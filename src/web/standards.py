"""Read-only standards progress API."""

import os

from fastapi import APIRouter, HTTPException

from src.standards_progress import get_standards


router = APIRouter(prefix='/api/standards', tags=['standards'])


@router.get('')
def standards():
    if os.environ.get('DNEWS_RESEARCH_DOMAIN') != 'ic':
        raise HTTPException(404, '当前工作台不提供标准进展')
    return get_standards()
