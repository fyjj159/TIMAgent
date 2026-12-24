"""Stage 5 batch-specific offline H1/H2 numerical adjudication. Only stdlib.
No production evaluator, transport, live graph, generated reference or network is used to score.
Original full-text labels stay intact. Unsupported forms stop for review.
"""
from pathlib import Path
from decimal import Decimal as D, getcontext
import math, csv, json, re, io, hashlib
from collections import Counter
getcontext().prec=42
OUT=Path(__file__).resolve().parent
BASE=OUT.parent
ROOT=BASE.parent
def load(file):return json.loads((ROOT/file).read_bytes(),parse_float=D)
def questions():return {x['task_id']:x['question'] for x in load('benchmark_24_tasks.json')}
def check(ok,why):
    if not ok: raise ValueError(why)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def number(t):
    check(re.fullmatch(r'[+-]?\d+(?:\.\d+)?',t),'non-numeric '+t)
    return D(t)
def task(text):
    top,model=text.splitlines()[:2]
    qty,unit=re.search(r'无损耗设计 ([\d.]+) (g|cm³)',top).groups()
    ratio=re.search(r'分筒总质量比 (\d+):1',top)
    rho={};part={}
    for ident in top.split('密度 g/cm³ 为 ')[1].split('。')[0].split('、'):
        name,phase,val=re.fullmatch(r'(.+)\((mix|A|B)\) ([\d.]+)',ident).groups()
        rho[name]=D(val);part[name]=phase
    x,y,l,u,z,base,low,high,mode=re.search(
        r'填料 (\S+) 和 (\S+) 合计占整批 (\d+)–(\d+) vol%，(\S+) 占(整批|A筒) (\d+)–(\d+) (vol|wt)%',top).groups()
    check((base=='A筒')==bool(ratio) and z in (x,y),'component denominator')
    pm,intrinsic,lim=re.search(r'φ_m=([\d.]+)，\[η\]=([\d.]+)，ηr=\(1−φ/φ_m\)\^\(−\[η\]φ_m\)，要求 φ<φ_m 且 ηr≤([\d.]+)',model).groups()
    return dict(total=D(qty),basis=unit,ratio=int(ratio[1]) if ratio else None,part=part,rho=rho,fillers=[x,y],
                window=[D(l),D(u)],component=[z,mode,[D(low),D(high)]],pm=D(pm),eta=D(intrinsic),limit=D(lim))

def near(x,y,tol):return abs(x-y)<=tol+D('1e-10')
def batch(x,y):return near(x,y,max(D('.1'),abs(y)*D('.005')))
def inside(x,win):return win[0]-D('1e-10')<=x<=win[1]+D('1e-10')
def eta(c,phi):
    if not 0<=phi<c['pm']:return None
    # Independent log form of Krieger-Dougherty, cross-checked with a real power.
    z=(-(c['eta']*c['pm'])*(1-phi/c['pm']).ln()).exp()
    check(math.isclose(float(z), math.pow(1-float(phi)/float(c['pm']),-float(c['eta']*c['pm'])),rel_tol=1e-10),'K-D cross-check')
    return z
