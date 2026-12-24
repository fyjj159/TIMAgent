"""TIM V3 phase 2. Only plans and offline MockTransport dispatch are exposed."""
from offline import HERE,ROOT,sha,frozen,save
import json,hashlib,argparse
from decimal import Decimal
from unittest.mock import patch
from pathlib import Path
from evaluator_v3 import H
from orchestrator_v3 import closed_loop,metrics
from experiments.tim_benchmark import runner as core

GPT_ENDPOINT='https://api.jiekou.ai/openai/chat/completions'
GPT_MODEL='gpt-4.1-2025-04-14'
MAIN=('qwen_direct','qwen_source','base_agent','gpt41_direct','enhanced_agent')
ABL=('wo_kg','wo_source','wo_calc','wo_post_audit')
SUBSET=('UG-01','UG-02','UG-05','UG-08','US-01','US-02','US-04','US-06','UP-01','UP-02','UP-04','UP-07')
GROUPS=dict(zip(MAIN+ABL,['Bare V1','Source-only V1','Full V1','Bare V1','Full V1',
                          'w/o KG','w/o Source','w/o Tools','Full V1']))

def policy(g):
    enhanced=g in ABL or g=='enhanced_agent'
    return dict(model=GPT_MODEL if g=='gpt41_direct' else core.MODEL_IDS['qwen'],
                tools=sorted(core.TOOL_SETS[GROUPS[g]]),pre=enhanced and g!='wo_calc',
                post=enhanced and g!='wo_post_audit',calc=bool(core.TOOL_SETS[GROUPS[g]] & core.DOMAIN),
                review=GROUPS[g]!='Bare V1',temperature=0,automatic_retries=0)

def load_tasks(dev=False):
    bank='development_6_tasks.json' if dev else 'benchmark_24_tasks.json'
    params=json.loads((HERE/'public_parameters.json').read_bytes())
    tasks=json.loads((HERE/bank).read_bytes())
    return {t['task_id']:dict(params[t['task_id']],question=t['question']) for t in tasks}

def matrix(dev=False):
    return [(tid,g) for tid in load_tasks(dev) for g in (
        ('enhanced_agent','gpt41_direct') if dev else MAIN+(ABL if tid in SUBSET else ()))]

def digest(d): return hashlib.sha256(core.encode(d)).hexdigest()

def plan():
    frozen()
    main=load_tasks()
    pilot=load_tasks(True)
    assert len(main)==24 and len(pilot)==6 and not set(main)&set(pilot)
    def slot(t,g,bank):
        return dict(id=t,group=g,question_sha256=core.digest(bank[t]['question'].encode('utf8')))
    config=dict(groups={g:policy(g) for g in GROUPS},ablations=SUBSET,max_revisions=1,
                tasks_sha256=sha(HERE/'benchmark_24_tasks.json'),slots=[slot(t,g,main) for t,g in matrix()])
    config['evaluation_sha256']=sha(HERE/'evaluator_v3.py')
    config['reference_sha256']=sha(HERE/'benchmark_24_reference_solutions.json')
    save('experiment_matrix.json',config)
    budget=core.estimate([{'group':g} for _ in pilot for g in ('Full V1','Full R1')])
    budget.pop('answers')
    inp=len(pilot)*core.INPUT_RESERVATION
    out=len(pilot)*core.OUTPUT['design']
    cost=Decimal(inp*2+out*8)/1000000
    budget['jiekou']=dict(currency='USD',requests=len(pilot),reserved_input_tokens=inp,reserved_output_tokens=out,
        input_per_million='2',output_per_million='8',max_cost=str(cost),rate_status='planning assumption only, not verified pricing')
    slots=[slot(t,g,pilot) for t,g in matrix(True)]
    scope=dict(name='V3_DEV6_ONLY',slots=slots,matrix_sha256=digest(slots),temperature=0,automatic_retries=0,
               role_caps_per_agent={'initial':core.roles('Full V1'),'revision':core.roles('Full R1')},
               max_revisions=1,max_requests=sum(x['requests'] for x in budget.values()),
               roles_output_tokens=core.OUTPUT,input_reservation_per_call=core.INPUT_RESERVATION,
               models={**core.MODEL_IDS,'jiekou':GPT_MODEL},endpoints={**core.ENDPOINTS,'jiekou':GPT_ENDPOINT},
               budget=budget,rate_reference=core.RATE_REFERENCE,
               ceilings={'CNY':budget['qwen']['max_cost'],'USD':str(cost+Decimal(budget['deepseek']['max_cost']))},
               transfer={'jiekou':'开发题面和统一直接回答说明，无工具、答案或评审',
                         'qwen':'开发题、角色说明、工具定义、公开检索摘录、计算回执及本题首稿和修订诊断',
                         'deepseek':'本题、候选答卷、证据及核验上下文、审查规则，不含参考解'},
               excluded=['24 main tasks','reference solutions','external judge panel','historical answers','credentials in payload'],
               hashes={p.name:sha(p) for p in sorted(HERE.iterdir()) if p.suffix=='.py' or p.name in
                        ['development_6_tasks.json','public_parameters.json','experiment_matrix.json']})
    draft=dict(approved=False,authorized_request_count_now=0,automatic_retries=0,status='BLOCKED_OFFLINE_ONLY',
        prerequisites=['Verify jiekou.ai route, snapshot availability and billing currency/rates before requesting approval',
                       'Recheck supplier rates, regenerate and approve separate immutable scope. No live adapter in phase 2.'],
        scope=scope,scope_sha256=digest(scope))
    save('stage3_pilot6_authorization.pending.json',draft)
    print('main and ablations',len(config['slots']),'pilot',len(slots),scope['max_requests'],scope['ceilings'])
    return draft

