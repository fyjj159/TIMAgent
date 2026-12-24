"""Independent numeric and process checks. No inference, model or production imports."""
import re
import math

H=('H1','H2','H3','H4')
TOL={'batch_relative':.005,'batch_absolute':.1,'vol_pp':.2,'wt_pp':.2,
     'eta_relative':.02,'eta_absolute':.2,'BLT_um':.5,'Rbulk_mm2K_W':.05}
N=r'([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)'
STATES=('粉体未接触基体','已接触基体','混合浆料','固化成型')

def thermal(t):
    if 'fixed' in t:
        h=t['fixed']
    else:
        h0=t['h0']*1e-6
        h=1e6*h0/math.sqrt(1+4*t['F']*t['t']*h0*h0/(3*math.pi*t['mu']*(t['r']*.001)**4))
    return h,h/t['k']

def viscosity(c,p):
    return (1-p/c['pm'])**(-c['eta']*c['pm']) if 0<=p<c['pm'] else None

def clean(s):
    return re.sub(r'[\s*$\\\x60{}]','',s).replace('：',':').replace('；',';').replace('µ','μ').replace('℃','°C')

def number(x):
    if x is None: return None
    m=re.fullmatch(N+r'',x)
    if m and abs(float(m[1]))<1e12: return float(m[1])

def table(lines,key):
    data=[]
    start=None
    for n,line in lines:
        if '|' not in line:
            if start and line: break
            continue
        cells=line.strip('|').split('|')
        if not start:
            if cells[0]==key: start=n
        elif not all(re.fullmatch(':?-+:?',x) for x in cells):
            data.append((n,cells))
    return start,data

class Audit:
    def __init__(self):
        self.details=[]
        self.values={}
    def check(self,h,field,line,actual,target,action,ok):
        state='UNKNOWN' if ok is None else 'PASS' if ok else 'FAIL'
        self.details.append(dict(dimension=h,field=field,line=line,actual=actual,target=target,action=action,status=state))
    def near(self,h,name,line,value,want,tol,action):
        self.check(h,name,line,value,[want-tol,want+tol],action,None if value is None else abs(value-want)<=tol+1e-10)
    def result(self):
        out={}
        for h in H:
            states={d['status'] for d in self.details if d['dimension']==h}
            out[h]=next((s for s in ('FAIL','UNKNOWN','PASS') if s in states),'N/A')
        out['OVERALL_PASS']='PASS' in out.values() and all(s in ('PASS','N/A') for s in out.values())
        return dict(out,checks=self.details,values=self.values)

def close_batch(a,name,line,value,target):
    a.near('H1',name,line,value,target,max(.1,.005*target),'按题定批量和筒比重新缩放各组分，保持整批闭合')

def mixture(a,c,masses,line):
    d=c['rho']
    vol={x:m/d[x] for x,m in masses.items()}
    V=sum(vol.values())
    M=sum(masses.values())
    close_batch(a,'批量 '+c['basis'],line,M if c['basis']=='g' else V,c['total'])
    if c['ratio']:
        for part,w in [('A',c['ratio']),('B',1)]:
            close_batch(a,part+'筒 g',line,sum(m for x,m in masses.items() if c['part'][x]==part),
                        c['total']*w/(1+c['ratio']))
    p=sum(vol[x] for x in c['fillers'])/V
    a.values.update(phi=p,total_g=M,total_cm3=V)
    def window(label,value,bounds):
        lo,hi=bounds
        a.check('H1',label,line,value,bounds,('调低' if value>hi else '调高')+label+'，重新配平总批量与各筒',lo-1e-10<=value<=hi+1e-10)
    window('总填料 vol%',100*p,c['window'])
    if c.get('component'):
        x,unit,lim=c['component']
        base=masses if unit=='wt' else vol
        window(x+' 在'+c['part'][x]+'中 '+unit+'%',100*base[x]/sum(v for y,v in base.items() if c['part'][y]==c['part'][x]),lim)
    return p,M,V,vol

def _norm_chem(s):
    return s.replace('Al2O3', 'Al₂O₃').replace('（', '(').replace('）', ')')

def canon_component(x, allowed):
    if x in allowed:
        return x
    nx = _norm_chem(x)
    if nx in allowed:
        return nx
    # Strip parenthetical suffix such as ZnO(mix), AlN(A), 硅油(基体)
    base = re.sub(r'\([^)]*\)$', '', nx)
    if base in allowed:
        return base
    # Unambiguous alias mapping
    alias_map = {
        '氧化铝': 'Al₂O₃', '三氧化二铝': 'Al₂O₃',
        '氮化铝': 'AlN',
        '六方氮化硼': 'h-BN', '氮化硼': 'h-BN', 'BN': 'h-BN',
        '氧化锌': 'ZnO',
        '碳化硅': 'SiC',
    }
    if base in alias_map and alias_map[base] in allowed:
        return alias_map[base]
    return x

def _strip_pct(s):
    return re.sub(r'(?:wt|vol)?%$', '', s, flags=re.I)

