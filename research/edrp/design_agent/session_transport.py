"""Provider transport for one TIM session turn and historical wire replay."""

import hashlib
import json
import os
import re
from collections import Counter
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
from threading import Lock

import httpx
from langchain_core.utils.function_calling import convert_to_openai_tool

from .providers import ENDPOINTS, OUTPUT_LIMITS, _persist, _provider_messages, decode_message
from .review import REVIEW_PARSER_VERSION, RUBRIC_SHA256


MODELS = {'qwen': 'qwen3.8-max-0902', 'deepseek': 'deepseek-v4-pro'}
CURRENCIES = {'qwen': 'CNY', 'deepseek': 'USD'}
ROLE_LIMITS = {
    'text_start': {'requirement': 1, 'evidence': 3, 'design': 3, 'review': 1},
    'text_revise': {'design': 3, 'review': 1},
    'ask': {'answer': 3},
}
ROLE_OUTPUTS = {**OUTPUT_LIMITS, 'answer': 4096}
TOOL_ROLES = {'evidence', 'design', 'answer'}
MAX_REQUEST_BYTES = 65536
INPUT_TOKEN_RESERVATION = 65536
ARCHIVE_CALL = re.compile(r'(\d+)-([a-z_]+)')


class SessionTransportError(ValueError):
    def __init__(self, code, **details):
        super().__init__(code)
        self.code = code
        self.details = details


def _provider(role):
    return 'deepseek' if role == 'review' else 'qwen'


def _sha(payload):
    return hashlib.sha256(payload).hexdigest()


def _encode(payload):
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')


def _save(path, payload):
    _persist(path, _encode(payload))


def _unique_object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('duplicate JSON field')
    return data


def session_scope(*, action, query, run_dir, tools=(), context_sha256=None):
    """Prepare an unapproved, credential-free authorization draft for one turn."""
    if action not in ROLE_LIMITS or not isinstance(query, str) or not query.strip() or run_dir is None:
        raise SessionTransportError('session_turn_scope_required')
    if context_sha256 is not None and (not isinstance(context_sha256, str) or
                                       not re.fullmatch(r'[a-f0-9]{64}', context_sha256)):
        raise SessionTransportError('invalid_context_sha256')
    if action != 'text_start' and context_sha256 is None:
        raise SessionTransportError('context_sha256_required')
    limits = ROLE_LIMITS[action].copy()
    endpoints = {name: url + '/chat/completions' for name, url in ENDPOINTS.items()
                 if any(_provider(role) == name for role in limits)}
    schemas = [convert_to_openai_tool(tool) for tool in tools]
    if not TOOL_ROLES.intersection(limits) and schemas:
        raise SessionTransportError('tools_outside_scope')
    accounting = {name: dict(currency=CURRENCIES[name], input_per_million=None, output_per_million=None,
                             max_cost=None, verified_rate_reference='') for name in endpoints}
    reserved_tokens = {}
    for provider in endpoints:
        role_caps = {role: count for role, count in limits.items() if _provider(role) == provider}
        reserved_tokens[provider] = dict(input=INPUT_TOKEN_RESERVATION * sum(role_caps.values()),
                                         output=sum(ROLE_OUTPUTS[role] * count for role, count in role_caps.items()))
    scope = dict(kind='EDRP_TIM_SESSION_TURN_V1', action=action,
                 query_sha256=_sha(query.encode('utf-8')), context_sha256=context_sha256,
                 run_dir=str(Path(run_dir).resolve()), endpoints=endpoints,
                 models={name: MODELS[name] for name in endpoints},
                 role_caps=limits, max_requests=sum(limits.values()), max_retries=0,
                 tool_loop_policy='evidence_full_slice_reserve_final_and_review_v1',
                 evidence_view_policy='neo4j_returned_rows_with_receipt_local_aliases_v1',
                 max_output_tokens={role: ROLE_OUTPUTS[role] for role in limits},
                 max_request_bytes=MAX_REQUEST_BYTES, input_token_reservation=INPUT_TOKEN_RESERVATION,
                 reserved_tokens_max_by_provider=reserved_tokens,
                 tools=sorted(schema['function']['name'] for schema in schemas),
                 tool_schema_sha256=_sha(_encode(sorted(schemas, key=lambda schema: schema['function']['name']))),
                 rubric_sha256=RUBRIC_SHA256 if 'review' in limits else None,
                 review_parser_version=REVIEW_PARSER_VERSION if 'review' in limits else None,
                 transfer='This turn text, its supplied session context, public-source excerpts and selected tool '
                          'results, model drafts for this turn, and the named public-source tool schemas.',
                 accounting_kind='Local conservative reservation and reported-usage estimate by provider currency.')
    return dict(approved=False, approval_reference='', scope=scope, accounting=accounting)


