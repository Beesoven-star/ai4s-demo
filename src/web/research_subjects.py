"""IC subject lookup and explicit confirmation of a local OpenAlex lead."""

import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, StringConstraints

from src import ic_topic_scope, research_subjects as store


def require_ic():
    if os.environ.get('DNEWS_RESEARCH_DOMAIN') != 'ic':
        raise HTTPException(404, '当前工作台未开放主体快查')


router = APIRouter(prefix='/api/research-subjects', dependencies=[Depends(require_ic)])
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)]


class ReviewedWork(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: Annotated[str, StringConstraints(pattern=r'^W[0-9]+$')]
    title: str
    date: str
    doi: str | None
    venue: str
    affiliations: list[str]


class ConfirmLead(BaseModel):
    model_config = ConfigDict(extra='forbid')
    lead_id: Annotated[str, StringConstraints(pattern=r'^[AI][0-9]+$')]
    work: ReviewedWork
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    alias: Text = ''


@router.get('')
def catalog():
    subjects = store.catalog()
    affiliations = ic_topic_scope.verified_publication_affiliations(subjects)
    return [{**row, 'verifiedPublicationAffiliations': affiliations[row['id']]}
            if row['id'] in affiliations else row for row in subjects]


@router.get('/leads')
def leads(q: str = Query(default='', max_length=160)):
    return store.search_leads(q)


@router.get('/leads/browse')
def browse(q: str = Query(default='', max_length=160), kind: Literal['', 'person', 'institution'] = '',
           page: int = Query(default=1, ge=1)):
    return store.browse_leads(q, kind, page)


@router.post('/confirm')
def confirm(body: ConfirmLead):
    try:
        return store.confirm(body.lead_id, body.work.model_dump(), body.name, body.alias)
    except KeyError as error:
        raise HTTPException(404, error.args[0]) from error
    except store.SubjectLeadConflict as error:
        raise HTTPException(409, str(error)) from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
