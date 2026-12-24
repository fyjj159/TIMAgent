"""Figure S2 preview. Render the read-only local Neo4j response without database access.
Run python render_S2.py [--dpi 600] in the figure directory. Requires Matplotlib.
English labels and grouping are checked against CN107057370A, description pp. 2–3.
"""
from pathlib import Path
import argparse,csv,json,math,re,hashlib
import matplotlib as mpl
mpl.use('Agg')
from matplotlib import pyplot as plt
from matplotlib.patches import Circle,FancyArrowPatch

out=Path(__file__).resolve().parent
args=argparse.ArgumentParser()
args.add_argument('--dpi',type=int,default=600)
dpi=args.parse_args().dpi
src=out/'neo4j.json'
raw=json.loads(src.read_text(encoding='utf8'))
data=raw['results']
pat='CN107057370A'
assert len({p for s in data['inventory'] for p in s['patents']})==104
assert sum(s['examples'] for s in data['inventory'])==984
def clean(k):return k.removeprefix('V12')
schema={(clean(e['source']),clean(e['rel']),clean(e['target'])) for e in data['schema']}
edges=data['case']
def rows(rel,step=None):
    return [e for e in edges if clean(e['rel'])==rel and (step is None or e['a'].get('seq')==str(step))]
def one(seq):
    assert len(seq)==1,seq
    return seq[0]
example=one(rows('HAS_EMBODIMENT'))
assert example['a']['id'].split('::')[1].replace('_','')==pat
assert example['b']['emb_label']=='实施例一' and example['b']['emb_type']=='working_example'
components={e['b']['comp_id']:e['b'] for e in rows('HAS_COMPONENT')}
ops={int(e['b']['seq']):e['b'] for e in rows('HAS_STEP')}
# Material identities in [0030]–[0035] refine the generic graph labels for C2 and C3.
materials={
'C1':('乙烯基硅油','Vinyl silicone oil','Parts A and B','[0027], [0031]'),
'C2':('导热填料','Hydrophobic alumina','Parts A and B','[0027], [0032]'),
'C3':('吸波材料','Ferrite','Parts A and B','[0027], [0030]'),
'C4':('含氢硅油','Methyl hydrogen silicone oil','Part A','[0028], [0033]'),
'C5':('铂金催化剂','Platinum catalyst','Part B','[0029], [0034]'),
'C6':('抑制剂','Inhibitor','Part B','[0029], [0035]')}
assert set(components)==set(materials)
assert {e['b']['comp_id'] for e in rows('USED',1)}=={'C1','C2','C3','C4'}
process=[('混合','Mixing','物料','Mixture'),('混炼','Kneading','混炼物','Kneaded paste'),('脱低','Vacuum\nstripping','组分A','Part A')]
for i,(verb,_,product,_) in enumerate(process,1):
    assert ops[i]['action']==verb and one(rows('GENERATED',i))['b']['name']==product
    if i<3:assert one(rows('NEXT_STEP',i))['b']['id']==ops[i+1]['id']
def conditions(i):
    return {e['b']['parameter']:e['b'] for e in rows('UNDER_CONDITION',i)}
def val(c):
    m=re.fullmatch(r'(=|>)([\d.]+)(.+)',c['value'])
    assert m and m[3]==c['unit']
    return ('>' if m[1]=='>' else '')+format(float(m[2]),'g')+' '+m[3]
