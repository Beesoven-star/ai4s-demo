from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from src import organization_sources as sources


class OrganizationSourceTests(IsolatedAsyncioTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / 'watch.sqlite'
        sources.initialize(self.db)

    def test_storage_keeps_profiles_and_preserves_unchanged_checks(self):
        values = {'news': 'https://lab.example/news', 'paper': 'https://lab.example/publications'}
        sources.set_sources(self.db, 'one', 'lab', values)
        self.assertFalse(sources.request_check(self.db, 'two', 'lab'))
        self.assertTrue(sources.request_check(self.db, 'one', 'lab'))
        scheduled = sources.subscriptions(self.db, 'one')
        self.assertEqual([(row['kind'], row['url']) for row in scheduled['sources']], sorted(values.items()))
        self.assertTrue(all(row['next_check'] > 0 for row in scheduled['sources']))
        self.assertEqual(sources.subscriptions(self.db, 'two'), {'sources': [], 'entries': []})
        sources.set_sources(self.db, 'one', 'lab', values)
        self.assertEqual(sources.subscriptions(self.db, 'one'), scheduled)
        sources.set_sources(self.db, 'one', 'lab', {})
        self.assertEqual(sources.subscriptions(self.db, 'one'), {'sources': [], 'entries': []})

    def test_storage_rejects_non_public_urls_before_replacing_sources(self):
        valid = {'news': 'https://lab.example/latest'}
        sources.set_sources(self.db, 'one', 'lab', valid)
        for url in ('https://localhost/', 'http://127.0.0.1/', 'http://[::1]/', 'http://169.254.169.254/',
                    'https://www.example.org:8000/', 'file:///private', 'https://user@www.example.org/'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                sources.set_sources(self.db, 'one', 'lab', {'news': url})
        self.assertEqual(sources.subscriptions(self.db, 'one')['sources'][0]['url'], valid['news'])

    async def test_reads_homepage_publications_and_advertised_feed(self):
        homepage = b'<nav><a href="/papers">Publications</a></nav>'
        papers = b'''<main><nav><a href="/contact">Contact the research team</a></nav>
          <ul><li><a href="https://doi.org/10.1234/sample">An efficient accelerator for edge inference</a></li>
          <li><time class="published" datetime="2026-10-08">Oct 8</time><a href="/rf">A compact millimeter-wave transceiver</a></li></ul></main>'''
        downloads = [(homepage, 'https://lab.example/'), (papers, 'https://lab.example/papers')]
        with patch.object(sources, '_download', AsyncMock(side_effect=downloads)):
            self.assertEqual(await sources._read_entries(None, 'https://lab.example/', 'paper'), [
                ('https://doi.org/10.1234/sample', 'An efficient accelerator for edge inference', None),
                ('https://lab.example/rf', 'A compact millimeter-wave transceiver', '2026-10-08'),
            ])
        news = b'<link rel="alternate" type="application/rss+xml" href="/feeds/news.xml">'
        feed = b'''<?xml version="1.0"?>
          <rss version="2.0"><channel><title>Lab</title><link>https://lab.example/</link>
          <item><title>New compute platform</title><link>/update</link><pubDate>Thu, 08 Oct 2026 10:00:00 GMT</pubDate></item>
          </channel></rss>'''
        downloads = [(news, 'https://lab.example/news'), (feed, 'https://lab.example/feeds/news.xml')]
        with patch.object(sources, '_download', AsyncMock(side_effect=downloads)):
            self.assertEqual(await sources._read_entries(None, 'https://lab.example/news', 'news'),
                             [('https://lab.example/update', 'New compute platform', '2026-10-08')])

    async def test_resolver_rejects_any_non_public_connection_candidate(self):
        resolver = sources.PublicResolver()
        with patch('aiohttp.resolver.ThreadedResolver.resolve', AsyncMock(return_value=[
            {'host': '8.8.8.8'}, {'host': '10.10.0.1'},
        ])):
            with self.assertRaisesRegex(sources.SourceError, '非公开地址'):
                await resolver.resolve('lab.example')

    async def test_scheduled_checks_keep_first_seen_and_old_entries_on_failures(self):
        sources.set_sources(self.db, 'one', 'lab', {'news': 'https://lab.example/news'})
        entry = ('https://lab.example/first', 'First update', None)
        more = ('https://lab.example/second', 'Second update', None)
        now = datetime.now(sources.discovery.LOCAL_TZ) - timedelta(days=3)

        async def check(moment, result):
            with (patch.object(sources.time, 'time', return_value=moment.timestamp()),
                  patch.object(sources.discovery, '_now', return_value=moment.isoformat()),
                  patch.object(sources, 'fetch_entries', AsyncMock(**result))):
                return await sources.process_next(self.db)

        self.assertTrue(await check(now, {'return_value': [entry]}))
        self.assertFalse(await check(now + timedelta(minutes=4), {'return_value': [entry]}))
        tomorrow = now + timedelta(days=1, seconds=1)
        self.assertTrue(await check(tomorrow, {'return_value': [more, entry]}))
        week = now + timedelta(days=2, seconds=2)
        self.assertTrue(await check(week, {'side_effect': sources.SourceError('网站维护')}))
        status = sources.subscriptions(self.db, 'one')
        self.assertEqual([(row['url'], row['collected_at']) for row in status['entries']],
                         [(more[0], tomorrow.isoformat()), (entry[0], now.isoformat())])
        self.assertEqual(status['sources'][0]['error'], '网站维护')
        self.assertEqual(status['sources'][0]['next_check'], int(week.timestamp()) + sources.RETRY_INTERVAL)
        sources.set_sources(self.db, 'one', 'lab', {})
        self.assertEqual(sources.subscriptions(self.db, 'one')['entries'], [])
        sources.set_sources(self.db, 'one', 'lab', {'news': 'https://lab.example/news'})
        self.assertEqual(sources.subscriptions(self.db, 'one')['entries'], status['entries'])

    async def test_updates_are_discovered_beyond_initial_display_limit(self):
        sources.set_sources(self.db, 'one', 'lab', {'paper': 'https://lab.example/papers'})
        items = [(f'https://lab.example/{number}', f'Paper {number}', None) for number in range(51)]
        with patch.object(sources, 'fetch_entries', AsyncMock(return_value=items)):
            self.assertTrue(await sources.process_next(self.db))
        self.assertEqual(len(sources.subscriptions(self.db, 'one')['entries']), 50)
        with patch.object(sources, 'MIN_CHECK_GAP', 0):
            self.assertTrue(sources.request_check(self.db, 'one', 'lab'))
        new = ('https://lab.example/new', 'New paper', None)
        with patch.object(sources, 'fetch_entries', AsyncMock(return_value=items + [new])):
            self.assertTrue(await sources.process_next(self.db))
        entries = sources.subscriptions(self.db, 'one')['entries']
        self.assertEqual(len(entries), 51)
        self.assertIn(new[0], {entry['url'] for entry in entries})
        self.assertNotIn(items[-1][0], {entry['url'] for entry in entries})
