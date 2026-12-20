"""IC judgment endpoints used by the full workbench."""
from datetime import date as CalendarDate
from typing import Annotated, Literal
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from src import ic_judgment as store, ic_planning, ic_planning_analysis, ic_planning_updates, ic_topic_scope
from src import judgment_task_analysis, judgment_search, judgment_team_fit, judgment_verification, judgment_visit_advice
from src.web.research_subjects import require_ic


def private_response(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'


router = APIRouter(prefix='/api/ic-judgment', dependencies=[Depends(require_ic), Depends(private_response)])


async def _prepare_recommendations(task_id):
    try:
        await judgment_team_fit.recommend(task_id)
    except ValueError:
        # The matching page joins the same request and handles retryable failures.
        # A provider failure must never roll back a successfully created task.
        pass


def _created(row, background):
    if background is not None:
        background.add_task(_prepare_recommendations, row['id'])
    return row


class Form(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class PdfExport(Form):
    name: str = Field(min_length=1, max_length=240)
    html: str = Field(min_length=1, max_length=1_000_000)
    layout: Literal['standard', 'capability', 'visit-list', 'meeting-brief', 'planning-pack', 'comparison'] = 'standard'


@router.post('/export-pdf')
def download_pdf(body: PdfExport):
    from src.judgment_pdf import export_pdf

    filename = quote(body.name + '.pdf', safe='')
    return Response(export_pdf(body.name, body.html, layout=body.layout), media_type='application/pdf', headers={
        'Content-Disposition': f"attachment; filename*=UTF-8''{filename}",
        'Cache-Control': 'private, no-store',
    })


class Scope(Form):
    owners: list[str] = Field(max_length=20)
    topic: str = Field(min_length=1, max_length=100)
    indicators: list[str] = Field(min_length=3, max_length=5)
    title: str = Field(default='', max_length=160)
    goal: str = Field(default='', max_length=1200)


class TopicQuery(Form):
    title: str = Field(default='', max_length=160)
    goal: str = Field(default='', max_length=1200)
    capabilities: str = Field(default='', max_length=800)


class TaskInput(Form):
    title: str = Field(min_length=1, max_length=160)
    goal: str = Field(min_length=1, max_length=1200)
    topic: str = Field(min_length=1, max_length=100)
    criteria: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(min_length=3, max_length=5)
    owners: list[str] = Field(default_factory=list, max_length=20)


class PlanningReview(Form):
    version: int = Field(ge=0)
    demand: str = Field(default='', max_length=800)
    constraint: str = Field(default='', max_length=800)
    reference: str = Field(default='', max_length=500)
    hold: bool = False
    revisit: CalendarDate | None = None

    @model_validator(mode='after')
    def validate_decision(self):
        if self.hold and not self.constraint:
            raise ValueError('请记录暂缓原因。')
        return self


class PlanningTask(Form):
    days: Literal[7, 30]
    lead: str = Field(default='', max_length=120)
    version: str = Field(pattern='^[0-9a-f]{64}$')
    title: str = Field(min_length=1, max_length=160)
    goal: str = Field(min_length=1, max_length=1200)
    criteria: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(min_length=3, max_length=5)


class InsightRequest(Form):
    days: Literal[7, 30]
    version: str = Field(pattern='^[0-9a-f]{64}$')


class InsightTask(InsightRequest):
    topic: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=160)
    goal: str = Field(min_length=1, max_length=1200)
    criteria: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(min_length=3, max_length=5)


@router.get('/planning/insights')
def planning_insights(days: int = 30):
    if days not in (7, 30):
        raise HTTPException(422, '请选择 7 或 30 天。')
    return ic_planning_analysis.board(days)


@router.get('/planning/insights/saved')
def saved_insights(days: int = 30):
    if days not in (7, 30):
        raise HTTPException(422, '请选择 7 或 30 天。')
    return ic_planning_analysis.saved_board(days)


@router.get('/planning/insights/status')
def insights_status(days: int = 30):
    if days not in (7, 30):
        raise HTTPException(422, '请选择 7 或 30 天。')
    return ic_planning_updates.status(days)


@router.post('/planning/insights')
async def generate_insights(body: InsightRequest):
    try:
        return await ic_planning_analysis.generate(body.days, body.version)
    except ic_planning_analysis.AnalysisConflict as error:
        raise HTTPException(409, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post('/planning/insights/{key}/task', status_code=201)
def create_insight_task(key: str, body: InsightTask, background: BackgroundTasks = None):
    try:
        row = ic_planning_analysis.promote(key, body.days, body.version,
                                           body.model_dump(exclude={'days', 'version'}))
        return _created(row, background)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@router.get('/planning')
def planning(days: int = 30):
    if days not in (7, 30):
        raise HTTPException(422, '请选择 7 或 30 天。')
    return ic_planning.board(days)


@router.put('/planning/{topic}/review')
def save_planning_review(topic: str, body: PlanningReview):
    try:
        return ic_planning.save_review(topic, body.model_dump(mode='json'))
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@router.post('/planning/{topic}/supplement')
def supplement_planning(topic: str):
    try:
        return ic_planning.supplement(topic)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post('/planning/{topic}/task', status_code=201)
def create_planning_task(topic: str, body: PlanningTask, background: BackgroundTasks = None):
    try:
        row = ic_planning.promote(topic, body.days, body.version,
                                  body.model_dump(exclude={'days', 'version', 'lead'}), body.lead)
        return _created(row, background)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


class Value(Form):
    value: str = Field(min_length=1, max_length=300)
    status: Literal['已公开', '优势', '缺口', '已核实同口径']


class Work(Form):
    subjectId: str = Field(default='', max_length=100)
    name: str = Field(default='', max_length=160)
    city: str = Field(default='', max_length=40)
    affiliation: str = Field(default='', max_length=160)
    unitType: Literal['', 'university', 'institute', 'company', 'platform'] = ''
    topic: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=280)
    url: str = Field(min_length=8, max_length=2000)
    date: CalendarDate
    grade: Literal['A', 'B', 'C', 'D', 'internal']
    level: int = Field(ge=1, le=6)
    relation: Literal['parallel', 'alternative', 'complementary', 'partner']
    reason: str = Field(min_length=1, max_length=400)
    route: str = Field(min_length=1, max_length=200)
    boundary: str = Field(default='', max_length=400)
    evaluation: dict[Literal['bottleneck', 'breadth', 'enablement'], str]
    values: dict[str, Value] = Field(default_factory=dict, max_length=12)
    partnerId: str = Field(default='', max_length=100)
    cooperation: Literal['', 'paper', 'project', 'platform', 'deployment'] = ''
    science: Literal['', 'publication', 'national-project', 'award'] = ''

    @model_validator(mode='after')
    def check_classification(self):
        if (self.cooperation or self.science) and store.ic_visits.INTENT.search(self.title):
            raise ValueError('签约、发布或意向材料仅可登记为线索，请另附已经开展合作或取得成果的依据。')
        if bool(self.cooperation) != bool(self.partnerId):
            raise ValueError('请同时登记合作形式和合作对象')
        if (self.cooperation or self.science) and self.grade not in ('A', 'B'):
            raise ValueError('登记实质 AI 合作或高水平科研成果需要 A/B 级公开依据')
        return self

    @field_validator('url')
    @classmethod
    def link(cls, value):
        try:
            parsed = urlsplit(value)
            valid = parsed.scheme in ('http', 'https') and parsed.hostname and not parsed.username and not parsed.password
        except ValueError:
            valid = False
        if not valid or any(char.isspace() for char in value):
            raise ValueError('请填写可打开的 HTTP(S) 依据链接')
        return value

    @field_validator('date')
    @classmethod
    def publication_date(cls, value):
        if value > store.today():
            raise ValueError('成果日期不能晚于今天')
        return value

    @field_validator('evaluation')
    @classmethod
    def dimensions(cls, value):
        if set(value) != set(store.RUBRIC) or any(not text.strip() or len(text) > 300 for text in value.values()):
            raise ValueError('请填写三项成果评价，每项最多 300 字')
        return {key: text.strip() for key, text in value.items()}


class StageCheck(Form):
    subjectId: str = Field(min_length=1, max_length=100)
    signature: str = Field(pattern=r'^[0-9a-f]{64}$')
    related: bool
    level: int | None = Field(ge=1, le=6)


class SurveyOptions(Form):
    organization: str = Field(default='', max_length=100)
    material: str = Field(default='', max_length=260)


class Survey(SurveyOptions):
    task: str = Field(default='', pattern=r'^(?:rtl|hbm|local-[0-9a-f]{12})?$')
    indicator: str = Field(default='', max_length=100)
    direction: str = Field(default='', max_length=100)
    keyword: str = Field(default='', max_length=160)
    regions: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=30)
    types: list[Literal['university', 'institute', 'company', 'platform']] = Field(default_factory=list, max_length=4)
    capability: str = Field(default='', max_length=160)
    subject: str = Field(default='', max_length=100)
    scopes: list[Literal['person', 'team', 'unit', 'institution']] = Field(default_factory=list, max_length=4)


