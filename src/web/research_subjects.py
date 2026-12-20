"""IC subject lookup and explicit confirmation of a local OpenAlex lead."""

import os
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, StringConstraints

from src import ic_judgment, ic_topic_scope, research_subjects as store, subject_enrichment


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
def catalog(basic: bool = False):
    subjects = store.catalog()
    reviews = store.linked_lead_reviews()
    reports = subject_enrichment.latest()
    for card in subjects:
        if report := reports.get(card['id']):
            card['publicCheck'] = report
        if review := reviews.get(card['id']):
            card['leadReview'] = review
            if review['kind'] == 'institution' and review['name'] not in [card['name'], *card['aliases']]:
                card['aliases'] = [*card['aliases'], review['name']]
    if basic:
        return subjects
    affiliations = publication_affiliations()
    return [{**row, 'verifiedPublicationAffiliations': affiliations[row['id']]}
            if row['id'] in affiliations else row for row in subjects]


class PublicCheck(BaseModel):
    model_config = ConfigDict(extra='forbid')
    subject_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]


@router.post('/public-check')
async def check_public_profile(body: PublicCheck):
    try:
        return await subject_enrichment.enrich(body.subject_id)
    except KeyError as error:
        raise HTTPException(404, '没有找到这张卡片') from error
    except (ValueError, sqlite3.Error) as error:
        message = str(error) if isinstance(error, subject_enrichment.Changed) else '本次核对没有写入，请稍后再试'
        raise HTTPException(409, message) from error


@router.get('/affiliations')
def publication_affiliations():
    return ic_topic_scope.verified_publication_affiliations(None, graph=ic_judgment.evidence_index()[0])


@router.get('/leads')
def leads(q: str = Query(default='', max_length=160)):
    return store.search_leads(q)


@router.get('/leads/browse')
def browse(q: str = Query(default='', max_length=160), kind: Literal['', 'person', 'institution'] = '',
           page: int = Query(default=1, ge=1),
           status: Literal['pending', 'verified', 'linked', 'all'] = 'pending',
           issue: str = Query(default='', max_length=32)):
    return store.browse_leads(q, kind, page, status=status, issue=issue)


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