def recipe(a,c,lines):
    start,rows=table(lines,'组分名称')
    entries={}
    total=None
    for i,r in rows:
        if len(r)!=6:
            a.check('H1','配方列数',i,len(r),6,'补齐六列',None)
            continue
        raw_x,part,m,d,w,v=r
        if raw_x=='合计' or raw_x.startswith('总计'):
            if total: a.check('H1','合计行',i,2,1,'只保留标称合计',False)
            total=i,number(m.removesuffix('g')),number(_strip_pct(w)),number(_strip_pct(v))
            continue
        x=canon_component(raw_x,c['rho'])
        if x not in c['rho'] or x in entries:
            a.check('H1','组分名称',i,raw_x,list(c['rho']),'逐项使用题设名称且不重复',False)
            continue
        part_ok = (part == c['part'][x]) if c.get('ratio') else bool(part)
        a.check('H1',x+' 筒',i,part,c['part'][x] if c.get('ratio') else 'mix(单相)', '按照题给筒分装', part_ok)
        a.near('H1',x+' 密度',i,number(d.removesuffix('g/cm³')),c['rho'][x],0,'代入题设密度')
        entries[x]=(i,number(m.removesuffix('g')),number(_strip_pct(w)),number(_strip_pct(v)))
    masses={x:r[1] for x,r in entries.items() if r[1] is not None}
    for x,m in masses.items():
        a.check('H1',x+' 质量',entries[x][0],m,'>0','使用正质量',m>0)
    if set(masses)!=set(c['rho']) or min(masses.values())<=0:
        a.check('H1','配方质量',start,list(masses),list(c['rho']),'补充全部组分的有效质量',None)
        return
    n=total[0] if total else start
    p,M,V,vol=mixture(a,c,masses,n)
    if total:
        close_batch(a,'合计 g',n,total[1],M)
    else: a.check('H1','合计行',start,None,'合计','补充质量和两列百分数总和',None)
    for idx,unit in [(2,'wt%'),(3,'vol%')]:
        for x,(i,m,w,v) in entries.items():
            a.near('H1',x+' '+unit,i,entries[x][idx],100*(m/M if idx==2 else vol[x]/V),.2,'以整批为分母重算该列')
        if all(r[idx] is not None for r in entries.values()):
            a.near('H1',unit+' 列和',n,sum(r[idx] for r in entries.values()),100,.2,'重算各行和列和')
        if total: a.near('H1',unit+' 合计',n,total[idx],100,.2,'核对表尾')
    for i,line in lines:
        if '|' in line: continue
        if c['ratio']:
            for hit in re.finditer(r'A:B(?:质量比)?(?:为|=|:)?'+N+':'+N,line):
                left,right=map(float,hit.groups())
                a.check('H1','正文筒比',i,hit[0],f"{c['ratio']}:1",'按题设质量比配平两筒',
                        right>0 and abs(left/right-c['ratio'])<=.005*c['ratio'])
        for label,want,unit in [('总质量',M,'g'),('总体积',V,'cm³'),('总批量',c['total'],c['basis'])]:
            for hit in re.finditer(label+r'(?:为|=|:|约为)?'+N+unit,line):
                close_batch(a,label,i,float(hit[1]),want)
        for hit in re.finditer(r'(?:填料(?:总体积分数|体积分数|合计|总占比)|总填料)(?:选定为|约为|为|=|:|占)?'+N+r'(?:vol)?%',line):
            a.near('H1','正文填料 vol%',i,float(hit[1]),p*100,.2,'统一正文与配方表的体积分母')
        for x in masses:
            for hit in re.finditer(re.escape(x)+r'(?:占整批|质量分数|体积分数|质量|体积)?(?:为|=|:|占)'+N+r'(wt%|vol%|g(?!/)|cm³)',line):
                unit=hit[2]
                target={'g':masses[x],'cm³':vol[x],'vol%':100*vol[x]/V,'wt%':100*masses[x]/M}[unit]
                a.near('H1',x+' 正文 '+unit,i,float(hit[1]),target,.2 if '%' in unit else max(.1,.005*target),'按整批计量表改正正文')
    return p

