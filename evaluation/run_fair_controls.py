"""Stage 5. Run 'prepare' offline. 'run' needs a separate exact-scope authorization."""
import sys
import os
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent))
LIVE = __name__ == '__main__' and sys.argv[1:] == ['run']
PENDING = BASE/'authorization.pending.json'
APPROVED = BASE/'authorization.approved.json'
OUT = BASE/'run'
if LIVE:
    # No provider environment lookup during import, planning or tests.
    if not APPROVED.is_file() or OUT.exists():
        raise SystemExit('No fresh authorization or run directory already in use')
    import json
    if json.loads(APPROVED.read_bytes()).get('approved') is not True:
        raise SystemExit('Not authorized')
    live_keys = {p:os.getenv(k) for p,k in [('qwen','DASHSCOPE_API_KEY'),('deepseek','DEEPSEEK_API_KEY')]}

from offline import HERE, ROOT, frozen, sha
import json
import logging
from collections import Counter
from tempfile import TemporaryDirectory
from unittest.mock import patch
import autonomous as a
from autonomous import core, v, require, save, httpx
from stage4_autonomous_rerun import RerunBook
from stage4_ablation import digest

HISTORY = HERE/'stage4_autonomous_rerun/run_seq/authorization.json'
# The legacy key selects the same tool allow-list and budget schedule as Stage 4.
# Only condition (never that internal key) identifies a Stage 5 treatment.
LABELS = dict(qwen_source='source_retrieval_active', base_agent='retrieval_agent',
              wo_calc='wo_calc_unified', wo_post_audit='wo_post_audit_unified')
GATE = BASE/'graph_gate.json'

def locks():
    require(frozen()==66, 'release')
    lock=HERE/'stage3_review/sha256_manifest.json'
    require(sha(lock)==a.m.LOCK,'review lock')
    for row in core.read(lock):
        require(sha(HERE/row['file'])==row['sha256'],'review drift')
    previous=core.read(HISTORY)['scope']
    for name,h in previous['hashes'].items():
        require(sha(ROOT/name)==h,'stage 4 drift')
    require(previous['models']==core.MODEL_IDS and previous['endpoints']==core.ENDPOINTS,'route drift')
    gate=core.read(GATE)
    require(gate['uri']=='bolt://localhost:7687' and all(
        gate['evidence'][k]['status']=='FOUND' and gate['evidence'][k]['backend']=='NEO4J'
        for k in a.KG),'graph check')
    return previous

def draft():
    prev=locks()
    bank=v.load_tasks()
    subset=set(v.SUBSET)
    require(len(bank)==24 and len(subset)==12 and subset<set(bank),'matrix')
    for key in ['wo_kg','wo_source']:
        require({j['id'] for j in prev['slots'] if j['group']==key}==subset,'subset drift')
    old={j['id']:j['question_sha256'] for j in prev['slots'] if j['group']=='enhanced_agent'}
    jobs=[]
    for tid,c in bank.items():
        h=core.digest(c['question'].encode())
        require(old.get(tid)==h,'question mismatch')
        for g,condition in LABELS.items():
            if g.startswith('wo_') and tid not in subset:
                continue
            jobs.append(dict(id=tid,group=g,condition=condition,question_sha256=h))
    pol={g:v.policy(g) for g in LABELS}
    require(len(jobs)==72 and all(p['review'] for p in pol.values()),'policy')
    require(set(pol['qwen_source']['tools'])==a.SOURCE and set(pol['wo_calc']['tools'])==a.RETRIEVE
            and pol['base_agent']['tools']==pol['wo_post_audit']['tools']==prev['policies']['enhanced_agent']['tools']
            and [(p['pre'],p['post'],p['calc']) for p in pol.values()]==
                [(False,False,False),(False,False,True),(False,True,False),(True,False,True)],'condition drift')
    def estimate(batch):
        turns=[dict(group=v.GROUPS[j['group']]) for j in batch]
        turns.extend(dict(group='Full R1') for j in batch if pol[j['group']]['post'])
        budget=core.estimate(turns)
        budget.pop('answers')
        return budget
    budget=estimate(jobs)
    require({k:b['requests'] for k,b in budget.items()}==dict(qwen=540,deepseek=84),'budget')
    paths=[Path(__file__),GATE,HISTORY,HERE/'stage3.py',HERE/'offline.py',HERE/'orchestrator_v3.py',
           HERE/'evaluator_v3.py',HERE/'run_benchmark_v3.py',Path(core.__file__),Path(a.old.__file__),
           ROOT/'experiments/tim_session_11_final_acceptance/release_manifest.json']
    hashes={**prev['hashes'],**{str(p.resolve().relative_to(ROOT)):sha(p) for p in paths}}
    scope=dict(experiment='STAGE5_FAIR_CONTROLS_72',directory=str(OUT),slots=jobs,condition_by_key=LABELS,
        matrix_sha256=digest(jobs),models=core.MODEL_IDS,endpoints=core.ENDPOINTS,temperature=0,
        policies=pol,hashes=hashes,review_lock=a.m.LOCK,automatic_retries=0,concurrency=1,
        max_revisions_per_eligible_answer=1,max_revisions=12,max_input_tokens=65536,max_request_bytes=65536,
        role_max_output_tokens=core.OUTPUT,budget=budget,max_requests=sum(b['requests'] for b in budget.values()),
        budget_by_condition={label:estimate([j for j in jobs if j['condition']==label]) for label in LABELS.values()},
        currency_caps={b['currency']:b['max_cost'] for b in budget.values()},
        transfer='Public question, stage instructions, tool schemas, retrieved public material, candidate answers, internal review context and applicable calculation or revision messages.',
        excludes=['GPT','external PoLL','reference solutions','previous answers','repeat of earlier slots'],
        selection='Same evidence policy as historical Enhanced. First evidence choice required, then auto. Model chooses names and inputs. Require initial evidence executions for passage search and, where enabled, graph search. Record empty results separately.',
        stop='Serial. Stop on technical error, any missing required retrieval execution, authorization or budget violation. Preserve incomplete slots. No automatic retry or continuation.')
    return dict(approved=False,authorized_request_count_now=0,automatic_retries=0,scope=scope,scope_sha256=digest(scope))

