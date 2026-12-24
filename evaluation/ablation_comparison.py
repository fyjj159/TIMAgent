"""Offline comparison. Never impute a missing answer or change the original adoption decisions."""
from offline import HERE,sha,frozen
from collections import Counter,defaultdict
from stage4_phase_sensitivity import put,relax,csv_bytes,audit,M,OUT
from run_benchmark_v3 import SUBSET,MAIN,ABL,load_tasks,core
from reviewed_v3 import H
import json,csv
read=core.read
base='enhanced_agent'
groups=(base,*ABL)
retrieval={'search_kg','get_embodiment','search_publications','search_source_passages'}

def exposure(dirs):
    counts=defaultdict(Counter)
    for d in dirs:
        hashes=read(d/'sha256_manifest.json')
        s=read(d/'summary.json')
        assert not s['simulated']
        for call in s['receipts']:
            if call['provider']!='qwen':continue
            folder=d/'calls'/f"{call['sequence']:03d}"
            p=folder/'request.json'
            assert sha(p)==call['request_sha256']==hashes[str(p.relative_to(d))]
            req=read(p)
            tc=counts[call['task'],call['group']]
            tc['qwen_calls']+=1
            names={x['function']['name'] for x in req.get('tools',[])}
            if names:
                tc['KG_offered']+=int(bool(names & {'search_kg','get_embodiment'}))
                tc['source_offered']+=int(bool(names & {'search_publications','search_source_passages'}))
                for msg in req['messages']:
                    if msg['role']=='tool':tc['tool_messages']+=1
                    if msg['role']=='user':
                        try:ctx=json.loads(msg['content'])
                        except (ValueError,TypeError):continue
                        if isinstance(ctx,dict) and ctx.get('evidence_memo'):tc['memo']+=1
            if call['status']!='OK':
                tc['incomplete_qwen_calls']+=1
                continue
            p=folder/'response.bin'
            assert sha(p)==call['response_sha256']==hashes[str(p.relative_to(d))]
            for choice in read(p)['choices']:
                for event in choice['message'].get('tool_calls') or []:
                    name=event['function']['name']
                    tc['requested_'+name]+=1
                    if name in retrieval: tc['retrieval_requests']+=1
        for p in d.glob('*/candidate?.json'):
            assert sha(p)==hashes[str(p.relative_to(d))]
            if d==OUT/'run' and p.parent.name.startswith('UP-07-'):continue
            group=p.parent.name.split('-',2)[2]
            t=p.parent.name.split('-'+group)[0]
            tc=counts[t,group]
            tc['candidates']+=1
            for event in read(p).get('tool_receipts',[]):
                tc['receipt_'+event['name']+'_'+str(event.get('status'))]+=1
                if event['name'] in retrieval:tc['retrieval_receipts']+=1
    return counts

