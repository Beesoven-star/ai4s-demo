"""Structured comparisons tied to exact passages in local paper abstracts."""

from collections import Counter
from contextlib import closing
import csv
from decimal import Decimal
from io import StringIO
import json
import re
from uuid import uuid4

from src import discovery


METRICS = {
    'rate': ('数据速率', 'Gb/s'),
    'energy': ('单位比特能耗', 'pJ/bit'),
    'time': ('时延 / 时间', 'ns'),
}
SCOPES = {
    'unknown': '口径待核对', 'wavelength': '单波长', 'aggregate': '多通道合计',
    'driver_modulator': '驱动器与调制器', 'transmitter': '发射器芯片',
    'architecture': '互连架构', 'link': '点到点链路',
}
BASES = {
    'unknown': '方法待核对', 'measurement': '实测', 'simulation': '仿真',
    'analysis': '解析 / 估算', 'paper_comparison': '论文内对照',
}


def _unit_definitions():
    units = {}
    for prefix, exponent in [('', 0), ('k', 3), ('M', 6), ('G', 9), ('T', 12)]:
        factor = Decimal(10) ** (exponent - 9)
        for notation in ('b/s', 'bit/s', 'bits/s', 'bps'):
            units[prefix + notation] = ('rate', factor)
        for notation in ('B/s', 'byte/s', 'bytes/s', 'Bps'):
            units[prefix + notation] = ('rate', factor * 8)
    for prefix, exponent in [('f', -15), ('p', -12), ('n', -9), ('u', -6), ('µ', -6), ('μ', -6)]:
        for notation in ('J/b', 'J/bit'):
            units[prefix + notation] = ('energy', Decimal(10) ** (exponent + 12))
    for unit, factor in [('ps', '0.001'), ('ns', '1'), ('us', '1000'), ('µs', '1000'), ('μs', '1000'), ('ms', '1000000')]:
        units[unit] = ('time', Decimal(factor))
    return units


UNITS = _unit_definitions()
UNIT_PATTERN = '|'.join(re.escape(unit) for unit in sorted(UNITS, key=len, reverse=True))
MEASUREMENT = re.compile(
    r'(?<![\w.+,⁻−/\-–±])(?P<number>(?:\d{1,3}(?:,\d{3})+|\d{1,18})(?:\.\d{1,12})?(?:[eE][+-]?\d{1,2})?)'
    rf'\s*(?:[-‐–]\s*)?(?P<unit>{UNIT_PATTERN})(?P<wavelength>\s*/\s*[λΛ])?(?![\w]|\s*[/·])'
)
SENTENCE_END = re.compile(r'[.!?](?=\s|$)|[。！？]')
RANGE_SEPARATOR = re.compile(r'\s*(?:[-–−±]|\bto\b)\s*', re.I)
RANGE_PREFIX = re.compile(rf'[-–−±]\s*$|\d(?:\s*(?:{UNIT_PATTERN}))?\s+(?i:to)\s*$')


SCHEMA = """
CREATE TABLE IF NOT EXISTS technical_benchmark_projects (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS technical_benchmark_sources (
    project_id TEXT NOT NULL REFERENCES technical_benchmark_projects(id) ON DELETE CASCADE,
    item_id TEXT NOT NULL, title TEXT NOT NULL, url TEXT, doi TEXT, passage TEXT NOT NULL, basis TEXT NOT NULL,
    added_at TEXT NOT NULL, PRIMARY KEY(project_id, item_id)
);
CREATE TABLE IF NOT EXISTS technical_benchmark_measurements (
    project_id TEXT NOT NULL, item_id TEXT NOT NULL, position INTEGER NOT NULL,
    scheme TEXT NOT NULL, scope TEXT NOT NULL, basis TEXT NOT NULL,
    conditions TEXT NOT NULL, comparison_group TEXT NOT NULL, evidence TEXT NOT NULL, confirmed_at TEXT NOT NULL,
    PRIMARY KEY(project_id,item_id,position),
    FOREIGN KEY(project_id,item_id) REFERENCES technical_benchmark_sources(project_id,item_id) ON DELETE CASCADE
);
"""


