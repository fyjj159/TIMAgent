"""Deterministic document identity, publication structure and local source reads."""

import hashlib
import json
import re
from collections import defaultdict
from pathlib import PureWindowsPath
from unicodedata import normalize

from bs4 import BeautifulSoup

from research.edrp.process_qa.knowledge import PATENT_ROOT, ROOT, arabic_emb_label


PATENT_NUMBER = re.compile(r'([A-Z]{2})0*(\d{5,13})([A-Z]\d?)\Z')
CASE_NAME = r'(?:(?:实施例|実施例|对比例|比較例|比较例)\s*(?:\d+|[一二三四五六七八九十]+)|(?:comparative\s+)?example\s+\d+)'
CASE = re.compile(CASE_NAME, re.I)
SAMPLE = re.compile(r'(?i)(?:(?<![A-Za-z0-9_])sample[ \t]+|样品[ \t]*)([A-Za-z0-9]+(?:[_.-][A-Za-z0-9]+)*)(?![A-Za-z0-9_])')
PARAGRAPH = re.compile(r'(?m)^[ \t]*\[(\d{4})[\]］]')
HEADING = re.compile(rf'(?mi)^[ \t]*(?:\[\d{{4}}[\]］][ \t]*(?:\n[ \t]*)?)?'
                     rf'(?P<label>{CASE_NAME})(?![\w\d])(?=[ \t]*[:：]|[ \t]*$)')
SHARED_SECTION = re.compile(r'(?mi)^[ \t]*(?:\[\d{4}[\]］][ \t]*(?:\n[ \t]*)?)?'
                            r'(?:性能检测试验|性能检测|性能测试|测试结果|权利要求书|performance tests?|test results)'
                            r'(?=[ \t:：]*$)')
SHARED_TEXT = re.compile(r'(?mi)^\[\d{4}[\]］]\s*(?:[一二三四五六七八九十\d]+组实施例采用上述步骤|'
                         r'表\s*\d+\s*[^\n]*(?:结果|时间|性能)|对(?:上述|所有|各|[一二三四五六七八九十]+组)实施例[^\n]*测)')
PAGE = re.compile(r'(?i)(?:pdf\s*)?(?:page|p|页)\s*[:： ]?\s*(\d+)(?:\s*页)?\Z')
PAGE_TABLE = re.compile(r'(?i)page:(\d+)/table:(\d+)\Z')
TABLE_CAPTION = re.compile(r'(?im)^\s*(?:table\s*\d+\b|表\s*\d+)\s*[.:：]?[^\n]*')
TABLE_CONTEXT = re.compile(r'(?i)performance|test|result|composition|formulation|parts|性能|测试|检测|配方|重量份')
TABLE_REQUEST = re.compile(r'(?i)\b(?:table|performance|results?|thermal conductivity|weight parts)\b|性能|热导率|导热系数|热阻|配方|表格')
ACCESS = {'open', 'gold', 'green', 'bronze', 'hybrid', 'diamond'}


def publication_id(value):
    compact = re.sub(r'[\s_/-]', '', normalize('NFKC', str(value))).upper()
    match = PATENT_NUMBER.fullmatch(compact)
    return ''.join(match.groups()) if match else None


def graph_key(value):
    return re.sub(r'[_ /-]', '', normalize('NFKC', str(value))).casefold()


def case_key(value):
    value = normalize('NFKC', str(value)).strip()
    if not CASE.fullmatch(value):
        return None
    value = re.sub(r'(?i)^comparative\s+example|^比較例|^比较例', '对比例', value)
    value = re.sub(r'(?i)^example|^実施例', '实施例', value)
    return arabic_emb_label(value)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def asset_record(path, sha=None):
    file = path.relative_to(ROOT).as_posix()
    sha = sha or digest(path)
    return dict(asset_id=f'{file}@{sha}', file=file, sha256=sha, format=path.suffix[1:].lower())


def identity(block, document_id):
    position = f"{block['locator']}:{block.get('start','')}:{block.get('end','')}"
    asset = block.get('asset_id') or f"{block['file']}@{block['sha256']}"
    return dict(block, document_id=document_id, asset_id=asset, passage_id=f'{asset}#{position}')