def compare():
    assert __debug__ and frozen()==66
    orig=audit()
    bank=load_tasks()
    ver=read(OUT/'verified_summary.json')
    assert ver['manifest_sha256']==sha(OUT/'run/sha256_manifest.json')
    usage=exposure([M/'run',M/'remaining',OUT/'run',OUT/'remaining'])
    records={}
    for p in [OUT/'phase_sensitivity.csv',OUT/'verified_results.csv']:
        for x in csv.DictReader(p.read_text(encoding='utf-8-sig').splitlines()):
            t,g=x['task'],x['group']
            assert (t,g) not in records
            r=records[t,g]=dict(task=t,group=g,state=x['state'],answer_sha256='',**{h:None for h in H},
                       initial_pass=None,locked_pass=None,label_rows=None,sensitivity_H1=None,sensitivity_pass=None,
                       precomputed=None,revision=None,formula_receipt=None,adopted=None)
            if x['state']!='DELIVERED':continue
            path=M/x['file'] if g in MAIN else OUT/('remaining' if t=='UP-07' else 'run')/(t+'-'+g)/'answer.txt'
            assert sha(path)==(x.get('sha256') or x.get('answer_sha256'))
            rec=read(path.with_name('result.json'))
            assert (t,g)==(rec['task'],rec['group'])
            rev=rec['revisions']
            sc=rec['final']['score']
            r.update(answer_sha256=sha(path),**{h:sc[h] for h in H},initial_pass=rec['initial']['score']['OVERALL_PASS'],
                     locked_pass=sc['OVERALL_PASS'],**relax(bank[t],sc),precomputed=bool(rec['prepass']),
                     revision=len(rev),formula_receipt=sum(bool(y.get('receipt')) for y in rev),
                     adopted=sum(y['accepted'] for y in rev))
    assert len(records)==168 and set(usage)<=set(records)
    exposure_keys=sorted({'retrieval_requests','retrieval_receipts','source_offered','KG_offered','memo'}|
                         {k for z in usage.values() for k in z})
    log=[dict(task=t,group=g,**{k:usage[t,g][k] for k in exposure_keys}) for t,g in records]
    put(OUT/'tool_exposure.csv',csv_bytes(log))
    common=[t for t in SUBSET if all(records[t,g]['state']=='DELIVERED' for g in groups)]
    put(OUT/'comparison.csv',csv_bytes([dict(**records[t,g],common=t in common) for t in SUBSET for g in groups]))
    def summarize(tasks):
        output={}
        for g in groups:
            rows=[records[t,g] for t in tasks if records[t,g]['state']=='DELIVERED']
            output[g]=dict(planned=len(tasks),delivered=len(rows),
                **{h:sum(r[h]=='PASS' for r in rows) for h in H},
                **{k:sum(r[k] for r in rows) for k in ['initial_pass','locked_pass','sensitivity_pass','precomputed','revision','adopted','formula_receipt']},
                sensitivity_H1=sum(r['sensitivity_H1']=='PASS' for r in rows))
        return output
    def paired(g,k):
        tasks=[t for t in SUBSET if all(records[t,a]['state']=='DELIVERED' for a in (base,g))]
        def passed(t,a):
            s=records[t,a][k]
            return s=='PASS' if k in H else s
        return dict(n=len(tasks),both=sum(passed(t,base) and passed(t,g) for t in tasks),
                    enhanced_only=[t for t in tasks if passed(t,base) and not passed(t,g)],
                    ablated_only=[t for t in tasks if not passed(t,base) and passed(t,g)],
                    neither=sum(not passed(t,base) and not passed(t,g) for t in tasks))
    counts={g:dict(sum((usage[t,g] for t in bank),Counter())) for g in (*MAIN,*ABL)}
    report=dict(status=ver['status'],rules_sha256=orig['rules_sha256'],subset=list(SUBSET),common=common,
        planned=summarize(SUBSET),matched=summarize(common),
        pairwise={g:{k:paired(g,k) for k in (*H,'locked_pass','sensitivity_pass')} for g in ABL},
        all_batch_exposure=counts,
        note='Cross-batch comparisons. Precomputation and recipe feedback are programmatic. Tool requests count explicit Qwen tool calls only. Missing answers excluded from matched comparisons. Sensitivity removes a single-phase label check on final texts only.')
    put(OUT/'comparison.json',core.encode(report))
    names=['resume_ablation.py','stage4_ablation/remaining/sha256_manifest.json','stage4_ablation/remaining/summary.json','stage4_ablation.py','stage4_phase_sensitivity.py','verify_ablation.py','ablation_comparison.py',
        'stage4_main/main_sha256.json','reviewed_v3.py','benchmark_24_tasks.json']
    names+=['stage4_ablation/'+f for f in ('phase_sensitivity.csv','phase_sensitivity.json','authorization.approved.json','authorization.pending.json','run/sha256_manifest.json','run/summary.json','verified_summary.json','verified_results.csv','tool_exposure.csv','comparison.csv','comparison.json')]
    put(OUT/'ablation_sha256.json',core.encode([dict(path=f,bytes=(HERE/f).stat().st_size,sha256=sha(HERE/f)) for f in names]))
    print('common',common)
    for g in groups:print(g,report['matched'][g])
    return report

if __name__=='__main__':compare()