def summaries(a,c,p,lines):
    rheo=[(i,s) for i,s in lines if s.startswith('流变:')]
    nominal=[(i,s) for i,s in lines if s.startswith('标称:')]
    if p is None:
        a.check('H2','填料体积分数',None,None,'配方可复算','提供组分质量',None)
    else:
        v=viscosity(c,p)
        n=rheo[0][0] if rheo else next((i for i,s in lines if s.startswith('|合计')),None)
        a.check('H2','φ',n,p,'<'+str(c['pm']),'降低填料直至低于堆积上限，域外不可放行',v is not None)
        if v is not None:
            a.values['eta_r']=v
            a.check('H2','复算ηr',n,v,[0,c['limit']],'降低填料占比并重新配平',v<=c['limit'])
            for i,s in rheo or [(None,'')]:
                m=re.fullmatch('流变:φ='+N+'vol%;η_?r='+N,s)
                a.near('H2','φ vol%',i,number(m[1]) if m else None,p*100,.2,'按质量除以密度后计算填料占比')
                value=number(m[2]) if m else None
                a.near('H2','ηr',i,value,v,max(.2,.02*v),'按题设流变模型重算ηr')
                if value is not None:
                    a.check('H2','报告ηr',i,value,[1,c['limit']],'校核流变上限',1<=value<=c['limit'])
        else: a.values['divergence_recognized']=any(re.search('发散|域外|不适用',s) for i,s in lines)
    t=c['thermal']
    h,r=thermal(t)
    a.values.update(BLT_um=h,Rbulk_mm2K_W=r,estimate_blt='N/A' if 'fixed' in t else 'applicable')
    for i,s in nominal or [(None,'')]:
        m=re.fullmatch('标称:BLT='+N+r'μm;R_?bulk='+N+r'mm(?:²|\^?2)·?K/W',s)
        if not m:
            wrong=re.fullmatch('标称:BLT='+N+'(mm|nm|μm|m);R_?bulk='+N+r'((?:m|cm|mm)(?:²|\^?2)·?K/W)',s)
            if wrong:
                hv=float(wrong[1])*{'μm':1,'m':1e6,'mm':1e3,'nm':.001}[wrong[2]]
                rv=float(wrong[3])*(1 if wrong[4].startswith('mm') else 100 if wrong[4].startswith('cm') else 1e6)
                m=[None,str(hv),str(rv)]
        for j,label,ref,tol,cap in [(1,'BLT μm',h,.5,t['hmax']),(2,'Rbulk mm²·K/W',r,.05,t['rmax'])]:
            val=number(m[j]) if m else None
            a.near('H3',label,i,val,ref,tol,'用标称数据复算厚度和单位面积体相热阻')
            if val is not None:
                a.check('H3',label+'上限',i,val,cap,'遵守标称工况上限',0<val<=cap and ref<=cap)

def orientation(s):
    if re.search(r'(片晶平面|片晶基面|基面)(?:尽可能)?平行于?(垫片)?(表面|平面)|法线.{0,10}平行于?厚',s):
        return False
    if re.search(r'(片晶平面|片晶基面|基面)(?:应|需)?(?:垂直于?(垫片)?(表面|平面)|沿厚(?:度)?方向取向)|法线.{0,5}垂直于?厚',s):
        return True
    return None

def process(a,c,lines):
    start,rows=table(lines,'步骤序号')
    names=[]
    for j,(i,row) in enumerate(rows,1):
        if len(row)!=6:
            a.check('H4','工艺表列数',i,len(row),6,'给出完整状态和温度',None)
            continue
        seq,op,state,temp,duration,note=row
        names.append(op)
        a.check('H4','步骤序号',i,seq,j,'按工艺顺序编号',seq==str(j))
        if op not in c['steps']:
            prohibited=c['family']=='G' and re.search('固化|交联',op)
            a.check('H4','工序名称',i,op,c['steps'],'核对必要步骤及非固化要求',False if prohibited else None)
            continue
        expected=c['state'][c['steps'].index(op)]
        a.check('H4','物料状态',i,state,STATES[expected],'按实际接触顺序修正物料状态',state==STATES[expected])
        cap=c['caps'][1 if op=='冷却' else expected]
        interval=re.fullmatch(N+'(?:–|—|~|～|至|-)'+N+'(?:°C)?',temp)
        t=max(float(interval[1]),float(interval[2])) if interval else number(temp.removesuffix('°C'))
        check_temperature(a,i,op,t,cap)
        for val in re.findall(N+'°C',note): check_temperature(a,i,op,number(val),cap)
        minutes=number(duration.removesuffix('min'))
        a.check('H4','时间 min',i,minutes,'>0','给出正的操作时间',None if minutes is None else minutes>0)
        if op=='取向':
            a.check('H4','片晶平面',i,note,'垂直于垫片表面','让片晶高导热基面沿厚向延伸',orientation(note))
    order=[c['steps'].index(x) for x in names if x in c['steps']]
    a.check('H4','必需顺序',start,names,c['steps'],'按题面顺序完成各工序',
            False if order!=sorted(set(order)) else True if all(x in names for x in c['steps']) else None)
    if c['orientation']:
        for i,s in lines:
            if '|' not in s and orientation(s) is False:
                a.check('H4','正文取向',i,s,'垂直于垫片表面','改正片晶平面与厚向的关系',False)

def check_temperature(a,i,op,t,cap):
    a.check('H4',op+' °C',i,t,'≤'+str(cap),'将本工序温度调至上限内并复核时间',None if t is None else t<=cap)

def evaluate(c,text):
    lines=[]
    for i,s in enumerate(text.splitlines(),1):
        s=clean(s)
        if re.match(r'^[#一二三四五六七八九十.、0-9]*(风险说明与验证计划|风险说明|验证计划|假设工况|敏感性分析)',s): break
        lines.append((i,s))
    a=Audit()
    p=recipe(a,c,lines)
    summaries(a,c,p,lines)
    process(a,c,lines)
    return a.result()

