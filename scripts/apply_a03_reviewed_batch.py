"""Apply the explicitly reviewed A03 batch without promoting ambiguous leads."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import sqlite3
import sys
from uuid import uuid4


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import research_subjects as store


GPU_PAPER = 'https://arxiv.org/pdf/2601.19912v2'
VISION_PAPER = 'https://sscs.ieee.org/tag/intelligent-vision-system-on-chip-soc/'
SUSTECH = 'https://sme.sustech.edu.cn/index/news/neiye/id/884.html'
SOUND_PAPER = 'https://sscs.ieee.org/category/ieee-journal-of-solid-state-circuits/ieee-journal-of-solid-state-circuits-early-access/page/7/'
GEMM_PAPER = 'https://ieeexplore.ieee.org/abstract/document/11670223/authors'
ZKP_PAPER = 'https://sscs.ieee.org/tag/crypto-processor/'
INSTITUTIONS = (
    ('trial-pku', 'I20231570', 'W7204543065', '北京大学集成电路学院为多位作者署名单位',
     GEMM_PAPER, None),
    ('ict-cas', 'I4210090176', 'W7117258492', '合著者李雪琦在中科院计算所官方主页列出该成果',
     'https://www.ict.ac.cn/sourcedb/cn/jssrck/202404/t20240410_7089947.html', None),
    ('trial-beihang', 'I82880672', 'W4415317322', '第一作者及通讯作者署名北京航空航天大学',
     'https://arxiv.org/html/2509.12993v1', 'hpim'),
    ('trial-bupt', 'I139759216', 'W7126097788', '第一作者 Duo Chai 和多位作者署名北京邮电大学',
     GPU_PAPER, None),
)
NEW_CARDS = (
    ('I3045169105', 'W7220948641', '南方科技大学', ['南科大', 'SUSTech'], '深圳',
     '深港微电子学院公开披露了智能视觉芯片与存内计算研究。', SUSTECH, VISION_PAPER),
    ('A5021091015', 'W7220948641', '林龙扬', ['Longyang Lin'], '深圳',
     '南方科技大学深港微电子学院，开展智能视觉芯片与集成电路设计研究。', SUSTECH, VISION_PAPER),
    ('A5124321003', 'W7220948641', '周菲迟', ['Feichi Zhou'], '深圳',
     '南方科技大学公开师资资料列有神经形态视觉和传感器研究。', 'https://twww.sustech.edu.cn/zh/faculties/zhoufeichi.html', VISION_PAPER),
    ('A5100358856', 'W7207581786', '刘雷波', ['Leibo Liu'], '北京',
     '清华大学集成电路学院，公开成果涉及集成电路设计与密码处理器。', 'https://www.ime.tsinghua.edu.cn/info/1014/1807.htm', ZKP_PAPER),
    ('A5101440489', 'W7207797282', '周军', ['Jun Zhou'], '成都',
     '电子科技大学信息与通信工程学院，研究低功耗端侧 AI 芯片与系统。', 'https://www.sice.uestc.edu.cn/info/1089/6303.htm', SOUND_PAPER),
    ('A5100347853', 'W7207797282', 'Jiahao Liu', [], '',
     '电子科技大学公开报道确认其曾与周军合作发表 AI 芯片研究。', 'https://www.sice.uestc.edu.cn/sice_en/info/1564/1009.htm', SOUND_PAPER),
)
CONFLICTS = (
    ('A5111750509', 'OpenAlex 档案显示 Zeyu Kong，IEEE 在该论文署名为 Zhen Kong。需核对人物归属后再处理。',
     VISION_PAPER),
    ('A5033698712', 'OpenAlex 档案显示 Xicheng Zhang，IEEE 在该论文署名为 Siqi Zhang。需核对人物归属后再处理。',
     'https://sscs.ieee.org/tag/qubit-control/'),
)


def reviewed_work(db, lead_id, work_id):
    row = db.execute('''SELECT l.kind, l.name, e.payload FROM subject_leads l
                        JOIN subject_lead_evidence e ON e.lead_id=l.id WHERE l.id=? AND e.work_id=?''',
                     (lead_id, work_id)).fetchone()
    if not row:
        raise ValueError(f'Expected lead evidence is missing: {lead_id}/{work_id}')
    return row['kind'], row['name'], json.loads(row['payload'])


def add_result(card, work, role, original, prior_source=None):
    key = work['id']
    links = card.setdefault('sources', {})
    links[key] = {'title': '论文署名依据', 'url': original}
    doi = f'{key}-doi'
    links[doi] = {'title': '期刊 DOI', 'url': work['doi']}
    if prior_source:
        result, = [row for row in card['results'] if prior_source in row['sources']]
        result['sources'] = list(dict.fromkeys([*result['sources'], key, doi]))
    elif not any(key in row['sources'] for row in card['results']):
        card['results'].append({'title': work['title'], 'year': int(work['date'][:4]),
                                'role': role, 'stage': '已发表论文', 'sources': [key, doi]})


def apply(path=None):
    reviewed_on = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    with store.connect(path) as db, db:
        db.execute('BEGIN IMMEDIATE')
        for lead_id, note, url in CONFLICTS:
            if db.execute('SELECT 1 FROM subjects WHERE lead_id=?', (lead_id,)).fetchone():
                raise ValueError(f'Conflict already approved elsewhere: {lead_id}')
            db.execute('INSERT OR IGNORE INTO subject_lead_conflicts VALUES (?,?,?)', (lead_id, note, url))
        for sid, lead_id, work_id, role, original, prior_source in INSTITUTIONS:
            kind, _, work = reviewed_work(db, lead_id, work_id)
            row = db.execute('SELECT lead_id, payload FROM subjects WHERE id=?', (sid,)).fetchone()
            if not row or row['lead_id'] not in (None, lead_id) or kind != 'institution':
                raise ValueError(f'Unexpected institution card mapping: {sid}')
            card = json.loads(row['payload'])
            add_result(card, work, role, original, prior_source)
            card['reviewedOn'] = reviewed_on
            card['externalId'] = lead_id
            db.execute('UPDATE subjects SET lead_id=?, payload=? WHERE id=?',
                       (lead_id, store.encode(card), sid))
        new_ids = []
        for lead_id, work_id, name, aliases, city, summary, identity, original in NEW_CARDS:
            kind, listed_name, work = reviewed_work(db, lead_id, work_id)
            present = db.execute('SELECT payload FROM subjects WHERE lead_id=?', (lead_id,)).fetchone()
            if present:
                if json.loads(present['payload'])['name'] != name:
                    raise ValueError(f'Lead already linked to a different name: {lead_id}')
                continue
            sid = uuid4().hex
            names = list(dict.fromkeys(value for value in [*aliases, listed_name] if value != name))
            card = {'id': sid, 'kind': kind, 'name': name, 'aliases': names, 'city': city,
                    'summary': summary, 'topics': [], 'identitySources': ['identity'], 'results': [],
                    'reviewedOn': reviewed_on, 'externalId': lead_id,
                    'sources': {'identity': {'title': '单位官方身份依据', 'url': identity}}}
            role = ('论文署名机构' if kind == 'institution' else '论文作者')
            add_result(card, work, role + '，发表时署名：' + '、'.join(work['affiliations']), original)
            db.execute('INSERT INTO subjects VALUES (?,?,?)', (sid, lead_id, store.encode(card)))
            new_ids.append(sid)
        return len(new_ids)


if __name__ == '__main__':
    source = store.database_path()
    backup = store.ROOT / '.runtime' / ('a03-before-reviewed-batch-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '.sqlite')
    backup.parent.mkdir(exist_ok=True)
    with sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True) as live, sqlite3.connect(backup) as saved:
        live.backup(saved)
    print(f'Preserved backup: {backup.name}; added {apply()} new subjects.')