class LocalGraph:
    def search(self,**kwargs): return dict(status='NO_MATCH',backend='NEO4J',hits=[])
    def embodiment(self,**kwargs): return dict(status='NO_MATCH',backend='NEO4J')

def gpt_mock(question,directory,transport):
    """GPT has no native production provider. Send only to in-process handler; reuse frozen response decoder."""
    import httpx
    from research.edrp.design_agent import session_transport as st
    if type(transport) is not httpx.MockTransport: raise PermissionError('mock only')
    wire=dict(model=GPT_MODEL,temperature=0,max_tokens=core.OUTPUT['design'],
              messages=[dict(role='system',content=core.COMMON),dict(role='user',content=question)])
    body=st._encode(wire)
    if len(body)>st.MAX_REQUEST_BYTES: raise ValueError('oversize')
    core.save(directory/'request.json',body)
    with httpx.Client(transport=transport,trust_env=False,follow_redirects=False) as session:
        resp=session.post(GPT_ENDPOINT,content=body)
    core.save(directory/'raw_response.bin',resp.content)
    if resp.status_code!=200: raise st.SessionTransportError('provider_http_error',status=resp.status_code)
    msg,packet=st._decode_response(resp.content,GPT_MODEL,{})
    return msg.content,bool(msg.content and not msg.tool_calls and msg.response_metadata.get('finish_reason')=='stop')

def run_mock(dest,slots,handler,rounds=1):
    """Run an isolated mock. No endpoint or credentials can be supplied by the caller."""
    import httpx
    from research.edrp.design_agent import session_transport as st
    from research.edrp.design_agent.tools import make_tools
    from research.edrp.design_agent.natural_session import NaturalSession,context_hash
    from experiments.tim_engineering_benchmark_v2.extension import run_experiment as old
    from langchain_core.messages import SystemMessage,HumanMessage
    frozen()
    dest=Path(dest).resolve()
    if HERE not in dest.parents or not slots or len(set(slots))!=len(slots): raise ValueError('invalid output or duplicates')
    if not (set(slots)<=set(matrix()) or set(slots)<=set(matrix(True))): raise ValueError('outside matrix')
    if type(rounds)!=int or rounds not in (0,1,2): raise ValueError('bad rounds')
    dest.mkdir(exist_ok=False)
    bank=load_tasks(slots[0][0].startswith('D'))
    graph=LocalGraph()
    registry=make_tools(public_sources_only=True,graph=graph)
    results=[]
    stop=None
    # Only single-process offline tests. No provider configuration is read.
    with patch('socket.socket.connect', side_effect=AssertionError('offline network forbidden')), patch.object(st,'_credentials',return_value={k:'SIMULATED_ONLY_V3_'+k for k in core.ENDPOINTS}):
        for tid,g in slots:
            folder=dest/(tid+'-'+g)
            folder.mkdir()
            c=bank[tid]
            pol=policy(g)
            group=GROUPS[g]
            tools=core.select_tools(group,registry)
            service=NaturalSession(folder/'session.sqlite',tools=tools) if pol['review'] else None
            turns=[{'group':group}]+[{'group':'Full R1'} for _ in range(rounds if pol['post'] else 0)]
            bound=core.estimate(turns)
            bound.pop('answers')
            usage=old.Usage(dict(budget=bound,models=core.MODEL_IDS))
            failures=[]
            sessions=[]
            def turn(message,ctx):
                rev=len(sessions)
                query=message or c['question']
                tr=httpx.MockTransport(lambda req:handler(tid,g,rev,req))
                if g=='gpt41_direct': return gpt_mock(query,folder,tr)
                context=None
                mode='OFFLINE_V3_MOCK'
                if rev:
                    last=sessions[-1]
                    service.commit(last['session'],last['candidate'])
                    context=context_hash(service.show(last['session']))
                def send(invoke):
                    if not service:
                        msg=invoke('design',[SystemMessage(content=core.COMMON),HumanMessage(content=query)],())
                        return dict(raw_answer=msg.content,candidate_complete=bool(msg.content and not msg.tool_calls and
                            not msg.invalid_tool_calls and msg.response_metadata.get('finish_reason')=='stop'))
                    if rev:
                        return service.feedback_text(last['session'],query,invoke=invoke,mode=mode,expected_context=context)
                    return service.start_text(query,invoke=invoke,mode=mode,journal=folder/'journal.jsonl')
                attach='【预计算】'+json.dumps(ctx,ensure_ascii=False) if ctx else None
                packet=old.dispatch_turn('Full R1' if rev else group,query,folder/f'wire{rev}',tools,graph,
                    dict(approval_reference='OFFLINE_MOCK_ONLY',scope_sha256=digest(pol)),usage,failures,send,
                    transport=tr,context=context,design_attachment=attach)
                if failures: raise st.SessionTransportError(failures[0])
                sessions.append(packet)
                core.save(folder/f'candidate{rev}.json',core.encode(packet))
                return packet.get('raw_answer') or '',bool(packet.get('candidate_complete'))
            try:
                row=closed_loop(c,turn,pre=pol['pre'],post=pol['post'],calc=pol['calc'],rounds=rounds)
            except st.SessionTransportError as err:
                stop=dict(task=tid,group=g,error=err.code)
                break
            row.update(task=tid,group=g)
            results.append(row)
            core.save(folder/'result.json',core.encode(row))
    output=dict(mode='HTTP_MOCK_ONLY',status='STOPPED' if stop else 'COMPLETED',stop=stop,rows=results,
                metrics={g:metrics([r for r in results if r['group']==g]) for g in sorted({r['group'] for r in results})})
    core.save(dest/'summary.json',core.encode(output))
    return output

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=['plan','smoke'])
    if parser.parse_args().command=='plan': plan()
    else:
        from test_v3_offline import suite
        suite()
