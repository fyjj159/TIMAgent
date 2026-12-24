"""Index existing local documents in a separate Neo4j namespace."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from neo4j import Query

from research.edrp.process_qa.knowledge import ROOT

from .documents import asset_record, publication_id
from .neo4j_evidence import local_connection
from .tools import LocalCorpus


CONSTRAINTS = (
    'CREATE CONSTRAINT tim_document_id IF NOT EXISTS FOR (n:TIMDocument) REQUIRE n.id IS UNIQUE',
    'CREATE CONSTRAINT tim_asset_id IF NOT EXISTS FOR (n:TIMSourceAsset) REQUIRE n.id IS UNIQUE',
    'CREATE CONSTRAINT tim_passage_id IF NOT EXISTS FOR (n:TIMPassage) REQUIRE n.id IS UNIQUE',
    'CREATE CONSTRAINT tim_section_id IF NOT EXISTS FOR (n:TIMSection) REQUIRE n.id IS UNIQUE',
)
DOCUMENTS = 'UNWIND $rows AS row MERGE (d:TIMDocument {id:row.id}) SET d += row'
ASSETS = '''UNWIND $rows AS row
MATCH (d:TIMDocument {id:row.document_id}) MERGE (a:TIMSourceAsset {id:row.id})
SET a += row MERGE (d)-[:TIM_HAS_ASSET]->(a)'''
PASSAGES = '''UNWIND $rows AS row
MATCH (a:TIMSourceAsset {id:row.asset_id}) MERGE (p:TIMPassage {id:row.id})
SET p += row MERGE (a)-[:TIM_HAS_PASSAGE]->(p)
FOREACH (_ IN CASE WHEN row.kind='table' THEN [1] ELSE [] END | SET p:TIMTable)'''
SECTIONS = '''UNWIND $rows AS row
MATCH (p:TIMPassage {id:row.passage_id}) MATCH (a:TIMSourceAsset {id:row.asset_id})
MERGE (s:TIMSection {id:row.id}) SET s.name=row.name,s.scope=row.scope
MERGE (a)-[:TIM_HAS_SECTION]->(s) MERGE (s)-[:TIM_CONTAINS_PASSAGE]->(p)'''
LEGACY = '''MATCH (n) WHERE n:V12Patent OR n:Patent OR n:V12Paper
RETURN elementId(n) AS element_id,n.id AS id,n.doi AS doi'''
LINKS = '''UNWIND $rows AS row
MATCH (n) WHERE elementId(n)=row.element_id AND (n:V12Patent OR n:Patent OR n:V12Paper)
MATCH (d:TIMDocument {id:row.document_id}) MERGE (n)-[:TIM_INDEXES_SOURCE]->(d)'''
COUNTS = '''MATCH (d:TIMDocument)
RETURN count(d) AS documents, sum(CASE WHEN d.kind='patent' THEN 1 ELSE 0 END) AS patents,
       sum(CASE WHEN d.kind='paper' THEN 1 ELSE 0 END) AS papers'''


def local_records(corpus):
    tables = defaultdict(dict)

    def add(collection, key, **fields):
        tables[collection][key] = dict(id=key, **fields)

    def add_asset(document_id, asset):
        add('assets', asset['asset_id'], document_id=document_id, file=asset['file'],
            sha256=asset['sha256'], format=asset.get('format'))

    def add_passage(document_id, block):
        add_asset(document_id, block)
        kind = 'table' if 'table' in block else 'page' if block['locator'].startswith('page:') else 'passage'
        position = {key: block[key] for key in ('start', 'end', 'page', 'locator') if key in block}
        add('passages', block['passage_id'], asset_id=block['asset_id'], kind=kind, case_label=block.get('case_label'),
            visual_reference=bool(block.get('visual_references')), scope=block['evidence_kind'], **position)
        section = block.get('case_label')
        heading = section or block.get('section')
        if heading and heading != 'UNKNOWN':
            section_id = f"{block['asset_id']}#section:{block.get('case_start', heading)}"
            tables['sections'][block['passage_id']] = dict(id=section_id, name=heading, asset_id=block['asset_id'],
                passage_id=block['passage_id'], scope='explicit_case_heading' if section else 'source_section')

    for key, source in corpus.patent_catalog.items():
        assets = corpus.patent_files.get(key, [])
        if not assets:
            continue
        add('documents', key, kind='patent', source_id=source['source_id'], title=source['title'], access='public')
        for path in assets:
            add_asset(key, asset_record(path, corpus.source_digest(path)))
        try:
            for block in corpus.patent_blocks(key):
                add_passage(key, block)
        except (OSError, ValueError, RuntimeError) as error:
            add('unavailable', key, error=type(error).__name__)
    for pid, paper in corpus.papers.items():
        assets = {path: sha for path, sha in paper.get('original_assets', [])}
        assets.update({path: corpus.source_digest(path) for path in corpus.paper_files.get(pid, ())})
        try:
            blocks = list(corpus.paper_blocks(pid))
        except (OSError, ValueError, RuntimeError) as error:
            add('unavailable', pid, error=type(error).__name__)
            blocks = []
        if not (blocks or assets):
            continue
        key = paper.get('doi') or pid
        add('documents', key, kind='paper', source_id=pid, title=paper.get('title'), access=paper.get('open_access_status'))
        for path, sha in assets.items():
            add_asset(key, asset_record(path, sha))
        for block in blocks:
            add_passage(key, block)
    return {name: list(rows.values()) for name, rows in tables.items()}


def index_local_documents():
    records = local_records(LocalCorpus())
    ids = {row['id'] for row in records['documents']}
    with local_connection(read_only=False) as session:
        receipt = []

        def write(query, **params):
            result = session.run(Query(query, timeout=30), params)
            rows = result.data()
            summary = result.consume()
            receipt.append(dict(cypher=query, database=summary.database, rows=rows if not params else [],
                                parameters_count=len(params.get('rows', [])),
                                nodes_created=summary.counters.nodes_created,
                                relationships_created=summary.counters.relationships_created))
            return rows

        for constraint in CONSTRAINTS:
            write(constraint)
        records['links'] = []
        for node in write(LEGACY):
            key = node.get('doi') or publication_id(str(node['id']).removeprefix('P::'))
            if key in ids:
                records['links'].append(dict(element_id=node['element_id'], document_id=key))
        for name, query in (('documents', DOCUMENTS), ('assets', ASSETS), ('passages', PASSAGES),
                            ('sections', SECTIONS), ('links', LINKS)):
            rows = records.get(name, [])
            for start in range(0, len(rows), 500):
                write(query, rows=rows[start:start+500])
        counts = write(COUNTS)[0]
    return dict(status='INDEXED', counts=counts, input_counts={k:len(v) for k,v in records.items()},
                unavailable=records.get('unavailable', []), query_receipts=receipt)


def main():
    parser = argparse.ArgumentParser(description='Index existing original-evidence assets in local Neo4j')
    parser.add_argument('--record', required=True, type=Path, help='New JSON run receipt inside the project')
    args = parser.parse_args()
    path = args.record.resolve()
    if ROOT not in path.parents or not path.parent.is_dir() or path.exists():
        parser.error('Provide a new file in an existing project directory')
    with path.open('x', encoding='utf-8') as output:
        try:
            result = index_local_documents()
        except Exception as error:
            json.dump(dict(status='FAILED', type=type(error).__name__, code=getattr(error,'code',None)), output)
            raise
        json.dump(result, output, ensure_ascii=False, indent=2)
    print(json.dumps(result['counts'], ensure_ascii=False))


if __name__ == '__main__':
    main()
