"""Read-only local evidence and explicit-quantity tools for TIM design."""
import csv
import json
import math
import re
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Annotated, Optional
from unicodedata import normalize

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from research.edrp.process_qa.knowledge import KnowledgeBase, ROOT
from research.edrp.process_qa.retriever import SourceRetriever, block_number
from research.edrp.process_qa.lexical import retrieval_terms

from .documents import (ACCESS, CASE, PAGE, PAGE_TABLE, SAMPLE, TABLE_REQUEST, asset_record, case_key, digest, graph_key,
                        html_blocks, identity, jats_publication, json_file, literature_asset, named_table_excerpt,
                        patent_assets, pdf_case_context, pdf_pages, publication_id, sample_cell, split_patent, table_block)
from .neo4j_evidence import Neo4jEvidence


LITERATURE = ROOT / 'data/tim_literature'
HANDBOOK = ROOT / 'knowledge_graph/GPU专利/handbook_materials.csv'
SearchLimit = Annotated[int, Field(strict=True, ge=1, le=8)]
Query = Annotated[str, Field(min_length=1, max_length=500, pattern=r'\S')]
Positive = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
Nonnegative = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
Finite = Annotated[float, Field(strict=True, allow_inf_nan=False)]
PUBLICATION_REF = re.compile(r'(?<![a-z0-9])[a-z]{2}[\s_-]*\d{5,13}(?:/\d{4,8})?[\s_-]*[a-z]\d?(?![a-z0-9])', re.I)


class Ingredient(BaseModel):
    material: Query
    mass_g: Nonnegative
    density_g_cm3: Optional[Positive] = None


class Filler(BaseModel):
    material: Query
    particle_size_um: Positive
    morphology: str = ''


def _rank(query, rows, text, limit):
    terms = retrieval_terms(query)
    phrase = query.casefold()
    scored = []
    for row in rows:
        value = text(row)
        scored.append((len(terms & retrieval_terms(value)) + 2 * int(phrase in value.casefold()), row))
    return [row for score, row in sorted(scored, key=lambda pair: -pair[0])[:limit] if score]


def _publication_refs(query):
    return {key for ref in PUBLICATION_REF.findall(normalize('NFKC', query)) if (key := publication_id(ref))}


def _patent_passages(query, blocks, limit):
    locator = re.fullmatch(r'\[(\d+)\]|(\d{4})', query.strip())
    if locator:
        return [block for block in blocks if block_number(block) == (locator[1] or locator[2])][:limit]
    mention = CASE.search(query)
    if example := (case_key(mention[0]) if mention else None):
        located = [block for block in blocks if block.get('case_label') == example]
        if len({block['case_start'] for block in located}) != 1:
            return []
        return [block for block in located if not block.get('heading_only')][:limit]
    exact = [block for block in blocks if block['locator'].casefold() == query.casefold()]
    if exact:
        return exact[:limit]
    if re.fullmatch(r'(?i)table\s*[: -]?\s*[\w.-]+', query.strip()):
        return []
    return _rank(query, blocks, lambda block: block['quote'], limit)


def _rows(path):
    if path.is_file():
        with path.open(encoding='utf-8-sig') as stream:
            for line in stream:
                if line.strip():
                    yield json.loads(line)


