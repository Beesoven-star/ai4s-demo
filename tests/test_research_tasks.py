from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src import discovery, research_task_model as model, research_task_scope as scope_service, research_tasks as tasks


class ResearchTasksTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / 'discovery.sqlite'
        tasks.initialize(self.db)

    def add(self, slug, title, *, kind='paper', abstract=''):
        url = f'https://example.org/{slug}'
        discovery.upsert_items([{'title': title, 'content_type': kind, 'url': url, 'source': 'Test',
                                 'abstract_text': abstract, 'summary_kind': 'source'}], db_path=self.db)
        return url

    def scope(self, goal='reproduce'):
        return scope_service.Scope(title='封装热点', question='堆叠方案如何影响热点？', goal=goal,
                                   deliverable=scope_service.GOALS[goal][1], constraints='公开算例',
                                   topics=scope_service.THERMAL_TERMS, context=scope_service.PACKAGING)

    def test_manual_flow_has_no_preselected_direction(self):
        result = scope_service.manual_clarification()
        self.assertEqual(result['directions'], [])
        self.assertFalse(result['model_used'])
        self.assertEqual(scope_service.draft_route(self.scope('survey'))[0]['id'], 'scope')
        self.assertEqual(scope_service.draft_route(self.scope())[0]['id'], 'baseline')

    def test_model_questions_only_show_directions_with_retrieved_evidence(self):
        paper = self.add('aging', 'Bias Temperature Instability in Ring Oscillators', abstract='Estimates oscillator aging.')
        self.add('news', 'Ring Oscillator Drift Measurement', kind='news')
        self.add('other', 'AI-Assisted Chip Design and Verilog Verification')
        scope = scope_service.Scope(title='环形振荡器老化', question='如何测量频率漂移？', goal='survey',
                                    deliverable='梳理测量方法', topics=['ring oscillator', 'ring oscillators'])
        proposals = model.RetrievalProposals(directions=[scope])
        candidates, searches = model.clarification_candidates(proposals, self.db)
        self.assertEqual({item['kind'] for item in candidates.values()}, {'paper', 'news'})
        self.assertEqual(set(candidates), set(searches[0]['candidate_ids']))
        evidence_id = next(ident for ident, item in candidates.items() if item['url'] == paper)
        generated = model.GroundedClarification(question='你想估算长期老化，还是先量一次频率漂移？',
            goal_question='手头有温度与振荡频率的实测数据吗？', directions=[
                model.GroundedDirection(scope=scope, evidence_ids=[evidence_id, 'unverified'], distinction='论文介绍了环振老化估计。'),
                model.GroundedDirection(scope=scope, evidence_ids=['unverified'], distinction='当前方向缺少证据。'),
            ])
        result = model.grounded_clarification(generated, proposals, candidates)
        self.assertTrue(result['model_used'])
        self.assertEqual(result['question'], generated.question)
        self.assertEqual(result['goal_question'], generated.goal_question)
        self.assertEqual(len(result['directions']), 1)
        self.assertEqual([item['id'] for item in result['directions'][0]['examples']], [evidence_id])

    def test_resource_limits_change_reproduction_ranking(self):
        self.add('pdk', 'Thermal Analysis for Chiplet Stacking', abstract='Uses a process design kit (PDK) and GDS.')
        self.add('open', 'Thermal Analysis for 3D IC Packaging', abstract='Provides an open-source benchmark.')
        scope = self.scope().model_copy(update={'constraints': '两周，只用公开参数，没有厂商版图和工艺包。'})
        result = scope_service.preview(scope, self.db)
        self.assertTrue(result['sample'][0]['url'].endswith('/open'))
        self.assertIn('公开替代输入', result['sample'][1]['reason'])

    def test_background_matches_and_proposal_are_idempotent(self):
        task_id = tasks.create_task('跟踪封装热点', self.scope(), self.db)['id']
        paper = self.add('m3', 'Thermal Simulation for Chiplet Systems')
        self.add('tsv', 'Thermal Stress in TSV Array')
        self.add('ucie', 'UCIe Chiplet Verification', kind='news')
        self.add('stack', 'Thermal Sensitivity of 3D IC Stacking', kind='news', abstract='Materials affect temperature.')
        self.assertTrue(tasks._process_changes(self.db))
        result = tasks.get_task(task_id, self.db)
        self.assertEqual([m['status'] for m in result['materials']].count('accepted'), 2)
        self.assertEqual([m['status'] for m in result['materials']].count('pending'), 1)
        self.assertFalse(result['suggestions'])
        self.assertFalse(tasks._process_changes(self.db))
        self.assertEqual(tasks.get_task(task_id, self.db)['activity'], result['activity'])
        self.add('m3', 'Thermal Simulation for Chiplet Systems', abstract='An open-source benchmark is provided.')
        self.assertTrue(tasks._process_changes(self.db))
        result = tasks.get_task(task_id, self.db)
        item = next(m for m in result['materials'] if m['url'] == paper)
        self.assertEqual(item['basis'], 'abstract')
        self.assertEqual(result['route']['version'], 1)
        self.assertEqual(result['suggestions'][0]['item_id'], item['id'])
        result = tasks.decide_suggestion(task_id, item['id'], True, self.db)
        self.assertEqual(result['route']['version'], 2)
        self.assertIn(item['title'], result['route']['steps'][0]['notes'])
        self.assertEqual(len(result['versions']), 2)

    def test_pause_resume_and_manual_dismissal(self):
        task_id = tasks.create_task('跟踪封装热点', self.scope(), self.db)['id']
        tasks.change_tracking(task_id, True, self.db)
        self.add('method', 'Thermal Simulation in Chiplet Packaging')
        self.assertFalse(tasks._process_changes(self.db))
        self.assertEqual(tasks.get_task(task_id, self.db)['materials'], [])
        result = tasks.change_tracking(task_id, False, self.db)
        item_id = result['materials'][0]['id']
        tasks.decide_material(task_id, item_id, 'dismissed', self.db)
        self.add('method', 'Thermal Simulation in Chiplet Packaging', abstract='Open-source benchmark available')
        tasks._process_changes(self.db)
        result = tasks.save_scope(task_id, self.scope(), db_path=self.db)
        self.assertEqual(result['materials'], [])
        self.assertEqual(result['route']['version'], 1)

    def test_manual_material_follows_revised_scope_and_route(self):
        self.add('tsv', 'Thermal Stress in TSV Array')
        task = tasks.create_task('跟踪封装热点', self.scope(), self.db)
        item_id = task['materials'][0]['id']
        tasks.decide_material(task['id'], item_id, 'accepted', self.db)
        task = tasks.save_scope(task['id'], self.scope('survey'), replace_route=True, db_path=self.db)
        self.assertEqual(task['materials'][0]['status'], 'accepted')
        self.assertEqual(task['materials'][0]['step'], 'compare')
        self.assertEqual(task['route']['version'], 2)

    def test_model_route_and_materials_are_confirmed_from_the_exact_preview(self):
        self.add('abstract', 'Thermal Simulation of Chiplet Systems', abstract='Includes simulation conditions.')
        self.add('metadata', 'Thermal Benchmark for Chiplet Systems')
        scope = self.scope()
        candidates, cursor = model.candidate_pool(scope, self.db)
        route = [model.DraftStep(id=step['id'], title='模型建议 ' + step['title'], action=step['action'],
                                 done_when=step['done_when']) for step in scope_service.draft_route(scope)]
        result = model.ModelPlan(route=route, reviews=[model.MaterialReview(
            id=item['id'], status='accepted', step='baseline', reason='封装热仿真的基线候选。',
        ) for item in candidates])
        partial = model.validate_plan(scope, candidates, result.model_copy(update={
            'reviews': [result.reviews[0].model_copy(update={'id': 'unknown'}), result.reviews[1]],
        }))
        self.assertTrue(all(item['id'] != 'unknown' for item in partial['rows']))
        self.assertTrue(any('未完成' in item['reason'] and item['status'] == 'pending' for item in partial['rows']))
        plan = model.validate_plan(scope, candidates, result) | {'cursor': cursor}
        key = tasks.save_model_preview(scope, plan, self.db)
        with self.assertRaisesRegex(ValueError, '范围已经变更'):
            tasks.create_task('试用光仿真', scope.model_copy(update={'title': '其他范围'}), self.db, preview_id=key)
        task = tasks.create_task('试用热仿真', scope, self.db, preview_id=key)
        self.assertEqual(task['route']['steps'][0]['title'], route[0].title)
        self.assertEqual([item['status'] for item in task['materials']], ['accepted', 'pending'])
        with self.assertRaisesRegex(ValueError, '已使用'):
            tasks.create_task('试用热仿真', scope, self.db, preview_id=key)

    def test_model_query_expansion_keeps_user_exclusions(self):
        self.add('sim', 'Photonic Computing System Simulation', abstract='Compares electronic and photonic parts.')
        self.add('marketing', 'Photonic Computing Funding News', kind='news', abstract='Company fundraising.')
        scope = self.scope().model_copy(update={'topics': ['optical computing'], 'context': [], 'exclude': ['funding']})
        initial, _ = model.candidate_pool(scope, self.db)
        expanded, _ = model.candidate_pool(scope, self.db, expanded=['photonic computing'])
        self.assertFalse(initial)
        self.assertEqual([item['url'].split('/')[-1] for item in expanded], ['sim'])
        self.assertEqual(scope.topics, ['optical computing'])

    def test_model_subject_anchors_narrow_broad_search_only(self):
        self.add('sim', 'Photonic Computing System Simulation', abstract='Compares electronic and photonic parts.')
        self.add('generic', 'Electronic Computing System Simulation', abstract='Characterizes electronic logic.')
        self.add('seed', 'Optical Computing Benchmark', abstract='Baseline with experimental apparatus.')
        scope = self.scope().model_copy(update={'topics': ['optical computing'], 'context': []})
        results, _ = model.candidate_pool(scope, self.db, expanded=['computing system simulation'], anchors=['photonic'])
        self.assertEqual([item['url'].split('/')[-1] for item in results][:2], ['seed', 'sim'])

    def test_model_keeps_bounded_lists_when_query_response_has_extra_metadata(self):
        expansion = model.QueryExpansion.model_validate({'type': 'object',
                                                       'topics': [f'term {i}' for i in range(20)],
                                                       'anchors': [' Photonic ', 'photonic']})
        self.assertEqual(len(expansion.topics), 14)
        self.assertEqual(expansion.anchors, ['photonic'])
