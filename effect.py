"""Seek the fee ruler, freeze the game, then commit. No blind timed retries."""
from contextlib import nullcontext
import time
import json
from pathlib import Path
import numpy as np
import cv2 as cv
from cards import locate,ready
from hud import Reader,battle_pause_state
from costbar import CostBar,CostBarError,StateMismatch
from ruler import Ruler,label,Estimate,plan_cycle
from cooldown import Cooldown
from plan import level,project,compile_live,uses_cd,first_step, integer,DEPLOY_LEAD

def _dim_controls(im,percentile=90):
    h,w=im.shape[:2]
    return np.percentile(im[int(.05*h):int(.09*h),int(.93*w):int(.96*w),1],percentile)<145

def _dial_edges(im):
    # Perspective tilts the four white edges. Two opposite slopes remain
    # visible even when an edge of the map clips part of the diamond.
    small=cv.resize(im,(960,540),interpolation=cv.INTER_AREA)
    white=cv.inRange(small,(160,160,160),(255,255,255))
    lines=cv.HoughLinesP(white,1,np.pi/180,threshold=35,minLineLength=80,maxLineGap=10)
    if lines is None:return False
    x,y,u,v=lines.reshape(-1,4).T
    dx,dy=u-x,v-y
    diagonal=(abs(dy)>.55*abs(dx)) & (abs(dy)<1.8*abs(dx))
    signs=(dx*dy)[diagonal]
    return bool((signs>0).any() and (signs<0).any())

def _low_hp_panel(im):
    # The HP label slides with the fill. At low HP the right side of
    # the track is empty, but the cyan label with white digits remains.
    h,w=im.shape[:2]
    track=im[round(.458*h):round(.462*h),round(.17*w):round(.282*w)]
    if not track.size:return False
    gray=cv.inRange(track,(28,28,28),(70,70,70))
    if cv.countNonZero(gray)<.85*gray.size:return False
    band=im[round(.468*h):round(.493*h),:round(.24*w)]
    cyan=cv.inRange(band,(185,110,0),(255,210,90))
    digits=cv.inRange(band,(180,175,150),(255,255,255))
    # Require both the background and text in the same label-width window.
    width=round(.074*w)
    def counts(mask):
        sums=np.cumsum(np.count_nonzero(mask,axis=0))
        return sums[width:]-sums[:-width]
    area=width*len(band)
    return bool(((counts(cyan)>.59*area)&(counts(digits)>.025*area)).any())

def selected(im):
    h,w=im.shape[:2]
    a=im[int(.455*h):int(.505*h),:int(w*.29)]
    blue=(a[:,:,0]>90)&(a[:,:,0].astype('int16')-a[:,:,2]>52)
    if (blue[:,:int(w*.22)].mean(axis=1)>.69).any():return True
    if (w,h)==(1280,720):
        # Downsampling softens the HP divider. Require a thin band with
        # several adjacent blue rows and a strong core, not a blue backdrop.
        band=a[:,:int(w*.22)]
        soft=(band[:,:,0]>75)&(band[:,:,0].astype('int16')-band[:,:,2]>40)
        rows=soft.mean(axis=1)>.78
        if 3<=rows.sum()<=9 and (rows[:-2]&rows[1:-1]&rows[2:]).any():
            if blue[:,:band.shape[1]][rows].mean(axis=1).max()>.52:return True
    if _low_hp_panel(im):return True
    # The red cancel button can split the HP divider on left-side drops.
    # Require independent dial evidence before accepting a shorter divider.
    return bool((blue.mean(axis=1)>.48).any() and _dim_controls(im) and _dial_edges(im))

def pointing(im,*,after_drag=False):
    if not selected(im):return False
    if _dim_controls(im):return True
    # A white diamond edge may cross the dimmed controls on top-right drops.
    return after_drag and _dim_controls(im,85) and _dial_edges(im)

def field_hp(im,point,*,side=False):
    # A paused friendly HP bar is a thin cyan strip below the tile centre.
    if im is None:return False
    h,w=im.shape[:2]
    x,y=point
    # After selection the camera tilts and the bar crosses the projected tile.
    low,high=(-.024,.024) if side else (.040,.071)
    band=im[round((y+low)*h):round((y+high)*h),round((x-.038)*w):round((x+.038)*w)]
    if not band.size:return False
    b,g,r=cv.split(band.astype(np.int16))
    mask=(b>75)&(b-r>32)&(g-r>16)&(b>g)
    for left,top,width,height,area in cv.connectedComponentsWithStats(mask.astype(np.uint8))[2][1:]:
        if (.013*w<=width and .002*h<=height<=.011*h and
                width>=4*height and left<.019*w and area>(.45 if side else .65)*width*height):
            return True
    return False