class LocalCorpus:
    @cached_property
    def kg(self):
        return KnowledgeBase()

    @cached_property
    def patents(self):
        return SourceRetriever(self.kg)

    @cached_property
    def patent_files(self):
        return patent_assets()

    @cached_property
    def patent_ids(self):
        ids = {key: sid for sid in self.kg.sources() if (key := publication_id(sid))}
        for path in self.kg.original_paths.values():
            if key := publication_id(path.stem):
                ids.setdefault(key, path.stem)
        for key, paths in self.patent_files.items():
            ids.setdefault(key, paths[0].stem)
        return ids

    @cached_property
    def patent_catalog(self):
        rows = {}
        for key, sid in self.patent_ids.items():
            path = self.kg.original_paths.get(key)
            title = self.kg.source_title(sid)
            if path and title == sid:
                try:
                    with path.open(encoding='utf-8-sig') as stream:
                        header = stream.read(3000)
                    match = re.search(r'[（(]54[）)][^\n]*\n(.+?)(?=\n[（(]57[）)])', header, re.S)
                    if match:
                        title = ' '.join(match[1].split())
                except (OSError, UnicodeError):
                    pass
            coverage = ('local_patent_text' if path else 'audited_pack' if self.kg.pack(sid)
                        else 'local_source_asset' if key in self.patent_files else 'kg_only')
            rows[key] = dict(source_id=sid, title=title, kind='patent', coverage=coverage)
        return rows

    @cached_property
    def papers(self):
        catalog = {row['paper_id']: row for row in _rows(LITERATURE / 'metadata/literature_index.jsonl')}
        by_doi = {str(row.get('doi', '')).casefold(): pid for pid, row in catalog.items()}
        root = ROOT / 'knowledge_graph/papers'
        sources = root / 'sources'
        manifest = sources / 'manifest.json'
        if manifest.is_file():
            for row in json_file(manifest).get('results', []):
                if row.get('oaAssessment') != 'confirmed_oa' or not (pmc := row.get('oaChecks', {}).get('pmc', {}).get('pmcid')):
                    continue
                folder = sources / pmc
                if not (folder / 'acquisition.json').is_file():
                    continue
                record = json_file(folder / 'acquisition.json')
                if record.get('doi', '').casefold() != row.get('doi', '').casefold():
                    continue
                assets = [(folder / f'main.{f["kind"]}', f.get('sha256')) for f in record.get('files', [])
                          if f.get('status') == 'downloaded' and f.get('kind') in ('pdf', 'xml')]
                self._add_paper(catalog, by_doi, row, assets)
        pilot = root / 'unseen_pilot_20260921'
        if (pilot / 'manifest.json').is_file():
            for row in json_file(pilot / 'manifest.json').get('papers', []):
                folder = pilot / row['label']
                meta = folder / 'acquisition.json'
                if meta.is_file() and (raw := json_file(meta)).get('access') == 'publisher_open_pdf':
                    self._add_paper(catalog, by_doi, row, [(folder / 'main.pdf', raw.get('source_sha256'))])
        return catalog

    def _add_paper(self, catalog, by_doi, row, assets):
        doi = row['doi'].casefold()
        verified = [(p, sha) for p, sha in assets if p.is_file() and ROOT in p.resolve().parents and sha
                    and self.source_digest(p) == sha]
        if not verified:
            return
        pid = by_doi.get(doi, doi)
        catalog.setdefault(pid, dict(paper_id=pid, doi=doi, title=row['title']))
        catalog[pid].update(open_access_status='open', fulltext_status='VERIFIED_LOCAL_ASSET', original_assets=verified)

    @cached_property
    def doi_ids(self):
        return {str(row['doi']).casefold(): pid for pid, row in self.papers.items() if row.get('doi')}

    @cached_property
    def paper_files(self):
        files = {}
        for folder in ('pdf', 'xml', 'html', 'supplements'):
            for candidate in sorted((LITERATURE / folder).glob('*')):
                if candidate.is_file() and (pid := candidate.stem[:20]) in self.papers:
                    resolved = candidate.resolve()
                    if LITERATURE in resolved.parents:
                        files.setdefault(pid, []).append(resolved)
        return files

    def resolve_paper(self, value):
        key = value.strip().casefold().removeprefix('https://doi.org/').removeprefix('doi:').strip()
        return self.doi_ids.get(key, key if key in self.papers else None)

    def public_dois(self):
        return sorted({str(row['doi']).casefold() for pid, row in self.papers.items()
                       if row.get('doi') and str(row.get('open_access_status', '')).lower() in ACCESS
                       and (pid in self.paper_files or row.get('original_assets'))})

    @lru_cache(maxsize=24)
    def patent_blocks(self, key):
        sid = self.patent_ids[key]
        files = self.patent_files.get(key, [])
        existing = next((p for p in self.kg.original_paths.values() if publication_id(p.stem) == key), None)
        text = existing or next((p for p in files if p.suffix.lower() in ('.txt', '.md')), None)
        if self.kg.pack(sid):
            fallback = []
            for row in self.patents.blocks(sid):
                if row.get('extraction', '').startswith('AUDITED_PARTIAL'):
                    fallback.append(identity(dict(row, evidence_kind='AUDITED_PARTIAL_TRANSCRIPTION'), key))
            html = next((p for p in files if p.suffix.lower() == '.html' and p.parent.name == 'sources'), None)
            if html:
                return [*html_blocks(sid, html, key), *fallback]
        if text:
            return list(split_patent(sid, text))
        for p in files:
            if p.suffix.lower() in ('.xml', '.html') and (blocks := html_blocks(sid, p, key)):
                return blocks
        pdf = next((p for p in files if p.suffix.lower() == '.pdf'), None)
        return [identity(block, key) for block in pdf_pages(sid, pdf)] if pdf else []

    def paper_blocks(self, paper_id):
        document_id = self.papers[paper_id].get('doi') or paper_id
        matched = {}
        for row in _rows(LITERATURE / 'chunks' / (paper_id + '.jsonl')):
            path = literature_asset(LITERATURE, row['source_path'])
            if path is None or self.source_digest(path) != row['source_sha256']:
                continue
            asset = matched.setdefault(path, asset_record(path, row['source_sha256']))
            yield identity(dict(asset, source_id=paper_id, doi=row.get('doi'), quote=row['text'],
                                locator=row['locator'], page=row.get('page'), section=row.get('section'),
                                offset_basis=row.get('offset_basis'), case_label=None,
                                evidence_kind='ORIGINAL_TEXT_EXTRACTION'), document_id)
        table_file = LITERATURE / 'tables' / f'{paper_id}.json'
        if table_file.is_file():
            for row in json_file(table_file):
                path = literature_asset(LITERATURE, row.get('source_path', ''))
                if path in matched and row.get('rows') and row.get('locator'):
                    block = table_block(paper_id, matched[path], row['locator'], row.get('headers', []), row['rows'],
                                        caption=row.get('caption',''), page=row.get('page'))
                    block['table']['index_file'] = table_file.relative_to(ROOT).as_posix()
                    yield identity(block, document_id)
        for path, sha in self.papers[paper_id].get('original_assets', []):
            if path in matched or self.source_digest(path) != sha:
                continue
            if path.suffix.lower() == '.xml':
                yield from html_blocks(paper_id, path, document_id)
            elif not matched:
                yield from (identity(row, document_id) for row in pdf_pages(paper_id, path))
        for path in self.paper_files.get(paper_id, ()) if not matched else ():
            if path.suffix.lower() == '.xml' and document_id == jats_publication(path):
                yield from html_blocks(paper_id, path, document_id)
                break

    @lru_cache(maxsize=48)
    def source_digest(self, path):
        return digest(path)


