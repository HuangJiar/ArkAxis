"""Read ArkLab actions. Normalized XY are independent of client DPI."""
import math, json
from pathlib import Path
from dataclasses import dataclass
from functools import lru_cache

from paths import ROOT,RESOURCE
DEPLOY_LEAD=5
TILES=RESOURCE/'Arknights-Tile-Pos'
DIR={'R':(1,0),'L':(-1,0),'U':(0,-1),'D':(0,1),'N':(0,0)}
kind_alias={'部署':'deploy','技能':'skill','撤退':'retreat','子弹时间选点修改':'slow_point'}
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
    options=list(TILES.glob(stage+'-*.json'))
    if not options and stage[0].isdigit(): options=list(TILES.glob('main_'+'-'.join(s.zfill(2) for s in stage.split('-'))+'-*.json'))
    if not options:
        for sid in sorted(codes().get(stage.upper(),[])):
            options.extend(TILES.glob(sid+'-*.json'))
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
    @property
    def slow_lead(self):
        return self.lead or 24
    @property
    def slow_label(self):
        return f'场上 {self.slow_tile}' if self.slow_tile else '底栏最右头像'
    @property
    def target(self):
        return self.name or f'格位 {self.tile}'
    @property
    def when(self):
        if self.kind=='slow_point':return '从下步起'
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

def compile_plan(plan, require=True):
    for key in ('practice','allow_ambiguous','check_ready','pause_end'):
        if key in plan and type(plan[key]) is not bool:
            raise ValueError(f'{key} 必须是 JSON 布尔值 true 或 false')
    integer(plan.get('late',0),0,10)
    integer(plan.get('deploy_lead',DEPLOY_LEAD),1,10)
    integer(plan.get('timeout',240),1,7200)
    m=level(plan['stage'])
    if not isinstance(plan.get('actions'),list) or not plan['actions']:raise ValueError('轴为空')
    cycle=integer(plan.get('cycle',30),2,180)
    speed=plan.get('clock','bar')
    if speed not in ('bar','time'):raise ValueError('clock 需为 bar 或 time')
    integer(plan.get('start_frame',0))
    if 'stage_initial_dp' in plan:integer(plan['stage_initial_dp'],0,99)
    active=dict(plan.get('on_field',{}))
    deployed=set(active)
    steps=[]
    previous=-1
    slow_tile,slow_point=(),RIGHTMOST
    for idx,item in enumerate(plan['actions'],1):
        try:
            opts=unpack_action(item)
            kind=opts['op'];name=opts.get('name','')
            kind=kind_alias.get(kind,kind)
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
            if not isinstance(name,str):raise ValueError('干员名应为文本')
            if not name.strip():name=''
            if kind not in ('deploy','skill','retreat'):raise ValueError('未知动作')
            if isinstance(when,dict):
                dp=integer(when['dp'],0,99)
                if 'pct' in when:
                    v=when['pct']
                    if not 0<=v<100:raise ValueError('百分比范围 0～99.99')
                    tick=round(v*(cycle-1)/100)
                else:tick=integer(when.get('tick',0),0,cycle-1)
                frame=None
            else:
                dp=None;tick=0;frame=integer(when)
                if frame<previous:raise ValueError('帧数不能倒退')
                previous=frame
            lead=integer(opts.get('lead',plan.get('lead',0)),0,60)
            if 0<lead<9:raise ValueError('选人提前量应为 0 或 9～60')
            face='N';cost=None
            if kind=='deploy':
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
                if card is None and require:raise ValueError('需要设定 '+name+' 的底栏卡位')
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
            steps.append(Action(name,kind,tuple(tile),face,frame,dp,tick,lead,path,cost,early,slow_tile,slow_point))
        except (ValueError,KeyError,TypeError) as exc:
            raise ValueError(f'第 {idx} 步：{exc}') from exc
    if require and all(a.kind=='slow_point' for a in steps):raise ValueError('轴中缺少战斗操作')
    return steps

