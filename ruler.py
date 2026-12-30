"""PC fee ruler. Internally count natural ticks, never cumulative spendable DP."""
from functools import lru_cache
from paths import GAME
from costbar import CostBarError
import json
from recovery import MAX_CYCLE, recovery
import time
from plan import level,unpack_action,kind_alias

def display(f,cycle=30):
    return recovery(cycle).phase(f,False)

def matches(f,cycle=30):
    return recovery(cycle).matches(f,False)

def label(frames):
    return ' / '.join('F'+str(x) for x in sorted(set(frames)))

@lru_cache(maxsize=16)
def economy(stage):
    m=level(stage)
    lv=m['levelId'].lower()
    masks={'ALL'}
    if m['stageId'].lower().endswith('#f#'):masks.add('FOUR_STAR')
    file=GAME/'levels'/(lv+'.json') if GAME else None
    if not file or not file.is_file():
        return None,30,99
    data=json.loads(file.read_text(encoding='utf8'))
    options=data['options']
    interval=options['costIncreaseTime']
    for rune in data.get('runes') or []:
        if rune['key']=='global_cost_recovery_mul' and rune.get('difficultyMask','ALL') in masks:
            for entry in rune['blackboard']:
                if entry['key']=='scale':interval*=entry['value']
    return options['initialCost'],round(30*interval),options['maxCost']

def plan_cycle(plan):
    # v0.3.0 saved cycle=30 on every edit, even for slow stages.
    manual=plan.get('cycle',30)
    if not plan.get('external_ruler') and manual!=30:return manual
    return economy(plan['stage'])[1] if 'stage' in plan else 30

def validate_recovery(plan):
    period=plan_cycle(plan)
    if not 2<=period<=MAX_CYCLE:
        raise ValueError(f'关卡回费周期 {period} 帧无法用于精准模式，请使用再部署计时或估时')
    return period

def hint(plan,step):
    if plan.get('clock')=='time':return '实际时间估算，无法辨帧'
    if step.kind=='pulse':return ''
    if step.cd is not None:return '再部署倒计时，约 3 帧同显'
    cycle=validate_recovery(plan)
    if step.dp is not None or step.seconds is not None:
        if step.pct is not None:return '按费用尺当期帧数换算'
        hidden=recovery(cycle).empty_span()
        if step.tick==0:return f'空条可能有 {hidden} 帧同显' if hidden>1 else ''
        if plan.get('external_ruler'):
            if step.tick<hidden:return f'早期费用尺可能从 0 跳至 {hidden}'
            if step.tick>=cycle:return f'需当期至少 {step.tick+1} 帧，执行时核对'
            return ''
        if step.tick==cycle-1:return '早期可能无满条'
        if step.tick<hidden-1:return '该刻度可能始终不可见'
        return ''
    if plan.get('sync','opening')=='relative':
        return '相对起点，现场判定'
    frames=recovery(cycle).matches(step.frame,bool(plan.get('external_ruler')))
    return '同显 '+label(frames) if len(frames)>1 else ''

def fee_only(plan):
    if plan.get('sync')=='anchor':return False
    found=False
    for item in plan.get('actions',[]):
        a=unpack_action(item)
        if kind_alias.get(a['op'],a['op'])=='slow_point':continue
        if kind_alias.get(a['op'],a['op'])=='pulse':
            found=True
            continue
        if not isinstance(a.get('at'),dict) or 'cd' in a['at']:return False
        found=True
    return found

def stage_base(plan):
    base=plan.get('stage_initial_dp',economy(plan['stage'])[0])
    if base is None and 'natural_at_start' not in plan and plan.get('sync','opening')!='anchor' and not fee_only(plan):
        raise ValueError('含帧数的轴需要关卡初始费用。请在轴设置中填写，或标定已知帧、填写已自然回复费用数、配置游戏数据。')
    return base

