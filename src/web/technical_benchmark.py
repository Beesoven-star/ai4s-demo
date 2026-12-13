"""HTTP routes for the local technical benchmark workbench."""

import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from src import technical_benchmark as store


def require_local_ic():
    if os.environ.get('DNEWS_RESEARCH_DOMAIN') != 'ic':
        raise HTTPException(404, '技术对标台仅在本地集成电路工作台开放')


router = APIRouter(prefix='/api/benchmarks', dependencies=[Depends(require_local_ic)])


class ProjectInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')

    name: str = Field(min_length=1, max_length=100)


ItemID = Annotated[str, StringConstraints(min_length=1, max_length=64)]


class SourceInput(BaseModel):
    item_ids: list[ItemID] = Field(min_length=1, max_length=20)


class Confirmation(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')

    item_id: ItemID
    position: int = Field(ge=0)
    scheme: str = Field(min_length=1, max_length=100)
    scope: Literal['unknown', 'wavelength', 'aggregate', 'driver_modulator', 'transmitter', 'architecture', 'link']
    basis: Literal['unknown', 'measurement', 'simulation', 'analysis', 'paper_comparison']
    conditions: str = Field(default='', max_length=500)
    comparison_group: str = Field(default='', max_length=100)


def _apply(action, *args, **kwargs):
    try:
        return action(*args, **kwargs)
    except KeyError as error:
        raise HTTPException(404, error.args[0]) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get('')
def list_projects():
    metrics = {key: {'label': details[0], 'unit': details[1]} for key, details in store.METRICS.items()}
    return {'projects': store.list_projects(), 'metrics': metrics, 'scopes': store.SCOPES, 'bases': store.BASES}


@router.post('', status_code=201)
def create_project(body: ProjectInput):
    return store.create_project(body.name)


@router.get('/{project_id}')
def get_project(project_id: str):
    return _apply(store.get_project, project_id)


@router.post('/{project_id}/sources')
def add_sources(project_id: str, body: SourceInput):
    return _apply(store.add_sources, project_id, body.item_ids)


@router.post('/{project_id}/measurements')
def confirm(project_id: str, body: Confirmation):
    return _apply(store.confirm, project_id, **body.model_dump())


@router.get('/{project_id}/export.csv')
def export_csv(project_id: str):
    project = _apply(store.get_project, project_id)
    return Response(store.export_csv(project), media_type='text/csv',
                    headers={'Content-Disposition': 'attachment; filename="technical-benchmark.csv"'})
