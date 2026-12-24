"""Batch 1 only. A separate exact-scope authorization and an unused directory are mandatory."""
import sys,os
LIVE=__name__=='__main__' and sys.argv[1:]==['run']
if LIVE:
    window_keys={p:os.getenv(k) for p,k in [('qwen','DASHSCOPE_API_KEY'),('deepseek','DEEPSEEK_API_KEY')]}
from offline import HERE,ROOT,sha,frozen
import json,logging,threading,hashlib
from decimal import Decimal as D
from collections import Counter
from concurrent.futures import ThreadPoolExecutor,as_completed
from tempfile import TemporaryDirectory
from pathlib import Path
import httpx
import run_benchmark_v3 as v
from run_benchmark_v3 import core,digest
from stage3 import save,require,now,charge,Guard
from reviewed_v3 import H,evaluate,closed_loop
from orchestrator_v3 import metrics
from experiments.tim_engineering_benchmark_v2.extension import run_experiment as old
from research.edrp.design_agent import session_transport as st
from research.edrp.design_agent.natural_session import NaturalSession,context_hash
from research.edrp.design_agent.tools import make_tools
from langchain_core.messages import HumanMessage,SystemMessage

LOCK='050dc182ed198395bc401fe2c058cd1f0a4609984dedfe3b69f0f93e33738beb'
DIR=HERE/'stage4_main'
OUT=DIR/'run'
APP=DIR/'authorization.approved.json'
PEND=DIR/'authorization.pending.json'
GPT='gpt41_direct'
AG='enhanced_agent'
LIMIT={'CNY':'35.00','USD':'2.40'}

def scope():
    frozen()
    manifest=HERE/'stage3_review/sha256_manifest.json'
    require(sha(manifest)==LOCK,'review lock')
    for item in core.read(manifest):
        require(sha(HERE/item['file'])==item['sha256'],'review drift')
    p=core.read(HERE/'stage3_review/offline_preflight.json')
    a=p['main']
    groups={g:p['policies'][g] for g in v.MAIN}
    models=dict(core.MODEL_IDS,highway=groups[GPT]['model'])
    for g,policy in groups.items():
        require(policy==dict(v.policy(g),model=models['highway' if g==GPT else 'qwen']),'policy')
    bank=v.load_tasks()
    jobs=[dict(id=r['task'],group=r['group'],question_sha256=core.digest(bank[r['task']]['question'].encode())) for r in p['matrix'] if r['group'] in v.MAIN]
    require([(s['id'],s['group']) for s in jobs]==[(t,g) for t in bank for g in v.MAIN] and len(jobs)==120,'matrix')
    require(a['requests']==720 and a['revisions']==24 and len(bank)==24,'cap')
    sources=[Path(__file__).resolve(),HERE/'stage3.py',HERE/'offline.py',Path(core.__file__),Path(old.__file__)]
    return dict(experiment='TIM_V3_MAIN_24x5',locked_manifest=LOCK,slots=jobs,matrix_sha256=digest(jobs),
        hashes={str(f.relative_to(ROOT)):sha(f) for f in sources},policies=groups,
        budget=a['by_provider'],currency_caps=LIMIT,max_requests=720,temperature=0,
        endpoints=p['routes'],models=models,automatic_retries=0,max_revisions=1,
        max_input_tokens=65536,role_max_output_tokens=core.OUTPUT,dir=str(OUT),
        transfer={'qwen':'Assigned task, instructions, allowed retrieval, calculations, revision feedback and prior candidate as applicable',
          'deepseek':'Internal review only: question, candidate, evidence, calculation records and review instructions',
          'highway':'Task and common direct-answer instructions only'},
        excluded=['reference solutions','ablation','external judge panel','development tasks'],
        cost_basis='Local reference token rates only. No exchange or billing lookup.')

