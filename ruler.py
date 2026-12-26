"""PC fee ruler. Internally count natural ticks, never cumulative spendable DP."""
from functools import lru_cache
from paths import GAME
from costbar import CostBarError
import json
import struct
import time
from plan import level,unpack_action,kind_alias

def f32(x):
    return struct.unpack('f',struct.pack('f',x))[0]

STEP=f32(.0333333)

@lru_cache(maxsize=8)
def table(cycle):
    # (number of automatic credits, visible mark). Extend lazily.
    def generate():
        period=f32(cycle/30)
        remaining=period
        paid=0
        while True:
            mark=max(0,min(cycle-1,round((period-remaining)/STEP)-1))
            yield paid,mark
            remaining=f32(remaining-STEP)
            if remaining<1.e-5:
                remaining=f32(remaining+period)
                paid+=1
    return [],generate()

def display(f,cycle=30):
    if not 0<=f<=500000:raise ValueError('费用尺范围限于开局后 50 万帧')
    values,source=table(cycle)
    while f>=len(values):values.append(next(source))
    return values[f]

def matches(f,cycle=30):
    key=display(f,cycle)
    return tuple(i for i in range(max(0,f-1),f+2) if display(i,cycle)==key)

def label(frames):
    return ' / '.join('F'+str(x) for x in sorted(set(frames)))

@lru_cache(maxsize=16)
def economy(stage):
    lv=level(stage)['levelId'].lower()
    file=GAME/'levels'/(lv+'.json') if GAME else None
    if not file or not file.is_file():
        return None,30,99
    options=json.loads(file.read_text(encoding='utf8'))['options']
    return options['initialCost'],round(30*options['costIncreaseTime']),options['maxCost']

def phase(f,period,external):
    # Logical-frame axes still use the battle clock. Predict which reading
    # matches an absolute F, without treating the app's own uptime as F.
    earned,mark=display(f,period)
    if external and mark and f>mark and display(f-mark-1,period)==(earned,0):
        mark+=1  # two empty frames at the beginning of this cycle
    return earned,mark

def phase_candidates(earned,mark,period,external=False):
    start=earned*period
    return tuple(i for i in range(max(start-1,0),start+period+3) if phase(i,period,external)==(earned,mark))

def hint(plan,step):
    cycle=plan.get('cycle',30)
    if plan.get('clock')=='time':return '实际时间估算，无法辨帧'
    if step.kind=='pulse':return ''
    if step.cd is not None:return '再部署倒计时，约 3 帧同显'
    if step.dp is not None:
        if step.tick==0:return '空条可能两帧同显'
        if plan.get('external_ruler'):
            if step.tick==1:return '早期费用尺可能从 0 跳至 2'
            if step.tick==cycle:return '仅限 31 帧周期'
            return ''
        if step.tick==cycle-1:return '早期可能无满条'
        return ''
    if plan.get('sync','opening')=='relative':
        return '相对起点，现场判定'
    frames=matches(step.frame,cycle)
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
        self.cycle=plan.get('cycle',30)
        base,period,self.cap=economy(plan['stage'])
        if period!=self.cycle or period!=30:
            raise ValueError(f'当前自然回复周期 {period}，精准模式只校准了每费 30 帧。请改为估时或使用离线模拟')
        if hud.dp>=self.cap:raise ValueError('封顶不能辨帧')
        sync=plan.get('sync','opening')
        self.offset=0
        self.external=plan.get('external_ruler',False)
        if self.external and hud.external is None:raise ValueError('等待外部费用尺读数')
        self.fee_only=fee_only(plan)
        if self.fee_only:
            # Relative HUD progress is used only for liveness and pause checks.
            # No elapsed battle frame can be inferred from spendable DP.
            self.h=hud
            self.progress=0
            self.full_seen=hud.tick==self.cycle-1
            return
        base=stage_base(plan)
        if sync=='anchor':
            f=plan['start_frame']
            if phase(f,self.cycle,self.external)[1]!=hud.tick:raise ValueError('标定帧与画面条内位置不符')
            choices=matches(f)
        else:
            earned=plan['natural_at_start'] if 'natural_at_start' in plan else hud.dp-base
            if type(earned)!=int or earned<0:raise ValueError('费用与开局不符，中途接入请选已知帧标定')
            choices=phase_candidates(earned,hud.tick,self.cycle,self.external)
            if not choices:raise ValueError('没有对应帧，核对起点自然回费数和费用尺')
            if sync=='relative':
                if len(choices)>1:raise ValueError('相对起点有两帧同显，请在非空条位置同步')
                self.offset=plan.get('start_frame',0)-choices[0]
            elif sync!='opening':raise ValueError('未知同步模式')
        self.absolute=choices
        self.h=hud

    @property
    def frames(self):
        if self.fee_only:
            ambiguous=self.h.external.ambiguous if self.external else not self.full_seen and self.h.tick==0
            if ambiguous:return (self.progress,self.progress+1)
            return (self.progress,)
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
        # One capture gap must be much shorter than a full period. The same
        # empty bar can persist across two logical frames, even when paused.
        opts=[f for f in range(self.absolute[0],self.absolute[-1]+17) if phase(f,self.cycle,self.external)[1]==h.tick]
        if not opts:raise RuntimeError(f'费用尺不连续 {self.h.tick} → {h.tick}，停止推算')
        self.absolute=tuple(opts)
        self.h=h

    def distance(self,a):
        if a.dp is None:
            if a.frame in self.frames:return 0
            return a.frame-self.frames[-1]
        if self.external:
            # Match the reported zero-based currentFrame verbatim. Spending
            # changes the displayed DP without resetting the current cycle.
            period=self.h.external.period
            diff=a.dp-self.h.dp
            if diff<0:return (a.tick-self.h.tick)%period or period
            if diff>0:return period-self.h.tick+(diff-1)*self.cycle+a.tick
            if a.tick>=period:
                raise CostBarError(f'{a.when} 不在费用尺当前 {period} 帧周期内')
            return a.tick-self.h.tick
        if self.h.dp>a.dp:
            # A passive drain may occur at any phase. Approach the next
            # matching tick and recheck DP; a matching tick alone is never zero.
            return (a.tick-self.h.tick)%self.cycle or self.cycle
        if self.fee_only:
            return a.distance(None,self.h,self.cycle)
        paid=display(self.absolute[-1])[0]+a.dp-self.h.dp
        if paid<0:raise RuntimeError(f'{a.when} 早于当前可推算的费用范围，无法验证迟到帧数')
        targets=phase_candidates(paid,a.tick,self.cycle)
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
