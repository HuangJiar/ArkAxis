"""Read ArkLab actions. Normalized XY are independent of client DPI."""
import math, json
from pathlib import Path
from dataclasses import dataclass
from functools import lru_cache

from paths import ROOT,RESOURCE
from recovery import MAX_CYCLE
DEPLOY_LEAD=5
TILES=RESOURCE/'Arknights-Tile-Pos'
DIR={'R':(1,0),'L':(-1,0),'U':(0,-1),'D':(0,1),'N':(0,0)}
kind_alias={'过1帧':'pulse','空操作':'wait','部署':'deploy','技能':'skill','撤退':'retreat','子弹时间选点修改':'slow_point'}
RIGHTMOST=(.954,.924)
face_alias=dict(zip('右左上下无','RLUDN'))

@lru_cache(maxsize=1)
def codes():
    table={}
    overview=TILES/'overview.json'
    if overview.is_file():
        stages=json.loads(overview.read_text(encoding='utf-8-sig')).values()
    else:
        stages=(json.loads(f.read_text(encoding='utf-8-sig')) for f in TILES.glob('*.json'))
    for s in stages:
        if s.get('code') and '#' not in s['stageId']:
            table.setdefault(s['code'].upper(),set()).add(s['stageId'])
    return table

@lru_cache(maxsize=32)
def level(stage):
    if not stage or any(c in stage for c in r'/\*?[]:'): raise ValueError('关卡编号错误')
    # Prefer stable stage IDs over ambiguous activity codes.
    if not TILES.is_dir():raise ValueError('请在路径设置中指定 MAA 安装目录')
    stage=stage.strip()
    if not stage:raise ValueError('关卡编号错误')
    tough=stage.startswith('磨难') or stage.endswith('磨难')
    code=stage.removeprefix('磨难').removesuffix('磨难').strip().upper()
    options=[] if tough else list(TILES.glob(stage+'-*.json'))
    if not options:
        challenge=code.endswith('#F#')
        ids=codes().get(code.removesuffix('#F#'),set())
        # Display codes and internal indices diverge, e.g. 12-17 is 12-15.
        if tough:ids={sid for sid in ids if sid.startswith('tough_')}
        elif code[0:1].isdigit():
            normal={sid for sid in ids if sid.startswith('main_')}
            if normal:ids=normal
        for sid in sorted(ids):
            if challenge:sid+='#f#'
            options.extend(TILES.glob(sid+'-*.json'))
    if not options and not tough and stage[0].isdigit():
        options=list(TILES.glob('main_'+'-'.join(s.zfill(2) for s in stage.split('-'))+'-*.json'))
    if len(options)!=1:
        raise ValueError('未找到唯一关卡，改用 stageId，例如 main_00-02。候选 '+str([f.stem for f in options[:4]]))
    return json.loads(options[0].read_text(encoding='utf-8-sig'))

def project(m,col,row,side):
    h,w=m['height'],m['width']
    if type(col)!=int or type(row)!=int or not (0<=col<w and 0<=row<h):raise ValueError('格子超出地图')
    tile=m['tiles'][row][col]
    return camera(m,col-(w-1)/2,(h-1)/2-row,-.4*tile['heightType'],side)

def camera(m,x,y,z,side):
    a,b,c=m['view'][int(side)]
    x-=a; y-=b; z-=c
    if side:
        co,si=math.cos(math.radians(10)),math.sin(math.radians(10))
        x,z=co*x+si*z,co*z-si*x
    focal=.5/math.tan(math.radians(20))/(.5*y+math.sqrt(.75)*z)
    return (.5+x*focal*9/16,.5-(math.sqrt(.75)*y-.5*z)*focal)

def coord(p):
    if len(p)!=2 or not all(isinstance(x,(int,float)) and .002<x<.998 for x in p):
        raise ValueError(f'坐标越界 {p}')
    return tuple(p)

