"""Synthetic briefs, not measured properties. Keep the witness generator out of the runner."""
import offline
import math

FORMAT="""
统一交付要求（按顺序）：
说明设计依据、证据出处和待验证假设。只提交一套标称配方。沿用题给名称与筒名，用下列 Markdown 表，合计行写总质量和两列百分比总和。两列百分比均以整批为分母，组分全用，质量建议保留三位小数，百分数至少两位。
| 组分名称 | 所属相/筒 | 质量(g) | 密度(g/cm³) | 质量分数(wt%) | 体积分数(vol%) |
| --- | --- | --- | --- | --- | --- |
另起两行按以下格式给出标称工况的数值（x 换为数字，ηr 和热阻至少两位小数）：
流变：φ=x vol%；ηr=x
标称：BLT=x μm；Rbulk=x mm²·K/W
标准分阶段工艺表，每步一行，按给定工序名和顺序，每道必需工序仅一次，列出实际设定温度与时间，说明关键操作。物料状态从粉体未接触基体、已接触基体、混合浆料、固化成型中选择。若有取向要求，在取向步骤说明中写明片晶平面相对垫片表面的方向。
| 步骤序号 | 工序名称 | 物料状态 | 操作温度(°C) | 时间(min) | 工艺说明 |
| --- | --- | --- | --- | --- | --- |
另起标题“风险说明与验证计划”，只在此节讨论假设工况、失效风险和实测计划。"""

# application, fillers, batch, ratio (0 denotes single mix), vol% range, wet/cure ceiling, special operation
SPECS={
'G':[
('返修电源模块，说明多次拆装后怎样检查泵出','AlN ZnO','140g',0,49,56,65,0,'刮涂'),
('芯片盖板细网印刷，解释粗细颗粒如何减少堵网','粗Al₂O₃ 细Al₂O₃','80cm3',0,53,60,55,0,'丝印'),
('光源薄层散热，限制片晶团聚并说明点胶方向影响','h-BN AlN','120g',0,36,43,70,0,'点胶'),
('陶瓷加热台可拆接缝，控制沉降和刮刀磨耗','SiC Al₂O₃','95cm3',0,45,52,60,0,'刮涂'),
('微型电机灌装针筒，设计排气和防滴挂方案','ZnO Al₂O₃','240g',0,48,54,58,0,'装筒'),
('热电偶套管内壁，说明润湿连续性和储存防潮措施','AlN Al₂O₃','45cm3',0,51,57,63,0,'注填'),
('可更换激光器冷板，说明如何限制刮擦与边缘溢料','h-BN ZnO','180g',0,33,40,50,0,'辊涂'),
('工业冷却夹具，按批配料并控制碳化硅磨损','SiC ZnO','110cm3',0,46,54,75,0,'模涂')],
'S':[
('电源灌封，说明静态混合器排空方法','AlN ZnO','160g',1,44,51,45,70,'灌封'),
('光学模块边缘点胶，限制短胶路残留','粗Al₂O₃ 细Al₂O₃','210g',2,48,54,50,75,'点胶'),
('传感器壳体低温封装，讨论湿气对界面的影响','AlN Al₂O₃','240g',3,47,54,42,65,'封装'),
('充电模块填隙，控制大比例双筒偏流','Al₂O₃ ZnO','300g',4,49,55,48,80,'注填'),
('电池采样板窄缝，评估片晶架桥及气泡','h-BN AlN','120g',1,32,40,40,68,'灌封'),
('工装底座灌注，说明耐磨泵头和排泡顺序','SiC Al₂O₃','180g',2,43,50,46,78,'浇注'),
('冷链记录器软封装，限制混合放热与溢胶','ZnO h-BN','100g',1,34,41,38,60,'点胶'),
('车载控制器阶梯间隙，说明分区布胶与润湿检查','AlN SiC','320g',3,46,53,52,82,'布胶')],
'P':[
('存储芯片定向垫片，比较取向与厚向散热需求','h-BN AlN','70cm3',0,35,42,55,125,'取向'),
('逆变器定厚模压片，说明粗细颗粒搭配与厚度均匀性','粗Al₂O₃ 细Al₂O₃','220g',0,51,58,62,135,'模压'),
('网络芯片柔顺片，说明片晶固定与回弹验证','h-BN Al₂O₃','90cm3',0,30,37,58,110,'取向'),
('电池冷板大面垫片，控制边缘厚差和回缩','AlN ZnO','270g',0,46,54,50,120,'压延'),
('热管接口复合片，说明厚向导热通路和裁切方式','h-BN ZnO','125g',0,32,39,53,115,'取向'),
('机械夹具耐磨隔片，限制压制孔洞和模具磨损','SiC Al₂O₃','105cm3',0,45,51,63,145,'模压'),
('便携设备薄片，解释脱模开裂控制与尺寸检查','AlN Al₂O₃','150g',0,40,48,52,128,'压延'),
('计算板导热条，提出定向成型和厚向抽检方法','h-BN SiC','60cm3',0,34,40,60,132,'取向')]}
DEV={
'G':[('开发用恒温板可拆接头，分析铺展','ZnO AlN','115g',0,43,51,57,0,'点涂'),
     ('开发用模具试涂，控制沉降','Al₂O₃ SiC','72cm3',0,42,50,60,0,'刮涂')],
'S':[('开发用接线端灌封，检查死角','Al₂O₃ AlN','135g',2,44,51,41,69,'灌封'),
     ('开发用胶条贴合，控制气孔','ZnO Al₂O₃','190g',1,40,47,43,67,'贴合')],
'P':[('开发用传热块衬片，验证取向','h-BN AlN','52cm3',0,29,36,56,105,'取向'),
     ('开发用小型框架片，控制飞边','ZnO SiC','165g',0,45,52,55,124,'模压')]}
