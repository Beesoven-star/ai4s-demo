from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src import discovery, research_question_followup as followup
from src.research_analysis import AnalysisService


class QuestionFollowupTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db = Path(temporary.name) / 'discovery.sqlite'
        self.service = AnalysisService(self.db)

    def store(self, slug, title, created_at, *, kind='paper', summary='', summary_kind='source'):
        with patch.object(discovery, '_now', return_value=created_at):
            discovery.upsert_items([{
                'title': title, 'url': f'https://example.org/{slug}', 'content_type': kind, 'source': 'Library fixture',
                'published_at': '2026-10-01', 'collected_at': created_at, 'summary_kind': summary_kind,
                'summary': summary,
            }], db_path=self.db)
        return next(item for item in discovery.list_items(db_path=self.db)['items'] if item['title'] == title)

    def test_saved_question_links_only_new_or_recent_material_with_visible_evidence(self):
        old = '2026-11-15T11:00:00+08:00'
        cited = self.store('cited', 'Silicon Photonics for Chiplet Interconnects', old)
        already_read = self.store('already-read', 'Near-Memory Computing with Chiplets', old)
        claim = {'text': '芯粒化光互连与近存计算', 'source_ids': ['S001'],
                 'evidence': [{'source_id': 'S001', 'quote': cited['title']}]}
        snapshot_sources = [
            {**item, 'ref': f'S{index:03d}'} for index, item in enumerate([cited, already_read], 1)
        ]
        self.service._save({'id': 'run', 'created_at': old, 'status': 'success', 'sources': snapshot_sources,
                            'report': {'title': 'Report', 'research_question': {
                                'question': claim, 'motivation': claim, 'approach': ['Build'], 'validation': ['Compare'],
                            }}})
        with patch.object(discovery, '_now', return_value='2026-12-05T11:00:00+08:00'):
            saved = self.service.save_question('run')
        original_report = self.service.get('run')
        recent = self.store('recent', 'In-Memory Computing Accelerator', old)
        future = '2026-12-06T12:00:00+08:00'
        self.store('weak', 'Chiplets for generic product design', future, kind='news')
        self.store('synthetic', 'A general show report', future, kind='news',
                   summary='Optical interconnect and processing-in-memory', summary_kind='ai')
        first = followup.for_questions(self.db, [saved])['run']
        self.assertEqual(first['new'], [])
        self.assertEqual([item['id'] for item in first['recent']], [recent['id']])

        paper = self.store('paper', 'Co-Packaged Optics for Processing-in-Memory Chiplets', future)
        news = self.store('news', 'A Silicon Photonics interconnect prototype', future, kind='news')
        after = followup.for_questions(self.db, [saved])['run']
        self.assertEqual([item['id'] for item in after['new']], [paper['id'], news['id']])
        self.assertEqual(after['recent'], first['recent'])
        self.assertTrue(all(reason['term'] in item['title'] and reason['field'] == '题名'
                            for item in after['new'] for reason in item['reasons']))
        self.assertEqual(self.service.list_questions(), [saved])
        self.assertEqual(self.service.get('run'), original_report)
