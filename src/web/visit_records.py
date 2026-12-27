"""Local visit shortlist. Selections, public sources and removal only."""
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from src import ic_visits, visit_records as records

router = APIRouter(prefix='/visits')
Key = Annotated[str, StringConstraints(pattern='^[a-f0-9]{64}$')]
Identity = Annotated[str, StringConstraints(min_length=1, max_length=180)]


class Form(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Link(Form):
    title: str = Field(min_length=1, max_length=500)
    url: str = Field(min_length=8, max_length=2400)

    @model_validator(mode='after')
    def check(self):
        if not ic_visits.usable_url(self.url):
            raise ValueError('来源需为完整的公开网页链接。')
        return self


class Note(Form):
    purpose: str = Field(min_length=1, max_length=1200)
    question: str = Field(min_length=1, max_length=2400)
    wanted: str = Field(default='', max_length=1200)
    sources: list[Link] = Field(default_factory=list, max_length=32)


class Manual(Note):
    subjectId: Identity
    origin: str = Field(default='', max_length=360)
    taskId: str = Field(default='', max_length=120)
    scope: Key | Literal[''] = ''
    indicator: str = Field(default='', max_length=160)
    reason: str = Field(default='', max_length=1600)


class Choice(Form):
    taskId: Identity
    token: Key


class Selection(Form):
    selections: list[Choice] = Field(min_length=1, max_length=500)
    note: Note | None = None


class Target(Form):
    key: Key
    version: int = Field(gt=0, strict=True)


class Activity(Form):
    targets: list[Target] = Field(min_length=1, max_length=500)
    active: bool = Field(strict=True)


def perform(fn, *args):
    try:
        return fn(*args)
    except sqlite3.DatabaseError as exc:
        raise HTTPException(503, '本机调研记录暂时无法读写。请保留原文件，检查占用或存储空间后再试。') from exc
    except KeyError as exc:
        raise HTTPException(404, '没有找到所选任务或调研记录。') from exc
    except records.Stale as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get('/board')
def board():
    return perform(records.board)


@router.get('/plan/{task_id}')
def plan(task_id: str):
    return perform(records.plan, task_id)


@router.post('/select')
def select(body: Selection):
    return perform(records.select, [s.model_dump() for s in body.selections],
                   body.note.model_dump() if body.note else None)


@router.post('/manual')
def manual(body: Manual):
    return perform(records.manual, body.model_dump())


@router.post('/activity')
def activity(body: Activity):
    return perform(records.set_active, [t.model_dump() for t in body.targets], body.active)
