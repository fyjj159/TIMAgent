"""Read the existing Neo4j graphs without substituting local extraction files."""

import os
from contextlib import contextmanager
from copy import deepcopy
from urllib.parse import urlsplit

from dotenv import dotenv_values
from neo4j import GraphDatabase, Query, READ_ACCESS
from neo4j.exceptions import DriverError, Neo4jError

from research.edrp.process_qa.knowledge import ROOT

from .documents import SAMPLE, case_key, sample_cell


# Historical agent_v2.store uses the same owner/child traversal. Limit each
# returned collection and keep the v11 and v12 paths separate in both queries.
CASES = """
MATCH (d)-[owner:V12HAS_EMBODIMENT|HAS_EMBODIMENT|V12HAS_SAMPLE]->(e)
WHERE coalesce(e.active,true) AND
      ((d:V12Patent AND e:V12Embodiment AND type(owner) = 'V12HAS_EMBODIMENT') OR
       (d:Patent AND e:Embodiment AND type(owner) = 'HAS_EMBODIMENT') OR
       (d:V12Paper AND e:V12PaperSample AND type(owner) = 'V12HAS_SAMPLE' AND
        ($public_dois IS NULL OR toLower(d.doi) IN $public_dois)))
WITH d,e,owner,CASE WHEN d:V12Paper THEN toLower(d.doi) ELSE substring(d.id,3) END AS source_id,
     CASE WHEN d:Patent THEN 'v11' ELSE 'v12' END AS graph_version
WHERE size($sources)=0 OR toLower(replace(replace(replace(replace(source_id,'_',''),' ',''),'-',''),'/','')) IN $sources
WITH d,e,owner,source_id,graph_version,
     [(e)-[r:HAS_COMPONENT|V12HAS_COMPONENT]->(c)
        WHERE coalesce(c.active,true) AND type(r)=CASE graph_version WHEN 'v11' THEN 'HAS_COMPONENT' ELSE 'V12HAS_COMPONENT' END
        | coalesce(toStringOrNull(c.material_canon),toStringOrNull(c.material_raw),'')] AS materials,
     [(e)-[r:HAS_STEP|V12HAS_STEP]->(o)
        WHERE coalesce(o.active,true) AND type(r)=CASE graph_version WHEN 'v11' THEN 'HAS_STEP' ELSE 'V12HAS_STEP' END
        | coalesce(toStringOrNull(o.action),'')] AS operations,
     [(e)-[r:HAS_PROPERTY|V12HAS_PROPERTY]->(p)
        WHERE coalesce(p.active,true) AND type(r)=CASE graph_version WHEN 'v11' THEN 'HAS_PROPERTY' ELSE 'V12HAS_PROPERTY' END
        | p {.id,.parameter,.parameter_canon,.unit,.value,.value_min,.value_max,.operator,.measured_on,.measured_on_name,.test_method}] AS reported
WITH d,e,owner,source_id,graph_version,reported,materials,operations,
     toLower(reduce(s=coalesce(toStringOrNull(d.title),'') || ' ' || source_id || ' ' ||
                     coalesce(toStringOrNull(e.emb_label),toStringOrNull(e.sample_name),'') || ' ' ||
                     coalesce(toStringOrNull(e.product_form),''),
                    field IN materials+operations | s || ' ' || field)) AS content
WITH d,e,owner,source_id,graph_version,reported,materials,operations,
     reduce(score=0,term IN $terms | score+CASE WHEN content CONTAINS term THEN 1 ELSE 0 END) AS score,
     [p IN reported WHERE $property IS NULL OR
        (toLower(coalesce(p.parameter_canon,p.parameter,''))=$property AND
         ($unit IS NULL OR toLower(coalesce(p.unit,''))=$unit) AND
         (($min_value IS NULL AND $max_value IS NULL) OR
          (coalesce(p.operator,'=') IN ['=','==','range','between','~'] AND
           ($min_value IS NULL OR toFloatOrNull(p.value_min)>=$min_value) AND
           ($max_value IS NULL OR toFloatOrNull(coalesce(p.value_max,p.value_min))<=$max_value))))] AS properties
WHERE ($property IS NULL OR size(properties)>0) AND (size($terms)=0 OR score>0 OR size($sources)>0)
RETURN source_id, graph_version, e.id AS embodiment_id, coalesce(e.emb_label,e.sample_name,e.id) AS embodiment,
       elementId(e) AS case_element_id, type(owner) AS case_relationship, d.id AS document_node_id, d.title AS title,
       e.product_form AS form, properties[..8] AS reported_properties, size(operations) AS operation_count, score,
       head([(d)-[:TIM_INDEXES_SOURCE]->(original:TIMDocument) | original.id]) AS original_document_id
ORDER BY graph_version DESC, score DESC, source_id, embodiment_id LIMIT $max_cases
"""

