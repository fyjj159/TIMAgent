"""Wire serialization shared by the TIM session transport and offline replay."""
import json
import os

from langchain_core.messages import AIMessage


ENDPOINTS = {'qwen': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
             'deepseek': 'https://api.deepseek.com'}
OUTPUT_LIMITS = {'requirement': 1600, 'evidence': 2500, 'design': 6400, 'review': 6000}


def _provider_messages(messages):
    roles = {'system': 'system', 'human': 'user', 'ai': 'assistant', 'tool': 'tool'}
    output = []
    for msg in messages:
        turn = dict(role=roles[msg.type], content=msg.content)
        if msg.type == 'ai' and (msg.tool_calls or msg.invalid_tool_calls):
            valid = [dict(id=c['id'], type='function', function=dict(name=c['name'],
                          arguments=json.dumps(c['args'], ensure_ascii=False))) for c in msg.tool_calls]
            invalid = [dict(id=c['id'], type='function', function=dict(name=c['name'], arguments=c.get('args') or ''))
                       for c in msg.invalid_tool_calls]
            turn['tool_calls'] = valid + invalid
        if msg.type == 'tool':
            turn['tool_call_id'] = msg.tool_call_id
        output.append(turn)
    return output


def decode_message(response):
    choice = response['choices'][0]
    message = choice['message']
    valid, invalid, missing_ids = [], [], []
    for index, call in enumerate(message.get('tool_calls') or []):
        if not isinstance(call, dict):
            call = {}
        function = call.get('function')
        function = function if isinstance(function, dict) else {}
        raw = function.get('arguments')
        args = None
        try:
            args = json.loads(raw) if isinstance(raw, str) else None
        except (ValueError, RecursionError):
            pass
        name = function.get('name') if isinstance(function.get('name'), str) else 'invalid_tool_call'
        identity = call.get('id')
        if not isinstance(identity, str) or not identity.strip():
            missing_ids.append(index)
            invalid.append(dict(name=name, id=f'invalid-call-{index}', args=raw if isinstance(raw, str) else None,
                                error='Provider tool call ID missing', type='invalid_tool_call'))
        elif isinstance(args, dict):
            valid.append(dict(name=name, id=identity, args=args, type='tool_call'))
        else:
            invalid.append(dict(name=name, id=identity, args=raw if isinstance(raw, str) else None,
                                error='Tool arguments must be a JSON object', type='invalid_tool_call'))
    body = message.get('content')
    return AIMessage(content=body if isinstance(body, (str, list)) else '', tool_calls=valid, invalid_tool_calls=invalid,
                     response_metadata=dict(finish_reason=choice.get('finish_reason'), model=response.get('model'),
                                            missing_tool_call_ids=missing_ids))


def _persist(path, payload):
    with path.open('xb') as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
