"""Prospective development rules. The archived v3 modules and scores stay intact."""
import offline
import re
import evaluator_v3 as ev
import orchestrator_v3 as orig
from evaluator_v3 import H, N, clean, table, number

ALIASES = {'氧化铝':'Al₂O₃','三氧化二铝':'Al₂O₃','Al2O3':'Al₂O₃','氮化铝':'AlN',
           '六方氮化硼':'h-BN','氧化锌':'ZnO','碳化硅':'SiC'}
RISK = re.compile(r'^[#一二三四五六七八九十.、0-9]*(风险说明与验证计划|风险说明|验证计划|假设工况|敏感性分析)')

def component(c, token):
    def ident(s):
        s=s.removesuffix('填料')
        return ALIASES.get(s,s)
    m=re.fullmatch(r'([^()（）]+)(?:[（(]([^()（）]+)[)）])?',token)
    if not m: return None
    name,tag=m.groups()
    options=[x for x in c['rho'] if ident(x)==ident(name)]
    if len(options)!=1: return None
    x=options[0]
    if tag and tag!=c['part'][x] and ident(tag)!=ident(x): return None
    return x

def normalized(c,answer):
    lines=[]
    for i,s in enumerate(answer.splitlines(),1):
        s=clean(s)
        if RISK.match(s): break
        lines.append((i,s))
    _,rows=table(lines,'组分名称')
    errors=[]
    for n,fields in rows:
        if len(fields)!=6:
            errors.append((n,'列数'))
            continue
        raw,part,m,d,w,v=fields
        if raw not in ('合计','总计'):
            x=component(c,raw)
            if x is None:
                errors.append((n,'组分或筒名不明确'))
                fields[0]='?'
            else:
                fields[0]=x
                if c['ratio']:
                    fields[1]=part.removesuffix('筒')
                else:
                    role='填料' if x in c['fillers'] else '基体'
                    if part not in (c['part'][x],role,x,'单相'):
                        errors.append((n,'组分所属相与题设不符'))
        if re.search('vol%$',w,re.I) or re.search('wt%$',v,re.I):
            errors.append((n,'质量与体积分数单位混用'))
        lines[n-1]=(n,'|'+'|'.join(fields)+'|')
    if sum(s.strip('|').startswith('组分名称|') for _,s in lines)>1:
        errors.append((None,'多张标称配方表'))
    return lines,errors

def evaluate(c,answer):
    lines,errors=normalized(c,answer)
    audit=ev.Audit()
    for n,msg in errors:
        audit.check('H1',msg,n,None,None,'按题面使用唯一组分、筒名和单位',False)
    p=ev.recipe(audit,c,lines)
    # Recognise clearly delimited scalar results only. Never execute model text.
    expanded=r'流变:φ='+N+r'[（(]'+N+r'vol%[）)];η_?r=(?:[0-9.+−*/^()×=-]+=)?'+N
    for idx,(n,line) in enumerate(lines):
        m=re.fullmatch(expanded,line)
        if m and all(number(v) is not None for v in m.groups()):
            audit.near('H2','小数与百分比',n,100*number(m[1]),number(m[2]),.2,'统一体积分数的两种表示')
            lines[idx]=(n,'流变:φ='+m[2]+'vol%;ηr='+m[3])
    ev.summaries(audit,c,p,lines)
    ev.process(audit,c,lines)
    # Compare only explicit nominal statements with an identifiable denominator.
    _,rows=table(lines,'组分名称')
    masses={f[0]:number(f[2].removesuffix('g')) for n,f in rows if len(f)==6 and f[0] in c['rho']}
    for i,s in lines:
        if c['orientation']:
            wrong=r'(?:法向量?|法线|[cC]轴)(?:应|需)?平行于?(?:厚度方向|厚向|垫片表面法向|表面法线)'
            if re.search(r'(?<!不)(?<!非)(?<!避免)(?<!禁止)'+wrong,s):
                audit.check('H4','取向与厚向冲突',i,'法向沿厚向','法向垂直厚向','统一基面、法向与厚度方向',False)
        if p is None or '|' in s: continue
        for x,m in masses.items():
            prefix=r'(?:整批)?'+re.escape(x)+r'(?:在([AB])筒中|占([AB])筒|占整批|(?<=整批'+re.escape(x)+r')(?=体积分数|质量分数))'
            for match in re.finditer(prefix+r'的?(体积分数|质量分数)?(?:为|=|:|约为)?'+N+r'(vol|wt)?%',s):
                a,b,word,value,unit=match.groups()
                part=a or b
                if word is None and unit is None: continue
                if word and unit and (word=='体积分数')!=(unit=='vol'):
                    audit.check('H1','分数单位',i,unit,word,'统一质量或体积口径',False)
                    continue
                vol=word=='体积分数' or unit=='vol'
                amounts={y:v/c['rho'][y] if vol else v for y,v in masses.items()}
                denominator=sum(v for y,v in amounts.items() if not part or c['part'][y]==part)
                if part and c['part'][x]!=part:
                    audit.check('H1',x+' 正文筒名',i,part,c['part'][x],'更正组分所属筒',False)
                    continue
                audit.near('H1',x+' 正文 '+(part+'筒' if part else '整批')+(' vol%' if vol else ' wt%'),
                           i,float(value),100*amounts[x]/denominator,.2,'按对应筒或整批分母更新正文')
    return audit.result()