SUBGRAPH = """
MATCH (e) WHERE elementId(e)=$case_element_id
OPTIONAL MATCH (e)-[r]->(n)
WHERE type(r) IN $children AND coalesce(n.active,true)
WITH e, collect({type:type(r), start_id:e.id, end_id:n.id, labels:labels(n),
                node:n {.id,.comp_id,.material_raw,.material_canon,.role,.amount_value_min,.amount_value_max,.amount_unit,
                        .seq,.action,.op_class,.parameter_canon,.parameter,.unit,.value,.value_min,.value_max,
                        .measured_on,.measured_on_name,.test_method}}) AS children,
     collect(CASE WHEN type(r)=$step THEN n END) AS operations,
     collect(CASE WHEN type(r)=$component THEN n END) AS components
RETURN e {.id,.emb_label,.sample_name,.target,.product_form} AS embodiment_node,
       [c IN children WHERE c.type IS NOT NULL] AS children,
       reduce(edges=[],o IN operations | edges + [(o)-[r]->(n)
           WHERE type(r) IN $relations AND coalesce(n.active,true) AND
             (type(r)<>$next OR n IN operations) AND (type(r)<>$used OR n IN components)
           | {type:type(r),start_id:o.id,end_id:n.id,labels:labels(n),
              node:CASE WHEN type(r) IN [$next,$used] THEN null ELSE n {.id,.name,.parameter,.value,.unit,.value_min,.value_max} END}]) AS process_relationships
"""


MODEL_CASE_FIELDS = (
    'source_id', 'graph_version', 'embodiment_id', 'embodiment', 'case_relationship', 'title', 'form',
    'operation_count', 'original_document_id', 'locator', 'source_locator', 'source_sha256', 'provenance',
)


def model_evidence_view(result, receipt_ref):
    """Project existing extraction rows and return the local alias map for the journal."""
    if not isinstance(result, dict) or result.get('backend') != 'NEO4J':
        return result, None
    fields = ('status', 'backend', 'evidence_kind', 'error', 'candidates', *MODEL_CASE_FIELDS)
    view = {key: result[key] for key in fields if key in result}
    view.update(view='NEO4J_LOOKUP_PROJECTION_V1', archive_ref=receipt_ref,
                coverage_scope='RETURNED_ROWS_ONLY', original_verification='UNVERIFIED_BY_GRAPH')

    def properties(node):
        return {key: value for key, value in node.items() if key not in ('id', 'comp_id') and value is not None}

    if 'hits' in result:
        view['hits'] = [dict({key: hit[key] for key in MODEL_CASE_FIELDS if key in hit},
                             reported_properties=[properties(row) for row in hit.get('reported_properties', [])])
                        for hit in result['hits']]
    if not (subgraph := result.get('subgraph')):
        return view, {}

    aliases, nodes, relations, variants = {}, {}, [], []

    def alias(identity):
        if identity not in aliases:
            aliases[identity] = f'N{len(aliases) + 1}'
        return aliases[identity]

    def remember(local_id, node, labels=()):
        current = nodes.setdefault(local_id, {})
        if labels and 'labels' not in current:
            current['labels'] = labels
        conflicting = {}
        for key, value in properties(node).items():
            if key in current and current[key] != value:
                conflicting[key] = value
            else:
                current[key] = value
        if conflicting:
            variants.append(dict(node=local_id, fields=conflicting))

    case = subgraph['embodiment_node']
    case_id = alias(case['id'])
    remember(case_id, case)
    for edge in [*subgraph['children'], *subgraph['process_relationships']]:
        start, end = alias(edge['start_id']), alias(edge['end_id'])
        relations.append([edge['type'], start, end])
        remember(end, edge.get('node') or {}, edge.get('labels') or ())
    reported_only = []
    for prop in result.get('reported_properties', []):
        if (local_id := aliases.get(prop.get('id'))) is not None:
            remember(local_id, prop)
        else:
            reported_only.append(properties(prop))

    view.update(view='NEO4J_CASE_PROJECTION_V1', case_node=case_id, nodes=nodes, relations=relations,
                relation_scope=result.get('relation_scope'),
                quantity_basis_scope='USE_EXPLICIT_BASIS_FIELDS_ONLY; OTHERWISE UNKNOWN')
    if reported_only:
        view['reported_without_returned_node'] = reported_only
    if variants:
        view['property_variants'] = variants
    return view, {local: identity for identity, local in aliases.items()}


@contextmanager
def local_connection(*, read_only=True):
    file_values = dotenv_values(ROOT / '.env', interpolate=False)
    uri = os.environ.get('NEO4J_URI') or file_values.get('NEO4J_URI') or 'bolt://localhost:7687'
    parts = urlsplit(uri)
    if (parts.scheme not in ('bolt', 'bolt+s', 'bolt+ssc') or parts.hostname not in ('localhost', '127.0.0.1', '::1')
            or parts.username or parts.password or parts.query or parts.fragment or parts.path not in ('', '/')):
        raise ValueError('Neo4j requires a direct local Bolt endpoint')
    password = os.environ.get('NEO4J_PASSWORD') or file_values.get('NEO4J_PASSWORD')
    if not password:
        raise ValueError('NEO4J_PASSWORD missing')
    user = os.environ.get('NEO4J_USER') or file_values.get('NEO4J_USER') or 'neo4j'
    database = os.environ.get('NEO4J_DATABASE') or file_values.get('NEO4J_DATABASE') or 'neo4j'
    with GraphDatabase.driver(uri, auth=(user, password), connection_timeout=3, max_transaction_retry_time=0) as driver:
        options = {'default_access_mode': READ_ACCESS} if read_only else {}
        with driver.session(database=database, **options) as session:
            yield session


