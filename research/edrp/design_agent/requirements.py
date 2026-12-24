"""Lossless source clauses with advisory, verbatim model annotations."""
import re
from unicodedata import normalize

from research.edrp.process_qa.knowledge import publication_key

from .documents import CASE, SAMPLE, publication_id, sample_cell
from .review import locate
from .tools import PUBLICATION_REF


KINDS = ('goal', 'constraint', 'preference', 'unknown', 'deliverable')
CASE_PREFETCH_LIMIT = 4
DOI_REF = re.compile(r'(?<![\w.])10\.\d{4,9}/[-._()/A-Z0-9:]+', re.I | re.ASCII)
EVIDENCE_REQUEST = re.compile(
    r'(?:检索|查找|查阅|查证|核对|核实|核验|引用|以.{0,12}为依据).{0,16}(?:专利|文献|原文|知识图谱|工艺证据)|'
    r'(?:请|需要|须|要求)提供.{0,10}(?:专利|文献|原文|工艺证据)|'
    r'\b(?:search|find|consult|verify|cite)\b.{0,28}\b(?:patent|literature|sources?)\b', re.I)


def _requested(text, pattern):
    match = pattern.search(text)
    return match and not re.search(r'不得|禁止|不要|无需|仅在|只能|若|如果|\b(?:not|if)\b',
                                  text[:match.start()], re.I)


def requested_evidence(clauses):
    """A direct request to obtain or check a source, not a citation policy."""
    for clause in clauses:
        text = clause['text']
        if _requested(text, EVIDENCE_REQUEST):
            reference = PUBLICATION_REF.search(text)
            return ('search_publications' if reference else 'search_kg',
                    reference[0] if reference else text.strip()[:500])
    return None


def requested_patent_passages(clauses):
    """Keep explicit publication IDs paired with their exact paragraph numbers."""
    direct = re.compile(r'检索|查找|查阅|查证|核对|核实|核验|引用|\b(?:search|find|consult|verify|cite|check)\b', re.I)
    locator = re.compile(r'\[(\d{4})\]|第\s*(\d{4})\s*段')
    selected = {}
    for clause in clauses:
        text = normalize('NFKC', clause['text'])
        if not (_requested(text, EVIDENCE_REQUEST) or _requested(text, direct)):
            continue
        references = list(PUBLICATION_REF.finditer(text))
        ends = [ref.start() for ref in references[1:]] + [len(text)]
        for ref, end in zip(references, ends):
            for item in locator.finditer(text[ref.end():end]):
                selected[publication_key(ref[0]), '[' + (item[1] or item[2]) + ']'] = None
    return list(selected)


def requested_cases(clauses):
    """Pair literal case or sample labels with the preceding publication in the same clause."""
    selected = {}
    for clause in clauses:
        text = normalize('NFKC', clause['text'])
        refs = [(ref, publication_id(ref[0])) for ref in PUBLICATION_REF.finditer(text)]
        refs += [(ref, ref[0].rstrip('.').lower()) for ref in DOI_REF.finditer(text)]
        refs.sort(key=lambda item: item[0].start())
        for index, (ref, identity) in enumerate(refs):
            if not identity or re.search(r'不得|禁止|不要|无需|\b(?:do not|without)\b', text[:ref.start()], re.I):
                continue
            end = refs[index + 1][0].start() if index + 1 < len(refs) else len(text)
            context = text[ref.end():end]
            for match in [*CASE.finditer(context), *SAMPLE.finditer(context)]:
                label = match[0].strip().rstrip('.')
                selected.setdefault((identity, sample_cell(label)), (identity, label))
    return list(selected.values())


def case_prefetch_requests(cases):
    for source_id, case in cases[:CASE_PREFETCH_LIMIT]:
        yield 'get_embodiment', dict(source_id=source_id, embodiment=case)
        yield 'search_source_passages', dict(source_id=source_id, query=case, limit=4)


def source_clauses(query):
    """Keep all source characters, including separators and numerical bases."""
    return [dict(id=f'R{index}', text=match[0], span=list(match.span()))
            for index, match in enumerate(re.finditer(r'[^。；;！？!?\n]*[。；;！？!?\n]|[^。；;！？!?\n]+$', query), 1)]


def requirement_record(clauses, proposal):
    by_id = {clause['id']: clause for clause in clauses}
    annotations = []
    proposed = proposal.get('annotations')
    if isinstance(proposed, list):
        for item in proposed:
            if not isinstance(item, dict):
                continue
            identity, kind, quote = (item.get(key) for key in ('clause_id', 'kind', 'quote'))
            clause = by_id.get(identity) if isinstance(identity, str) else None
            spans = locate(clause['text'], quote) if clause and kind in KINDS else []
            if spans:
                annotations.append(dict(clause_id=identity, kind=kind, quote=quote,
                                        spans=[[clause['span'][0] + a, clause['span'][0] + b] for a, b in spans]))
    covered = {row['clause_id'] for row in annotations}
    return dict(source_clauses=clauses, annotations=annotations,
                unclassified=[clause['id'] for clause in clauses if clause['id'] not in covered])