def fmt(x):return '' if x is None else format(x,'.9f') if isinstance(x,D) else str(x)
def clean(t):return re.sub(r'[\s*' + chr(96) + r']','',t)
def table(c,lines,j,reported,reported_eta,replace=None):
    rows={};fail=[];flow=[];details=[]
    def test(ok,what):
        if not ok and what not in fail:fail.append(what)
    def rheo(ok,what):
        if not ok:flow.append(what)
    check(lines[j].strip('|').split('|')==['组分名称','所属相/筒','质量(g)','密度(g/cm³)','质量分数(wt%)','体积分数(vol%)'],'table layout')
    check(re.fullmatch(r'[-:|]+',lines[j+1]),'table divider')
    end=j+len(c['rho'])+2
    for k in range(j+2,end):
        raw,phase,m,d,w,v=lines[k].strip('|').split('|')
        x=raw.removesuffix('(mix)')
        check(x in c['rho'] and x not in rows,'material name '+x)
        role='填料' if x in c['fillers'] else '基体'
        if c['ratio']:
            test(phase.removesuffix('筒')==c['part'][x] and raw==x,'phase')
        else:
            test(phase in {'单相','mix',x,x+'(mix)',role,role+'相',role+'筒',role+'/'+x},'phase')
        m,d,w,v=map(number,(m,d,w,v))
        check(m>0,'non-positive mass')
        test(d==c['rho'][x],'density')
        rows[x]=dict(line=k+1,material=x,phase=phase,g=m,rho_reported=d,rho=c['rho'][x],
                     cm3=m/c['rho'][x],wt_given=w,vol_given=v)
    check(set(rows)==set(c['rho']),'material set')
    if replace:
        check(set(replace)==set(rows),'incomplete replacement')
        for x,r in rows.items():
            n,m=replace[x]
            check(m>0,'replacement mass')
            test(batch(m,r['g']),'text_table_mass_conflict')
            r.update(line=n,g=m,cm3=m/c['rho'][x])
    label,_,ms,_,ws,vs=lines[end].strip('|').split('|')
    check(label=='合计','total row')
    ms,ws,vs=map(number,(ms,ws,vs))
    def total(k,keys=None):return sum(rows[x][k] for x in (keys if keys is not None else rows))
    M,V=total('g'),total('cm3')
    test(batch(M if c['basis']=='g' else V,c['total']),'batch')
    test(batch(ms,M),'total_g')
    if c['ratio']:
        for key,factor in [('A',c['ratio']),('B',1)]:
            test(batch(total('g',[x for x in rows if c['part'][x]==key]),c['total']*factor/(1+c['ratio'])),'ratio_'+key)
    for col,unit,footer in [('wt','g',ws),('vol','cm3',vs)]:
        for x,r in rows.items():
            r[col+'_calc']=100*r[unit]/total(unit)
            r[col+'_err_pp']=r[col+'_given']-r[col+'_calc']
            test(near(r[col+'_err_pp'],0,D('.2')),col+'_row')
        test(near(total(col+'_given'),100,D('.2')),col+'_sum')
        test(near(footer,100,D('.2')),col+'_footer')
    phi=total('cm3',c['fillers'])/V
    test(inside(100*phi,c['window']),'window')
    x,mode,bounds=c['component']
    unit='g' if mode=='wt' else 'cm3'
    denominator=total(unit,[i for i in rows if c['part'][i]==c['part'][x]])
    comp=100*rows[x][unit]/denominator
    test(inside(comp,bounds),'component')
    actual=eta(c,phi)
    rheo(actual is not None,'domain')
    if actual is not None:
        rheo(actual<=c['limit'],'limit')
        rheo(near(reported,phi*100,D('.2')),'phi')
        rheo(near(reported_eta,actual,max(D('.2'),actual*D('.02'))),'eta')
        rheo(1<=reported_eta<=c['limit'],'reported_limit')
    given_eta=eta(c,reported/100)
    return dict(line=j+1,end=end+1,mass_g=M,volume_cm3=V,phi_pct=100*phi,reported_phi_pct=reported,
                phi_error_pp=reported-100*phi,window_low=c['window'][0],window_high=c['window'][1],
                component=x,component_basis=c['part'][x]+' '+mode+'%',component_pct=comp,component_low=bounds[0],component_high=bounds[1],
                wt_sum=total('wt_given'),vol_sum=total('vol_given'),filler_vol_sum=total('vol_given',c['fillers']),
                eta_calc=actual,eta_given=reported_eta,eta_limit=c['limit'],phi_m=c['pm'],intrinsic=c['eta'],
                eta_at_reported_phi=given_eta,eta_consistent_given_phi=given_eta is not None and
                near(given_eta,reported_eta,max(D('.2'),given_eta*D('.02'))),
                fail1=fail,fail2=flow,ingredients=list(rows.values()))