class Ruler:
    def __init__(self,plan,hud):
        _,_,self.cap=economy(plan['stage'])
        nominal=validate_recovery(plan)
        if hud.dp>=self.cap:raise ValueError('封顶不能辨帧')
        sync=plan.get('sync','opening')
        self.offset=0
        self.external=plan.get('external_ruler',False)
        self.fee_only=fee_only(plan)
        if self.external:
            sample=hud.external
            if sample is None:raise ValueError('等待外部费用尺读数')
            self.model=sample.model
            if not sample.calibrated and sample.period in (nominal,nominal+1):
                self.model=recovery(nominal,sample.model.k)
            if nominal!=30 and abs(sample.period-nominal)>1:
                raise CostBarError(f'此轴预计 {nominal} 帧/费，费用尺报告 {sample.period} 帧。请核对校准和 2606 端口，避免同时运行多份费用尺')
        else:
            self.model=recovery(nominal,hud.scale)
        self.cycle=self.model.nominal
        self.h=hud
        if self.fee_only:
            # Relative progress is only used for liveness and pause checks.
            # Spendable DP cannot tell us how many natural cycles have passed.
            self.progress=0
            self.full_seen=hud.tick==self.cycle-1
            return
        base=stage_base(plan)
        if sync=='anchor':
            f=plan['start_frame']
            if self.model.phase(f,self.external)[1]!=hud.tick:raise ValueError('标定帧与画面条内位置不符')
            choices=self.matches(f)
        else:
            earned=plan['natural_at_start'] if 'natural_at_start' in plan else hud.dp-base
            if type(earned)!=int or earned<0:raise ValueError('费用与开局不符，中途接入请选已知帧标定')
            choices=self.model.candidates(earned,hud.tick,self.external)
            if not choices:raise ValueError('没有对应帧，核对起点自然回费数和费用尺')
            if sync=='relative':
                if len(choices)>1:raise ValueError('相对起点有多帧同显，请在非空条位置同步')
                self.offset=plan.get('start_frame',0)-choices[0]
            elif sync!='opening':raise ValueError('未知同步模式')
        self.absolute=choices

    def matches(self,f):
        return self.model.matches(f,self.external)

    @property
    def period(self):
        return self.h.external.period if self.external else self.cycle

    @property
    def frames(self):
        if self.fee_only:
            if self.external:
                span=self.h.external.span
            elif self.h.tick==0:
                span=max(1,self.model.empty_span()-int(self.full_seen))
            else:span=1
            return tuple(range(self.progress,self.progress+span))
        return tuple(f+self.offset for f in self.absolute)

    def observe(self,h):
        if h.dp>=self.cap:raise RuntimeError('费用封顶，无法辨帧')
        if self.external:
            advance=h.external.advance(self.h.external)
        if self.fee_only:
            if not self.external:advance=(h.tick-self.h.tick)%self.cycle
            if advance>16:raise RuntimeError(f'费用尺不连续 {self.h.tick} → {h.tick}，停止执行')
            self.progress+=advance
            self.full_seen |= h.tick==self.cycle-1
            self.h=h
            return
        opts=[f for f in range(self.absolute[0],self.absolute[-1]+17)
              if self.model.phase(f,self.external)[1]==h.tick]
        if not opts:raise RuntimeError(f'费用尺不连续 {self.h.tick} → {h.tick}，停止推算')
        self.absolute=tuple(opts)
        self.h=h

    def distance(self,a):
        if a.seconds is not None:
            sample=self.h.external
            now=sample.elapsed
            start=a.seconds*30
            end=start+30
            if start<=now<end and sample.tick==a.tick:return 0
            # The current cycle origin is known even when the global timer
            # has been adjusted. Only forecast beyond it for approach speed.
            origin=now-sample.tick
            target=origin+a.tick
            if a.tick<sample.period and max(start,now)<target<end:
                return target-now
            following=origin+sample.period+a.tick
            if following>=end:
                raise CostBarError(f'{a.when} 已错过或该秒内无此刻度，当前费用尺 {now//30}s{sample.tick}，未确认')
            return max(start,following)-now
        if a.dp is None:
            if a.frame in self.frames:return 0
            return a.frame-self.frames[-1]
        if self.external:
            # Use the actual cycle for the last approach and confirmation.
            # Later cycles are estimates until the next live observation.
            period=self.period
            diff=a.dp-self.h.dp
            tick=a.tick_for(period)
            if diff<0:return (tick-self.h.tick)%period or period
            if diff>0:return period-self.h.tick+(diff-1)*self.cycle+a.tick_for(self.cycle)
            if tick>=period:
                raise CostBarError(f'{a.when} 不在费用尺当前 {period} 帧周期内')
            return tick-self.h.tick
        if self.h.dp>a.dp:
            # A passive drain may occur at any phase. A matching tick alone is never zero.
            return (a.tick-self.h.tick)%self.cycle or self.cycle
        if self.fee_only:
            return a.distance(None,self.h,self.cycle)
        paid=self.model.phase(self.absolute[-1],False)[0]+a.dp-self.h.dp
        targets=self.model.candidates(paid,a.tick,False)
        if not targets:raise RuntimeError(f'{a.when} 在本段没有对应显示帧')
        if set(self.absolute).intersection(targets):return 0
        return targets[0]-self.absolute[-1]

class Estimate:
    """Explicit opt-in when the HUD offers no clock. Never produces verification."""
    def __init__(self,plan,h):
        self.h=h
        self.position=plan.get('start_frame',0)
        self.rate=0
        self.last=time.perf_counter()
    def observe(self,h):self.h=h
    @property
    def frames(self):
        return (round(self.position+(time.perf_counter()-self.last)*self.rate),)
    def _rate(self,rate):
        now=time.perf_counter()
        self.position+=(now-self.last)*self.rate
        self.last=now
        self.rate=rate
    def switch(self,paused):self._rate(0 if paused else 30)
    def slow(self):self._rate(6)
    def distance(self,a):
        return a.frame-self.frames[0] if a.dp is None else 30*abs(a.dp-self.h.dp)