def _replay_packets(path):
    if path.is_dir():
        calls = [(int(match[1]), match[2], item) for item in path.iterdir()
                 if item.is_dir() and (match := ARCHIVE_CALL.fullmatch(item.name))]
        calls.sort(key=lambda row: row[0])
        if len({number for number, _, _ in calls}) != len(calls):
            raise SessionTransportError('duplicate_replay_sequence')
        return [(role, folder / 'request.json', folder / 'raw_response.bin', None)
                for _, role, folder in calls]
    manifest = json.loads(path.read_bytes(), object_pairs_hook=_unique_object)
    items = manifest.get('calls') if isinstance(manifest, dict) else None
    if not isinstance(items, list):
        raise SessionTransportError('invalid_replay_manifest')
    if any(not isinstance(item, dict) or not all(isinstance(item.get(field), str) and item[field].strip()
                                                 for field in ('role', 'response', 'model')) for item in items):
        raise SessionTransportError('invalid_replay_manifest')
    return [(item['role'], None, (path.parent / item['response']).resolve(), item['model']) for item in items]


def _decode_response(body, model, details):
    try:
        packet = json.loads(body, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError) as error:
        raise SessionTransportError('invalid_response_json', **details) from error
    if not isinstance(packet, dict):
        raise SessionTransportError('invalid_response_packet', **details)
    if 'error' in packet or ('code' in packet and 'choices' not in packet):
        raise SessionTransportError('provider_error_packet', **details)
    if packet.get('model') != model:
        raise SessionTransportError('model_identity_mismatch', **details)
    try:
        message = decode_message(packet)
    except (AttributeError, KeyError, IndexError, TypeError, ValueError) as error:
        raise SessionTransportError('invalid_response_packet', **details) from error
    return message, packet


def _open_replay(path, action):
    packets = iter(_replay_packets(path))
    failed = False

    def invoke(role, messages, available):
        nonlocal failed
        if failed:
            raise SessionTransportError('transport_stopped')
        if role not in ROLE_LIMITS[action]:
            raise SessionTransportError('role_outside_scope', role=role)
        failed = True
        row = next(packets, None)
        if row is None:
            raise SessionTransportError('replay_exhausted', requested_role=role)
        archived_role, request, response, model = row
        if role != archived_role:
            raise SessionTransportError('replay_role_mismatch', requested_role=role, archived_role=archived_role)
        details = dict(role=role, response_path=str(response.resolve()))
        if not response.is_file():
            raise SessionTransportError('replay_response_missing', **details)
        body = response.read_bytes()
        details['response_sha256'] = _sha(body)
        if request is not None:
            try:
                model = json.loads(request.read_bytes())['model']
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise SessionTransportError('replay_request_invalid', **details) from error
        if not isinstance(model, str) or not model.startswith(_provider(role)):
            raise SessionTransportError('replay_model_outside_role', **details)
        message, _ = _decode_response(body, model, details)
        message.response_metadata.update(transport='OFFLINE_HISTORICAL_REPLAY', **details)
        failed = False
        return message

    return invoke


