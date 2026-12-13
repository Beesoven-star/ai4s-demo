import csv
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src import discovery, technical_benchmark as bench


class TechnicalBenchmarkTest(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db = Path(self.directory.name) / 'discovery.sqlite'
        bench.initialize(self.db)

    def source(self, slug, abstract):
        discovery.upsert_items([{'title': slug, 'content_type': 'paper', 'url': f'https://example.org/{slug}',
                                 'source': 'Test', 'abstract_text': abstract}], db_path=self.db)
        return discovery.list_items(q=slug, db_path=self.db)['items'][0]['id']

    def test_exact_values_case_and_denominator(self):
        text = 'The link runs at 38 Gb/s per wavelength and 304 Gb/s total. Density is 2.1 Tb/s/mm2. The core uses 106 fJ/b. The other system peaks at 1.6 TB/s. Latency is 3 ns to 5 ns.'
        candidates = bench.find_candidates(text)
        self.assertEqual([(row['original'], row['value']) for row in candidates], [
            ('38 Gb/s', '38'), ('304 Gb/s', '304'), ('106 fJ/b', '0.106'), ('1.6 TB/s', '12800'),
        ])
        self.assertEqual(candidates[0]['suggested_scope'], 'wavelength')
        self.assertTrue(all(row['quote'] in text for row in candidates))
        self.assertEqual(bench.find_candidates('1.6 Tb/s')[0]['value'], '1600')

    def test_confirmation_keeps_evidence_and_is_idempotent(self):
        ident = bench.create_project('快照测试', self.db)['id']
        item = self.source('transmitter', 'The transmitter operates at 38 Gb/s per wavelength.')
        bench.add_sources(ident, [item, item], self.db)
        result = bench.get_project(ident, self.db)
        self.assertEqual(len(result['sources']), 1)
        position = result['sources'][0]['candidates'][0]['position']
        with self.assertRaisesRegex(ValueError, '单波长'):
            bench.confirm(ident, item, position, 'test', 'aggregate', 'unknown', '', '', self.db)
        with self.assertRaisesRegex(ValueError, '不存在'):
            bench.confirm(ident, item, 0, 'test', 'wavelength', 'unknown', '', '', self.db)
        bench.confirm(ident, item, position, 'test', 'wavelength', 'measurement', '8 波长', '', self.db)
        updated = bench.confirm(ident, item, position, '=不执行表格公式', 'wavelength', 'measurement', '单波长速率', '', self.db)
        self.assertEqual(len(updated['measurements']), 1)
        self.assertEqual(updated['measurements'][0]['quote'], 'The transmitter operates at 38 Gb/s per wavelength.')
        rows = list(csv.DictReader(StringIO(bench.export_csv(updated).decode('utf-8-sig'))))
        self.assertEqual(rows[0]['方案'], "'=不执行表格公式")
        self.assertEqual(rows[0]['原文摘录'], updated['measurements'][0]['quote'])

    def test_reported_comparison_requires_same_paper_and_same_conditions(self):
        ident = bench.create_project('论文内结果', self.db)['id']
        first = self.source('actual-study', 'APEX uses 0.69 pJ/bit and Simba uses 1.17 pJ/bit.')
        second = self.source('other-study', 'Independent study reports 0.5 pJ/bit.')
        sources = bench.add_sources(ident, [first, second], self.db)['sources']
        for source, scheme, index, conditions in [(sources[0], 'APEX', 0, 'BERT'), (sources[0], 'Simba', 1, 'BERT'),
                                                  (sources[1], 'Other', 0, 'BERT')]:
            result = bench.confirm(ident, source['item_id'], source['candidates'][index]['position'], scheme,
                                   'architecture', 'paper_comparison', conditions, 'BERT 对照', self.db)
        self.assertEqual(len(result['groups']), 1)
        self.assertEqual([row['scheme'] for row in result['groups'][0]['rows']], ['APEX', 'Simba'])
        self.assertEqual([Decimal(row['value']) for row in result['groups'][0]['rows']], [Decimal('0.69'), Decimal('1.17')])
        changed = bench.confirm(ident, first, sources[0]['candidates'][1]['position'], 'Simba',
                                'architecture', 'paper_comparison', 'ResNet', 'BERT 对照', self.db)
        self.assertEqual(changed['groups'], [])