class Book:
    def __init__(self,dest,auth,keys,transport):
        self.dest,self.auth,self.keys,self.transport=dest,auth,keys,transport
        self.a=auth['scope']
        self.lock=threading.Lock()
        self.calls=Counter()
        self.spent=Counter()
        self.reserved=Counter()
        self.tokens=Counter()
        self.stop=None
        self.history=[]
        self.snapshot=None

    def halt(self,tid,g,err):
        with self.lock:
            if not self.stop:self.stop=dict(task=tid,group=g,reason=err)

    def safe(self,body):
        require(not any(key.encode() in body for key in self.keys.values()),'credential in body')

    def request(self,slot,rev,request):
        a=self.a
        tid,g=slot['id'],slot['group']
        wire=json.loads(request.content)
        provider=next((k for k,url in a['endpoints'].items() if str(request.url)==url),None)
        require(provider and request.method=='POST' and wire['model']==a['models'][provider] and wire['temperature']==0,'route')
        require((provider=='highway')==(g==GPT) and (provider!='deepseek' or a['policies'][g]['review']),'provider group')
        require(rev==0 or (g==AG and rev==1),'revision')
        require({t['function']['name'] for t in wire.get('tools',[])}<=set(a['policies'][g]['tools']),'permissions')
        n=wire['max_tokens']
        require(len(request.content)<=65536 and n in ([6400] if provider=='highway' else [6000] if provider=='deepseek' else [1600,2500,6400]),'wire')
        self.safe(request.content)
        cap=a['budget'][provider]
        curr=cap['currency']
        reserve=charge(cap,65536,n)
        with self.lock:
            require(not self.stop,'stopped')
            require(self.calls[provider]<cap['requests'] and len(self.history)<a['max_requests'],'requests')
            if self.spent[curr]+self.reserved[curr]+reserve>D(a['currency_caps'][curr]):
                self.stop=dict(task=tid,group=g,reason='budget '+curr)
                raise PermissionError('budget')
            seq=len(self.history)+1
            path=self.dest/'calls'/f'{seq:03d}'
            path.mkdir(parents=True,exist_ok=False)
            meta=dict(sequence=seq,task=tid,group=g,provider=provider,revision=rev,started=now(),status='PENDING',
                model=wire['model'],currency=curr,reservation=str(reserve),request_sha256=core.digest(request.content))
            core.save(path/'request.json',request.content)
            save(path/'sent.json',meta)
            self.calls[provider]+=1
            self.reserved[curr]+=reserve
            self.history.append(meta)
        try:
            res=self.transport.handle_request(request)
            meta['http']=res.status_code
            body=res.read()
            self.safe(body)
            core.save(path/'response.bin',body)
            meta['response_sha256']=core.digest(body)
            require(res.status_code==200,'http')
            out=json.loads(body)
            x=out['usage']['prompt_tokens']
            y=out['usage']['completion_tokens']
            require(type(x)==type(y)==int and 0<=x<=65536 and 0<=y<=n,'tokens')
            cost=charge(cap,x,y)
            with self.lock:
                self.reserved[curr]-=reserve
                self.spent[curr]+=cost
                self.tokens[provider+'_input']+=x
                self.tokens[provider+'_output']+=y
                meta.update(input_tokens=x,output_tokens=y,cost=str(cost),cumulative=str(self.spent[curr]),
                            request_id=out.get('id'),returned_model=out.get('model'))
                if provider=='highway':
                    require(out['model'] in (wire['model'],v.GPT_MODEL) and self.snapshot in (None,out['model']),'alias')
                    self.snapshot=out['model']
                else:require(out['model']==wire['model'],'model')
                require(self.spent[curr]<=D(a['currency_caps'][curr]),'cost')
            meta.update(status='OK',finish_reason=out['choices'][0]['finish_reason'])
            return httpx.Response(200,content=body,headers={'content-type':'application/json'})
        except Exception as e:
            problem=str(e) if str(e) in ('tokens','alias','model','cost','http') else type(e).__name__
            self.halt(tid,g,problem)
            meta.update(status='STOPPED',reason=problem)
            raise
        finally:
            meta['completed']=now()
            save(path/'receipt.json',meta)

class Channel(httpx.BaseTransport):
    def __init__(self,book,slot):
        self.book,self.slot,self.rev=book,slot,0
    def handle_request(self,request):
        return self.book.request(self.slot,self.rev,request)