def split_patent(source_id, path):
    """Split by literal markers and explicit headings, leaving unbound text at document scope."""
    text = path.read_text(encoding='utf-8-sig')
    asset = asset_record(path)
    headings = [m for m in HEADING.finditer(text) if not re.match(r'[ \t]*\n\s*\d', text[m.end():])]
    marks = list(PARAGRAPH.finditer(text))
    stops = [match.start() for pattern in (SHARED_SECTION, SHARED_TEXT) for match in pattern.finditer(text)]
    boundaries = sorted({0, len(text), *stops, *(m.start() for m in marks), *(m.start() for m in headings)})
    cases = {m.start(): (case_key(m['label']), m.end()) for m in headings}
    labels = {m.start(): f'[{m[1]}]' for m in marks}
    scope, case_start, heading_end, locator = None, None, 0, 'front-matter'
    for start, end in zip(boundaries, boundaries[1:]):
        if start in labels:
            locator = labels[start]
        if start in stops:
            scope, case_start, heading_end = None, None, 0
        if start in cases:
            scope, heading_end = cases[start]
            case_start = start
        quote = text[start:end]
        body = quote[heading_end-start:] if start <= heading_end <= end else quote
        heading_only = start == case_start and not body.strip(' \t\r\n:：')
        yield identity(dict(asset, source_id=source_id, locator=locator, start=start, end=end, quote=quote,
                            case_label=scope, case_start=case_start, heading_only=heading_only,
                            evidence_kind='ORIGINAL_TEXT_EXTRACTION'), publication_id(source_id))


def table_block(source_id, asset, locator, headers, rows, *, caption='', page=None):
    # Keep whole rows and their headers so a later reader can check every column.
    selected = [['' if cell is None else str(cell) for cell in row] for row in rows[:32]]
    headers = list(map(str, headers))
    lines = [caption, ' | '.join(headers), *(' | '.join(row) for row in selected)]
    return dict(asset, source_id=source_id, locator=locator, page=page, quote='\n'.join(filter(None, lines)),
                table=dict(caption=caption, headers=headers, rows=selected, row_count=len(rows)),
                excerpt_clipped=len(rows) > len(selected), evidence_kind='ORIGINAL_TEXT_EXTRACTION',
                case_label=None)


def html_blocks(source_id, path, document_id):
    soup = BeautifulSoup(path.read_bytes(), 'xml' if path.suffix.lower() == '.xml' else 'html.parser')
    if path.suffix.lower() == '.xml':
        scope = soup.find('description') if publication_id(source_id) else soup.find('body')
    else:
        scope = soup.find('section', itemprop='description') or soup.find('div', class_='description')
    if scope is None:
        return []
    asset = asset_record(path)
    blocks = []
    for index, item in enumerate(scope.find_all(['p', 'div', 'table'])):
        if item.find_parent('table') or (item.name == 'div' and 'description-line' not in item.get('class', [])):
            continue
        locator = item.get('id') or item.get('num') or f'{item.name}:{index}'
        if item.name == 'table':
            rows = [[cell.get_text(' ', strip=True) for cell in row.find_all(['td', 'th'], recursive=False)]
                    for row in item.find_all('tr')]
            headers = rows[0] if item.find('thead') and rows else []
            caption = item.find('caption')
            block = table_block(source_id, asset, locator, headers, rows[1:] if headers else rows,
                                caption=caption.get_text(' ', strip=True) if caption else '')
            block['table']['layout'] = 'Source row order; consult the asset for merged cells.'
        else:
            block = dict(asset, source_id=source_id, locator=locator, quote=item.get_text(' ', strip=True),
                         case_label=None, num=item.get('num'), evidence_kind='ORIGINAL_TEXT_EXTRACTION')
        if path.suffix.lower() == '.xml' and (section := item.find_parent('sec')) and (title := section.find('title', recursive=False)):
            block['section'] = title.get_text(' ', strip=True)
        if block['quote'].strip():
            blocks.append(identity(block, document_id))
    return blocks


def pdf_pages(source_id, path, page_number=None):
    """Read text in page order and expose visual references without inventing OCR."""
    import fitz

    asset = asset_record(path)
    with fitz.open(path) as document:
        if page_number is None:
            pages = range(len(document))
        elif 1 <= page_number <= len(document):
            pages = [page_number - 1]
        else:
            return []
        return [block for index in pages for block in _page_blocks(
            source_id, asset, document[index], index+1, include_tables=page_number is not None)]


def _page_blocks(source_id, asset, page, number, *, include_tables):
    quote = page.get_text(sort=True).strip()
    visual = [dict(bbox=list(image['bbox']), pixel_width=image['width'], pixel_height=image['height'])
              for image in page.get_image_info() if image['width'] >= 300 and image['height'] >= 80]
    blocks = []
    if include_tables and quote:
        for index, table in enumerate(page.find_tables().tables, 1):
            rows = table.extract()
            if rows:
                block = table_block(source_id, asset, f'page:{number}/table:{index}', [], rows, page=number)
                block['access_status'] = 'READABLE'
                block['table'].update(bbox=list(table.bbox), layout='PDF grid order. Read sample labels and condition cells in place.')
                blocks.append(block)
    blocks.append(dict(asset, source_id=source_id, locator=f'page:{number}', page=number, quote=quote,
                       visual_references=visual, case_label=None,
                       evidence_kind='ORIGINAL_TEXT_EXTRACTION' if quote else 'ORIGINAL_VISUAL_REFERENCE'))
    return blocks