@dataclass
class Action:
    name:str
    kind:str
    tile:tuple
    face:str
    frame:int|None
    dp:int|None
    tick:int
    lead:int
    path:list
    cost:int|None
    deploy_lead:int=DEPLOY_LEAD
    slow_tile:tuple=()
    slow_point:tuple=RIGHTMOST
    slow_before:bool=False
    slow_after:bool=False
    step_before:bool=False
    step_after:bool=False
    cd:int|None=None
    skip_deploy_check:bool=False
    skip_retreat_check:bool=False
    pct:float|None=None
    seconds:int|None=None

    def tick_for(self,period):
        return self.tick if self.pct is None else round(self.pct*(period-1)/100)
    @property
    def slow_lead(self):
        return self.lead or 24
    @property
    def slow_label(self):
        return f'场上 {self.slow_tile}' if self.slow_tile else '底栏最右头像'
    @property
    def target(self):
        if self.kind=='pulse':return '过1帧'
        if self.kind=='wait':return '空操作'
        return self.name or f'格位 {self.tile}'
    @property
    def when(self):
        if self.kind=='pulse':return '立即'
        if self.cd is not None:return f'CD{self.cd/10:.1f}'
        if self.kind=='slow_point':return '从下步起'
        if self.seconds is not None:return f'{self.seconds}s{self.tick}'
        if self.pct is not None:return f'{self.dp} 费 + {self.pct:g}%'
        return f'F{self.frame}' if self.dp is None else f'{self.dp} 费 + {self.tick}'
    def distance(self,frame,hud,cycle):
        if self.dp is None:return self.frame-frame
        return (self.dp-hud.dp)*cycle+self.tick-hud.tick

def integer(v,minval=0,maxval=10000000):
    if type(v)!=int or not minval<=v<=maxval:raise ValueError(f'应为 {minval}～{maxval} 的整数，收到 {v}')
    return v

def unpack_action(item):
    if not isinstance(item,list):return item
    when,op,*values=item
    kind=kind_alias.get(op,op)
    if kind=='wait':
        if values:raise ValueError('空操作只需指定时机')
        return dict(at=when,op=kind)
    if kind in ('skill','retreat') and (len(values)==2 or
            len(values)==1 and isinstance(values[0],(list,tuple))):
        return dict(at=when,op=kind,tile=values if len(values)==2 else values[0])
    name,*args=values
    out=dict(at=when,op=kind,name=name)
    if args:
        if kind!='deploy':raise ValueError('技能或撤退填写名字或列、行')
        x,y,face=args
        out.update(tile=[x,y],face=face)
    return out

def deployment_mode(plan):
    if plan.get('clock')=='time':return '部署按估时执行'
    return '子弹时间默认选底栏最右头像'

def resume_plan(plan, index):
    """Build a separate, fee-only run starting at the selected zero-based row."""
    from copy import deepcopy
    actions = plan['actions']
    if not 0 <= index < len(actions):
        raise ValueError('请先选中要续打的操作')
    start = plan.get('_resume', {}).get('first', 1)
    active = dict(plan.get('on_field', {}))
    deployed = set(active) | set(plan.get('_resume', {}).get('deployed', []))
    slow = plan.get('_resume', {}).get('slow_tile')
    hold = plan.get('_resume', {}).get('slow_before',False)
    single = plan.get('_resume', {}).get('step_before',False)
    stop = plan.get('_resume', {}).get('stop')
    end = len(actions)
    found = False
    for i, raw in enumerate(actions):
        item = unpack_action(raw)
        kind = kind_alias.get(item['op'], item['op'])
        if i >= index:
            if kind == 'slow_point':
                continue
            if kind=='pulse':
                found=True
                continue
            if type(item.get('at')) is int:
                end = i
                stop = f"第 {start+i} 步为逻辑帧 F{item['at']}，续打在此步前停止"
                break
            found = True
            continue
        # Only reconstruct state. Earlier cards need not be bound or visible.
        if kind not in ('slow_point','pulse'):
            hold=item.get('slow_after',False)
            single=item.get('step_after',False)
        name = item.get('name','')
        if kind == 'slow_point':
            slow = item.get('tile')
        elif kind == 'deploy':
            active[name] = item['tile']
            deployed.add(name)
        elif kind == 'retreat':
            if name:
                active.pop(name, None)
            elif 'tile' in item:
                active = {n:p for n,p in active.items() if tuple(p)!=tuple(item['tile'])}
    if not found:
        raise ValueError(stop or '所选位置之后没有可执行的费用操作')
    out = deepcopy(dict(plan, actions=actions[index:end], on_field=active,
                        clock='bar', sync='opening', start_frame=0,
                        _resume=dict(first=start+index, slow_tile=slow,
                                     deployed=sorted(deployed), stop=stop, slow_before=hold, step_before=single)))
    for key in ('initial_dp','natural_at_start','stage_initial_dp'):
        out.pop(key,None)
    if stop:
        out['pause_end'] = True
    return out


def uses_cd(plan):
    return any('cd' in at for a in plan.get('actions',[])
               if isinstance(at:=unpack_action(a).get('at'),dict))


def first_step(plan):
    return integer(plan.get('_resume', {}).get('first', 1),1)


def compile_live(plan):
    return compile_plan(plan, allow_names=True)