def answer(book,slot,c,graph,registry,simulated):
    tid,g=slot['id'],slot['group']
    folder=book.dest/(tid+'-'+g)
    folder.mkdir()
    pol=book.a['policies'][g]
    query=c['question']
    require(core.digest(query.encode())==slot['question_sha256'],'question')
    tools=core.select_tools(v.GROUPS[g],registry)
    tr=Channel(book,slot)
    usage=old.Usage(dict(budget={k:book.a['budget'][k] for k in core.ENDPOINTS},models=core.MODEL_IDS))
    svc=NaturalSession(folder/'session.sqlite',tools=tools) if pol['review'] else None
    history=[]
    failures=[]
    def turn(message,ctx):
        rev=tr.rev=len(history)
        require(not book.stop and (not message or g==AG and rev==1),'stop or revision')
        if g==GPT:
            wire=dict(model=pol['model'],temperature=0,max_tokens=6400,
                      messages=[dict(role='system',content=core.COMMON),dict(role='user',content=query)])
            with httpx.Client(transport=tr,trust_env=False,timeout=120,follow_redirects=False) as client:
                response=client.post(book.a['endpoints']['highway'],content=st._encode(wire),
                    headers={'Content-Type':'application/json','Authorization':'Bearer '+book.keys['highway']})
            msg,_=st._decode_response(response.content,book.snapshot,{})
            require(msg.response_metadata.get('finish_reason')!='content_filter','blocked')
            return msg.content,bool(msg.content and not msg.tool_calls and not msg.invalid_tool_calls and msg.response_metadata.get('finish_reason')=='stop')
        context=None
        if rev:
            last=history[-1]
            svc.commit(last['session'],last['candidate'])
            context=context_hash(svc.show(last['session']))
            core.save(folder/'feedback.txt',message.encode())
        def send(invoke):
            mode='V3_MAIN_MOCK' if simulated else 'V3_MAIN_AUTHORIZED'
            if not svc:
                m=invoke('design',[SystemMessage(content=core.COMMON),HumanMessage(content=query)],())
                return dict(raw_answer=m.content,candidate_complete=bool(m.content and not m.tool_calls and not m.invalid_tool_calls and m.response_metadata.get('finish_reason')=='stop'))
            if rev:return svc.feedback_text(last['session'],message,invoke=invoke,expected_context=context,mode=mode)
            return svc.start_text(query,invoke=invoke,journal=folder/'journal.jsonl',mode=mode)
        result=old.dispatch_turn('Full R1' if rev else v.GROUPS[g],message or query,folder/f'wire{rev}',tools,graph,
            book.auth,usage,failures,send,transport=tr,context=context,
            design_attachment='【预计算】'+json.dumps(ctx,ensure_ascii=False) if ctx else None)
        save(folder/f'candidate{rev}.json',result)
        require(not failures,'turn')
        history.append(result)
        return result.get('raw_answer') or '',bool(result.get('candidate_complete'))
    result=closed_loop(c,turn,pre=pol['pre'],post=pol['post'],calc=pol['calc'],rounds=1)
    result.update(task=tid,group=g)
    if result['final']['delivered']:
        core.save(folder/'answer.txt',result['final']['answer'].encode())
        result['answer_sha256']=sha(folder/'answer.txt')
    save(folder/'result.json',result)
    return result

def execute(book,graph,gate,limit=None):
    simulated=type(book.transport) is httpx.MockTransport
    if not simulated:
        require(LIVE and book.dest==OUT and gate and limit is None and book.auth==core.read(APP),'run protection')
        require(book.auth['approved'] is True and book.auth['authorized_request_count_now']==720 and
                book.auth['scope_sha256']==digest(book.a) and book.a==scope() and book.auth['automatic_retries']==0,'scope')
    else:require(book.dest!=OUT,'mock only')
    book.dest.mkdir(exist_ok=False)
    save(book.dest/'authorization.json',book.auth)
    save(book.dest/'graph_gate.json',gate or {'mode':'SIMULATED'})
    registry=make_tools(public_sources_only=True,graph=graph)
    bank=v.load_tasks()
    results=[]
    def worker(slot):
        try:
            if book.stop:return
            return answer(book,slot,bank[slot['id']],graph,registry,simulated)
        except Exception as err:
            book.halt(slot['id'],slot['group'],type(err).__name__)
            if simulated and not book.history and not isinstance(err,PermissionError):raise
    jobs=book.a['slots'][:limit]
    with ThreadPoolExecutor(max_workers=3) as pool:
        active={pool.submit(worker,s) for s in list(jobs[:3])}
        pending=iter(jobs[3:])
        while active:
            f=next(as_completed(active))
            active.remove(f)
            row=f.result()
            if row:
                results.append(row)
                print(len(results),row['task'],row['group'],row['final']['delivered'],len(book.history),flush=True)
            if not book.stop:
                s=next(pending,None)
                if s:active.add(pool.submit(worker,s))
    groups={}
    for g in v.MAIN:
        rows=[x for x in results if x['group']==g]
        scores=[x['final']['score'] for x in rows if x['final']['delivered']]
        groups[g]=dict(completed=len(rows),delivered=len(scores),all_pass=sum(d['OVERALL_PASS'] for d in scores),
           states={h:dict(Counter(x[h] for x in scores)) for h in H},accepted=sum(t['accepted'] for x in rows for t in x['revisions']),metrics=metrics(rows))
    report=dict(status='STOPPED' if book.stop else 'COMPLETED',stop=book.stop,requests=len(book.history),
        by_provider=book.calls,cost={k:str(v) for k,v in book.spent.items()},unresolved={k:str(x) for k,x in book.reserved.items() if x},
        tokens=book.tokens,groups=groups,receipts=book.history,finished=now(),release=frozen(),simulated=simulated)
    save(book.dest/'summary.json',report)
    save(book.dest/'sha256_manifest.json',{str(p.relative_to(book.dest)):sha(p) for p in sorted(book.dest.rglob('*')) if p.is_file()})
    print(report['status'],book.calls,report['cost'],book.stop,flush=True)
    return report