def sample_cell(value):
    text = ' '.join(normalize('NFKC', str(value or '')).split())
    if match := SAMPLE.fullmatch(text):
        return 'sample ' + match[1].casefold()
    return case_key(text) or text.casefold()


def named_table_excerpt(block, label):
    """Keep literal cells for a uniquely labeled sample, plus its visible headers."""
    table = block['table']
    rows = table['rows']
    matches = [(i, j) for i, row in enumerate(rows) for j, cell in enumerate(row) if sample_cell(cell) == label]
    if table['headers']:
        matches += [(-1, j) for j, cell in enumerate(table['headers']) if sample_cell(cell) == label]
    if len(matches) != 1:
        return None
    i, j = matches[0]
    names = table['headers'] if i == -1 else rows[i]
    columns = [k for k, cell in enumerate(names) if case_key(' '.join(str(cell).split())) or
               SAMPLE.fullmatch(' '.join(str(cell).split()))]
    if i == -1 or (j > 0 and len(columns) >= 2):
        dimensions = [k for k in range(min(columns or [j])) if all(len(row) > k for row in rows)]
        projection = [*dimensions, j]
        excerpt = [[row[k] if k < len(row) else '' for k in projection] for row in rows]
        headings = [names[k] for k in projection] if i == -1 else []
        selector = {'axis': 'column', 'index': j + 1, 'label_row': i + 1 if i >= 0 else 'header'}
    elif j == 0:
        first = next((k for k, row in enumerate(rows[:i]) if row and
                      (case_key(' '.join(str(row[0]).split())) or SAMPLE.fullmatch(str(row[0]).strip()))), i)
        excerpt, headings = [*rows[:first], rows[i]], table['headers']
        selector = {'axis': 'row', 'index': i + 1}
    else:
        return None
    projected = table_block(block['source_id'], {k: block[k] for k in ('asset_id', 'file', 'sha256', 'format')},
                            block['locator'], headings, excerpt, caption=table['caption'], page=block.get('page'))
    if len(projected['quote'].encode('utf-8')) > 2400:
        # Preserve sample binding and table address without truncating cells out of context.
        return {key: projected[key] for key in ('asset_id', 'file', 'sha256', 'format', 'source_id', 'locator', 'page')} | dict(
            access_status='LOCATOR_ONLY', sample_association='EXACT_SAMPLE_CELL', sample_label=names[j],
            scope='SELECTED_ORIGINAL_CELLS', selector=selector, table_content_status='TOOL_EXCERPT_LIMIT')
    for key in ('bbox', 'layout', 'index_file'):
        if key in table:
            projected['table'][key] = table[key]
    projected['table']['source_row_count'] = table['row_count']
    projected['table']['selector'] = selector
    projected.update(access_status='READABLE', sample_association='EXACT_SAMPLE_CELL',
                     sample_label=names[j], scope='SELECTED_ORIGINAL_CELLS',
                     excerpt_clipped=block.get('excerpt_clipped', False))
    return projected


