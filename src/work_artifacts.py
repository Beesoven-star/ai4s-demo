"""Publication-linked archives and institutional materials. Never extract or execute packages."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import md5
from pathlib import PurePosixPath
from io import BytesIO
from zipfile import BadZipFile, ZipFile
import re
import stat
from xml.etree import ElementTree as ET

from src import paper_text
from src.work_fetch import clean_url
from src.work_registry import doi

_PMC = 'https://pmc-oa-opendata.s3.amazonaws.com/'
_FORMAT = re.compile(r'(?i)\.(?:pdf|docx|xlsx|csv|tsv|txt|zip|json)$')


@dataclass(frozen=True)
class Asset:
    url: str
    category: str
    via: str
    name: str = ''
    checksum: str = ''
    size: int = 0

    def valid(self, data):
        return bool(data and (not self.size or len(data) == self.size)
                    and (not self.checksum or md5(data, usedforsecurity=False).hexdigest() == self.checksum))


def manifest_link(value):
    url = clean_url(value)
    if m := re.fullmatch(r'https://(?:[a-z0-9-]+\.)?figshare\.com/articles/[^/?]+/[^/?]+/(\d{4,12})(?:/(\d{1,6}))?/?', url):
        return 'https://api.figshare.com/v2/articles/' + m[1] + (('/versions/' + m[2]) if m[2] else '')
    if m := re.fullmatch(r'https://zenodo\.org/(?:doi/10\.5281/zenodo\.|records?/)(\d{4,12})/?', url):
        return 'https://zenodo.org/api/records/' + m[1]
    return ''


def manifest(url, data, expected, *, include_bundles=False):
    """Accept only files listed by this record. Check the DOI, edition, size and supplied MD5."""
    if not isinstance(data, dict):
        return []
    assets = []
    if url.startswith(_PMC + 'metadata/'):
        key = url[len(_PMC + 'metadata/'):-5]
        if (not re.fullmatch(r'PMC\d+\.\d+', key) or not expected or doi(data.get('doi')) != expected
                or not data.get('is_pmc_openaccess') or data.get('is_retracted')):
            return []
        for field, category in [('pdf_url', 'paper'), ('xml_url', 'xml'), ('media_urls', 'supplement')]:
            values = data.get(field) or []
            for value in values if isinstance(values, list) else [values]:
                prefix = 's3://pmc-oa-opendata/' + key + '/'
                if not isinstance(value, str) or not value.startswith(prefix):
                    continue
                m = re.fullmatch(r'([\w.+-]{1,180})\?md5=([a-f0-9]{32})', value[len(prefix):])
                if not m or category == 'supplement' and not _FORMAT.search(m[1]):
                    continue
                assets.append(Asset(_PMC + key + '/' + m[1], category, 'pmc', m[1], m[2]))
    elif url.startswith(('https://api.figshare.com/v2/articles/', 'https://zenodo.org/api/records/')):
        fig = 'api.figshare.com' in url
        if fig:
            key = url.split('/articles/')[1].split('/')[0]
            if str(data.get('id')) != key:
                return []
            if '/versions/' in url and str(data.get('version')) != url.split('/')[-1]:
                return []
        else:
            if url.split('/')[-1] not in (str(data.get('id')), str(data.get('conceptrecid'))):
                return []
        for item in data.get('files') or ():
            if not isinstance(item, dict) or item.get('is_link_only'):
                continue
            name = str(item.get('name') or item.get('key') or '')
            bundle = include_bundles and not fig and name.endswith('.tar.gz')
            if (not bundle and not _FORMAT.search(name)) or re.search(r'\.\.|[/\\:\x00-\x1f]', name):
                continue
            link = clean_url(item.get('download_url') if fig else (item.get('links') or {}).get('self'))
            pattern = (r'https://ndownloader\.figshare\.com/files/\d+' if fig else
                       r'https://zenodo\.org/api/records/' + re.escape(str(data.get('id'))) + r'/files/[^/]+/content')
            checksum = str(item.get('computed_md5') or item.get('checksum') or '').removeprefix('md5:').lower()
            size = item.get('size', 0)
            if (not re.fullmatch(pattern, link) or not re.fullmatch('[0-9a-f]{32}', checksum)
                    or not isinstance(size, int) or size < 1):
                continue
            assets.append(Asset(link, 'bundle' if bundle else 'supplement',
                                'figshare' if fig else 'zenodo', name[:200], checksum, size))
    return assets[:16]


_DATA_FILE = re.compile(r'(?i)\.(?:csv|tsv|xlsx?|json|dat|txt|mat|h5|hdf5|parquet|nc)$')


def _data_file(entry):
    name = PurePosixPath(entry.filename).name
    return bool(entry.file_size > 0 and not entry.is_dir() and _DATA_FILE.search(name)
                and not re.match(r'^(?:readme|li[cs]en[cs]e|copying|changelog|instructions?|metadata|'
                                 r'使用说明|说明文件|版权声明)(?:[._ -]|$)', name, re.I))


def _sheet_summary(book):
    """Read a bounded header only. Never cells, formulas, links, or macros."""
    items = book.infolist()
    if (len(items) > 2000 or any(i.flag_bits & 1 or i.filename.lower().endswith('vbaproject.bin')
                               or i.filename.startswith('xl/externalLinks/') for i in items)):
        return {}
    sheets = [i for i in items if re.fullmatch(r'xl/worksheets/sheet[0-9]+\.xml', i.filename)]
    if not sheets or not {'xl/workbook.xml', '[Content_Types].xml'} <= {i.filename for i in items}:
        return {}
    out = {'sheets': len(sheets)}
    first = next((i for i in sheets if i.filename == 'xl/worksheets/sheet1.xml'), None)
    if first:
        with book.open(first) as stream:
            first_bytes = stream.read(4096)
        m = re.search(rb'<dimension\s+ref="([A-Z]{1,3}[1-9]\d{0,6}(?::[A-Z]{1,3}[1-9]\d{0,6})?)"', first_bytes)
        if m:
            out['range'] = m[1].decode('ascii')
    return out


def _directory(z, entries):
    """Public file names, formats and sizes only. The package remains a single attachment."""
    result, budget = [], 128_000_000
    for entry in entries:
        name = entry.filename
        if (not _data_file(entry)
                or not paper_text.safe(name) or re.search(r'[\x00-\x1f<>\\\u202a-\u202e]', name)):
            continue
        row = dict(name=name, size=entry.file_size)
        if name.lower().endswith('.xlsx') and entry.file_size <= min(15_000_000, budget):
            budget -= entry.file_size
            try:
                with ZipFile(BytesIO(z.read(entry))) as book:
                    row.update(_sheet_summary(book))
            except (BadZipFile, RuntimeError, ValueError, OSError, NotImplementedError):
                pass  # The filename remains visible, with no asserted worksheet information.
        result.append(row)
        if len(result) >= 80:
            break
    return result


def package(data):
    """Read only a bounded directory or a macro-free Word document's text layer."""
    try:
        with ZipFile(BytesIO(data)) as z:
            entries = z.infolist()
            if not entries or len(entries) > 6000:
                return {}
            names = set()
            for row in entries:
                name = row.filename.replace('\\', '/')
                if (len(name) > 320 or name.startswith('/') or '..' in PurePosixPath(name).parts
                        or ':' in name or stat.S_ISLNK(row.external_attr >> 16) or row.flag_bits & 1
                        or name in names or name.lower().endswith(('.exe', '.dll', '.msi', '.bat', '.ps1', '.cmd',
                                                                  '.scr', 'vbaproject.bin'))):
                    return {}
                names.add(name)
            if sum(i.file_size for i in entries) > 650_000_000:
                return {}
            out = dict(files=sum(not i.is_dir() for i in entries), kind='archive',
                       dataFiles=sum(_data_file(i) for i in entries))
            if '[Content_Types].xml' in names and 'xl/workbook.xml' in names:
                sheet = _sheet_summary(z)
                if not sheet:
                    return {}
                out.update(kind='xlsx', **sheet)
            if '[Content_Types].xml' in names and 'word/document.xml' in names:
                if z.getinfo('word/document.xml').file_size > 2_000_000:
                    return {}
                xml = z.read('word/document.xml')
                if re.search(rb'<!DOCTYPE|<!ENTITY|<w:(?:instrText|object)\b', xml, re.I):
                    return {}
                obj = ET.fromstring(xml)
                body = '\n'.join(''.join(el.text or '' for el in p.findall('.//{*}t')) for p in obj.findall('.//{*}p'))
                out.update(kind='docx', text=body[:80000])
            if out['kind'] == 'archive' and out['dataFiles']:
                out.update(entries=_directory(z, entries))
            return out
    except (BadZipFile, RuntimeError, ValueError, OSError, ET.ParseError, LookupError, NotImplementedError):
        return {}