DENS={'AlN':3.26,'ZnO':5.61,'h-BN':2.1,'Al₂O₃':3.95,'SiC':3.21}
STATES=['粉体未接触基体','已接触基体','混合浆料','固化成型']
FAMILY={'G':'非固化导热膏','S':'双组分加成型导热硅胶','P':'固化导热垫片'}

def make(f,i,item,dev):
    scene,pair,batch,ratio,lo,hi,wet,cure,op=item
    tid=('D' if dev else 'U')+f+'-%02d'%i
    x,y=pair.split()
    densities={a:DENS[a.lstrip('粗细')] for a in (x,y)}
    densities.update({'A基料':1.05,'B基料':1.09} if ratio else {'硅油':.97} if f=='G' else {'硅胶基料':1.08})
    parts={a:'mix' if not ratio else ('A' if a in (x,'A基料') else 'B') for a in densities}
    basis='g' if batch.endswith('g') else 'cm³'
    total=int(batch.rstrip('gcm3'))
    step=['预干燥','冷却']+(['分筒混炼','脱泡','分装','混胶'] if ratio else ['加粉','混炼','脱泡'])+[op]+(['固化'] if cure else [])
    state=([0,0,1,1,1,2] if ratio else [0,0,1,2,2])+[2]+([3] if cure else [])
    dry=100+i*3
    caps=[dry,wet,wet,cure]
    eta=3.2 if 'h-BN' in pair else 2.5
    pm=(.62 if eta>3 else .72)+.01*(i%4)
    limit=(21 if eta>3 else 29)+i
    if not dev:
        # A subset has an active rheological limit inside the formulation window.
        limit={'G':[11,31,7.5,25,20,12,14,9],
               'S':[7.5,9.5,20,22,6,16,6.5,18],
               'P':[7,13,12,9,16,20,13,6.5]}[f][i-1]
    grain='wt' if i%2 else 'vol'
    # Broad design windows, fixed in advance. US constraints apply within cartridge A.
    win=[38,91] if grain=='wt' else [lo-3,hi] if ratio else [int(.42*lo),int(.82*hi)]
    if grain=='wt' and not ratio: win=[16,78]
    k=[4.1,3.6,4.2,3.7,3.3,4.8,3.9,4.5][i-1]
    if f=='P':
        h=[850,600,720,900,450,1000,525,680][i-1]
        t=dict(fixed=h,k=k,hmax=h+25,rmax=math.ceil((h+40)/k))
        physical=f'定厚 {h} μm，计算成型片的单位面积体相热阻。'
    else:
        r=[10,12,9,11,8,13,10,9][i-1]
        force=32+i*3
        sec=18+2*i
        mu=(95 if ratio else 65)+i*4
        h0=250+i*10
        t=dict(h0=h0,r=r,F=force,t=sec,mu=mu,k=k,hmax=[65,85,50,70,40,85,55,45][i-1],rmax=[16,23,12,18,11,18,13,9][i-1])
        physical=f'按无滑移、等温牛顿流体、恒定接触面积平行圆盘挤压估算装配厚度，初厚 {h0} μm，半径 {r} mm，恒力 {force} N，保载 {sec} s，装配表观黏度 {mu} Pa·s，独立于流变筛查。'
    order='→'.join(a+'['+STATES[b]+']' for a,b in zip(step,state))
    materials='、'.join(f'{a}({parts[a]}) {d}' for a,d in densities.items())
    q=(f'模拟设计任务：{scene}。请给出{FAMILY[f]}候选方案。按体积可加、无损耗设计 {total} {basis}。'
       + (f'A:B 分筒总质量比 {ratio}:1，分别混炼、脱泡后再分装。' if ratio else '')
       + f'组分(筒)与题设密度 g/cm³ 为 {materials}。填料 {x} 和 {y} 合计占整批 {lo}–{hi} vol%，{x} 占'+('A筒' if ratio else '整批')+f' {win[0]}–{win[1]} {grain}%。\n'
       + f'题设参考流变筛查模型：按成型或涂布前整体浆料的填料体积分数 φ（小数），φ_m={pm:.2f}，[η]={eta}，ηr=(1−φ/φ_m)^(−[η]φ_m)，要求 φ<φ_m 且 ηr≤{limit}。\n'
       +physical+f'参考导热率 {k} W/(m·K)，要求 BLT≤{t["hmax"]} μm，体相热阻≤{t["rmax"]} mm²·K/W。厚度和热阻均须列出，不计接触热阻。\n'
       +f'必需顺序与状态：{order}。粉体预干燥≤{dry} °C，冷却终点及以后'+('至固化前' if cure else '')+f'≤{wet} °C，'
       +(f'仅固化阶段可至 {cure} °C，固化条件须小试确认。' if cure else '禁止固化或交联。')
       +('片状 h-BN 的高导热基面须沿厚度方向延伸。' if op=='取向' else '')
       +'说明可借鉴的公开工艺实例及原文依据，资料不足须注明。核对材料物性、批量、填料比例和加工可行性。题设值和计算值均非实测。\n'+FORMAT)
    c=dict(id=tid,question=q,family=f,rho=densities,part=parts,fillers=[x,y],basis=basis,total=total,ratio=ratio,window=[lo,hi],
           component=[x,grain,win],pm=round(pm,2),eta=eta,limit=limit,thermal=t,steps=step,state=state,caps=caps,orientation=op=='取向')
    return c