assert [[val(conditions(i)[k]) for k in (('温度' if i<3 else '真空度'),'时间')] for i in range(1,4)]==[['25 °C','30 min'],['120 °C','2 h'],['>0.095 MPa','1 h']]
assert [components[k]['amount_value_min'] for k in materials]==[100,900,100,20,0.1,0.001]
assert all(components[k]['material_raw']==v[0] and components[k]['amount_unit']=='重量份' for k,v in materials.items())
with (out/'S2_edges.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f); w.writerow(['panel','source','relation','target','graph_value','graph_unit','English_label','source_paragraph'])
    for a,r,b in sorted(schema):w.writerow(['a',a,r,b,'','','',''])
    for e in edges:
        a,b,r=e['a'],e['b'],clean(e['rel'])
        if r=='HAS_COMPONENT':
            _,en,part,ref=materials[b['comp_id']]
            w.writerow(['b',a['id'],e['rel'],b['id'],b['amount_value_min'],b['amount_unit'],en+' / '+part,ref])
        elif r=='HAS_EMBODIMENT':w.writerow(['b',a['id'],e['rel'],b['id'],'','','Example 1','[0025]'])
        elif r=='HAS_STEP' and int(b['seq'])<=3:w.writerow(['c',a['id'],e['rel'],b['id'],'','',process[int(b['seq'])-1][1].replace('\n',' '),'[0037]'])
        elif a.get('seq') in ['1','2','3'] and not (r=='NEXT_STEP' and a['seq']=='3'):
            w.writerow(['c',a['id'],e['rel'],b['id'],b.get('value',''),b.get('unit',''),b.get('parameter',b.get('name',b.get('action',b.get('material_raw','')))),'[0037]'])
mpl.rcParams.update({'font.family':'Arial','svg.fonttype':'none','pdf.fonttype':42,'svg.hashsalt':'CN107057370A','axes.unicode_minus':False})
W,H=518,641
fig=plt.figure(figsize=(W/72,H/72),dpi=150,facecolor='white')
ax=fig.add_axes([0,0,1,1],xlim=(0,W),ylim=(H,0),aspect='equal');ax.axis('off')
ink='#152F40'; secondary='#405967'; teal='#146D69'; line='#526D7A'
pal={'Patent':('#D8E4F3','#436B94'),'Embodiment':('#334F76','#293F61'),'Component':('#C4E7DE','#368577'),'Operation':('#317B83','#1C666D'),'Condition':('#F9E5BD','#BA8538'),'Intermediate':('#DCE5F4','#597697'),'Property':('#E9DCF0','#8A6993')}
def text(x,y,t,size=8.6,bold=False,color=ink,align='center',z=5,**kw):
    return ax.text(x,y,t,size=size,fontweight='bold' if bold else 'normal',color=color,va='center',ha=align,linespacing=1.12,zorder=z,**kw)
def head(i,y,t,note=''):
    text(7,y-1,i,14,True,align='left')
    text(25,y,t,10.9,True,align='left')
    if note:text(W-7,y,note,7.8,False,secondary,align='right')
nodes={}
info={}
def node(k,x,y,r,kind,label,size=8.5,detail=''):
    f,s=pal[kind]
    dot=Circle((x,y),r,facecolor=f,edgecolor=s,lw=.95,zorder=3)
    dot.set_gid('node_'+k)
    ax.add_patch(dot)
    nodes[k]=(x,y,r)
    lab=text(x,y,label,size,True,'white' if kind in ['Embodiment','Operation'] else ink)
    lab.set_gid('name_'+k)
    info[k]=[label.replace('\n',' '),detail or kind]
def arrow(a,b,caption='',xy=None,accent=False):
    x,y,r=nodes[a];X,Y,R=nodes[b];d=math.hypot(X-x,Y-y);u,v=(X-x)/d,(Y-y)/d
    start=(x+(r+.8)*u,y+(r+.8)*v);end=(X-(R+1.1)*u,Y-(R+1.1)*v)
    p=FancyArrowPatch(start,end,arrowstyle='-|>',mutation_scale=8 if accent else 7.1,shrinkA=0,shrinkB=0,capstyle='round',linewidth=1.5 if accent else .83,color=teal if accent else line,zorder=1)
    p.set_gid('edge_'+a+'_'+b);ax.add_patch(p)
    if caption:
        tx,ty=xy or ((start[0]+end[0])/2,(start[1]+end[1])/2)
        text(tx,ty,caption,7.6,accent,teal if accent else secondary,bbox=dict(facecolor='white',edgecolor='none',pad=1.4))
head('a',14,'Structure of the patent knowledge graph','104 patent publications')
node('pat',36,103,23,'Patent','Patent',8.7,'A patent publication is linked to its preparation examples.')
node('ex',161,103,26,'Embodiment','Example',8.8,'A structured record within a patent. Distinct publications are counted once.')
node('mat',244,49,24,'Component','Material',8.7,'Ingredients are linked to the example and to the operations that use them.')
node('prop',161,178,21,'Property','Property',8,'A reported characteristic, such as silicone oil viscosity.')
node('op',332,103,28,'Operation','Operation',8.6,'An ordered processing step, such as mixing or kneading.')
node('cond',477,50,25,'Condition','Condition',8.3,'A parameter associated with a particular operation.')
node('out',477,153,26,'Intermediate','Process\noutput',8.5,'A material produced by an operation, including intermediate mixtures.')
schema_labels={'pat':'Patent','ex':'Embodiment','mat':'Component','prop':'Property','op':'Operation','cond':'Condition','out':'Intermediate'}
mapped=[('pat','ex','HAS_EMBODIMENT','contains'),('ex','mat','HAS_COMPONENT','includes'),('ex','prop','HAS_PROPERTY','reports'),('ex','op','HAS_STEP','has step'),('op','mat','USED','uses'),('op','cond','UNDER_CONDITION','runs under'),('op','out','GENERATED','produces')]
assert {(schema_labels[a],r,schema_labels[b]) for a,b,r,_ in mapped}|{('Operation','NEXT_STEP','Operation')}==schema
for a,b,r,l in mapped:arrow(a,b,l)
node('later',332,177,22,'Operation','Next\noperation',7.85,'NEXT_STEP links two operations in the order recorded for the example.')
arrow('op','later',accent=True)
head('b',219,'Composition of a two-part silicone gap filler','Amounts in parts by weight')
node('hub',259,306,36,'Embodiment','CN107057370A\nExample 1',8.25,'Paragraphs [0027]–[0035]. The quantities for the common ingredients apply to each part separately.')
for j,(k,(zh,en,part,ref)) in enumerate(materials.items()):
    c=components[k];left=j<3; y=255+51*(j%3);x=158 if left else 360
    n=format(c['amount_value_min'],'g')
    node(k,x,y,17.7,'Component',n,8.8 if len(n)>4 else 9.6,f'{en} · {n} parts by weight · {part} · {ref}')
    arrow('hub',k)
    tx=130 if left else 388; ha='right' if left else 'left'
    text(tx,y-5.6,en,8.65,True,align=ha)
    text(tx,y+6.4,part,7.9,color=teal,align=ha)
head('c',397,'Preparation of part A','CN107057370A, paragraph [0037]')
for i,(verb,label,product,prod_en) in enumerate(process,1):
    x=88+(i-1)*171
    op='op'+str(i)
    node(op,x,527,29,'Operation',label,9.1,verb+' · '+label.replace('\n',' ')+' · [0037]')
    for j,k in enumerate(['温度' if i!=3 else '真空度','时间']):
        cond=conditions(i)[k]
        value=val(cond);key=op+'c'+str(j)
        tag={'温度':'Temperature','真空度':'Vacuum level','时间':'Duration'}[k]
        cx=x+(-38 if j==0 else 38)
        text(cx,423,tag,7.8,color=secondary)
        lab=value if k!='真空度' else value.replace(' ','\n')
        node(key,cx,453,20,'Condition',lab,8.55,tag+' · '+value+' · '+label.replace('\n',' ')+' · [0037]')
        arrow(op,key)
    node('prod'+str(i),x,608,24,'Intermediate',prod_en.replace('Kneaded ','Kneaded\n'),8.65,product+' · '+prod_en+' · [0037]')
    arrow(op,'prod'+str(i),'produces')
    if i>1:arrow('op'+str(i-1),op,'next step',accent=True)
fig.canvas.draw()
rr=fig.canvas.get_renderer()
for t in ax.texts:
    bb=t.get_window_extent(rr)
    assert bb.x0>=0 and bb.y0>=0 and bb.x1<=fig.bbox.x1 and bb.y1<=fig.bbox.y1,t.get_text()
for ext in ('svg','pdf'):fig.savefig(out/('Fig_S2.'+ext))
for filename,d in [('Fig_S2.png',dpi),('preview.png',190)]:fig.savefig(out/filename,dpi=d)
print('Node count in display',len(nodes),'source edges',len(edges),'distinct publications',len({p for s in data['inventory'] for p in s['patents']}))
# The Browser queries return nodes and relationships rather than projected scalar fields.
view_query="""MATCH (p:V12Patent {id:'P::CN_107057370_A'})-[r:V12HAS_EMBODIMENT]->(e:V12Embodiment {emb_label:'实施例一'})
MATCH (e)-[s:V12HAS_STEP]->(o:V12Operation)
WHERE coalesce(e.active,true) AND o.seq IN ['1','2','3']
OPTIONAL MATCH (o)-[u:V12USED]->(m:V12Component)<-[h:V12HAS_COMPONENT]-(e)
OPTIONAL MATCH (o)-[c:V12UNDER_CONDITION]->(v:V12Condition)
OPTIONAL MATCH (o)-[g:V12GENERATED]->(i:V12Intermediate)
OPTIONAL MATCH (o)-[n:V12NEXT_STEP]->(z:V12Operation)
WHERE z.seq IN ['2','3']
RETURN p,r,e,s,o,u,m,h,c,v,g,i,n,z"""
(out/'S2_view.cypher').write_text(view_query+';\n',encoding='utf8')
# For local inspection only. This is a rendering of query results, with no network resources.
import base64,html
def nodeid(value):return value['id']
lookup={'hub':example['b']['id']}
labels={'pat':'专利公开号','ex':'专利中的制备实例','mat':'组分及其用量','prop':'原料或产品的性能','op':'工艺操作','cond':'操作对应的条件','out':'中间物料或产物','later':'下一道工序'}
reltext={'HAS_EMBODIMENT':'包含实例','HAS_STEP':'包含步骤','HAS_COMPONENT':'包含组分','HAS_PROPERTY':'记录性能','UNDER_CONDITION':'操作条件','NEXT_STEP':'下一步','USED':'使用','GENERATED':'得到'}
for k,c in components.items():lookup[k]=c['id']
for i in (1,2,3):
    key='op'+str(i)
    lookup[key]=ops[i]['id']
    lookup['prod'+str(i)]=one(rows('GENERATED',i))['b']['id']
    for j,k in enumerate(['温度' if i!=3 else '真空度','时间']):
        lookup[key+'c'+str(j)]=conditions(i)[k]['id']
def brief(r):
    for key in ('emb_label','material_raw','name','action'):
        if key in r:return r[key]
    return r.get('parameter','')+r.get('value',r['id'])
details={}
for k,(heading,detail) in info.items():
    if k in lookup:
        this=lookup[k]
        rels=[]
        for e in edges:
            if this not in (nodeid(e['a']),nodeid(e['b'])):continue
            direction=nodeid(e['a'])==this
            neighbor=e['b'] if direction else e['a']
            rels.append([('→ ' if direction else '← ')+reltext[clean(e['rel'])],brief(neighbor),e['rel']])
        details[k]=[heading,detail,this,rels]
    else:
        t='Operation' if k=='later' else schema_labels[k]
        details[k]=[heading,labels[k],t,[[('→ ' if u==t else '← ')+reltext[r],v if u==t else u,r] for u,r,v in sorted(schema) if t in (u,v)]]
svg=(out/'Fig_S2.svg').read_text(encoding='utf8')
svg=svg[svg.index('<svg '):]
svg=svg.replace('<svg ','<svg id="plot" ',1)
template="""<!doctype html><html lang="zh-CN"><meta charset="UTF-8"><title>Fig. S2 · CN107057370A</title>
<style>
*{box-sizing:border-box}body{font:15px Arial,"Microsoft YaHei",sans-serif;margin:0;color:#152f40;background:#f2f6f7}main{display:grid;grid-template-columns:minmax(450px, 1fr) minmax(330px,32%);max-width:1510px;margin:auto;gap:18px;padding:18px}
section,aside{background:white;padding:16px}aside{position:sticky;top:18px;max-height:calc(100vh - 36px);overflow:auto;align-self:start}h2{font-size:20px;line-height:1.3}p{line-height:1.6}nav{display:flex;gap:7px;padding:0 0 14px}button{cursor:pointer;background:#e4eff0;padding:8px 12px;border:none;color:#155059;font-weight:bold;border-radius:4px}button.active{background:#225c64;color:white}
#plot{display:block;width:100%;height:auto}g[id^="node_"],g[id^="name_"]{cursor:pointer}.chosen path,g[id^="node_"]:hover path{stroke:#ce5220;stroke-width:2.1px}
code{font:12px Consolas,monospace;overflow-wrap:anywhere;color:#466778}
.row{display:grid;grid-template-columns:1fr 1.3fr;gap:5px;padding:10px 0;border-bottom:1px solid #bdd4d4}.row b{color:#216961}.row code{grid-column:1/3}small{line-height:1.65;color:#416371}
@media(max-width:830px){main{grid-template-columns:1fr;padding:5px}aside{position:static;max-height:none}nav{flex-wrap:wrap}}
</style>
<main><section><nav><button>全图</button><button>图谱结构</button><button>材料组成</button><button>制备条件</button></nav>__SVG__</section>
<aside><small>Fig. S2　·　Neo4j 查询结果的离线视图</small><h2>点击圆形节点查看关系</h2>
<p>图中展示实施例一的组成和 A 组分制备。右栏列出选中节点在该实例中的关联记录，箭头表示存储方向。</p>
<div id="detail"></div>
<p><small>原文依据为 CN107057370A 第 [0027]–[0037] 段。图中填料名称取自专利原文。数据库中的 NEXT_STEP 只表示记录顺序，不能单独证明物料流向。B 组分的冷却和后加料信息未完整保存在图谱中。</small></p>
</aside></main>
<script>
const details=__DETAILS__, plot=document.getElementById('plot'), holder=document.getElementById('detail');
function add(el,kind,txt){let c=document.createElement(kind);c.textContent=txt;el.append(c);return c}
function show(k){
 document.querySelectorAll('.chosen').forEach(x=>x.classList.remove('chosen'));
 document.getElementById('node_'+k).classList.add('chosen');
 holder.replaceChildren();const [title,desc,id,rows]=details[k];
 add(holder,'h2',title);add(holder,'p',desc);add(holder,'code',id);
 for(let [dir,adj,edge] of rows){const r=add(holder,'div','');r.className='row';add(r,'b',dir);add(r,'span',adj);add(r,'code',edge)}
}
for(const k in details)for(const p of ['name_','node_']){const e=document.getElementById(p+k); e.onclick=()=>show(k);e.setAttribute('role','button');e.setAttribute('aria-label',details[k][0]);if(p==='node_'){e.setAttribute('tabindex','0');e.onkeydown=ev=>{if(ev.key==='Enter')show(k)}}}
const buttons=document.querySelectorAll('button');
buttons.forEach((b,i)=>b.onclick=()=>{
 const [y,h]=[[0,641],[0,204],[205,178],[383,258]][i];
 plot.setAttribute('viewBox','0 '+y+' 518 '+h);plot.setAttribute('height',h+'pt');plot.style.aspectRatio='518 / '+h;plot.style.overflow='hidden';
 buttons.forEach(x=>x.classList.remove('active'));b.classList.add('active');show(['op1','op','C2','op2'][i])
});buttons[0].click();
</script></html>"""
(out/'S2_explore.html').write_text(template.replace('__SVG__',svg).replace('__DETAILS__',json.dumps(details,ensure_ascii=False).replace('</','<\\/')),encoding='utf8')
