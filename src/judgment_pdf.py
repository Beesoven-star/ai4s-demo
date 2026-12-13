"""Render judgment exports with searchable Chinese text."""
from functools import lru_cache
from io import BytesIO
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape, quoteattr

from bs4 import BeautifulSoup, NavigableString
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont, TTFError
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle


@lru_cache(maxsize=1)
def export_fonts():
    windows = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'

    def register(name, filename, fallback):
        path = windows / filename
        if path.is_file():
            try:
                pdfmetrics.registerFont(TTFont(name, str(path)))
                return name
            except (TTFError, OSError):
                pass
        return fallback

    chinese = register('JudgmentChinese', 'simsun.ttc', 'STSong-Light')
    if chinese == 'STSong-Light':
        pdfmetrics.registerFont(UnicodeCIDFont(chinese))
    return chinese, register('JudgmentLatin', 'times.ttf', 'Times-Roman')


def text_markup(text):
    # Apply fonts to text runs only, never to markup or link destinations.
    chinese, _ = export_fonts()
    return re.sub(r'[\u3000-\u303f\u3400-\u9fff\uf900-\ufaff\uff00-\uffef\U00020000-\U000323af“”‘’↗]+',
                  rf'<font name="{chinese}">\g<0></font>', escape(text))


def paragraph_markup(node):
    if isinstance(node, NavigableString):
        return text_markup(str(node))
    if node.name == 'br':
        return '<br/>'
    label = ''.join(paragraph_markup(child) for child in node.children)
    if node.name == 'a':
        href = node.get('href', '')
        try:
            url = urlsplit(href)
            if url.scheme in ('https', 'http') and url.netloc:
                return f'<a href={quoteattr(href)} color="#135f78"><u>{label}</u></a>'
        except ValueError:
            pass
    return label


def visit_table(block, body, width):
    cell = ParagraphStyle('VisitCell', parent=body, fontSize=9, leading=14)
    header = ParagraphStyle('VisitHeader', parent=cell, textColor=colors.white)
    rows = []
    for row in block.find_all('tr'):
        cells = row.find_all(['th', 'td'], recursive=False)
        if len(cells) == 4:
            rows.append([Paragraph(paragraph_markup(item), header if item.name == 'th' else cell) for item in cells])
    if not rows:
        return None
    table = Table(rows, colWidths=[width * fraction for fraction in (0.37, 0.13, 0.24, 0.26)],
                  repeatRows=1, splitInRow=1, hAlign='LEFT', spaceBefore=9)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#15564f')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.whitesmoke, colors.white]),
        ('LINEBELOW', (0, 1), (-1, -1), 0.4, colors.HexColor('#d8e2de')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
    ]))
    return table


def export_pdf(title, html, *, layout='standard'):
    buffer = BytesIO()
    chinese, font = export_fonts()
    styled = layout != 'standard'
    body = ParagraphStyle('Body', fontName=font, fontSize=10, leading=16,
                          spaceAfter=7, wordWrap='CJK', textColor=colors.HexColor('#1c2530'))
    heading = ParagraphStyle('Heading', parent=body, fontSize=14, leading=21,
                             spaceBefore=9, spaceAfter=8, keepWithNext=True)
    cover = ParagraphStyle('Title', parent=heading, fontSize=20, leading=29, spaceAfter=13)
    bullet = ParagraphStyle('Bullet', parent=body, leftIndent=12, bulletFontName=font)
    metadata = body
    subheading = heading
    if styled:
        accent = colors.HexColor('#15564f')
        muted = colors.HexColor('#526470')
        body = ParagraphStyle('CardBody', parent=body, fontSize=10, leading=15, spaceAfter=5)
        cover = ParagraphStyle('CardTitle', parent=body, fontSize=24, leading=34,
                               spaceAfter=5, keepWithNext=True, textColor=colors.HexColor('#102d37'))
        heading = ParagraphStyle('CardSection', parent=body, fontSize=12, leading=17,
                                 spaceBefore=15, spaceAfter=10, leftIndent=8, rightIndent=8,
                                 borderPadding=(3, 8, 3, 8), backColor=colors.HexColor('#eaf3ef'),
                                 textColor=accent, keepWithNext=True)
        subheading = ParagraphStyle('CardItem', parent=body, fontSize=12, leading=17,
                                    spaceBefore=6, spaceAfter=3, keepWithNext=True,
                                    textColor=colors.HexColor('#102d37'))
        metadata = ParagraphStyle('CardMetadata', parent=body, fontSize=9, leading=14,
                                  spaceAfter=6, textColor=muted)
        bullet = ParagraphStyle('CardSource', parent=metadata, leftIndent=13, bulletFontName=font,
                                bulletColor=accent, spaceAfter=3)
    document = SimpleDocTemplate(buffer, pagesize=A4, title=title, author='AI4S 科研信息工作台',
                                 leftMargin=48, rightMargin=48, topMargin=63 if styled else 43, bottomMargin=48)
    tags = ['h1', 'h2', 'h3', 'p', 'li']
    if layout == 'visit-list':
        tags.append('table')
    blocks = BeautifulSoup(html, 'html.parser').find_all(tags)
    story = []
    for block in blocks:
        if block.name == 'table':
            if table := visit_table(block, body, document.width - 12):
                story.append(table)
            continue
        if block.find_parent('table'):
            continue
        if block.name == 'p' and block.find_parent('li'):
            continue
        label = paragraph_markup(block).strip()
        if label:
            paragraph = metadata if styled and block.find_parent('blockquote') else body
            style = {'h1': cover if not story else heading, 'h2': heading, 'h3': subheading,
                     'li': bullet}.get(block.name, paragraph)
            story.append(Paragraph(label, style, bulletText='•' if block.name == 'li' else None))
    if not story:
        story.append(Paragraph(text_markup(title), cover))

    def page_details(canvas, _document):
        width, height = A4
        if styled:
            canvas.setStrokeColor(colors.HexColor('#bfd5cc'))
            canvas.setLineWidth(0.6)
            canvas.line(48, height - 53, width - 48, height - 53)
            canvas.line(48, 39, width - 48, 39)
            canvas.setFillColor(accent)
            if layout == 'capability':
                canvas.setFont(chinese, 10)
                canvas.drawString(48, height - 41, '能力卡')
            brand = '科研信息工作台'
            canvas.setFont(chinese, 9)
            canvas.drawRightString(width - 48, height - 41, brand)
            canvas.setFont(font, 9)
            canvas.drawRightString(width - 48 - pdfmetrics.stringWidth(brand, chinese, 9),
                                   height - 41, 'AI4S ')
        canvas.setFont(font, 9)
        canvas.setFillColor(colors.HexColor('#54606b'))
        canvas.drawRightString(width - 48, 26, str(canvas.getPageNumber()))

    document.build(story, onFirstPage=page_details, onLaterPages=page_details)
    return buffer.getvalue()
