"""Locate original passages and match literal tool identifiers to actual receipts."""
import re

from research.edrp.process_qa.knowledge import publication_key


GOOD_RESULTS = {'FOUND', 'CALCULATED', 'ORIGINAL_TEXT_LOCATED', 'TRANSCRIPTION_ONLY',
                'SCREENING_ONLY', 'FEASIBLE_UNDER_MODEL'}
TOOL_REFERENCE = re.compile(r'\[(T\d+)\]')


def receipt_succeeded(call):
    result = call.get('result')
    return call.get('status') == 'success' and isinstance(result, dict) and result.get('status') in GOOD_RESULTS


def original_passages(trace):
    for row in trace:
        if row.get('name') != 'search_source_passages' or not receipt_succeeded(row):
            continue
        result = row['result']
        if result['status'] != 'ORIGINAL_TEXT_LOCATED':
            continue
        tables = [hit for hit in result.get('table_evidence', ())
                  if hit.get('access_status') == 'READABLE' and hit.get('sample_association') == 'EXACT_SAMPLE_CELL']
        for hit in [*result.get('hits', ()), *tables]:
            if hit.get('evidence_kind') == 'ORIGINAL_TEXT_EXTRACTION' and all(
                    isinstance(hit.get(key), str) and hit[key].strip() for key in ('source_id', 'locator', 'quote')):
                yield row.get('ref'), hit


def patent_paragraph(hit):
    """Normalize the existing text and HTML locator forms without guessing a position."""
    position = re.fullmatch(r'\[(\d+)\]|(?:p[-_]?)?(\d+)', hit['locator'], re.I)
    if position:
        number = position[1] or position[2]
        if hit.get('num') is None or str(hit['num']) == number:
            return f'[{number}]'
    return None


def requested_passages(targets, trace):
    """Resolve only successful original text matching both the publication and locator."""
    found = {}
    for ref, hit in original_passages(trace):
        if ref:
            key = (publication_key(hit['source_id']), patent_paragraph(hit))
            found.setdefault(key, (ref, hit))
    records = []
    for source_id, locator in targets:
        ref, hit = found.get((publication_key(source_id), locator), (None, None))
        records.append(dict(source_id=source_id, locator=locator, ref=ref,
                            status='ORIGINAL_TEXT_LOCATED' if hit else 'UNVERIFIED',
                            quote=hit['quote'] if hit else None,
                            excerpt_clipped=bool(hit and hit.get('excerpt_clipped'))))
    return records


def audit_citations(text, trace, targets=(), *, archive_only=()):
    """Report receipt presence separately from the LLM's assessment of claim support."""
    available = {row['ref']: row for row in trace if row.get('ref') and row.get('dispatch') != 'CANDIDATE_CHECK'}
    archived = set(archive_only)
    references = []
    for match in TOOL_REFERENCE.finditer(text):
        ref = match[1]
        receipt = available.get(ref)
        status = 'UNSUPPORTED_REFERENCE'
        if ref in archived:
            status = 'ARCHIVE_ONLY'
        elif receipt is not None:
            status = 'RECEIPT_LOCATED' if receipt_succeeded(receipt) else 'NO_USABLE_RESULT'
        references.append(dict(ref=ref, status=status, span=list(match.span())))
    requested = requested_passages(targets, sorted(trace, key=lambda receipt: receipt.get('ref') in archived))
    for row in requested:
        if row['ref'] in archived:
            row.update(status='ARCHIVE_ONLY', quote=None)
    return dict(references=references, requested_sources=requested)
