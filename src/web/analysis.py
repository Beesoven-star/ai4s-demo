"""Evidence preview, model connection, and asynchronous analysis API."""
import os

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from src import analysis_connection, research_question_followup
from src.research_analysis import Filters, MAX_SOURCES, select, export_markdown, filter_options

router=APIRouter(prefix='/api/analysis',tags=['research analysis'])


def require_research_questions():
    if os.environ.get('DNEWS_RESEARCH_DOMAIN') != 'ic':
        raise HTTPException(404, '当前工作台不提供在研问题')


@router.get('/questions')
def research_questions(request: Request):
    require_research_questions()
    return request.app.state.research_analysis.list_questions()


@router.get('/questions/follow-up')
def research_question_materials(request: Request):
    require_research_questions()
    service = request.app.state.research_analysis
    return {'lookback_days': research_question_followup.LOOKBACK_DAYS,
            'questions': research_question_followup.for_questions(service.db_path, service.list_questions())}


@router.post('/runs/{run_id}/question')
def save_question(run_id: str, request: Request):
    require_research_questions()
    try:
        return request.app.state.research_analysis.save_question(run_id)
    except KeyError:
        raise HTTPException(404, '分析记录不存在')
    except ValueError:
        raise HTTPException(409, '请从已完成且通过引用核验的报告收录问题')


@router.get('/options')
def options(request: Request):
    return filter_options(request.app.state.research_analysis.db_path)


def _with_reading_status(request: Request, status: dict):
    if os.environ.get('DNEWS_RESEARCH_DOMAIN') == 'ic':
        from src.ic_paper_analysis import QUEUE
        waiting = QUEUE.held_paper_count(request.app.state.research_analysis.db_path)
        if waiting is not None:
            return {**status, 'paused_paper_count': waiting}
    return status


@router.get('/connection')
async def connection(request: Request):
    return _with_reading_status(request, analysis_connection.status())


@router.put('/connection')
async def save_connection(request:Request):
    try:
        value=await request.json()
        return _with_reading_status(request, analysis_connection.save(value))
    except (ValueError,TypeError):
        # Do not allow validation errors to echo credentials from the request.
        raise HTTPException(422,'连接设置无效；请检查模型名、HTTPS 服务地址和密钥。更换服务地址需要重新填写密钥。')


@router.post('/connection/test')
async def test_connection(request: Request, resume_readings: bool = False):
    try:
        await analysis_connection.complete('Reply with OK only.',check=True)
        if resume_readings and os.environ.get('DNEWS_RESEARCH_DOMAIN') == 'ic':
            from src.ic_paper_analysis import QUEUE
            waiting = QUEUE.resume_after_connection_test(request.app.state.research_analysis.db_path)
            if waiting:
                return {'ok':True,'message':f'模型连接成功，已恢复 {waiting} 篇论文的后台解读'}
        return {'ok':True,'message':'模型连接成功'}
    except ValueError as error:
        raise HTTPException(400,str(error))


@router.post('/preview')
def preview(filters: Filters, request: Request):
    try:
        return select(filters, request.app.state.research_analysis.db_path)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


class Start(BaseModel):
    model_config=ConfigDict(extra='forbid')
    filters:Filters
    fingerprint:str=Field(pattern=r'^[a-f0-9]{64}$')
    item_ids:list[str]=Field(min_length=2,max_length=MAX_SOURCES)


@router.post('/runs',status_code=202)
async def start(body:Start,request:Request):
    try:
        return await request.app.state.research_analysis.start(body.filters,body.fingerprint,body.item_ids)
    except ValueError as error:
        raise HTTPException(422,str(error))
    except RuntimeError as error:
        raise HTTPException(409,str(error))


@router.get('/runs')
async def history(request:Request):
    return request.app.state.research_analysis.history()


@router.post('/runs/{run_id}/retry',status_code=202)
async def retry_run(run_id:str,request:Request):
    try:
        return await request.app.state.research_analysis.retry(run_id)
    except KeyError:
        raise HTTPException(404,'分析记录不存在')
    except ValueError as error:
        raise HTTPException(422,str(error))
    except RuntimeError as error:
        raise HTTPException(409,str(error))


@router.get('/runs/{run_id}')
async def get_run(run_id:str,request:Request):
    result=request.app.state.research_analysis.get(run_id)
    if not result:
        raise HTTPException(404,'分析记录不存在')
    return result


@router.get('/runs/{run_id}/export')
async def export(run_id:str,request:Request):
    run=await get_run(run_id,request)
    if run['status']!='success':
        raise HTTPException(409,'分析完成后可导出')
    return Response(export_markdown(run),media_type='text/markdown; charset=utf-8',
        headers={'Content-Disposition':f'attachment; filename="research-analysis-{run_id}.md"'})