def _material_key(value):
    return ''.join(value.casefold().split())


@lru_cache(maxsize=1)
def _handbook():
    with HANDBOOK.open(encoding='utf-8-sig', newline='') as source:
        rows = list(csv.DictReader(source))
    index = {}
    for row in rows:
        aliases = [row['material_canon'], *row['aliases'].split(';')]
        for alias in aliases:
            if alias.strip():
                index.setdefault(_material_key(alias), []).append(row)
    return index


def make_tools(*, public_sources_only=False, graph=None):
    corpus = LocalCorpus()
    graph = Neo4jEvidence() if graph is None else graph

    def allowed_papers():
        return corpus.public_dois() if public_sources_only else None

    def source_key(identity):
        local_id = corpus.patent_ids.get(publication_id(identity), identity)
        return graph_key(local_id)

    @tool
    def search_kg(query: Query, limit: SearchLimit = 4, property_name: Optional[Query] = None,
                  unit: Optional[Query] = None, min_value: Optional[Finite] = None,
                  max_value: Optional[Finite] = None) -> dict:
        """Discover local Neo4j cases and leads by topic, document, material or indexed property. Use get_embodiment for one case's relations; verify extracted facts against original passages."""
        bounds = min_value is not None or max_value is not None
        if ((bounds and not (property_name and unit)) or (unit and not property_name)
                or (min_value is not None and max_value is not None and max_value < min_value)
                or (query == '*' and not property_name)):
            return dict(status='INVALID_INPUT', reason='Numeric bounds require a named property and unit; wildcard requires a property')
        refs = _publication_refs(query)
        doi = corpus.resolve_paper(query)
        sources = [source_key(ref) for ref in sorted(refs)]
        if doi:
            sources.append(graph_key(corpus.papers[doi].get('doi') or doi))
        examples = sorted({key for text in CASE.findall(query) if (key := case_key(text))}) if sources else []
        terms = [] if sources or query == '*' else sorted(retrieval_terms(query))[:24]
        return graph.search(sources=sources, terms=terms, examples=examples, limit=limit, public_dois=allowed_papers(),
                            property_name=property_name, unit=unit, min_value=min_value, max_value=max_value)

    @tool
    def get_embodiment(source_id: Query, embodiment: Query) -> dict:
        """Read one named Neo4j embodiment or sample for a patent/DOI, including available components, steps and relations. This is graph extraction, with step order distinct from causal dependency."""
        paper = corpus.resolve_paper(source_id)
        key = graph_key(corpus.papers[paper].get('doi') or paper) if paper else source_key(source_id)
        return graph.embodiment(source_key=key, label=embodiment, public_dois=allowed_papers())

    @tool
    def search_publications(query: Query, limit: SearchLimit = 5) -> dict:
        """Find a publication ID or local asset by number, DOI, title or terms. This returns catalog metadata, not case facts, table values or graph relations."""
        refs = _publication_refs(query)
        if refs:
            hits = [corpus.patent_catalog[key] for key in sorted(refs) if key in corpus.patent_catalog][:limit]
        else:
            paper = corpus.resolve_paper(query)
            records = [dict(source_id=pid, title=row.get('title'), doi=row.get('doi'), kind='paper',
                            coverage=row.get('fulltext_status')) for pid, row in corpus.papers.items()]
            hits = ([row for row in records if row['source_id'] == paper] if paper else
                    _rank(query, [*corpus.patent_catalog.values(), *records],
                          lambda row: ' '.join(str(val or '') for val in row.values()), limit))
        return dict(status='FOUND' if hits else 'NO_MATCH', evidence_kind='CATALOG_METADATA', hits=hits)

    @tool
    def search_source_passages(source_id: Query, query: Query, limit: SearchLimit = 4) -> dict:
        """Verify facts in original local text by named case, paragraph, table or PDF page (page:8). Where available, an explicit case returns named table cells or follow-up locators. Visual and unresolved results do not establish values or sample ownership."""
        paper = corpus.resolve_paper(source_id)
        key = publication_id(source_id)
        if paper and public_sources_only and str(corpus.papers[paper].get('open_access_status','')).lower() not in ACCESS:
            return dict(status='SOURCE_UNAVAILABLE', source_id=source_id, hits=[],
                        reason='Public access is not established in the existing catalog.')
        try:
            if paper:
                blocks = list(corpus.paper_blocks(paper))
            else:
                blocks = corpus.patent_blocks(key) if key in corpus.patent_ids else []
            table_evidence = []
            evidence_gaps = []
            label = (mention := CASE.search(query)) and case_key(mention[0])
            if paper and not label and (sample := SAMPLE.search(normalize('NFKC', query))):
                label = sample_cell(sample[0])
            if page := (PAGE.fullmatch(query.strip()) or PAGE_TABLE.fullmatch(query.strip())):
                if paper:
                    files = [p for p, _ in corpus.papers[paper].get('original_assets', [])]
                    files += [ROOT / b['file'] for b in blocks if b['file'].endswith('.pdf')]
                else:
                    files = corpus.patent_files.get(key, [])
                pdf = next((p for p in files if p.suffix.lower() == '.pdf'), None)
                document = corpus.papers[paper].get('doi') or paper if paper else key
                ranked = [identity(row, document) for row in pdf_pages(source_id, pdf, int(page[1]))] if pdf else []
                if page.re == PAGE_TABLE:
                    requested_table = f'page:{int(page[1])}/table:{int(page[2])}'
                    ranked = [row for row in ranked if row['locator'] == requested_table]
                ranked = ranked[:limit]
                blocks = blocks or ranked
            elif paper:
                exact = [b for b in blocks if b['locator'].casefold() == query.strip().casefold()]
                tables = [b for b in exact if 'table' in b]
                if exact:
                    ranked = (tables or exact)[:limit]
                elif re.fullmatch(r'(?i)table(?:[: -])\w+', query.strip()):
                    ranked = []
                else:
                    ranked = _rank(query, blocks, lambda block: block['quote'], limit)
            else:
                ranked = _patent_passages(query, blocks, limit)
            numbered_table = re.fullmatch(r'(?i)table\s*[: -]?\s*(\d+)|表\s*(\d+)', query.strip())
            if not page and not numbered_table and (label or (not paper and TABLE_REQUEST.search(query))):
                doc = corpus.papers[paper].get('doi') or paper if paper else key
                pdf = None
                if paper and label:
                    for block in blocks:
                        if 'table' in block and (match := named_table_excerpt(block, label)):
                            table_evidence.append(identity(match, doc))
                        if len(table_evidence) == 4:
                            break
                    if not table_evidence:
                        pdf = next((p for p, digest in corpus.papers[paper].get('original_assets', [])
                                    if p.suffix.lower() == '.pdf' and corpus.source_digest(p) == digest), None)
                elif not paper:
                    pdf = next((p for p in corpus.patent_files.get(key, []) if p.suffix.lower() == '.pdf'), None)
                if pdf:
                    case_blocks = [item for item in blocks if label and not paper and item.get('case_label') == label
                                   and not item.get('heading_only')]
                    returned = {item['passage_id'] for item in ranked}
                    pending = {a['locator']: (b['locator'], a['quote'].strip()) for a, b in zip(case_blocks, case_blocks[1:])
                               if a['passage_id'] in returned and a['case_start'] == b['case_start']
                               and a['quote'].rstrip().endswith((':', '：'))
                               and re.fullmatch(r'\[\d{4}\]', a['locator']) and re.fullmatch(r'\[\d{4}\]', b['locator'])}
                    try:
                        recovered, related = pdf_case_context(source_id, pdf, label, pending,
                                                              table_requested=bool(TABLE_REQUEST.search(query)))
                    except (OSError, UnicodeError, ValueError, RuntimeError):
                        recovered, related = {}, []
                        evidence_gaps.append('PDF_CONTEXT_UNAVAILABLE')
                    ranked = [identity(block, doc) if (block := recovered.get(item['locator'])) else item for item in ranked]
                    table_evidence = [identity(block, doc) for block in related]
                    if any(not recovered.get(locator) for locator in pending):
                        evidence_gaps.append('SOURCE_TEXT_INCOMPLETE')
                if not table_evidence:
                    evidence_gaps.append('TABLE_EVIDENCE_NOT_FOUND')
                else:
                    if label and not any(item['sample_association'] == 'EXACT_SAMPLE_CELL' for item in table_evidence):
                        evidence_gaps.append('TABLE_SAMPLE_ASSOCIATION_UNRESOLVED')
                    if not any(item['access_status'] == 'READABLE' for item in table_evidence):
                        evidence_gaps.append('TABLE_CONTENT_NOT_READABLE')
        except (OSError, UnicodeError, ValueError, RuntimeError) as error:
            return dict(status='SOURCE_UNAVAILABLE', source_id=source_id, hits=[], reason=type(error).__name__)
        if not blocks and not table_evidence:
            return dict(status='SOURCE_UNAVAILABLE', source_id=source_id, hits=[])
        if not ranked and not table_evidence:
            return dict(status='NO_MATCH', source_id=source_id, hits=[], evidence_gaps=evidence_gaps or ['SOURCE_EVIDENCE_NOT_FOUND'])
        hits = []
        remaining = 12000
        for block in ranked:
            excerpt = block['quote'][:min(2400, remaining)]
            remaining -= len(excerpt)
            hit = dict(block, quote=excerpt, excerpt_clipped=bool(block.get('excerpt_clipped') or len(excerpt) < len(block['quote'])))
            hit.pop('heading_only', None)
            if 'start' in hit and len(excerpt) < len(block['quote']):
                hit['end'] = hit['start'] + len(excerpt)
            hits.append(hit)
            if remaining <= 0:
                break
        kinds = {hit['evidence_kind'] for hit in hits}
        status = ('ORIGINAL_TEXT_LOCATED' if 'ORIGINAL_TEXT_EXTRACTION' in kinds else
                  'TRANSCRIPTION_ONLY' if 'AUDITED_PARTIAL_TRANSCRIPTION' in kinds else 'ORIGINAL_VISUAL_LOCATED')
        result = dict(status=status, source_id=source_id, hits=hits)
        if (label and not page) or table_evidence or evidence_gaps:
            result.update(table_evidence=table_evidence, evidence_gaps=evidence_gaps)
            if not hits and any(item['access_status'] == 'READABLE' for item in table_evidence):
                result['status'] = 'ORIGINAL_TEXT_LOCATED'
        if not paper and label and hits and all(hit.get('case_label') == label for hit in hits):
            scope = [b for b in blocks if b.get('case_label') == label and not b.get('heading_only')]
            delivered = {hit['passage_id'] for hit in hits if not hit['excerpt_clipped']}
            recovered = {hit['locator'] for hit in hits if hit.get('source_context') == 'PDF_BLOCKS_BETWEEN_PARAGRAPH_MARKERS'
                         and not hit['excerpt_clipped']}
            result['case_context'] = dict(case_label=label, association='EXPLICIT_SOURCE_HEADING',
                remaining_locators=list(dict.fromkeys(b['locator'] for b in scope
                     if b['passage_id'] not in delivered and b['locator'] not in recovered)),
                coverage_scope='RETURNED_EXCERPTS_ONLY',
                sample_variant='UNKNOWN')
        return result

    @tool
    def lookup_material(material: Query) -> dict:
        """Look up handbook density, directional intrinsic conductivity and published notes by material or exact alias."""
        rows = {row['material_canon']: row for row in _handbook().get(_material_key(material), [])}
        if len(rows) != 1:
            return dict(status='AMBIGUOUS' if rows else 'UNKNOWN', material=material, matches=sorted(rows))
        row = next(iter(rows.values()))
        return dict(status='FOUND', origin=HANDBOOK.relative_to(ROOT).as_posix(),
                    scope='Handbook constituent reference, generic grade, not a composite measurement',
                    properties={key: val or None for key, val in row.items() if key != 'aliases'})

    @tool
    def calculate_batch(total_mass_g: Positive, mass_percent: dict[str, Nonnegative], basis: Query) -> dict:
        """Convert per-ingredient mass percentages summing to 100 to gram amounts on an explicitly named shared basis."""
        if not mass_percent or not math.isclose(sum(mass_percent.values()), 100.0, rel_tol=0, abs_tol=1e-6):
            return dict(status='INVALID_INPUT', reason='mass percentages must sum to 100 on the named basis')
        return dict(status='CALCULATED', basis=basis, total_mass_g=total_mass_g,
                    ingredient_mass_g={name: value / 100 * total_mass_g for name, value in mass_percent.items()})

    @tool
    def calculate_volume_fractions(ingredients: Annotated[list[Ingredient], Field(min_length=1, max_length=12)],
                                   basis: Query) -> dict:
        """Calculate ideal additive volume fractions from all gram amounts and explicitly supplied g/cm³ densities."""
        missing = [i.material for i in ingredients if i.mass_g and i.density_g_cm3 is None]
        if missing:
            return dict(status='UNKNOWN', missing_density=missing, basis=basis)
        volumes = [i.mass_g / i.density_g_cm3 if i.mass_g else 0.0 for i in ingredients]
        total = sum(volumes)
        if not math.isfinite(total) or total <= 0:
            return dict(status='INVALID_INPUT', reason='positive finite volume required')
        return dict(status='CALCULATED', basis=basis, assumption='Additive constituent volumes, no voids',
                    ingredients=[dict(i.model_dump(), volume_cm3=v, volume_percent=100 * (v / total))
                                 for i, v in zip(ingredients, volumes)])

    @tool
    def screen_processing(filler_volume_percent: Annotated[float, Field(strict=True, gt=0, lt=100)],
                          fillers: Annotated[list[Filler], Field(min_length=1, max_length=8)]) -> dict:
        """Screen packing and relative viscosity from an explicitly computed total filler vol% and filler sizes. Primary filler first."""
        from physics_toolchain_v0.packing import evaluate_packing
        from physics_toolchain_v0.viscosity import evaluate_viscosity

        candidate = dict(fillers=[row.model_dump() for row in fillers],
                         total_loading=dict(value=filler_volume_percent, unit='vol%', provenance='MODEL_SUPPLIED_TOOL_INPUT'))
        packing, viscosity = evaluate_packing(candidate), evaluate_viscosity(candidate)
        return dict(status='SCREENING_ONLY', phi_percent=filler_volume_percent,
                    packing_proxy_percent=100 * packing['phi_max_estimate'] if packing['phi_max_estimate'] else None,
                    packing_ratio=packing['phi_over_phi_max'], relative_viscosity=viscosity['relative_viscosity'],
                    limitations=packing['assumptions'] + viscosity['assumptions'])

    @tool
    def estimate_blt(initial_thickness_um: Positive, radius_mm: Positive, force_n: Positive,
                     application_time_s: Positive, viscosity_pa_s: Positive) -> dict:
        """Estimate BLT under explicit Newtonian, constant-force, parallel-disc assumptions. Requires relevant viscosity."""
        from physics_toolchain_v0.blt import evaluate_blt

        assembly = dict(initial_thickness_um=initial_thickness_um, radius_mm=radius_mm, force_n=force_n,
                        application_time_s=application_time_s, input_provenance='MODEL_SUPPLIED_TOOL_INPUT')
        return dict(evaluate_blt({}, assembly, dict(viscosity_pa_s=viscosity_pa_s)), fidelity='MODEL_ESTIMATE')

    @tool
    def calculate_bulk_resistance(blt_um: Positive, conductivity_w_mk: Positive, conductivity_basis: Query) -> dict:
        """Calculate only bulk thermal resistance from supplied BLT and thermal conductivity. Name source or estimation basis."""
        from physics_toolchain_v0.thermal_resistance import evaluate_thermal_resistance

        return evaluate_thermal_resistance(dict(claimed_k=conductivity_w_mk,
                                              claimed_k_provenance=conductivity_basis), dict(predicted_blt_um=blt_um))

    return [search_kg, get_embodiment, search_publications, search_source_passages, lookup_material,
            calculate_batch, calculate_volume_fractions, screen_processing, estimate_blt, calculate_bulk_resistance]