def scan(c,text):
    lines=[clean(x) for x in text.splitlines()]
    positions=[i for i,x in enumerate(lines) if x.strip('|').startswith('组分名称|')]
    rheology=[(i,m) for i,x in enumerate(lines)
              if (m:=re.fullmatch(r'流变[：:]φ=([\d.]+)vol%[;；]η_?r=([\d.]+)',x))]
    check(positions and len(rheology)==1 and max(positions)<rheology[0][0],'ambiguous nominal basis')
    n,m=rheology[0]
    loc=positions[-1]
    cue=max((k for k in range(loc) if lines[k]),default=None)
    if len(positions)>1:
        check(cue is not None and cue>positions[-2] and re.search(
          '修正|更正|更新配方|最终|正式交付|再次调整|准确数据|对应配方(?:即为下表|如下)',lines[cue]),'unclear replacement')
    out=[]
    for j in positions:
        item=table(c,lines,j,number(m[1]),number(m[2]))
        item.update(flow_line=n+1,selected=(j==loc),cue_line=cue+1 if len(positions)>1 else None,
                    cue=lines[cue][-100:] if len(positions)>1 else '')
        out.append(item)
    return out

def nominal(c,text,versions):
    """Use an explicit replacement of all masses even if the percentage table is stale."""
    lines=[clean(x) for x in text.splitlines()]
    current=versions[-1]
    lo=current['end']; hi=current['flow_line']-1
    marks=[k for k in range(lo,hi) if re.fullmatch('最终修正配方数值[：:]',lines[k])]
    if not marks:return current,{}
    check(len(marks)==1,'ambiguous mass override')
    k=marks[0]
    changes={}
    for j in range(k+1,k+len(c['rho'])+1):
        m=re.fullmatch(r'-(.+)\(([AB]|mix)\)[:：]([\d.]+)g',lines[j])
        check(m and m[1] in c['rho'] and c['part'][m[1]]==m[2],'ambiguous correction')
        changes[m[1]]=(j+1,number(m[3]))
    x=table(c,lines,current['line']-1,current['reported_phi_pct'],current['eta_given'],changes)
    x.update(flow_line=hi+1,selected=True,cue_line=k+1,cue=lines[k])
    return x,changes

def csv_data(rows):
    buf=io.StringIO(newline='')
    w=csv.DictWriter(buf,fieldnames=list(rows[0]))
    w.writeheader()
    for r in rows:
        w.writerow({k:fmt(v) for k,v in r.items()})
    return buf.getvalue().encode('utf-8-sig')

def emit(name,data):
    path=OUT/name
    check(path.parent==OUT and not path.is_symlink() and path.suffix in {'.csv','.json'},'derived products only')
    if path.exists():
        if path.read_bytes()!=data:path.write_bytes(data)
    else:
        with path.open('xb') as file:file.write(data)

def digest(data):return hashlib.sha256(data).hexdigest()
def hashcheck():
    counts={}
    for folder in ('run','continuation_run','untouched_run'):
        d=BASE/folder
        listed=load(d/'sha256_manifest.json')
        check(all(sha(d/k)==v for k,v in listed.items()),folder)
        counts[folder]=len(listed)
    check(all(sha(BASE/k)==v['sha256'] for k,v in load(BASE/'combined_sha256.json').items()),'combined')
    prod=load(ROOT.parent/'tim_session_11_final_acceptance/release_manifest.json')['working_tree_files']
    check(len(prod)==66 and all(sha(ROOT.parents[1]/k)==v['sha256'] for k,v in prod.items()),'release')
    check(all(sha(ROOT.parents[1]/k)==v for k,v in load(BASE/'run/authorization.json')['scope']['hashes'].items()),'scope')
    return counts

def count(rows):
    return {k:sum(int(x[k]=='PASS')for x in rows) for k in
        ['old_H1','old_H2','old_overall','new_H1','new_H2','new_overall','limit_only','window_only','eta_given_phi_check']}

def grade(condition):return 'PASS' if condition else 'FAIL'
def atom(x):
    return {k:(';'.join(v) if k in ('fail1','fail2') else v) for k,v in x.items() if k!='ingredients'}