class Seeker:
    meter=None
    holding_hand=False

    def __init__(self,io,plan,log,meter=None):
        from runner import stroke,gestures
        self.io=io
        self.log=log
        self.plan=plan
        self.stroke=stroke
        self.gestures=gestures
        self.reader=Reader(plan_cycle(plan) if plan.get('clock')!='time' else 30)
        self.meter=meter
        self.reader.ignore_bar=uses_cd(plan) or self.meter is not None
        self.r=None
        self.resume_at=None
        self.data=[]
        self.last_change=time.monotonic()
        self.snapshot()
        if not self.h.paused:
            raise ValueError('请先暂停战斗')
        if 'initial_dp' in plan and plan['initial_dp']!=self.h.dp:raise ValueError('起点费用不符')
        self.estimated=plan.get('clock')=='time'
        if uses_cd(plan):
            ref=plan.get('cd_reference')
            self.r=Cooldown(self.im,ref)
            log('再部署参照 '+(ref['name'] if ref else '最右侧冷却卡')+f' · CD{self.r.left/10:.1f}')
        else:
            self.r=Estimate(plan,self.h) if self.estimated else Ruler(plan,self.h)
        log.save('00-start',self.im)
        log('同步 '+self.state())
    def state(self):
        if isinstance(self.r,Cooldown):return f'再部署 CD{self.r.left/10:.1f} · {self.h.dp} 费'
        source=f'外部费用尺（全局 {self.h.external.elapsed//30}s，本周期 {self.h.external.period} 帧）' if self.meter else '费用尺'
        if getattr(self.r,'fee_only',False) is True:
            return f'{source} {self.h.dp}+{self.h.tick}'+(' 可能同显' if len(self.r.frames)>1 else '')
        return ('估算 · 无法辨帧 ' if self.estimated else source+' ' if self.meter else '')+label(self.r.frames)+(' 同显' if len(self.r.frames)>1 else '')+f' · {self.h.dp}+{self.h.tick}'
    def snapshot(self,*,dial=False):
        for attempt in range(3):
            im=self.io.grab(True)
            self.im=im  # Keep the actual failed frame for the stop screenshot.
            if dial:
                # Both drags share one paused sample. The diamond can obscure
                # the play icon and the bar. Read both again after release.
                dp=self.reader.read_cost(im)
                if dp is None:continue
                if dp!=self.h.dp:raise RuntimeError('选择方向期间费用改变')
                return
            h=self.reader.read(im)
            if h:
                if self.meter:
                    try:
                        # Holding a card inside the hand dims the pause button
                        # just like a direction dial. No tile has been targeted.
                        confirmed=(selected(im) and battle_pause_state(im)==h.paused
                                   and (self.holding_hand or not pointing(im)))
                        h=self.meter.read(h,im.shape,confirmed_selection=confirmed)
                    except StateMismatch:
                        if attempt==2:raise
                        continue
                if self.r:
                    # The first grab after resuming or pulsing can also miss a full cycle.
                    since=getattr(self,'resume_at',None) if self.h.paused else self.last_read
                    # External samples carry an elapsed counter. Sample.advance
                    # checks it even across wraps; a slow W need not lose sync.
                    if (not self.estimated and since is not None and time.monotonic()-since>.47
                            and not (self.meter and self.h.paused and h.paused)):
                        raise RuntimeError('运行时采样中断，无法排除费用条整圈丢帧')
                    if isinstance(self.r,Cooldown):
                        old=self.r.left
                        if not self.r.update(im):continue
                        if self.r.left!=old:self.last_change=time.monotonic()
                    else:
                        self.r.observe(h)
                        if h.tick!=self.h.tick:self.last_change=time.monotonic()
                self.h=h;self.last_read=time.monotonic()
                return
        if dial:raise RuntimeError('选择方向期间费用不可读，停止确认')
        if isinstance(getattr(self,'r',None),Cooldown):raise RuntimeError('再部署参照无法唯一追踪或费用不可读，停止确认')
        raise RuntimeError('费用条不可读，停止确认')
    def toggle(self,paused):
        if self.h.paused==paused:return
        if self.estimated:self.r.switch(paused)
        if not paused:self.resume_at=time.monotonic()
        self.io.space(.035)
        if paused:time.sleep(.13)
        for _ in range(8):
            self.snapshot()
            if self.h.paused==paused:
                self.resume_at=None
                if not paused:self.last_change=time.monotonic()
                return
        raise RuntimeError('空格未切换暂停状态，请核对键位')
    def slow_threshold(self,a):
        if a.cd is not None:return 3
        # An empty bar on a 90f stage can jump straight to +4. Pause
        # before that transition, even if the last distinct value was +0.
        if a.dp is not None and isinstance(self.r,Ruler) and self.r.cycle!=30:
            return max(2,len(self.r.frames)+1)
        return 2

    def approach(self,a,threshold):
        if self.r.distance(a)<=threshold:return
        previous=self.h
        self.toggle(False)
        while self.r.distance(a)>threshold:
            previous=self.h
            self.snapshot()
            if self.h.paused:raise RuntimeError('意外暂停')
            if time.monotonic()>self.deadline or (not self.estimated and time.monotonic()-self.last_change>2):
                self.toggle(True)
                raise RuntimeError('等候超时或费用条停滞')
        # A DP change without a wrap means the normal lead may be lost.
        return (a.dp is not None and previous.dp!=self.h.dp and self.h.tick>=previous.tick
                and self.r.distance(a)<threshold)
    def step(self,slow,remaining,*,single=False):
        # A pulse can advance zero or more than one frame. Always re-read it.
        if not self.h.paused:raise RuntimeError('逐步逼近需要暂停')
        self.resume_at=time.monotonic()
        if slow:
            key='R' if single or remaining==1 else 'T'
            self.io.press(ord(key),.040)
            time.sleep(.32)
            self.snapshot()
            self.resume_at=None
            if not self.h.paused:
                self.toggle(True)
                raise RuntimeError(f'AFA {key} 未回到暂停，停止')
            self.log(f'AFA {key} 过帧前差 {remaining} 帧，按后 '+self.state())
            return
        self.io.space(.018)
        if remaining==1:
            # Include key-down/up round trips in the last normal-speed pulse.
            time.sleep(max(.002,.022-(time.monotonic()-self.resume_at)))
        else:time.sleep(.010)
        self.io.space(.034)
        time.sleep(.15)
        self.snapshot()
        self.resume_at=None
        if not self.h.paused:
            self.toggle(True)
            raise RuntimeError('点动未回到暂停，停止')
        self.log(f'点动前差 {remaining} 帧，点动后 '+self.state())
    def reach(self,a,slow):
        if self.estimated:
            self.approach(a,0)
            self.toggle(True)
            if self.r.distance(a)<-integer(self.plan.get('late',0),0,10):
                raise RuntimeError('已错过估计目标，保持暂停')
            return
        if not self.h.paused:
            self.approach(a,2 if slow else a.deploy_lead)
            self.toggle(True)
        self.log('初停 '+self.state()+f'，距目标 {self.r.distance(a)} 帧')
        pulses=0
        while True:
            d=self.r.distance(a)
            if d<=0:break
            if a.cd is not None:
                if not slow or (d>3 and not a.step_before) or pulses>=24 or time.monotonic()>self.deadline:
                    raise RuntimeError('再部署计时未到达目标，保持暂停')
                self.step(True,d,single=True)
                pulses=pulses+1 if self.r.distance(a)==d else 0
                if not selected(self.im) or pointing(self.im):raise RuntimeError('再部署点动后面板异常')
                continue
            if a.step_before:
                if not slow or not self.h.paused:
                    raise RuntimeError('逐帧推进需要在暂停中选人')
                if time.monotonic()>self.deadline:raise RuntimeError('逐帧等待超时，保持暂停')
                if pulses>=24:raise RuntimeError('连续 24 次逐帧点动未见进展，保持暂停')
                prior=self.h.tick
                before=self.r.frames
                self.step(True,d,single=True)
                if not selected(self.im) or pointing(self.im):
                    raise RuntimeError('逐帧点动后选人面板异常，保持暂停')
                pulses=pulses+1 if self.h.tick==prior else 0
                # Zero can cover several frames. Compare the nearest two
                # possible frames, including the native bar's early wrap.
                jumped=self.r.frames[0]-before[-1]>1
                if self.r.fee_only and not self.meter and (prior,self.h.tick)==(self.r.cycle-2,0):
                    jumped=False
                if jumped:
                    raise RuntimeError('逐帧点动检测到跨帧，保持暂停')
                continue
            if slow and a.dp is not None and d>self.slow_threshold(a):
                # A debit can move the target away again during a T/R pulse.
                if time.monotonic()>self.deadline:raise RuntimeError('等待费用变化超时，保持暂停')
                self.toggle(False)
                self.wait_slow(a)
                if not selected(self.im) or pointing(self.im):
                    raise RuntimeError('等待费用变化时选中面板异常，保持暂停')
                pulses=0
                continue
            if d>12 or pulses>=24:raise RuntimeError('暂停点与目标相距过远或过帧无进展')
            pulses+=1
            self.step(slow,d)
            if slow and (not selected(self.im) or pointing(self.im)):
                raise RuntimeError('点动后选人面板消失或进入方向盘，保持暂停')
        d=self.r.distance(a)
        if (a.cd is not None and d!=0) or d>0 or d < -integer(self.plan.get('late',0),0,10):
            raise RuntimeError(f'错过目标 {a.when}，当前 {self.state()}，未确认')
        if len(self.r.frames)>1:
            self.log('不可分辨：'+self.state())
            if not self.plan.get('allow_ambiguous',False):
                raise RuntimeError('目标同显，默认保留暂停，请改轴或显式允许同显确认')
    def bind(self,a):
        if a.name in self.plan.get('portraits',{}):
            a.path[0],score=locate(self.im,self.plan['portraits'][a.name])
            self.log(f'{a.name} 头像匹配 {score:.2f}')
        elif a.path[0] is None:
            from portraits import resolve
            a.path[0],score=resolve(self.im,a.name)
            self.log(f'按名部署「{a.name}」匹配 {score:.2f}')
    def wait_slow(self,a):
        mark=self.r.frames[-1]
        start=self.last_read
        while self.r.distance(a)>self.slow_threshold(a):
            if self.h.paused:raise RuntimeError('减速期间意外暂停')
            if time.monotonic()>self.deadline or time.monotonic()-self.last_change>2:
                self.toggle(True)
                raise RuntimeError('减速期间费用尺停滞')
            self.snapshot()
            if self.last_read-start>.24 and self.r.frames[-1]-mark>12*(self.last_read-start)+1:
                self.toggle(True)
                raise RuntimeError('未检测到减速，请核对选点，已停止')
        elapsed=self.last_read-start
        count=self.r.frames[-1]-mark
        observed=(self.h.dp,self.h.tick)
        self.toggle(True)
        self.log(f'子弹时间 {elapsed:.3f} 秒推进 {count} 帧，发出暂停时 {observed[0]}+{observed[1]}，暂停后 '+self.state())
    def approach_slow(self,a):
        jumped=self.approach(a,a.slow_lead)
        # A skill refund can put us inside the lead window in one sample.
        # Pause before the hand drag consumes the remaining frames.
        if jumped is True:
            self.toggle(True)
            gap=self.r.distance(a)
            self.log(f'费用突变或接近目标，先暂停，剩余 {gap} 帧 '+self.state())
            if gap<0:raise RuntimeError(f'错过目标 {a.when}，保持暂停')
            if gap>0:
                self.select_paused(a,gap)
                return a.kind!='deploy'
            return False
        point=a.slow_point
        self.log(f'子弹时间选点 {a.slow_label} ({point[0]:.4f}, {point[1]:.4f}) 提前量 {a.slow_lead}，实际剩余 {self.r.distance(a)} 帧 '+self.state())
        self.toggle(False)
        if a.slow_tile:
            self.stroke(self.io,point,ms=34,rest=190)
            self.snapshot()
            if not selected(self.im) or pointing(self.im):
                self.toggle(True)
                raise RuntimeError('未选中场上减速干员，已暂停')
            self.wait_slow(a)
            before=self.r.frames,self.h.dp,self.h.tick
            if not self.h.paused or not selected(self.im) or pointing(self.im):
                raise RuntimeError('暂停后未识别场上面板，停止')
        else:
            # Keep the pointer inside the hand, away from any deployment tile.
            try:
                self.io.send('down',point)
                time.sleep(.045)
                self.io.send('move',(point[0],.855))
                self.holding_hand=True
                time.sleep(.085)
                self.snapshot()
                self.log.save(f'hold-{self.r.frames[-1]}',self.im)
                # A drag can fail to open the hand panel. Release in the hand
                # before trying a single tap, only while there is time to do so.
                retry=not selected(self.im) and self.r.distance(a)>=12 and not self.h.paused
                if not retry:
                    self.wait_slow(a)
                    before=self.r.frames,self.h.dp,self.h.tick
                self.io.send('move',point)
                if not retry:time.sleep(.05)
            finally:
                self.holding_hand=False
                self.io.release()
            if retry:
                time.sleep(.08)
                self.snapshot()
                if self.h.paused:raise RuntimeError('等待底栏选中时意外暂停')
                if not selected(self.im) and self.r.distance(a)>=9:
                    self.log('按住未见面板，原位单击一次 '+self.state())
                    self.stroke(self.io,point,ms=45,rest=125)
                    self.snapshot()
                    self.log.save(f'tap-{self.r.frames[-1]}',self.im)
                self.wait_slow(a)
                before=self.r.frames,self.h.dp,self.h.tick
            time.sleep(.22)
            self.snapshot()
        if not self.h.paused or before!=(self.r.frames,self.h.dp,self.h.tick) or pointing(self.im):
            raise RuntimeError('减速结束时暂停、时间或面板异常，未确认')
        if self.r.distance(a)>0:
            if not selected(self.im):
                self.afa_tap(point,'重新选中减速点')
            if not selected(self.im) or pointing(self.im):
                raise RuntimeError('未确认子弹时间面板，停止过帧')
            self.reach(a,True)
            before=self.r.frames,self.h.dp,self.h.tick
        if self.r.distance(a)<0:
            raise RuntimeError(f'错过目标 {a.when}，当前 {self.state()}，保持暂停')
        if selected(self.im):self.clear_slow_panel(a)
        self.log.save(f'release-{self.r.frames[-1]}',self.im)
        if not self.h.paused or selected(self.im) or pointing(self.im):
            raise RuntimeError('退出子弹时间后未回到普通暂停画面，停止')
        if before!=(self.r.frames,self.h.dp,self.h.tick):
            raise RuntimeError('退出子弹时间时帧或费用改变，未确认')
    def acceptable_frame(self,a):
        if len(self.r.frames)==1:return True
        if not self.plan.get('allow_ambiguous',False) or self.h.tick!=0:return False
        if a.seconds is not None:
            sample=self.h.external
            return sample is not None and sample.elapsed//30==a.seconds and a.tick==0
        return a.dp is not None and self.h.dp==a.dp and a.tick_for(self.r.period)==0

    def clear_slow_panel(self,a):
        if not self.h.paused or pointing(self.im) or (a is not None and (self.r.distance(a)!=0 or not self.acceptable_frame(a))):
            raise RuntimeError('未确认目标暂停帧或存在方向盘，不执行右侧 W')
        before=self.r.frames,self.h.dp,self.h.tick
        self.log.save(f'panel-{self.r.frames[-1]}',self.im)
        # Let the pause transition settle. Only retry a dismissal if the
        # original portrait is still present at exactly the same paused tick.
        def portrait():
            h,w=self.im.shape[:2]
            return self.im[int(.18*h):int(.44*h):4,:int(.19*w):4].astype(np.int16)
        def recheck(delay):
            time.sleep(delay)
            self.snapshot()
            if not self.h.paused or before!=(self.r.frames,self.h.dp,self.h.tick) or pointing(self.im):
                raise RuntimeError('等待立绘消失时暂停、时间、费用或面板改变，停止')
            return selected(self.im)
        if not recheck(.55):return
        original=portrait()
        for attempt,point in enumerate(((.982,.46),(.978,.38)),1):
            if attempt==2:
                if not recheck(.6):return
                if np.abs(original-portrait()).mean()>4:
                    raise RuntimeError('立绘已变化，不重复退出选中')
            self.afa_tap(point,f'右侧退出选中 #{attempt}',dismiss=True)
            self.log.save(f'dismiss-{before[0][0]}-{attempt}',self.im)
            for _ in range(4):
                if not selected(self.im) or not recheck(.075):return
        raise RuntimeError('右侧 W 后面板仍在，未继续')
    def afa_tap(self,point,reason,*,dismiss=False):
        before=self.r.frames,self.h.dp,self.h.tick
        self.resume_at=self.io.afa_select(point,hold=.10) if dismiss else self.io.afa_select(point)
        time.sleep(.18)
        self.io.center()
        self.snapshot()
        self.resume_at=None
        origin=f'{before[1]}+{before[2]}' if getattr(self.r,'fee_only',False) is True else label(before[0])
        self.log(f'AFA W {reason} {point}，{origin} → '+self.state())
        if not self.h.paused:
            self.toggle(True)
            raise RuntimeError(reason+'未回到暂停，已停止')
        if before!=(self.r.frames,self.h.dp,self.h.tick):
            raise RuntimeError(reason+'期间时间或费用改变，未确认 '+self.state())
        time.sleep(.12)
        self.snapshot()
        if not self.h.paused or before!=(self.r.frames,self.h.dp,self.h.tick):
            raise RuntimeError(reason+'期间时间或费用改变，未确认 '+self.state())
    def select_same_frame(self,a):
        self.select_paused(a,0)

    def select_paused(self,a,gap):
        """Enter bullet time using W before the first pulse, still paused."""
        before=self.r.frames
        dp=self.h.dp
        # Spending and panel fade-out are asynchronous even under pause.
        for _ in range(5):
            time.sleep(.09)
            self.snapshot()
            if not self.h.paused or self.r.frames!=before or self.h.dp!=dp:
                raise RuntimeError('等待面板关闭期间时间或费用改变，未选人')
            if not selected(self.im):break
        if (gap==0 and not self.acceptable_frame(a)) or not self.h.paused or selected(self.im):
            raise RuntimeError('同帧选人需要已确认时机、已暂停且未打开面板')
        point=a.slow_point if a.kind in ('deploy','wait') else a.path[0]
        if a.kind=='retreat' and not a.skip_retreat_check:
            self.retreat_hp=field_hp(self.im,point)
        self.afa_tap(point,'同帧选人' if gap==0 else f'提前 {gap} 帧暂停选人')
        if self.r.distance(a)!=gap:raise RuntimeError('暂停选人期间目标间隔变化，未确认')
        if not selected(self.im) or pointing(self.im):
            raise RuntimeError('未识别到选人面板，请检查 AFA 是否运行且 W 绑定暂停选中，未确认')
        if gap:
            self.log(f'已暂停选中，子弹时间剩余 {gap} 帧 '+self.state())
            if gap>self.slow_threshold(a) and not a.step_before:
                self.toggle(False)
                self.wait_slow(a)
                if not selected(self.im) or pointing(self.im):
                    raise RuntimeError('减速后选中面板异常，保持暂停')
            self.reach(a,True)
            if a.kind in ('deploy','wait'):
                self.clear_slow_panel(a)
                return
        # A skill can become ready on the very last pulse.
        self.check_skill_ready(a)

    def check_skill_ready(self,a):
        if a.kind!='skill' or not self.plan.get('check_ready',True):return
        button=a.path[1]
        if ready(self.im,button):return
        if self.h.paused and self.io.clear_ready_pointer(button):
            before=self.r.frames,self.h.dp,self.h.tick
            time.sleep(.08)
            self.snapshot()
            if not self.h.paused or before!=(self.r.frames,self.h.dp,self.h.tick):
                raise RuntimeError('移开鼠标复查 READY 时暂停、时间或费用改变，未开技能')
            if not selected(self.im) or pointing(self.im):
                raise RuntimeError('复查 READY 时选人面板异常，未开技能')
            if ready(self.im,button):
                self.log('移开鼠标后确认 READY')
                return
        raise RuntimeError('目标帧未见 READY，未开技能')
    def pulse_once(self,i,a):
        if not self.h.paused:raise RuntimeError('过1帧需要暂停')
        if not selected(self.im):
            self.afa_tap(a.slow_point,'过1帧选中减速点')
        if not selected(self.im) or pointing(self.im):raise RuntimeError('未进入子弹时间，未按 T')
        self.io.press(ord('T'),.040)
        time.sleep(.32)
        self.log(f'#{i} 过1帧 · 已按一次 T，不验证推进帧数，不补按')
        self.data.append(dict(step=i,op='pulse',verified=False,accepted=True))
        if hasattr(self.log,'path'):
            (self.log.path/'effects.json').write_text(json.dumps(self.data,ensure_ascii=False,indent=2),encoding='utf8')

    def aim(self,a):
        # A direction dial cannot be paused once opened while running.
        # Move into range first, then perform BOTH drags under pause.
        self.retreat_hp=False
        gap=None if self.estimated else self.r.distance(a)
        falling=a.dp is not None and self.h.dp>a.dp
        if falling:self.log(f'当前 {self.h.dp} 费，等待回落到 {a.when}')
        slowed=gap is not None and gap>a.slow_lead
        if gap is not None and gap>0 and (a.slow_before or a.step_before or gap<=a.slow_lead):
            if a.step_before:self.log('上一步指定逐帧过时间，暂停选人后仅用 AFA R 推进')
            if a.slow_before:self.log('上一步指定持续子弹时间，暂停选人后再推进')
            if not self.h.paused:raise RuntimeError('短间隔操作需要从暂停开始')
            self.select_paused(a,gap)
            if a.kind!='deploy':return
            slowed=True
        elif slowed and self.approach_slow(a):return
        if a.kind=='wait':
            self.reach(a,False)
            return
        if a.kind=='deploy':
            if not slowed:self.approach(a,3 if self.estimated else a.deploy_lead)
            self.reach(a,False)
            if a.cost and self.h.dp<a.cost:raise RuntimeError('费用不足')
            self.bind(a)
            if len(a.path)>2:
                if not self.h.paused:raise RuntimeError('拖卡前未暂停，停止部署')
                self.stroke(self.io,*self.gestures(a)[0])
                self.snapshot(dial=True)
                if not pointing(self.im,after_drag=True):
                    raise RuntimeError(f'未确认方向盘，目标格 {a.tile}，面板={selected(self.im)}，控件变暗={_dim_controls(self.im)}，白色斜边={_dial_edges(self.im)}，停止')
        else:
            if slowed:
                self.reach(a,False)
                if self.r.distance(a)!=0:
                    raise RuntimeError('已错过同帧选人目标，保持暂停')
            # The PC client ignores attempts to select a field unit while paused.
            if not self.estimated and self.r.distance(a)==0 and self.h.paused:
                return self.select_same_frame(a)
            lead=a.slow_lead
            if self.r.distance(a)+self.plan.get('late',0)<=0:
                raise RuntimeError('目标已到或已过，来不及提前选人，保持暂停')
            self.approach(a,lead)
            self.toggle(False)
            if self.estimated:self.r.slow()
            self.stroke(self.io,a.path[0],ms=34,rest=190)
            self.snapshot()
            if not selected(self.im):
                self.toggle(True)
                raise RuntimeError('未选中目标，已暂停')
            self.log('进入子弹时间 '+self.state())
            self.reach(a,True)
            self.check_skill_ready(a)
    def commit(self,i,a):
        if not self.h.paused:raise RuntimeError('禁止在运行中提交')
        self.log.save(f'{i:02}-select',self.im)
        pre=self.h
        selection=self.im
        frames=list(self.r.frames)
        self.log(f'#{i} {a.kind} {a.target} 目标 {a.when}，暂停确认 '+self.state())
        skip=(a.kind=='deploy' and a.skip_deploy_check) or (a.kind=='retreat' and a.skip_retreat_check)
        if a.kind!='wait':
            self.stroke(self.io,*self.gestures(a)[-1][:3])
            # Still refresh the HUD for the next action after the hand settles.
            for _ in range(1 if skip else 6):
                time.sleep(.18 if skip else .050)
                self.snapshot()
                if not self.h.paused or self.h.tick!=pre.tick or (a.cd is not None and self.r.left!=a.cd):
                    raise RuntimeError('确认期间时间发生变化，无法核实生效帧')
                if a.kind=='deploy' and pre.dp>self.h.dp:break
                if a.kind=='retreat' and self.h.dp>pre.dp:break
                if a.kind=='skill' and not selected(self.im):break
        self.log.save(f'{i:02}-after',self.im)
        if a.kind=='wait':
            ok=self.r.distance(a)==0
            evidence='空操作，保持暂停'
        elif skip:
            ok=True
            action='部署' if a.kind=='deploy' else '撤退'
            evidence=f'已跳过{action}确认，未核实{action}结果（费用 {pre.dp} → {self.h.dp}）'
        elif a.kind=='deploy':
            ok=pre.dp>self.h.dp and (a.cost is None or pre.dp-self.h.dp==a.cost)
            evidence=f'扣费 {pre.dp-self.h.dp}'
        elif a.kind=='retreat':
            ok=self.h.dp>pre.dp
            evidence=f'返费 {self.h.dp-pre.dp}'
            if self.h.dp==pre.dp and not selected(self.im) and not field_hp(self.im,a.path[0]):
                ok=getattr(self,'retreat_hp',False)
                # Damage may occur after early selection. Check the last
                # paused frame using the tilted camera only for zero refunds.
                if not ok and selected(selection) and not pointing(selection):
                    point=project(level(self.plan['stage']),*a.tile,True)
                    ok=field_hp(selection,point,side=True)
                if ok:evidence='返费 0，选人面板关闭且目标格血条消失'
        else:
            ok=not selected(self.im)
            evidence='技能面板关闭，内部结算帧未独立验证' if ok else '技能面板仍打开'
        delta=[f-a.frame for f in frames] if a.frame is not None and not self.estimated else None
        by_fee=getattr(self.r,"fee_only",False) is True or a.cd is not None
        record=dict(step=i,op=a.kind,name=a.name,tile=a.tile,target=a.when,confirmation=None if self.estimated or by_fee else frames,
                    estimated=frames[0] if self.estimated else None,ambiguous=len(frames)>1 or self.estimated,
                    observed_dp=[pre.dp,pre.tick],delta=delta,evidence=evidence,
                    verified=bool(ok and not skip and not by_fee and a.kind!='skill' and pre.dp!=self.h.dp and len(frames)==1 and not self.estimated),accepted=bool(ok))
        if self.meter:
            record.update(external_ruler=True,ruler_frame_id=pre.external.frame_id,
                          ruler_period=pre.external.period)
        if skip:
            record[f'skip_{a.kind}_check']=True
            record['confirmation']=None
        if a.cd is not None:record.update(observed_cd=self.r.left,ambiguous=True)
        self.data.append(record)
        if hasattr(self.log,'path'):
            (self.log.path/'effects.json').write_text(json.dumps(self.data,ensure_ascii=False,indent=2),encoding='utf8')
        self.log(f'#{i} {self.state()} {evidence}')
        if not ok:raise RuntimeError('生效证据不足，未继续')