def solve_candidate_recipe(c,answer):
    lines,errors=normalized(c,answer)
    if errors: return None
    _,rows=table(lines,'组分名称')
    entries=[f for _,f in rows if f[0] not in ('合计','总计')]
    if len(entries)!=len(c['rho']) or {f[0] for f in entries}!=set(c['rho']): return None
    seed={f[0]:number(ev._strip_pct(f[5])) for f in entries}
    if not all(v is not None and v>0 for v in seed.values()): return None
    if not (0<c['pm']<=1 and c['eta']>0 and c['limit']>1): return None
    cap=c['pm']*(1-c['limit']**(-1/(c['eta']*c['pm'])))
    if min(cap*100,c['window'][1])<c['window'][0]: return None
    # Keep already feasible volume choices. Otherwise identify a new proposal explicitly.
    shares={x:v/sum(seed.values()) for x,v in seed.items()}
    masses=orig._masses_from_part_vol_shares(c,shares)
    def formatted(masses):
        vol={x:m/c['rho'][x] for x,m in masses.items()}
        M,V=sum(masses.values()),sum(vol.values())
        phi=sum(vol[x] for x in c['fillers'])/V
        eta=ev.viscosity(c,phi)
        if eta is None: return None
        rr=dict(total_mass_g=M,total_vol_cm3=V,phi_pct=phi*100,eta_r=eta,
                rows=[dict(name=x,part=c['part'][x],mass_g=m,rho=c['rho'][x],
                           wt_pct=100*m/M,vol_pct=100*vol[x]/V) for x,m in masses.items()])
        actual=evaluate(c,orig.format_recipe_receipt(rr))
        if any(actual[h]!='PASS' for h in ('H1','H2')): return None
        rr['source_vol_pct']=seed
        rr['adjusted']=any(abs(seed[row['name']]-row['vol_pct'])>.005 for row in rr['rows'])
        return rr
    receipt=formatted(masses)
    if receipt: return receipt
    # The historical solver can project to different shares or miss a narrow window.
    # Only use a complete seed, and verify the proposed displayed numbers again.
    candidate=orig.solve_candidate_recipe(c,'\n'.join(s for _,s in lines))
    return formatted({row['name']:row['mass_g'] for row in candidate['rows']})

def feedback(a,calc,receipt):
    checks=[d for d in a['checks'] if d['status']=='FAIL' and
            not (receipt and d['dimension'] in ('H1','H2'))]
    parts=[orig.feedback(dict(a,checks=checks),calc)]
    if receipt:
        label='按题设约束调整后的候选配方' if receipt['adjusted'] else '按首稿比例换算的配方'
        parts.append('H1 配方与 H2 流变核算。'+label+'。以下表为唯一计算依据，同步替换表内、正文和流变摘要的旧值，分清整批与各筒的分母。')
        parts.extend(orig.format_recipe_receipt(receipt).splitlines()[1:])
        for row in receipt['rows']:
            x,part=row['name'],row['part']
            if part not in ('A','B'): continue
            group=[r for r in receipt['rows'] if r['part']==part]
            parts.append(f"{x} 在{part}筒内占 {100*row['vol_pct']/sum(r['vol_pct'] for r in group):.2f} vol%，"
                         f"{100*row['wt_pct']/sum(r['wt_pct'] for r in group):.2f} wt%。")
    for d in a['checks']:
        if d['status']=='UNKNOWN' and d['dimension']=='H4':
            parts.append(f"工艺表第{d['line']}行 {d['field']} 未能判定。{d['action']}。")
    return '\n'.join(parts)

def closed_loop(c,turn,*,pre,post,calc=True,rounds=1):
    if type(rounds)!=int or rounds not in (0,1): raise ValueError('at most one revision')
    ctx=orig.precompute(c) if pre and calc else {}
    def draft(msg):
        answer,complete=turn(msg,ctx)
        return dict(answer=answer,delivered=complete,score=evaluate(c,answer if complete else ''))
    initial=current=draft(None)
    a=initial['score']
    history=[]
    if post and rounds and initial['delivered'] and any(a[h]=='FAIL' for h in H):
        receipt=solve_candidate_recipe(c,initial['answer']) if calc and 'FAIL' in (a['H1'],a['H2']) else None
        msg=feedback(a,calc,receipt)
        attempt=draft(msg)
        b=attempt['score']
        accepted=attempt['delivered'] and orig.accept(a,b)
        regressed=any((a[h]=='PASS' and b[h]!='PASS') or (a[h]!='FAIL' and b[h]=='FAIL') for h in H)
        history.append(dict(feedback=msg,attempt=attempt,accepted=accepted,regressed=regressed,receipt=receipt))
        if accepted: current=attempt
    return dict(initial=initial,final=current,revisions=history,prepass=ctx,online_audit=post)