def pdf_case_context(source_id, path, label, pending, *, table_requested=False):
    """Locate source-native context in one selected PDF, with bounded table extraction."""
    import fitz

    recovered, evidence, candidate_pages = {}, [], []
    captions_by_page = {}
    asset = asset_record(path)
    with fitz.open(path) as document:
        for index, page in enumerate(document):
            text = page.get_text()
            captions = [m[0].strip() for m in TABLE_CAPTION.finditer(text)]
            captions_by_page[index] = captions
            case_mentioned = label and any(sample_cell(m[0]) == label for m in CASE.finditer(text))
            case_mentioned = case_mentioned or bool(label and label.startswith('sample ') and
                any(sample_cell(match[0]) == label for match in SAMPLE.finditer(text)))
            table_caption = any(TABLE_CONTEXT.search(caption) for caption in captions)
            if (captions and case_mentioned) or table_caption or (table_requested and captions):
                candidate_pages.append((not case_mentioned, not table_caption, index))
            for start, (following, prefix) in pending.items():
                if start not in text or following not in text:
                    continue
                blocks = [(tuple(b[:4]), b[4].strip()) for b in page.get_text('blocks', sort=True) if b[6] == 0]
                first = [b for b in blocks if b[1].startswith(start)]
                last = [b for b in blocks if b[1].startswith(following)]
                if len(first) != 1 or len(last) != 1:
                    continue
                a, original = first[0]
                z, _ = last[0]
                body = [b for b in blocks if a[3] <= b[0][1] < z[1] and b[0][3] <= z[1] and b[0][0] >= a[0] - 2]
                if (' '.join(original.split()) != ' '.join(prefix.split()) or not body or
                        any(CASE.fullmatch(value) or PARAGRAPH.search(value) for _, value in body)):
                    continue
                bounds = [min(x[0] for x in (a, *(bbox for bbox, _ in body))), a[1],
                          max(x[2] for x in (a, *(bbox for bbox, _ in body))), max(x[3] for x, _ in body)]
                record = dict(asset, source_id=source_id, locator=start, page=index+1, pdf_bbox=bounds,
                              quote='\n'.join([original, *(value for _, value in body)]), case_label=label,
                              evidence_kind='ORIGINAL_TEXT_EXTRACTION', access_status='READABLE',
                              source_context='PDF_BLOCKS_BETWEEN_PARAGRAPH_MARKERS',
                              extraction_note='PDF text layer; consult the page for glyphs and units.')
                # A duplicated locator across pages does not establish unique context.
                recovered[start] = record if start not in recovered else None
        selected = sorted(candidate_pages)[:4]
        for index in dict.fromkeys(index for _, _, page_index in selected for index in (page_index, page_index+1)
                                   if index < len(document)):
            captions = captions_by_page.get(index, [])
            # Adjacent pages can contain a scanned table referred to from the preceding page.
            adjacent = all(index != page_index for _, _, page_index in selected)
            if adjacent and not any(x['width'] >= 300 and x['height'] >= 80 for x in document[index].get_image_info()):
                continue
            blocks = _page_blocks(source_id, asset, document[index], index+1, include_tables=True)
            tables = [block for block in blocks if 'table' in block]
            attached = []
            for block in tables:
                if len(tables) == 1 and len(captions) == 1:
                    block['table']['caption'] = captions[0]
                if label and (match := named_table_excerpt(block, label)):
                    attached.append(match)
                elif captions:
                    attached.append({**asset, 'source_id': source_id, 'locator': block['locator'], 'page': index+1,
                        'caption_candidates': captions[:3], 'access_status': 'LOCATOR_ONLY',
                        'table_content_status': 'PDF_GRID_AVAILABLE', 'sample_association': 'UNRESOLVED',
                        'scope': 'DOCUMENT', 'pdf_bbox': block['table']['bbox']})
            if not attached and blocks:
                page = blocks[-1]
                visuals = page.get('visual_references', [])
                if visuals or captions:
                    attached.append({**asset, 'source_id': source_id, 'locator': page['locator'], 'page': index+1,
                        'caption_candidates': captions[:3], 'access_status': 'VISUAL_ONLY' if visuals else 'LOCATOR_ONLY',
                        'table_content_status': 'UNREADABLE_AS_TEXT', 'sample_association': 'UNRESOLVED', 'scope': 'DOCUMENT',
                        'visual_references': visuals[:4]})
            evidence.extend(attached)
    matched = [row for row in evidence if row['sample_association'] == 'EXACT_SAMPLE_CELL']
    return recovered, (matched or evidence)[:4]


def patent_assets():
    from research.edrp.process_qa.knowledge import PACK_DIR

    result = defaultdict(list)
    for folder in (PATENT_ROOT, ROOT / 'patent_supplement', PACK_DIR.parent / 'sources'):
        for path in sorted(folder.rglob('*')):
            if path.suffix.lower() not in {'.txt', '.md', '.pdf', '.html', '.xml'} or not path.is_file():
                continue
            if identity_key := publication_id(path.stem):
                resolved = path.resolve()
                if ROOT in resolved.parents:
                    result[identity_key].append(resolved)
    return dict(result)


def literature_asset(root, stored):
    path = PureWindowsPath(stored)
    if path.parent.name not in {'pdf', 'html', 'xml', 'supplements'}:
        return None
    local = (root / path.parent.name / path.name).resolve()
    return local if root in local.parents and local.is_file() else None


def jats_publication(path):
    article = BeautifulSoup(path.read_bytes(), 'xml')
    declared = article.find('article-id', attrs={'pub-id-type': 'doi'})
    return declared.get_text(strip=True).casefold() if declared else None


def json_file(path):
    return json.loads(path.read_bytes())
