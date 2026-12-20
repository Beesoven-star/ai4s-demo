from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from src import standards_progress as standards


class StandardsProgressTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / 'discovery.sqlite'
        standards.initialize(self.db)

    def test_ucie_keeps_announcement_and_not_supporting_quote(self):
        events = standards.parse('ucie', '''
        <ul><li><a href="/real-announcement">UCIe Consortium Advances System Integration with UCIe 10.0 Specification</a> / March 2, 2030</li>
        <li><a href="/quotes">UCIe 10.0 Statements of Support</a> March 2, 2030</li>
        <li><a href="/previous">UCIe™ Consortium Releases its 9.1 Specification</a> February 7, 2029</li></ul>''')
        self.assertEqual([(event.version, event.status, event.date) for event in events], [
            ('10.0', 'released', '2030-03-02'), ('9.1', 'released', '2029-02-07'),
        ])

    def test_pcie_only_base_formal_catalog_entries(self):
        rows = [
            ['PCI Express Base Specification Revision 6.0.1, Version 1.0', 'Specification', '6.0', '09/13/2022'],
            ['PCI Express Base Specification Revision 7.1 Showing Changes', 'Change Bar', '7.1', '09/17/2026'],
            ['PCI Express Base Specification Revision 7.1', 'Specification', '7.1', '09/17/2026'],
            ['PCI Express Card Electromechanical Specification Revision 8.0', 'Specification', '8.0', '11/25/2026'],
        ]
        html = '<table>' + ''.join(f'<tr><td><a href="/specification/item-{index}">{title}</a></td>'
                                  f'<td>PCI Express</td><td>{kind}</td><td>{label}</td><td>{day}</td></tr>'
                                  for index, (title, kind, label, day) in enumerate(rows)) + '</table>'
        events = standards.parse('pcie_catalog', html)
        self.assertEqual([event.version for event in events], ['6.0.1', '7.1'])
        self.assertTrue(all(event.status == 'released' for event in events))

    def test_newsroom_separates_draft_and_first_party_announcement(self):
        draft = standards.parse('pcie_newsroom', '<li><a href="/blog/draft">PCIe® 8.0 Specification, Draft 0.5 Now Available</a> Fri, 05/01/2026 - 14:47</li>')
        news = standards.parse('pcie_releases', '''
          <li>Vendor (August 5, 2025) <a href="https://example.org/report">Vendor Announces PCI Express 8.0 Specification</a></li>
          <li>PCI-SIG (August 5, 2025) <a href="https://example.org/press">PCI-SIG® Announces PCI Express® 8.0 Specification</a></li>''')
        self.assertEqual((draft[0].status, draft[0].revision), ('draft', '0.5'))
        self.assertEqual(len(news), 1)
        self.assertEqual(news[0].status, 'announced')
        self.assertTrue(news[0].url.startswith('https://pcisig.com/'))

    def test_jedec_uses_the_press_release_dateline_and_checks_the_subject(self):
        def row(title, path):
            return (f'<tr><td class="views-field-title"><a href="{path}">{title}</a></td>'
                    '<td class="views-field-created">Nov 2026</td></tr>')

        html = '<table>' + ''.join([
            row('JEDEC® Previews Next-Generation DDR6 DRAM: Higher Performance', '/news/pressreleases/ddr6'),
            row('JEDEC Publishes New DDR5 SPD Standard', '/news/pressreleases/spd'),
            row('JEDEC Publishes LPDDR6 Standard', '/news/pressreleases/lpddr6'),
            row('JEDEC Releases DDR7 SDRAM', 'https://example.org/news/pressreleases/ddr7'),
            row('New JEDEC® SPHBM4 Standard Enables HBM4-Class Bandwidth', '/news/pressreleases/sphbm4'),
        ]) + '</table>'
        articles = {
            'lpddr6': '<p>JULY 9, 2025 – JEDEC announced publication of JESD209-6.</p>',
            'ddr6': '<p>NOVEMBER 18, 2026 – JEDEC unveils a preview.</p>',
            'sphbm4': '<p>JULY 13, 2026 – JEDEC announced the publication of JESD330-4.</p>',
        }
        events = standards.parse('jedec_news', html, lambda url: '<div id="block-system-main">' +
                                 articles[url.split('/')[-1]] + '</div>')
        self.assertEqual([(event.family, event.version, event.status, event.date, event.series) for event in events], [
            ('ddr', '6', 'announced', '2026-11-18', ''),
            ('lpddr', '6', 'released', '2025-07-09', ''),
            ('hbm', '4', 'released', '2026-07-13', 'SPHBM'),
        ])
        self.assertEqual(events[1].document, 'JESD209-6')
        self.assertEqual(events[2].document, 'JESD330-4')

    def test_jedec_catalog_discovers_a_new_revision_and_preserves_published_month(self):
        html = '''
        <div class="field-item" property="content:encoded">
          <p><a href="/news/pressreleases/ddr6">DDR6</a> and HBM5 are in development in JEDEC.</p>
          <p>JEDEC published the latest DDR5 update <a href="/standards-documents/docs/jesd79-5e">JESD79-5E</a>.</p>
        </div>'''
        detail = '''
        <h1>DDR5 SDRAM</h1>
        <div id="block-system-main">JESD79-5E
          <div class="date-display-single">Release Number: Version 1.50</div>
          <div class="date-display-single">Published: Feb 2027</div>
        </div>'''
        events = standards.parse('jedec_memory', html, lambda url: detail)
        self.assertEqual([(event.family, event.status, event.document, event.date, event.edition) for event in events], [
            ('hbm', 'development', '', '', ''),
            ('ddr', 'released', 'JESD79-5E', '2027-02', '1.50'),
        ])
        stamp, _ = standards._claim(self.db)
        standards._finish(self.db, 'jedec_memory', stamp, events, None)
        standards.initialize(self.db)
        data = standards.get_standards(self.db)
        hbm = next(item for item in data['families'] if item['id'] == 'hbm')
        ddr = next(item for item in data['families'] if item['id'] == 'ddr')
        self.assertEqual(hbm['released']['document'], 'JESD270-4A')
        self.assertEqual(hbm['preview']['version'], '5')
        self.assertEqual(ddr['released']['document'], 'JESD79-5E')
        self.assertEqual(ddr['preview']['version'], '6')
        self.assertIn('JESD79-5D', {event['document'] for event in data['events'] if event['family'] == 'ddr'})

    def test_jedec_recent_catalog_accepts_base_spec_and_can_have_no_matches(self):
        def row(title, document):
            return (f'<tr><td class="views-field-title"><a href="/standards-documents/docs/{document.lower()}">{title}</a></td>'
                    f'<td class="views-field-field-doc-full-number">{document}</td>'
                    '<td class="views-field-field-doc-date-published">Feb 2027</td></tr>')
        accessory = row('Addendum No. 1 to JESD330-4 SPHBM4 for Bump Map', 'JESD330-4-1')
        spec = row('High Bandwidth Memory (HBM5) DRAM', 'JESD270-5')
        events = standards.parse('jedec_recent', '<table>' + accessory + spec + '</table>')
        self.assertEqual([(event.family, event.version, event.status) for event in events], [('hbm', '5', 'released')])
        self.assertEqual(standards.parse('jedec_recent', '<table>' + accessory + '</table>'), [])

    def test_jedec_follows_official_document_redirects_only(self):
        alias = standards.JEDEC + '/standards-documents/docs/jesd270-4'
        canonical_path = '/standards-documents/docs/jesd270-4a'
        with patch.object(standards, 'build_opener') as build, patch.object(standards, 'sleep'), \
                patch.object(standards, 'jedec_next_request', 0.0):
            opener = build.return_value
            page = MagicMock()
            page.__enter__.return_value.read.return_value = b'HBM4 revision'
            opener.open.side_effect = [HTTPError(alias, 301, 'Moved', {'Location': canonical_path}, None), page]
            self.assertEqual(standards._read_page(alias), b'HBM4 revision')
            self.assertEqual(opener.open.call_args.args[0].full_url, standards.JEDEC + canonical_path)
            opener.open.reset_mock()
            opener.open.side_effect = HTTPError(alias, 301, 'Moved', {'Location': 'https://example.org/'}, None)
            with self.assertRaises(ValueError):
                standards._read_page(alias)
            self.assertEqual(opener.open.call_count, 1)

    def test_full_pci_blog_accepts_no_draft_but_not_broken_markup(self):
        def post(name, slug):
            return f'''<div class="views-row">
                <div class="views-field-title"><a href="/blog/{slug}">{name}</a></div>
                <div class="views-field-created">December 16,  2026</div></div>'''
        news = post('PCIe CEM Form Factor Evolution', 'cem')
        draft = post('PCIe® 8.0 Specification, Draft 0.5 Now Available', 'draft')
        with patch.object(standards, '_read_page', side_effect=[news, news + draft, '<p>not a blog</p>']):
            events, updates = standards._fetch('pcie_newsroom')
            self.assertEqual(events, [])
            self.assertEqual([(item.family, item.date) for item in updates], [('pcie', '2026-12-16')])
            events, updates = standards._fetch('pcie_newsroom')
            self.assertEqual([(item.version, item.revision) for item in events], [('8.0', '0.5')])
            self.assertEqual(len(updates), 1)
            with self.assertRaises(ValueError):
                standards._fetch('pcie_newsroom')

    def test_cxl_release_and_blog_do_not_confuse_third_party_links(self):
        def card(title, path):
            return f'''<div class="vtm_ue_card"><div class="vtm_ue_title"><a href="{path}">{title}</a></div>
                <div class="vtm_ue_event_date">Nov 18, 2025</div></div>'''
        title = 'CXL Consortium Releases the Compute Express Link 4.0 Specification'
        rows = standards.parse('cxl_releases', card(title, '/wp-content/4.pdf') +
            card(title.replace('4.0', '9.0'), 'https://example.org/wp-content/9.pdf') +
            card('Statements of Support for CXL 5.0 Specification', '/wp-content/support.pdf'))
        self.assertEqual([(e.family, e.version, e.date) for e in rows], [('cxl', '4.0', '2025-11-18')])
        updates = []
        html = card('CXL DevCon', '/blog/devcon').replace('vtm_ue_event_date','vtm_ue_meta')
        self.assertEqual(standards.parse('cxl_blog', html, updates=updates), [])
        self.assertEqual(updates[0].kind, '会议与工作组')

    def test_memory_peripherals_do_not_change_generations(self):
        def row(title, number):
            return f'''<tr><td class="views-field-title"><a href="/standards-documents/docs/{number}">{title}</a></td>
                <td class="views-field-field-doc-full-number">{number}</td>
                <td class="views-field-field-doc-date-published"><span class="date-display-single"
                content="2026-12-11T00:00:00-08:00">Dec 2026</span></td></tr>'''
        updates = []
        rows = standards.parse('jedec_recent', '<table>' + row('DDR6 DIMM SOCKET', 'SO-035A') +
            row('LPDDR6 CAMM SOCKET', 'SO-036A') + row('Graphics Double Data Rate 7 SGRAM Standard (GDDR7)', 'JESD239F')
            + '</table>', updates=updates)
        self.assertEqual([(e.family, e.version) for e in rows], [('gddr', '7')])
        self.assertEqual([(u.family, u.date) for u in updates], [('ddr','2026-12-11'), ('lpddr','2026-12-11')])
        mobile = '''<div class="field-item" property="content:encoded"><div>LPDDR5 and LPDDR5X
          <a href="/standards-documents/docs/jesd209-5c">website</a></div></div>'''
        page = '''<h1>LOW POWER DOUBLE DATA RATE (LPDDR) 5/5X</h1><div id="block-system-main">JESD209-5C
          <span class="date-display-single">Published: Jul 2023</span></div>'''
        self.assertEqual(standards.parse('jedec_mobile', mobile, lambda url: page)[0].family, 'lpddr')

    def test_nvlink_is_vendor_technology_and_rss_requires_own_origin(self):
        generation = standards.parse('nvlink_product', '<p>Sixth-generation NVIDIA NVLink compared to PCIe Gen 6.</p>')
        self.assertEqual([(e.status, e.version, e.date) for e in generation], [('generation','6','')])
        item = '<item><title>Chiplets</title><pubDate>Wed, 07 Oct 2026 23:06:07 GMT</pubDate><link>/post/a</link></item>'
        updates = []
        standards.parse('ucie_blog', '<rss><channel>' + item +
            item.replace('/post/a', 'https://example.org/post/a') + '</channel></rss>', updates=updates)
        self.assertEqual([(u.family, u.date) for u in updates], [('ucie','2026-10-07')])

    def test_upgrade_keeps_original_data_and_rechecks_do_not_reset_added_time(self):
        old = self.db.with_name('legacy.sqlite')
        with closing(sqlite3.connect(old)) as db, db:
            db.execute('CREATE TABLE ic_standard_events(id TEXT PRIMARY KEY, priority INTEGER, payload TEXT)')
        standards.initialize(old)
        self.assertIsNone(standards.get_standards(old)['last_added_at'])
        stamp, _ = standards._claim(old)
        item = standards.Update('cxl_blog','cxl','2026-12-01','CXL blog','https://computeexpresslink.org/blog/test','技术解读')
        standards._finish(old, 'cxl_blog', stamp, [], None, [item])
        self.assertIsNotNone(standards.get_standards(old)['last_added_at'])
        with closing(sqlite3.connect(old)) as db, db:
            db.execute("UPDATE ic_standard_updates SET added_at='2026-01-01T00:00:00+00:00'")
        standards.initialize(old)
        standards._finish(old, 'cxl_blog', stamp, [], None, [item])
        standards._finish(old, 'ucie', stamp, [], 'offline')
        with closing(sqlite3.connect(old)) as db:
            data = standards.public_overview(db)
        self.assertEqual(data['last_added_at'], '2026-01-01T00:00:00+00:00')
        self.assertEqual(data['last_checked_at'], stamp)
        self.assertEqual(len(data['updates']), 1)
        self.assertTrue(all('error' not in f for f in data['feeds']))
        self.assertTrue(all(e['title'] != item.title for e in data['events']))

    def test_cache_uses_catalog_for_duplicate_and_keeps_previous_data_on_failure(self):
        stamp, due = standards._claim(self.db)
        self.assertIn('pcie_catalog', due)
        self.assertEqual(standards._claim(self.db)[1], [])
        catalog = standards.Event('pcie_catalog', 'pcie', '10.0', 'released', '', '2030-03-02', 'Catalog', 'https://pcisig.com/specifications')
        news = standards.Event('pcie_releases', 'pcie', '10.0', 'released', '', '2030-03-02', 'Press notice', 'https://pcisig.com/newsroom')
        standards._finish(self.db, 'pcie_catalog', stamp, [catalog], None)
        standards._finish(self.db, 'pcie_releases', stamp, [news], None)
        standards._finish(self.db, 'ucie', stamp, [], '暂时无法访问官方页面')
        data = standards.get_standards(self.db)
        pcie = next(item for item in data['families'] if item['id'] == 'pcie')
        ucie = next(item for item in data['families'] if item['id'] == 'ucie')
        self.assertEqual(pcie['released']['source'], 'pcie_catalog')
        self.assertIsNone(pcie['preview'])
        self.assertEqual(sum(event['version'] == '10.0' for event in data['events']), 1)
        self.assertIsNotNone(ucie['released'])
        self.assertEqual(next(feed for feed in data['feeds'] if feed['id'] == 'ucie')['error'], '暂时无法访问官方页面')