def initialize(db_path=None):
    with closing(discovery._connect(db_path)) as db:
        db.executescript(SCHEMA)


def _decimal(value):
    return format(value.normalize(), 'f')


def find_candidates(text):
    ends = [match.end() for match in SENTENCE_END.finditer(text)]
    source = []
    for match in MEASUREMENT.finditer(text):
        before = text[max(0, match.start() - 40):match.start()]
        after = text[match.end():match.end() + 40]
        if RANGE_PREFIX.search(before):
            continue
        separator = RANGE_SEPARATOR.match(after)
        if separator and re.match(r'\d', after[separator.end():]):
            continue
        kind, factor = UNITS[match['unit']]
        if match['wavelength'] and kind != 'rate':
            continue
        start = max((end for end in ends if end <= match.start()), default=0)
        end = next((end for end in ends if end >= match.end()), len(text))
        quote_start = max(start, match.start() - 380)
        quote_end = min(end, match.end() + 380)
        source.append({
            'position': match.start(), 'metric': kind, 'original': match.group(),
            'value': _decimal(Decimal(match['number'].replace(',', '')) * factor),
            'unit': METRICS[kind][1], 'quote': text[quote_start:quote_end].strip(),
            'suggested_scope': 'wavelength' if match['wavelength'] or (kind == 'rate' and re.match(r'\s+per wavelength\b', after, re.I)) else 'unknown',
        })
    return source


def _project(db, ident):
    row = db.execute('SELECT * FROM technical_benchmark_projects WHERE id=?', (ident,)).fetchone()
    if row is None:
        raise KeyError('对标项目不存在')
    return row


def list_projects(db_path=None):
    with closing(discovery._connect(db_path)) as db:
        rows = db.execute('''SELECT p.*,
            (SELECT count(*) FROM technical_benchmark_sources s WHERE s.project_id=p.id) AS source_count,
            (SELECT count(*) FROM technical_benchmark_measurements m WHERE m.project_id=p.id) AS measurement_count
            FROM technical_benchmark_projects p ORDER BY p.created_at DESC,p.id''').fetchall()
    return [dict(row) for row in rows]


def create_project(name, db_path=None):
    ident = uuid4().hex
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('INSERT INTO technical_benchmark_projects VALUES (?,?,?)', (ident, name, discovery._now()))
    return get_project(ident, db_path)


def add_sources(ident, item_ids, db_path=None):
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        _project(db, ident)
        for item_id in dict.fromkeys(item_ids):
            row = db.execute("SELECT payload FROM discovery_items WHERE id=? AND content_type='paper'", (item_id,)).fetchone()
            if row is None:
                raise KeyError('找不到该论文')
            item = json.loads(row['payload'])
            passage = (item.get('abstract_text') or '').strip()
            basis = '摘要'
            if not passage and item.get('summary_kind') == 'source':
                passage = (item.get('summary') or '').strip()
                basis = '来源简介'
            db.execute('''INSERT OR IGNORE INTO technical_benchmark_sources VALUES (?,?,?,?,?,?,?,?)''',
                       (ident, item_id, item['title'], item.get('url'), item.get('doi'), passage,
                        basis if passage else '仅题录', discovery._now()))
    return get_project(ident, db_path)


def _comparison_key(row):
    if row['basis'] == 'unknown' or row['scope'] == 'unknown' or not row['conditions'] or not row['comparison_group']:
        return None
    # Independent papers cannot share an author-reported comparison merely because the labels match.
    publisher_scope = row['item_id'] if row['basis'] == 'paper_comparison' else ''
    return row['metric'], row['scope'], row['basis'], row['comparison_group'].casefold(), ' '.join(row['conditions'].casefold().split()), publisher_scope