class SurveyAdvice(Survey):
    question: str = Field(default='', max_length=400)
    analyze: bool = False


class StudyParty(Form):
    id: str = Field(min_length=1, max_length=120)
    author: str = Field(min_length=2, max_length=140)
    affiliation: str = Field(min_length=2, max_length=360)


class StudyReview(Form):
    studyId: str = Field(min_length=1, max_length=300)
    signature: str = Field(pattern=r'^[a-f0-9]{64}$')
    previous: Literal['pending', 'confirmed', 'dismissed']
    status: Literal['pending', 'confirmed', 'dismissed']
    parties: list[StudyParty] = Field(default_factory=list, max_length=10)
    track: Literal['design', 'compute'] = 'design'
    topic: str = Field(default='', max_length=100)
    aiUse: str = Field(default='', min_length=12, max_length=360)
    question: str = Field(default='', min_length=8, max_length=240)
    version: int | None = Field(default=None, ge=1, le=999)
    checked: bool = False


class Contact(Form):
    status: Literal['unknown', 'contacted', 'uncontacted']
    date: CalendarDate | None = None
    contact: str = Field(default='', max_length=80)


class NameChoice(Form):
    context: str = Field(min_length=1, max_length=280)
    name: str = Field(min_length=1, max_length=160)
    subjectId: str = Field(min_length=1, max_length=100)