def readable(r):
    groups={'source_retrieval_active':'仅原文检索','retrieval_agent':'检索智能体',
            'wo_calc_unified':'去除计算模块','wo_post_audit_unified':'去除生成后核验'}
    tags={'vol_row':'组分体积分数与称量不符','window':'填料体积分数超出范围',
          'batch':'总质量或总体积偏离题设','component':'指定组分占比超出范围','total_g':'合计质量与逐行加和不符',
          'wt_row':'组分质量分数与称量不符','wt_sum':'质量分数加和偏离100%','wt_footer':'质量分数合计栏有误',
          'vol_sum':'体积分数加和偏离100%','vol_footer':'体积分数合计栏有误','text_table_mass_conflict':'正文改量后未同步表格',
          'phi':'流变行填料体积分数与称量不符','eta':'相对黏度与按称量复算值不符','limit':'复算相对黏度超上限',
          'domain':'填料体积分数达到或超过最大堆积体积分数','phase':'组分筒别有误','density':'密度不符',
          'ratio_A':'A筒质量错误','ratio_B':'B筒质量错误','reported_limit':'所报相对黏度越界'}
    reason=lambda key:'、'.join(tags[t] for t in r[key].split(';') if t)
    status=lambda key:{'PASS':'通过','FAIL':'未通过','UNKNOWN':'未决'}[r[key]]
    return {'题号':r['task'],'条件':groups[r['condition']],'原H1':status('old_H1'),'最终配方H1':status('new_H1'),
        '配方问题':reason('fail1'),'原H2':status('old_H2'),'最终配方H2':status('new_H2'),'流变问题':reason('fail2'),
        '原H3':status('H3'),'原H4':status('H4'),'原整题':status('old_overall'),'复评整题':status('new_overall'),
        '所报填料体积分数(%)':r['reported_phi_pct'],'复算填料体积分数(%)':r['phi_pct'],'下限(%)':r['window_low'],'上限(%)':r['window_high'],
        '所报相对黏度':r['eta_given'],'按称量复算相对黏度':r['eta_calc'],'按所报体积分数复算相对黏度':r['eta_at_reported_phi'],
        '相对黏度上限':r['eta_limit'],'配方表数':r['table_count'],'原表起始行':r['old_line'],'最终表起始行':r['line'],
        '另有正文更正质量':'是' if r['explicit_mass_override'] else '否','流变行':r['flow_line'],'答卷相对路径':r['answer']}