def compile_plan(plan, require=True, *, allow_names=False):
    for key in ('allow_ambiguous','check_ready','pause_end','external_ruler'):
        if key in plan and type(plan[key]) is not bool:
            raise ValueError(f'{key} 必须是 JSON 布尔值 true 或 false')
    integer(plan.get('late',0),0,10)
    integer(plan.get('deploy_lead',DEPLOY_LEAD),1,10)
    integer(plan.get('timeout',240),1,7200)
    m=level(plan['stage'])
    if not isinstance(plan.get('actions'),list) or not plan['actions']:raise ValueError('轴为空')
    from ruler import plan_cycle
    integer(plan.get('cycle',30),2,MAX_CYCLE)
    cycle=plan_cycle(plan)
    speed=plan.get('clock','bar')
    if speed not in ('bar','time'):raise ValueError('clock 需为 bar 或 time')
    if plan.get('external_ruler') and speed!='bar':
        raise ValueError('接入费用尺需要选择费用尺计时')
    integer(plan.get('start_frame',0))
    if 'stage_initial_dp' in plan:integer(plan['stage_initial_dp'],0,99)
    active=dict(plan.get('on_field',{}))
    deployed=set(active)
    steps=[]
    previous=-1
    slow_tile,slow_point=(),RIGHTMOST
    resume=plan.get('_resume',{})
    if resume:
        if speed!='bar' or plan.get('sync')=='anchor':
            raise ValueError('续打仅支持纯费用轴')
        deployed.update(resume.get('deployed',[]))
        if resume.get('slow_tile') is not None:
            slow_tile=tuple(resume['slow_tile'])
            slow_point=coord(project(m,*slow_tile,False))
    hold=resume.get('slow_before',False)
    single=resume.get('step_before',False)
    for idx,item in enumerate(plan['actions'],first_step(plan)):
        try:
            opts=unpack_action(item)
            kind=opts['op'];name=opts.get('name','')
            kind=kind_alias.get(kind,kind)
            skip=opts.get('skip_deploy_check',False)
            if type(skip) is not bool:raise ValueError('skip_deploy_check 必须是布尔值')
            skip_retreat=opts.get('skip_retreat_check',False)
            if type(skip_retreat) is not bool:raise ValueError('skip_retreat_check 必须是布尔值')
            if skip_retreat and kind!='retreat':raise ValueError('仅撤退操作可跳过撤退确认')
            if skip and kind!='deploy':raise ValueError('仅部署操作可删除部署确认')
            if kind=='pulse':
                if 'at' in opts or speed=='time':raise ValueError('过1帧无需时机，不能使用估时模式')
                steps.append(Action('',kind,(),'N',None,None,0,0,[],None,slow_tile=slow_tile,slow_point=slow_point))
                continue
            if kind=='slow_point':
                if 'at' in opts:raise ValueError('选点修改按顺序生效，无需指定时机')
                if 'tile' in opts:
                    x,y=opts['tile']
                    slow_tile=(x,y)
                    slow_point=coord(project(m,x,y,False))
                else:slow_tile,slow_point=(),RIGHTMOST
                steps.append(Action('',kind,slow_tile,'N',None,None,0,0,[slow_point],None,
                                    slow_tile=slow_tile,slow_point=slow_point))
                continue
            when=opts['at']
            if resume and not isinstance(when,dict):raise ValueError('续打仅支持费用时机')
            if not isinstance(name,str):raise ValueError('干员名应为文本')
            if not name.strip():name=''
            if kind not in ('deploy','skill','retreat','wait'):raise ValueError('未知动作')
            cd=pct=seconds=None
            if isinstance(when,dict) and 'seconds' in when:
                if not plan.get('external_ruler') or speed=='time':
                    raise ValueError('全局秒数时机需要勾选「接入费用尺」并使用费用尺计时')
                if set(when)!={'seconds','tick'}:raise ValueError('全局秒数仅搭配循环刻度，如 13s28')
                seconds=integer(when['seconds'],0,99999)
                tick=integer(when['tick'],0,MAX_CYCLE)
                frame=dp=None
            elif isinstance(when,dict) and 'cd' in when:
                if set(when)!={'cd'} or speed=='time':raise ValueError('再部署计时请单独使用 CD 秒数，不能估时')
                cd=integer(when['cd'],1,999)
                frame=dp=None
                tick=0
            elif isinstance(when,dict):
                dp=integer(when['dp'],0,99)
                if 'pct' in when:
                    v=when['pct']
                    if not 0<=v<100:raise ValueError('百分比范围 0～99.99')
                    tick=round(v*(cycle-1)/100)
                    if plan.get('external_ruler'):pct=v
                # An external cycle is only known after entering battle.
                else:tick=integer(when.get('tick',0),0,MAX_CYCLE if plan.get('external_ruler') else cycle-1)
                frame=None
            else:
                dp=None;tick=0;frame=integer(when)
                if frame<previous:raise ValueError('帧数不能倒退')
                previous=frame
            lead=integer(opts.get('lead',plan.get('lead',0)),0,60)
            if 0<lead<9:raise ValueError('选人提前量应为 0 或 9～60')
            face='N';cost=None
            if kind=='wait':
                if name or 'tile' in opts:raise ValueError('空操作不需要干员或格位')
                tile=()
                path=[]
            elif kind=='deploy':
                if not name:raise ValueError('部署需要干员名或卡片代号')
                x,y=opts['tile'];face=opts['face']
                tile=(x,y)
                face=face_alias.get(face,face)
                if face not in DIR:raise ValueError('朝向须为 R/L/U/D/N')
                if 'slot' in opts:
                    slot=integer(opts['slot'],1,13)
                    n=integer(opts.get('count',10),1,13)
                    if slot>n:raise ValueError('卡号大于本次卡片数')
                    card=(1-(slot-.5)*min(.0926,1/n),.921)
                else:card=opts.get('card',plan.get('cards',{}).get(name))
                if card is None and require:
                    from portraits import known
                    if not allow_names or (name not in plan.get('portraits',{}) and not known(name)):
                        raise ValueError(f'「{name}」缺少头像，请在卡片管理中收录或指定底栏卡位')
                if card is not None and coord(card)[1]<.815:raise ValueError('起点必须在底栏')
                # The panel price describes the first deployment only.
                cost=opts.get('cost')
                if 'cost' not in opts and name not in deployed:
                    cost=plan.get('units',{}).get(name,{}).get('observed',{}).get('cost')
                deployed.add(name)
                if cost is not None:integer(cost,0,99)
                dest=coord(opts.get('drop',project(m,x,y,True)))
                if m['tiles'][y][x]['buildableType']==0 and 'drop' not in opts: raise ValueError('该格不可部署')
                active[name]=tile
                path=[card,dest]
                if face!='N':
                    dx,dy=DIR[face]
                    end=tuple(min(.99,max(.01,f)) for f in (dest[0]+dx*.17,dest[1]+dy*.245))
                    if math.dist(dest,end)<.047:raise ValueError('朝向拖动空间不足')
                    path.append(end)
            else:
                tile=opts.get('tile',active.get(name))
                if tile is None:raise ValueError('请填写目标格位，或指定已有部署记录的干员')
                x,y=tile
                if not name:
                    occupants=[n for n,pos in active.items() if tuple(pos)==(x,y)]
                    if len(occupants)==1:name=occupants[0]
                    elif kind=='retreat':
                        for n in occupants:active.pop(n)
                sign=1 if kind=='skill' else -1
                btn=camera(m,1.31434*sign,-1.31434*sign,-.39679,True)
                path=[coord(opts.get('select',project(m,x,y,False))),coord(opts.get('button',btn))]
                if kind=='retreat':active.pop(name,None)
            early=integer(opts.get('deploy_lead',plan.get('deploy_lead',DEPLOY_LEAD)),1,10)
            after=opts.get('slow_after',False)
            step_after=opts.get('step_after',False)
            if any(type(v) is not bool for v in (hold,single,after,step_after)):
                raise ValueError('slow_after 和 step_after 必须是布尔值')
            if (hold and single) or (after and step_after):
                raise ValueError('保持子弹时间与逐帧过时间不能同时开启')
            if speed=='time' and (hold or single or after or step_after):
                raise ValueError('保持子弹时间和逐帧过时间需要费用尺模式')
            steps.append(Action(name,kind,tuple(tile),face,frame,dp,tick,lead,path,cost,early,
                                slow_tile,slow_point,hold,after,single,step_after,cd,skip_deploy_check=skip,skip_retreat_check=skip_retreat,pct=pct,seconds=seconds))
            hold,single=after,step_after
        except (ValueError,KeyError,TypeError) as exc:
            raise ValueError(f'第 {idx} 步：{exc}') from exc
    timed=[a for a in steps if a.kind not in ('pulse','slow_point')]
    if any(a.cd is not None for a in timed):
        ref=plan.get('cd_reference')
        if ref is not None and (not isinstance(ref,dict) or not all(isinstance(ref.get(k),str) and ref[k] for k in ('name','chip'))):
            raise ValueError('再部署参照无效，请重新指定')
        if any(a.cd is None for a in timed):raise ValueError('再部署计时请单独执行，或从第一条 CD 操作续打')
        if any(a.cd<b.cd for a,b in zip(timed,timed[1:])):raise ValueError('再部署剩余时间应逐步减少')
    if require and all(a.kind=='slow_point' for a in steps):raise ValueError('轴中缺少战斗操作')
    return steps