def _read_approval(path, draft):
    raw = Path(path).read_bytes()
    approved = json.loads(raw, object_pairs_hook=_unique_object)
    if (not isinstance(approved, dict) or approved.get('approved') is not True
            or set(approved) != set(draft)
            or not isinstance(approved.get('approval_reference'), str)
            or not approved['approval_reference'].strip() or approved.get('scope') != draft['scope']):
        raise SessionTransportError('authorization_scope_mismatch')
    rates = approved.get('accounting')
    if not isinstance(rates, dict) or set(rates) != set(draft['accounting']):
        raise SessionTransportError('invalid_cost_scope')
    amounts = {}
    for name, data in rates.items():
        if (not isinstance(data, dict) or set(data) != set(draft['accounting'][name])
                or data.get('currency') != CURRENCIES[name]
                or not isinstance(data.get('verified_rate_reference'), str)
                or not data['verified_rate_reference'].strip()):
            raise SessionTransportError('invalid_cost_scope', provider=name)
        try:
            fields = [data.get(key) for key in ('input_per_million', 'output_per_million', 'max_cost')]
            if any(not isinstance(value, str) or not re.fullmatch(r'\d{1,12}(\.\d{1,12})?', value)
                   for value in fields):
                raise InvalidOperation
            input_rate, output_rate, cap = map(Decimal, fields)
        except InvalidOperation as error:
            raise SessionTransportError('invalid_cost_scope', provider=name) from error
        if cap <= 0:
            raise SessionTransportError('invalid_cost_scope', provider=name)
        amounts[name] = (input_rate, output_rate, cap)
    return approved, _sha(raw), amounts


def _credentials(endpoints):
    keys = {}
    for provider in endpoints:
        if provider == 'qwen':
            key = os.environ.get('DASHSCOPE_API_KEY') or os.environ.get('QWEN_API_KEY')
        else:
            key = os.environ.get('DEEPSEEK_API_KEY')
        if not key or not key.strip():
            raise SessionTransportError('provider_credentials_required', provider=provider)
        keys[provider] = key
    return keys