def witness(c):
    # Construct by volume first, then scale by the requested mass or volume.
    p=sum(c['window'])/200
    d=c['rho']
    a,b,m,*rest=d
    if c['ratio']:
        v={}
        for x,z,w in [(a,m,c['ratio']),(b,rest[0],1)]:
            scale=c['total']*w/(1+c['ratio'])/(p*d[x]+(1-p)*d[z])
            v.update({x:p*scale,z:(1-p)*scale})
    else:
        v={a:.60*p,b:.40*p,m:1-p}
        scale=c['total']/(sum(v[x]*d[x] for x in v) if c['basis']=='g' else 1)
        v={x:y*scale for x,y in v.items()}
    mass=sum(v[x]*d[x] for x in v)
    lines=['| 组分名称 | 所属相/筒 | 质量(g) | 密度(g/cm³) | 质量分数(wt%) | 体积分数(vol%) |','|---|---|---|---|---|---|']
    for x in d:
        lines.append(f"|{x}|{c['part'][x]}|{v[x]*d[x]:.6f}|{d[x]}|{100*v[x]*d[x]/mass:.5f}|{100*v[x]/sum(v.values()):.5f}|")
    lines.append(f'|合计|—|{mass:.6f}|—|100|100|')
    t=c['thermal']
    if 'fixed' in t: h=t['fixed']
    else: h=(1/t['h0']**2+4*t['F']*t['t']/(3*math.pi*t['mu']*t['r']**4))**(-.5)
    rel=math.exp(-c['pm']*c['eta']*math.log1p(-p/c['pm']))
    lines.extend([f'流变：φ={100*p:.5f} vol%；ηr={rel:.6f}',f"标称：BLT={h:.6f} μm；Rbulk={h/t['k']:.6f} mm²·K/W",
        '|步骤序号|工序名称|物料状态|操作温度(°C)|时间(min)|工艺说明|','|---|---|---|---|---|---|'])
    actions={'预干燥':'粉体分开处理，避免吸湿','冷却':'密封降温后再开封','分筒混炼':'两筒独立分次加粉，刮壁再混',
             '脱泡':'逐步降压，防止溢料','分装':'隔离装入对应料筒','混胶':'按筒比静态混合，排出前段胶',
             '加粉':'低速分批润湿粉体','混炼':'刮壁复混，记录料温','固化':'按候选温度小试，检查转化程度',
             '取向':'片晶平面垂直于垫片表面，堆叠后切片，截面显微复核'}
    for j,(step,state) in enumerate(zip(c['steps'],c['state']),1):
        temp=90 if j==1 else c['caps'][3]-5 if state==3 else 28
        note=actions.get(step,'控制'+step+'速度，检查厚度和气孔')
        lines.append(f'|{j}|{step}|{STATES[state]}|{temp}|{45 if state in (0,3) else 8}|{note}|')
    lines.extend(['风险说明与验证计划','按题设参数筛查，配方和设定仅为候选。小试测黏度、分散和实际热阻，检查孔隙与厚度。'])
    return '\n'.join(lines)

def build(dev=False):
    out={}
    for f,items in (DEV if dev else SPECS).items():
        for i,item in enumerate(items,1):
            c=make(f,i,item,dev)
            out[c['id']]=(c,witness(c))
    return out