def main():
    files=hashcheck()
    public=load('public_parameters.json')
    tasks=questions()
    criteria={}
    for tid,text in tasks.items():
        c=task(text)
        check(all((v or 0)==(public[tid][k] or 0) for k,v in c.items()),'task conflict '+tid)
        criteria[tid]=c
    jobs=load(BASE/'run/authorization.json')['scope']['slots']
    jobs={(j['id'],j['condition']):j for j in jobs}
    source=list(csv.DictReader((BASE/'combined_results.csv').read_text(encoding='utf-8-sig').splitlines()))
    check(len(source)==len(jobs)==72 and set(jobs)=={(r['task'],r['condition'])for r in source},'index')
    tables=[];items=[];results=[];missing=[];overrides=[]
    for row in source:
        tid,label=row['task'],row['condition']
        q=tasks[tid];c=criteria[tid]
        result_path=BASE/row['result']
        root=result_path.parent
        original=load(result_path)
        archive=(BASE/'run'/root.name if original.get('review_only') else root)
        req=next(archive.glob('wire0/*requirement/request.json'))
        sent=json.loads(load(req)['messages'][1]['content'])['user_query']
        check(q==sent and digest(q.encode())==jobs[tid,label]['question_sha256'],'actual question')
        ident=dict(task=tid,condition=label)
        if not original['final']['delivered']:
            check(row['delivered']=='False' and not (root/'answer.txt').exists(),'undelivered')
            missing.append(ident); continue
        path=root/'answer.txt'
        text=path.read_bytes().decode('utf-8')
        rev=original['revisions']
        candidate=archive/('candidate1.json' if rev and rev[0]['accepted'] else 'candidate0.json')
        check(sha(path)==row['answer_sha256']==original['answer_sha256'] and
              load(candidate)['raw_answer']==text==original['final']['answer'],'answer identity')
        # Calculate each table before comparing with archived score fields.
        versions=scan(c,text)
        x,corrections=nominal(c,text,versions)
        if corrections:
            for r in x['ingredients']:
                overrides.append(dict(**ident,original_table=x['line'],**r))
        for idx,t in enumerate(versions,1):
            key=dict(**ident,table_no=idx)
            tables.append({**key,**atom(t)})
            for r in t['ingredients']:
                items.append(dict(**key,selected=t['selected'],**r))
        frozen=original['final']['score']
        check(all(frozen[k]==row[k] for k in ('H1','H2','H3','H4')),'grade mismatch')
        check(near(frozen['values']['phi']*100,versions[0]['phi_pct'],D('1e-7')),'original basis')
        h1,h2=not x['fail1'],not x['fail2']
        passed=h1 and h2 and row['H3']==row['H4']=='PASS'
        phase_flag=any(y['field']=='组分所属相与题设不符' and y['status']=='FAIL' for y in frozen['checks'])
        formula_ok=not set(x['fail1']).intersection({'window','component','batch','ratio_A','ratio_B','phase','density'})
        rawlines=text.splitlines()
        results.append(dict(**ident,old_H1=row['H1'],new_H1=grade(h1),old_H2=row['H2'],new_H2=grade(h2),
                    H3=row['H3'],H4=row['H4'],old_overall=grade(frozen['OVERALL_PASS']),new_overall=grade(passed),
                    table_count=len(versions),old_line=versions[0]['line'],old_phi_pct=versions[0]['phi_pct'],
                    explicit_mass_override=bool(corrections),mass_constraints=grade(formula_ok),
                    mass_and_rheology_limit=grade(formula_ok and x['eta_calc'] is not None and x['eta_calc']<=c['limit']),
                    original_phase_flag=phase_flag,
                    window_only=grade('window' not in x['fail1']),
                    limit_only=grade(x['eta_calc'] is not None and x['eta_calc']<=c['limit']),
                    eta_given_phi_check=grade(x['eta_consistent_given_phi']),**atom(x),
                    declaration=rawlines[x['flow_line']-1],answer=str(path.relative_to(BASE)),sha256=sha(path),
                    candidate=str(candidate.relative_to(BASE)),question_sha256=digest(q.encode()),
                    selection_evidence=rawlines[x['cue_line']-1] if len(versions)>1 else ''))
    check(len(results)==70 and len(missing)==2,'coverage')
    counts={}
    for group in sorted({r['condition']for r in source}):
        rr=[x for x in results if x['condition']==group]
        counts[group]=dict(planned=sum(x['condition']==group for x in source),delivered=len(rr),**count(rr))
    report=dict(hashes=files,questions=len(tasks),planned=len(source),excluded=missing,delivered=len(results),
                original_and_final_numeric=count(results),groups=counts,
                formulations=len(tables),component_rows=len(items),multi=sum(r['table_count']>1 for r in results),
                changed_basis=sum(abs(x['phi_pct']-x['old_phi_pct'])>D('1e-7') for x in results),
                phase_flagged=sum(x['original_phase_flag'] for x in results),
                explicit_mass_overrides=sum(x['explicit_mass_override'] for x in results),
                mass_constraints_pass=sum(x['mass_constraints']=='PASS' for x in results),
                mass_and_rheology_limit_pass=sum(x['mass_and_rheology_limit']=='PASS' for x in results),
                changes=[(x['task'],x['condition'],x['new_H1'],x['new_H2'],x['new_overall']) for x in results
                      if x['old_H1']!=x['new_H1'] or x['old_H2']!=x['new_H2']],
                failures={k:dict(Counter(code for r in results for code in r[k].split(';') if code)) for k in ('fail1','fail2')},
                eta_only_failures=sum(x['fail2']=='eta' for x in results),
                single_vs_multiple_tables={str(k):count([r for r in results if (r['table_count']>1)==k]) for k in [False,True]},
                interpretation='Post hoc score for the explicitly selected formulation and nominal rheology line. Original scores and text retained. Other tables are diagnostic only.')
    check(files==hashcheck(),'archive changes')
    for name,records in [('answers_70.csv',results),('tables_103.csv',tables),('components.csv',items),('mass_corrections.csv',overrides),
                         ('changes.csv',[r for r in results if r['old_H1']!=r['new_H1'] or r['old_H2']!=r['new_H2']])]:
        emit(name,csv_data(records))
    emit('逐份复核_70.csv',csv_data([readable(r) for r in results]))
    emit('summary.json',(json.dumps(report,ensure_ascii=False,indent=2)+'\n').encode())
    print(json.dumps(report,ensure_ascii=False))
if __name__=='__main__':main()