def check():
    from unittest.mock import patch
    from test_v3_offline import MockReplies
    a=scope()
    auth=dict(scope=a,scope_sha256=digest(a),approval_reference='OFFLINE_ONLY',approved=False,authorized_request_count_now=0,automatic_retries=0)
    keys={k:'NO_REAL_CREDENTIAL_'+k for k in a['models']}
    with TemporaryDirectory(dir=HERE) as tmp,patch.object(st,'_credentials',return_value=keys),patch('socket.socket.connect',side_effect=AssertionError):
        for mode in ('503','budget','repair'):
            fake=MockReplies('clean')
            def handler(req):
                if mode=='503':return httpx.Response(503,content=b'{}')
                meta=next(x for x in reversed(b.history) if x['request_sha256']==core.digest(req.content))
                fake.mode='clean'
                response=fake(meta['task'],meta['group'],meta['revision'],req)
                pack=response.json()
                if meta['group']==AG and meta['revision']==0:
                    import re
                    msg=pack['choices'][0]['message']
                    msg['content']=re.sub('ηr=[0-9.]+','ηr=500',msg['content'])
                return httpx.Response(200,json=pack)
            b=Book(Path(tmp)/mode,auth,keys,httpx.MockTransport(handler))
            if mode=='budget':b.spent['CNY']=D('35')
            rep=execute(b,v.LocalGraph(),{},limit=1 if mode!='repair' else 10)
            if mode=='budget':require(rep['requests']==0 and rep['stop']['reason']=='budget CNY','budget test')
            if mode=='503':require(rep['requests']==1 and rep['stop'],'stop test')
            if mode=='repair':
                require(rep['status']=='COMPLETED' and all(x['delivered']==2 for x in rep['groups'].values()),'delivery')
                require(rep['groups'][AG]['accepted']==2 and rep['requests']==26,'repair')
            try:execute(b,v.LocalGraph(),{},limit=1)
            except FileExistsError:pass
            else:raise AssertionError('duplicate')
    DIR.mkdir(exist_ok=True)
    if PEND.exists():require(core.read(PEND)==auth,'plan drift')
    else:save(PEND,auth)
    print('MOCK_OK',auth['scope_sha256'])

def live_run():
    require(not OUT.exists(),'duplicate')
    auth=core.read(APP)
    a=auth['scope']
    require(auth['approved'] is True and auth['scope_sha256']==digest(a) and a==scope() and
            auth['authorized_request_count_now']==720 and auth['automatic_retries']==0,'authorization')
    from dotenv import dotenv_values
    from research.edrp.design_agent.neo4j_evidence import Neo4jEvidence
    env=dotenv_values(ROOT/'.env',interpolate=False)
    require(env.get('OPENAI_BASE_URL','').rstrip('/')+'/chat/completions'==a['endpoints']['highway'],'endpoint')
    keys=dict(window_keys,highway=env.get('OPENAI_API_KEY'))
    require(all(x and x.strip()==x for x in keys.values()),'credentials unavailable')
    graph=old.ExtensionGraphWatch(Neo4jEvidence())
    gate=old.graph_gate(graph)
    os.environ.update(DASHSCOPE_API_KEY=keys['qwen'],DEEPSEEK_API_KEY=keys['deepseek'])
    with httpx.HTTPTransport(trust_env=False,retries=0) as tr:
        report=execute(Book(OUT,auth,keys,tr),graph,gate)
        if report['stop']:sys.exit(2)

if __name__=='__main__':
    logging.disable(logging.CRITICAL)
    if LIVE:
        try:live_run()
        except Exception as ex:
            print('STOP',type(ex).__name__,str(ex) if str(ex) in ('duplicate','credentials unavailable','endpoint','authorization','scope') else 'blocked')
            sys.exit(1)
    elif sys.argv[1:]==['check']:check()
    else:raise SystemExit('check or run')