def execute_effects(io,plan,log):
    steps=compile_live(plan)
    source=CostBar() if plan.get('external_ruler') and not uses_cd(plan) else nullcontext()
    with source as meter:
        _execute_steps(io,plan,log,steps,meter)

def _execute_steps(io,plan,log,steps,meter):
    s=Seeker(io,plan,log,meter)
    if meter and s.h.external.calibrated:
        for i,a in enumerate(steps,first_step(plan)):
            if (a.dp is not None or a.seconds is not None) and a.pct is None and a.tick>s.r.cycle:
                raise CostBarError(f'第 {i} 步 {a.when} 超出当前费用尺校准范围（约 {s.r.cycle} 帧/费），尚未操作')
    resume=plan.get('_resume')
    if resume:
        first=next(a for a in steps if a.kind!='slow_point')
        if selected(s.im):raise ValueError('续打前请退出选中面板，并保持游戏暂停')
        if first.kind!='pulse' and s.r.distance(first)<0:raise ValueError(f'续打目标 {first.when} 已过，当前 {s.state()}，尚未操作')
    if s.estimated and any(a.dp is not None and a.tick for a in steps):
        raise ValueError('估时模式不支持条内位置，请用帧或整数费')
    if not s.estimated and not plan.get('allow_ambiguous',False):
        for a in steps:
            if a.frame is not None and a.frame>=s.r.offset:
                candidates=s.r.matches(a.frame-s.r.offset)
                if len(candidates)>1:
                    raise ValueError('同显不可分辨：'+label(f+s.r.offset for f in candidates)+'，尚未操作')
    pulsed=False
    for i,a in enumerate(steps,first_step(plan)):
        if a.kind=='slow_point':
            log(f'#{i} 子弹时间选点修改 → {a.slow_label}')
            continue
        s.deadline=time.monotonic()+integer(plan.get('timeout',240),1,7200)
        log(f'#{i} 准备 {a.target} · 目标生效 {a.when}')
        log.save(f'{i:02}-before',s.im)
        io.begin_action()
        try:
            if pulsed:
                # Refresh for the next action only. No inference about the T pulse.
                s.snapshot()
                if not s.h.paused:raise RuntimeError('下一步开始前未暂停')
                if a.kind!='pulse' and selected(s.im):s.clear_slow_panel(None)
            pulsed=a.kind=='pulse'
            if pulsed:s.pulse_once(i,a)
            else:
                s.aim(a)
                s.commit(i,a)
        except Exception:
            log.save(f'{i:02}-stop',s.im)
            try:io.end_action()
            except Exception as exc:log(f'停止时未复位：{exc}')
            raise
        else:io.end_action()
    if resume and resume.get('stop'):
        log.save('end',s.im)
        log('停止：'+resume['stop']+'，保持暂停')
        return
    if not plan.get('pause_end',True):
        if pulsed:
            s.snapshot()
            if s.h.paused and selected(s.im):s.clear_slow_panel(None)
        s.toggle(False)
    log.save('end',s.im)
    log('操作序列已发完，请核对 effects.json 和逐步截图')