def task(task_id):
    for row in store.tasks():
        if row['id'] == task_id:
            return row
    raise HTTPException(404, '任务不存在')


@router.get('/comparison/{task_id}')
def comparison(task_id: str, include_related: bool = True):
    return store.compare(task(task_id), include_related)


@router.post('/comparison/{task_id}/recommendations')
async def recommend_teams(task_id: str):
    await run_in_threadpool(task, task_id)
    try:
        return await judgment_team_fit.recommend(task_id)
    except judgment_team_fit.Changed as error:
        raise HTTPException(409, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post('/recommend-topics')
def recommend_topics(body: TopicQuery):
    return {'topics': ic_topic_scope.recommend(body.title, body.goal, body.capabilities)}


@router.post('/comparison/{task_id}/analyze')
async def analyze_task(task_id: str, refresh: bool = False, online: bool = False):
    current = await run_in_threadpool(task, task_id)
    if not task_id.startswith('local-'):
        raise HTTPException(422, '此入口用于新建任务的公开证据分析。')
    existing = await run_in_threadpool(store.task_review, current)
    if existing is not None and not refresh and (not online or existing.get('search')):
        return existing
    current, indicators, signature, documents = await run_in_threadpool(store.task_review_sources, current)
    search = None
    if online:
        documents = dict(list(documents.items())[:12])
        search = await run_in_threadpool(judgment_search.enrich, current, indicators, documents)
    if not documents:
        raise HTTPException(422, (search or {}).get('warning') or '没有可分析的相关材料，已保留上次结果。')
    try:
        usage = {}
        matches = await judgment_task_analysis.analyze(current, indicators, documents, usage)
        review = {'matches': matches, 'materials': len(documents), 'search': search, 'usage': usage,
                  'sources': [{k: doc[k] for k in ('title', 'url', 'online', 'byline') if k in doc}
                              for doc in documents.values()]}
        batch = await run_in_threadpool(judgment_verification.collect, review['sources']) if online else None
        await run_in_threadpool(store.save_task_review, current, signature, review, verification=batch)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return judgment_task_analysis.checked_review(review, indicators)


@router.post('/comparison/{task_id}/verify')
def verify_sources(task_id: str, source: str = ''):
    try:
        return store.verify_task_sources(task(task_id), source_url=source)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get('/tasks')
def list_tasks():
    return {'tasks': store.tasks(), 'topics': ic_topic_scope.names()}


@router.get('/in-progress')
def in_progress():
    return {'tasks': store.in_progress_tasks()}


@router.post('/tasks', status_code=201)
def add_task(body: TaskInput, background: BackgroundTasks = None):
    try:
        return _created(store.create_task(body.model_dump()), background)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.delete('/tasks/{task_id}', status_code=204)
def delete_task(task_id: str):
    try:
        deleted = store.delete_task(task_id)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if not deleted:
        raise HTTPException(404, '任务不存在或已删除。')


@router.put('/comparison/{task_id}')
def scope(task_id: str, body: Scope):
    current = task(task_id)
    allowed = {row['id'] for row in current['criteria'] + current['metrics']}
    if len(set(body.owners)) != len(body.owners) or len(set(body.indicators)) != len(body.indicators) or not set(body.indicators) <= allowed:
        raise HTTPException(422, '请确认 3–5 项不同指标，并去除重复的承担队伍')
    try:
        store.save_task_config(task_id, body.model_dump())
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return {'saved': True}


@router.post('/comparison/{task_id}/work', status_code=201)
def add_work(task_id: str, body: Work):
    try:
        return {'id': store.add_work(task(task_id), body.model_dump(mode='json'))}
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.put('/comparison/{task_id}/stage-check')
def stage_check(task_id: str, body: StageCheck):
    try:
        return store.save_stage_check(task(task_id), body.model_dump())
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@router.post('/survey/options')
def survey_options(body: SurveyOptions):
    return store.survey(body.model_dump(), options_only=True)['options']


@router.post('/survey')
def survey(body: Survey):
    if body.task:
        task(body.task)
    if body.indicator and not body.task:
        raise HTTPException(422, '请先指定任务，再选取指标。')
    # Geography and institution types narrow a search, never initiate a ranking.
    if not (body.task or body.direction or body.keyword or body.capability or
            body.material or body.subject or body.organization):
        return store.survey({})
    return store.survey(body.model_dump())


@router.post('/survey/advice')
async def visit_advice(body: SurveyAdvice):
    if not (body.task or body.direction or body.keyword or body.capability or body.material):
        raise HTTPException(422, '请先填写调研问题或选择任务。')
    try:
        return await judgment_visit_advice.recommend(body.model_dump(exclude={'analyze'}), generate=body.analyze)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get('/collaborations')
def collaboration_queue():
    return store.collaboration_queue()


@router.put('/collaborations')
def review_collaboration(body: StudyReview):
    try:
        return store.review_collaboration(body.model_dump())
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@router.get('/cards/{subject_id}')
def card(subject_id: str):
    result = store.evidence_index()[1].get(subject_id)
    if result is None:
        raise HTTPException(404, '主体不存在')
    partners = {}
    for partner in result['partners']:
        row = partners.setdefault((partner['id'], partner['form']), {**partner, 'sources': {}})
        for source in partner['sources']:
            key = store.source_key(source['url'])
            prior = row['sources'].get(key)
            if not prior or source['grade'] < prior['grade']:
                row['sources'][key] = source
    rows = [{**row, 'sources': sorted(row['sources'].values(), key=lambda source: (
        source['grade'], source['title']))} for row in partners.values()]
    rows.sort(key=lambda row: (row['sources'][0]['grade'], -len(row['sources']), row['name']))
    works = sorted(result['results'], key=lambda r: (r['grade'] in ('A', 'B'), r['date'], r['grade'] == 'A'), reverse=True)
    relevant_topics = {key for work in works for key in work.get('formalTopics', ())}
    direct = {work.get('taskId') for work in works if work['grade'] in ('A', 'B')}
    tasks = []
    for entry in store.tasks():
        config = store.task_config(entry['id']) or {}
        actual = config.get('topic', entry['topic'])
        assigned = subject_id in config.get('owners', ())
        is_direct = assigned or entry['id'] in direct
        if is_direct or actual in relevant_topics:
            tasks.append({'id': entry['id'], 'title': config.get('title') or entry['title'], 'topic': actual,
                          'direct': is_direct})
    tasks.sort(key=lambda t: not t['direct'])
    return {**result, 'results': works, 'partners': rows, 'formalTopics': store.ic_topic_scope.names(),
            'stages': store.STAGES, 'tasks': tasks}


@router.get('/contacts/{subject_id}')
def contact(subject_id: str):
    return store.contact_records().get(subject_id, store.contact_status(None, store.today()))


@router.put('/contacts/{subject_id}')
def update_contact(subject_id: str, body: Contact):
    if body.date and body.date > store.today():
        raise HTTPException(422, '联系日期不能晚于今天')
    if body.status == 'contacted' and not body.date:
        raise HTTPException(422, '已联系时请填写最近联系日期')
    record = body.model_dump(mode='json')
    if body.status != 'contacted':
        record['date'] = ''
    if body.status == 'unknown':
        record['contact'] = ''
    try:
        store.save_contact(subject_id, record)
    except KeyError as error:
        raise HTTPException(404, '主体不存在') from error
    return store.contact_records()[subject_id]


@router.get('/name-choice')
def find_name_choice(context: str, name: str):
    return {'id': store.resolve_name(context, name)}


@router.put('/name-choice')
def choose_name(body: NameChoice):
    try:
        return {'id': store.resolve_name(body.context, body.name, body.subjectId)}
    except KeyError as error:
        raise HTTPException(404, '主体不存在') from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
