"""Read-only API for the IC task matching pilot."""

from fastapi import APIRouter, Depends, HTTPException

from src import ic_judgment, ic_topic_scope
from src.task_matching import find_candidates
from src.web.research_subjects import require_ic


router = APIRouter(prefix='/api/task-matching', dependencies=[Depends(require_ic)])


@router.get('/{task_id}')
def task_match(task_id: str, include_related: bool = True):
    if task_id.startswith('local-'):
        task = next((row for row in ic_judgment.tasks() if row['id'] == task_id), None)
        if task is None:
            raise HTTPException(404, '任务不存在')
        scope = ic_judgment.task_config(task_id) or {}
        task = {**task, 'title': scope.get('title') or task['title'], 'question': scope.get('goal') or task['question'],
                'topic': scope.get('topic') or task['topic']}
        return {'task': task, 'topics': ic_topic_scope.names(), 'searchedTopics': [task['topic']],
                'groups': {'direct': [], 'complementary': []}, 'candidateCount': 0}
    try:
        result = find_candidates(task_id, include_related)
    except KeyError as error:
        if error.args != (task_id,):
            raise
        raise HTTPException(404, '试点任务不存在') from None
    if scope := ic_judgment.task_config(task_id):
        task = result['task']
        task.update(title=scope.get('title') or task['title'], question=scope.get('goal') or task['question'])
    return result
