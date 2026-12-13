"""Local research task API."""

import os
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from starlette.concurrency import run_in_threadpool

from src import research_task_model, research_task_scope as scopes, research_tasks as store


LOGGER = logging.getLogger(__name__)


def _log_model_fallback(stage, error):
    if isinstance(error, ValidationError):
        details = [(issue['loc'], issue['type']) for issue in error.errors(include_input=False, include_context=False)]
    elif type(error) is ValueError:
        details = str(error)
    else:
        details = type(error).__name__
    LOGGER.warning('Research task model %s fallback: %s', stage, details)


def require_ic():
    if os.environ.get('DNEWS_RESEARCH_DOMAIN') != 'ic':
        raise HTTPException(404, '当前工作台未开放在研任务')


router = APIRouter(prefix='/api/research-tasks', tags=['research-tasks'], dependencies=[Depends(require_ic)])

Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]


class ClarifyRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    description: Description
    use_model: bool = False


class CreateRequest(BaseModel):
    description: Description
    scope: scopes.Scope
    preview_id: str | None = Field(default=None, max_length=32)


class ScopeUpdate(BaseModel):
    scope: scopes.Scope
    replace_route: bool = False


class TrackingUpdate(BaseModel):
    paused: bool


class MaterialUpdate(BaseModel):
    status: Literal['accepted', 'dismissed']


class RouteStep(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=30)
    title: str = Field(min_length=1, max_length=100)
    action: str = Field(min_length=1, max_length=800)
    done_when: str = Field(min_length=1, max_length=800)
    done: bool = False
    notes: str = Field(default='', max_length=8000)


class RouteUpdate(BaseModel):
    version: int = Field(gt=0)
    steps: list[RouteStep] = Field(min_length=1, max_length=12)


class SuggestionUpdate(BaseModel):
    accept: bool


def _apply(action, *args):
    try:
        return action(*args)
    except KeyError as error:
        raise HTTPException(404, error.args[0]) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post('/clarify')
async def clarify(body: ClarifyRequest):
    if body.use_model:
        try:
            return await research_task_model.clarify(body.description)
        except (ValueError, RuntimeError, OSError) as error:
            _log_model_fallback('clarify', error)
            return scopes.manual_clarification(warning='本次模型澄清未完成。你可以修改描述后重试，或直接填写范围。')
    return scopes.manual_clarification()


@router.post('/preview')
def preview(body: scopes.Scope):
    return scopes.preview(body)


@router.post('/model-preview')
async def model_preview(body: scopes.Scope):
    try:
        plan = await research_task_model.plan(body)
    except (ValueError, RuntimeError, OSError) as error:
        _log_model_fallback('preview', error)
        result = await run_in_threadpool(scopes.preview, body)
        return {**result, 'model_used': False, 'warning': '模型未返回有效的筛选和路线。这里显示本地规则生成的结果。'}
    key = await run_in_threadpool(store.save_model_preview, body, plan)
    return {'scope': body.model_dump(), 'route': plan['route'], 'model_used': True, 'preview_id': key,
            'sample': [scopes.public_item(item) for item in plan['rows'][:10]], 'reviews': plan['reviews'],
            'expanded_topics': plan['expanded_topics'],
            'counts': {key: sum(item['status'] == key for item in plan['rows']) for key in ('accepted', 'pending')}}


@router.get('')
def list_tasks():
    return {'tasks': store.list_tasks()}


@router.post('', status_code=201)
def create_task(body: CreateRequest):
    try:
        return store.create_task(body.description, body.scope, preview_id=body.preview_id)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get('/{task_id}')
def get_task(task_id: str):
    return _apply(store.get_task, task_id)


@router.patch('/{task_id}/scope')
def save_scope(task_id: str, body: ScopeUpdate):
    return _apply(store.save_scope, task_id, body.scope, body.replace_route)


@router.post('/{task_id}/check')
def check(task_id: str):
    return _apply(store.change_tracking, task_id, None)


@router.patch('/{task_id}/tracking')
def tracking(task_id: str, body: TrackingUpdate):
    return _apply(store.change_tracking, task_id, body.paused)


@router.patch('/{task_id}/materials/{item_id}')
def material(task_id: str, item_id: str, body: MaterialUpdate):
    return _apply(store.decide_material, task_id, item_id, body.status)


@router.patch('/{task_id}/route')
def edit_route(task_id: str, body: RouteUpdate):
    return _apply(store.edit_route, task_id, body.version, [step.model_dump() for step in body.steps])


@router.patch('/{task_id}/suggestions/{item_id}')
def suggestion(task_id: str, item_id: str, body: SuggestionUpdate):
    return _apply(store.decide_suggestion, task_id, item_id, body.accept)