@contextmanager
def _open_live(authorization, draft, tools, transport):
    approved, digest, amounts = _read_approval(authorization, draft)
    scope = draft['scope']
    run = Path(scope['run_dir'])
    keys = _credentials(scope['endpoints'])
    saved_scope = _encode(dict(approved, authorization_sha256=digest))
    secret_bytes = [key.encode('utf-8') for key in keys.values()]
    if any(key in saved_scope for key in secret_bytes):
        raise SessionTransportError('credential_in_authorization_record')
    run.mkdir(exist_ok=False)
    _persist(run / 'run_scope.json', saved_scope)
    spent = Counter()
    attempted = Counter()
    completed = set()
    lock = Lock()
    halted = False
    allowed_tools = {schema['function']['name']: schema for schema in map(convert_to_openai_tool, tools)}

    with httpx.Client(transport=transport or httpx.HTTPTransport(retries=0, trust_env=False), follow_redirects=False,
                      trust_env=False, timeout=120.0) as client:
        def reservation_for(role):
            input_rate, output_rate, _ = amounts[_provider(role)]
            return (INPUT_TOKEN_RESERVATION * input_rate + scope['max_output_tokens'][role] * output_rate) / 1000000

        def invoke(role, messages, available):
            nonlocal halted
            with lock:
                if halted:
                    raise SessionTransportError('transport_stopped')
                if role not in scope['role_caps']:
                    raise SessionTransportError('role_outside_scope', role=role)
                if attempted[role] >= scope['role_caps'][role]:
                    raise SessionTransportError('role_request_limit', role=role)
                if role in completed:
                    raise SessionTransportError('role_completed', role=role)
                provider = _provider(role)
                max_tokens = scope['max_output_tokens'][role]
                input_rate, output_rate, cost_cap = amounts[provider]
                reservation = reservation_for(role)
                reserved_after = Counter()
                if role in ('requirement', 'evidence') or role == 'design' and available:
                    reserved_after['qwen'] += reservation_for('design')
                if role != 'review' and 'review' in scope['role_caps']:
                    reserved_after['deepseek'] += reservation_for('review')
                if role == 'answer' and available:
                    reserved_after['qwen'] += reservation_for('answer')
                for name, (_, _, cap) in amounts.items():
                    if spent[name] + reserved_after[name] + (reservation if name == provider else 0) > cap:
                        raise SessionTransportError('authorized_cost_limit', provider=name)
                wire = dict(model=scope['models'][provider], messages=_provider_messages(messages),
                            temperature=0, max_tokens=max_tokens)
                if provider == 'deepseek':
                    wire['thinking'] = {'type': 'disabled'}
                else:
                    wire['enable_thinking'] = False
                if role in ('requirement', 'review'):
                    wire['response_format'] = {'type': 'json_object'}
                if available:
                    schemas = [convert_to_openai_tool(tool) for tool in available]
                    if role not in TOOL_ROLES or any(
                            schema != allowed_tools.get(schema['function']['name']) for schema in schemas):
                        raise SessionTransportError('tools_outside_scope', role=role)
                    if role != 'evidence' and attempted[role] >= scope['role_caps'][role] - 1:
                        raise SessionTransportError('tool_round_limit', role=role)
                    wire.update(tools=schemas, tool_choice='auto')
                elif role in TOOL_ROLES:
                    wire['tool_choice'] = 'none'
                body = _encode(wire)
                if len(body) > MAX_REQUEST_BYTES:
                    raise SessionTransportError('authorized_request_size_exceeded')
                if any(key in body for key in secret_bytes):
                    raise SessionTransportError('credential_in_request_body')

                attempted[role] += 1
                folder = run / f'{sum(attempted.values()):03d}-{role}'
                halted = True
                folder.mkdir()
                _persist(folder / 'request.json', body)
                _save(folder / 'reservation.json', dict(provider=provider, currency=CURRENCIES[provider],
                      estimated_upper_reservation=str(reservation), prior_estimated_cost=str(spent[provider]),
                      reserved_after={name: str(amount) for name, amount in reserved_after.items()}))
                try:
                    response = client.post(scope['endpoints'][provider], content=body,
                                           headers={'Authorization': 'Bearer ' + keys[provider],
                                                    'Content-Type': 'application/json'})
                    _persist(folder / 'raw_response.bin', response.content)
                    details = dict(role=role, response_path=str(folder / 'raw_response.bin'),
                                   response_sha256=_sha(response.content))
                    if response.status_code != 200:
                        raise SessionTransportError('provider_http_error', status=response.status_code, **details)
                    message, packet = _decode_response(response.content, wire['model'], details)
                    usage = packet.get('usage')
                    prompt = usage.get('prompt_tokens') if isinstance(usage, dict) else None
                    completion = usage.get('completion_tokens') if isinstance(usage, dict) else None
                    if type(prompt) is not int or type(completion) is not int or min(prompt, completion) < 0:
                        raise SessionTransportError('provider_usage_unreconciled', **details)
                    cost = (prompt * input_rate + completion * output_rate) / 1000000
                    spent[provider] += cost
                    _save(folder / 'usage.json', dict(provider=provider, currency=CURRENCIES[provider],
                          usage=usage, estimated_cost=str(cost), total_estimated_cost=str(spent[provider])))
                    if prompt > INPUT_TOKEN_RESERVATION or completion > max_tokens or spent[provider] > cost_cap:
                        raise SessionTransportError('provider_usage_above_reservation', **details)
                    message.response_metadata.update(transport='AUTHORIZED_SESSION_LIVE', **details)
                except (httpx.HTTPError, SessionTransportError) as error:
                    _save(folder / 'error.json', dict(error=getattr(error, 'code', type(error).__name__),
                                                     **getattr(error, 'details', {})))
                    raise
                finish = message.response_metadata.get('finish_reason')
                halted = finish == 'content_filter'
                if finish in {'length', 'max_tokens', 'max_output_tokens'} or not (message.tool_calls or message.invalid_tool_calls):
                    completed.add(role)
                return message

        yield invoke


@contextmanager
def open_session_transport(*, action, query, run_dir=None, tools=(), context_sha256=None,
                           replay=None, authorization=None, transport=None):
    """Yield an adapter for a supplied replay archive or a newly authorized live turn."""
    if (replay is None) == (authorization is None):
        raise SessionTransportError('exactly_one_transport_source_required')
    if action not in ROLE_LIMITS:
        raise SessionTransportError('session_turn_scope_required')
    if replay is not None:
        yield _open_replay(Path(replay).resolve(), action)
        return
    tools = tuple(tools)
    draft = session_scope(action=action, query=query, run_dir=run_dir, tools=tools, context_sha256=context_sha256)
    with _open_live(authorization, draft, tools, transport) as invoke:
        yield invoke