def validate(auth,pending):
    if auth.get('approved') is not True:
        raise PermissionError('approval required')
    expected=draft()
    require(pending==expected and auth['scope']==expected['scope']
            and auth['scope_sha256']==expected['scope_sha256'] and auth['automatic_retries']==0
            and auth['authorized_request_count_now']==expected['scope']['max_requests']
            and auth.get('approval_reference') and auth.get('approved_at'),'approval drift')

def channels(executions,visible):
    rows=[e for e in executions if e['turn']=='candidate0' and e['actor']=='evidence']
    facts={}
    for channel,names,status in [('kg',a.KG,'FOUND'),('source',{'search_source_passages'},'ORIGINAL_TEXT_LOCATED')]:
        calls=[e for e in rows if e['name'] in names]
        hits=[e for e in calls if e['status']==status]
        facts.update({channel+'_requested':bool(calls),channel+'_hit':bool(hits),
                      channel+'_visible':any(e['ref'] in visible for e in hits)})
    return facts

def inspect_slot(folder,job,rec,policy):
    result=core.read(folder/'result.json')
    require(not rec['unmatched_receipts'] and set(rec['model_executed'])<=set(policy['tools']),'tool receipts')
    require(rec['precomputed']==policy['pre'] and not rec['recipe_feedback']
            and rec['revisions']<=int(policy['post']) and result['online_audit']==policy['post'],'wrong treatment')
    # Separate initial exposure from later revision requests even when T numbers recur.
    refs=set()
    for path in folder.glob('wire0/*design*/request.json'):
        for msg in core.read(path)['messages']:
            if msg['role']!='user':continue
            try: data=json.loads(msg['content'])
            except (ValueError,TypeError):continue
            if isinstance(data,dict):
                refs.update(r['ref'] for r in data.get('tool_results',[]) if r.get('ref') and a.visible(r.get('result')))
    facts=channels(rec['executions'],refs)
    needed=job['group']!='qwen_source'
    ok=facts['source_requested'] and (facts['kg_requested'] if needed else not facts['kg_requested'])
    return dict(id=job['id'],condition=job['condition'],folder=folder.name,**facts,
                retrieval_executed=ok,delivered=rec['complete'],precomputed=rec['precomputed'],
                revisions=rec['revisions'],accepted=sum(r['accepted'] for r in result['revisions']),
                calls_by_tool=dict(Counter(rec['model_executed'])),answer_sha256=result.get('answer_sha256'),
                grades={h:result['final']['score'][h] for h in ('H1','H2','H3','H4','OVERALL_PASS')})

class SerialBook(RerunBook):
    """Check the wire after RequiredFirstEvidence has rewritten tool_choice."""
    def request(self,slot,rev,request):
        data=json.loads(request.content)
        msgs=data['messages']
        if data.get('tools'):
            first='取证决策' in msgs[0]['content'] and not any(m['role']=='tool' for m in msgs)
            require(data['tool_choice']==('required' if first else 'auto'),'wire tool choice')
            if first and rev==0:
                self.first+=1
        try:
            return super().request(slot,rev,request)
        except Exception as exc:
            self.halt(slot['id'],slot['group'],type(exc).__name__)
            raise