class Neo4jEvidence:
    def __init__(self, *, audit=None):
        self.audit = audit

    def _read(self, session, receipts, cypher, **parameters):
        receipt = {'cypher': cypher, 'parameters': parameters}
        receipts.append(receipt)
        try:
            result = session.run(Query(cypher, timeout=12), parameters)
            rows = result.data()
            summary = result.consume()
        except (DriverError, Neo4jError) as error:
            receipt.update(status='GRAPH_ERROR', error=type(error).__name__, code=getattr(error, 'code', None), database_rows=[])
            if self.audit is not None:
                self.audit(deepcopy(receipt))
            raise
        receipt.update(status='EXECUTED', database=summary.database, row_count=len(rows), database_rows=deepcopy(rows))
        if self.audit is not None:
            self.audit(deepcopy(receipt))
        return rows

    @staticmethod
    def _result(status, receipts, **fields):
        return dict(status=status, backend='NEO4J', evidence_kind='KG_EXTRACTION',
                    query_receipts=receipts, **fields)

    def _cases(self, session, receipts, *, sources, terms, public_dois, property_name=None, unit=None,
               min_value=None, max_value=None, max_cases=64):
        rows = self._read(session, receipts, CASES, sources=list(sources), terms=list(terms), public_dois=public_dois,
                         property=property_name.casefold() if property_name else None, unit=unit.casefold() if unit else None,
                         min_value=min_value, max_value=max_value, max_cases=max_cases)
        newest = {row['source_id'] for row in rows if row['graph_version'] == 'v12'}
        return [row for row in rows if row['graph_version'] == 'v12' or row['source_id'] not in newest]

    def search(self, *, sources, terms, examples, limit, public_dois, property_name=None, unit=None,
               min_value=None, max_value=None):
        receipts = []
        try:
            with local_connection() as session:
                rows = self._cases(session, receipts, sources=sources, terms=terms, public_dois=public_dois,
                                   property_name=property_name, unit=unit, min_value=min_value, max_value=max_value)
        except (DriverError, Neo4jError, OSError, ValueError) as error:
            return self._result('GRAPH_UNAVAILABLE', receipts, error=type(error).__name__, hits=[])
        hits = [{key: value for key, value in row.items() if key not in ('case_element_id', 'score')}
                for row in rows if not examples or case_key(row['embodiment']) in examples][:limit]
        return self._result('FOUND' if hits else 'NO_MATCH', receipts, hits=hits)

    def embodiment(self, *, source_key, label, public_dois):
        receipts = []
        try:
            with local_connection() as session:
                rows = self._cases(session, receipts, sources=[source_key], terms=[], public_dois=public_dois, max_cases=2048)
                exact_id = [row for row in rows if label in (row['embodiment_id'], row['embodiment_id'].removeprefix('E::'))]
                exact_label = [row for row in rows if label == row['embodiment']]
                normalized = case_key(label)
                chosen = exact_id or exact_label or [row for row in rows if normalized and case_key(row['embodiment']) == normalized]
                sample = SAMPLE.fullmatch(sample_cell(label))
                if not chosen and sample:
                    chosen = [row for row in rows if row['case_relationship'] == 'V12HAS_SAMPLE'
                              and sample_cell(row['embodiment']) in {sample[1], 'sample ' + sample[1]}]
                if len(chosen) != 1:
                    return self._result('AMBIGUOUS' if chosen else 'NO_MATCH', receipts,
                                        candidates=[row['embodiment_id'] for row in chosen])
                case = chosen[0]
                prefix = 'V12' if case['graph_version'] == 'v12' else ''
                detail = self._read(session, receipts, SUBGRAPH, case_element_id=case['case_element_id'],
                                    children=[prefix + name for name in ('HAS_COMPONENT','HAS_STEP','HAS_PROPERTY')],
                                    step=prefix+'HAS_STEP', component=prefix+'HAS_COMPONENT', next=prefix+'NEXT_STEP',
                                    used=prefix+'USED', relations=[prefix + name for name in
                                    ('NEXT_STEP','USED','GENERATED','UNDER_CONDITION')])
        except (DriverError, Neo4jError, OSError, ValueError) as error:
            return self._result('GRAPH_UNAVAILABLE', receipts, error=type(error).__name__)
        if len(detail) != 1:
            return self._result('NO_MATCH', receipts)
        payload = detail[0]
        for row in [*payload['children'], *payload['process_relationships']]:
            if row.get('node') is not None:
                row['node'] = {key: value for key, value in row['node'].items() if value is not None}
            else:
                row.pop('node', None)
        return self._result('FOUND', receipts, **case, subgraph=detail[0],
                            relation_scope='Existing stored relationships. NEXT_STEP expresses extracted sequence only.')