def _detail(db, ident):
    project = dict(_project(db, ident))
    sources = []
    for row in db.execute('SELECT * FROM technical_benchmark_sources WHERE project_id=? ORDER BY rowid', (ident,)):
        items = find_candidates(row['passage'])
        sources.append({'item_id': row['item_id'], 'title': row['title'], 'url': row['url'], 'doi': row['doi'],
                        'source_basis': row['basis'], 'candidates': items})
    measurements = [dict(row) | json.loads(row['evidence']) for row in db.execute('''
        SELECT m.item_id,m.position,m.scheme,m.scope,m.basis,m.conditions,m.comparison_group,m.evidence,
               m.confirmed_at,s.title,s.url,s.doi,s.basis AS source_basis
        FROM technical_benchmark_measurements AS m
        JOIN technical_benchmark_sources AS s USING(project_id,item_id)
        WHERE m.project_id=? ORDER BY m.rowid
    ''', (ident,))]
    for row in measurements:
        del row['evidence']
    keys = [_comparison_key(row) for row in measurements]
    counts = Counter(key for key in keys if key is not None)
    grouped = {}
    for row, key in zip(measurements, keys):
        if key is not None and counts[key] >= 2:
            grouped.setdefault(key, []).append(row)
    groups = [{'label': rows[0]['comparison_group'], 'metric': rows[0]['metric'], 'basis': rows[0]['basis'],
               'scope': rows[0]['scope'], 'conditions': rows[0]['conditions'],
               'rows': sorted(rows, key=lambda row: Decimal(row['value']))}
              for rows in grouped.values()]
    return project | {'sources': sources, 'measurements': measurements, 'groups': groups}


def get_project(ident, db_path=None):
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN')
        return _detail(db, ident)


def confirm(ident, item_id, position, scheme, scope, basis, conditions, comparison_group, db_path=None):
    if scope not in SCOPES or basis not in BASES:
        raise ValueError('指标口径或结果类型不受支持')
    with closing(discovery._connect(db_path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        _project(db, ident)
        source = db.execute('SELECT passage FROM technical_benchmark_sources WHERE project_id=? AND item_id=?', (ident, item_id)).fetchone()
        if not source:
            raise KeyError('请先把论文加入对标项目')
        saved = db.execute('SELECT evidence FROM technical_benchmark_measurements WHERE project_id=? AND item_id=? AND position=?',
                           (ident, item_id, position)).fetchone()
        candidate = json.loads(saved['evidence']) if saved else next((item for item in find_candidates(source['passage']) if item['position'] == position), None)
        if candidate is None:
            raise ValueError('该数值在保存的来源片段中不存在')
        if candidate['suggested_scope'] == 'wavelength' and scope not in ('wavelength', 'unknown'):
            raise ValueError('原文说明这是每波长速率，请选择单波长口径')
        db.execute('''INSERT INTO technical_benchmark_measurements VALUES (?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(project_id,item_id,position) DO UPDATE SET scheme=excluded.scheme,scope=excluded.scope,
            basis=excluded.basis,conditions=excluded.conditions,comparison_group=excluded.comparison_group,
            confirmed_at=excluded.confirmed_at''',
            (ident, item_id, position, scheme, scope, basis, conditions, comparison_group,
             json.dumps(candidate, ensure_ascii=False), discovery._now()))
    return get_project(ident, db_path)


def _csv_cell(value):
    value = str(value or '')
    if value.lstrip().startswith(('=', '+', '-', '@')) or value.startswith(('\t', '\r', '\n')):
        return "'" + value
    return value


def export_csv(project):
    output = StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['项目', '方案', '指标', '原始数值', '统一数值', '统一单位', '指标口径', '结果类型', '原文条件',
                     '确认的对照组', '资料标题', '证据位置', '原文摘录', 'DOI', '来源链接'])
    for row in project['measurements']:
        writer.writerow([_csv_cell(value) for value in (
            project['name'], row['scheme'], METRICS[row['metric']][0], row['original'], row['value'], row['unit'],
            SCOPES[row['scope']], BASES[row['basis']], row['conditions'], row['comparison_group'], row['title'],
            row['source_basis'], row['quote'], row['doi'], row['url'],
        )])
    return output.getvalue().encode('utf-8-sig')