def execute(dest,auth,keys,graph,transport,fixture=None):
    sim=fixture is not None
    if sim:
        require(type(transport) is httpx.MockTransport and auth['approved'] is False,'mock only')
    else:
        require(LIVE and dest==OUT and type(transport) is httpx.HTTPTransport,'live entry')
        validate(auth,core.read(PENDING))
    (dest/'calls').mkdir(exist_ok=False)
    save(dest/'authorization.json',auth)
    b=SerialBook(dest,auth,keys,transport)
    bank=v.load_tasks()
    tools=a.m.make_tools(public_sources_only=True,graph=graph)
    rows=[]
    slots=b.a['slots']
    for i,j in enumerate(slots):
        b.first=0
        if sim:fixture.begin(j)
        try:
            rec=a.slot(b,j,bank[j['id']],graph,tools,sim)
            require(b.first==1 and not b.stop,'initial evidence')
            folder=dest/(j['id']+'-'+j['group'])
            row=inspect_slot(folder,j,rec,b.a['policies'][j['group']])
            rows.append(row)
            save(folder/'control.json',row)
            if not row['retrieval_executed']:
                b.halt(j['id'],j['group'],'missing retrieval execution')
            if not rec['complete']:
                b.halt(j['id'],j['group'],'incomplete delivery')
        except Exception as exc:
            b.halt(j['id'],j['group'],type(exc).__name__)
            if sim and not fixture.fault:raise
        if b.stop:break
        if not sim or (i+1)%12==0:print('mock' if sim else 'live',i+1,'/',len(slots),flush=True)
    summary=dict(mode='MOCK' if sim else 'LIVE',status='STOPPED' if b.stop else 'COMPLETED',
                 stop=b.stop,untouched=slots[i+1:],rows=rows,calls=dict(b.calls),tokens=dict(b.tokens),
                 charges={k:str(v) for k,v in b.spent.items()} if not sim else {},
                 unresolved_reservations={k:str(v) for k,v in b.reserved.items() if v},release_files=frozen())
    save(dest/'summary.json',summary)
    if not sim:
        save(dest/'sha256_manifest.json',{str(f.relative_to(dest)):sha(f) for f in dest.rglob('*') if f.is_file()})
    return summary

def simulate(auth,dest,fault=None):
    from fixtures_offline import Provider, ReplayGraph
    keys={k:'MOCK_ONLY_'+k for k in auth['scope']['models']}
    with patch('socket.socket.connect',side_effect=AssertionError('network blocked')) as connect, \
         patch.object(a.st,'_credentials',return_value=keys):
        handler=Provider(fault)
        with httpx.MockTransport(handler) as tr:
            report=execute(dest,dict(auth,approval_reference='MOCK_ONLY'),keys,ReplayGraph(),tr,handler)
        connect.assert_not_called()
        return report

def live():
    require(LIVE and not OUT.exists(),'duplicate')
    auth=core.read(APPROVED)
    validate(auth,core.read(PENDING))
    require(all(k and k.strip()==k for k in live_keys.values()),'credentials')
    from research.edrp.design_agent.neo4j_evidence import Neo4jEvidence
    graph=a.old.ExtensionGraphWatch(Neo4jEvidence())
    gate=a.old.graph_gate(graph)
    OUT.mkdir(exist_ok=False)
    save(OUT/'graph_gate.json',gate)
    with patch.dict(os.environ,{'DASHSCOPE_API_KEY':live_keys['qwen'],'DEEPSEEK_API_KEY':live_keys['deepseek']}), \
         httpx.HTTPTransport(trust_env=False,retries=0) as tr:
        report=execute(OUT,auth,live_keys,graph,tr)
    print(report['status'],len(report['rows']),report['calls'],report['charges'])
    return report['status']=='COMPLETED'

def prepare():
    from fixtures_offline import verify_mock
    require(not OUT.exists() and not APPROVED.exists(),'existing batch')
    plan=draft()
    if PENDING.exists():require(core.read(PENDING)==plan,'existing draft drift')
    with TemporaryDirectory(dir=BASE) as tmp:
        dest=Path(tmp)
        report=simulate(plan,dest)
        summary=verify_mock(report,dest,plan)
    require(plan==draft(),'changed during validation')
    if not PENDING.exists():save(PENDING,plan)
    target=BASE/'offline_smoke_report.json'
    if not target.exists():save(target,summary)
    require(core.read(target)==summary,'mock drift')
    print('PASS',plan['scope_sha256'],plan['scope']['currency_caps'])

if __name__=='__main__':
    logging.disable(logging.CRITICAL)
    try:
        if sys.argv[1:]==['prepare']:prepare()
        elif LIVE:
            if not live():sys.exit(1)
        else:sys.exit('Use prepare or separately approved run')
    except Exception as exc:
        if not LIVE:raise
        sys.exit('Stopped: '+type(exc).__name__)
