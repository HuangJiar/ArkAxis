"""Read-only adapter for ArknightsCostBarRuler v2.3.2, local API v2."""
from dataclasses import dataclass, replace
import json
import select
import socket
import time

from wsproto import WSConnection, ConnectionType, events
from wsproto.utilities import ProtocolError
from recovery import MAX_CYCLE, Recovery, recovery, scale


class CostBarError(RuntimeError):
    pass


class StateMismatch(CostBarError):
    """The game and the ruler may capture opposite sides of a pause."""


@dataclass(frozen=True)
class Sample:
    frame_id:int
    tick:int
    period:int
    elapsed:int
    span:int
    model:Recovery
    calibrated:bool

    @property
    def ambiguous(self):
        return self.span>1

    @classmethod
    def parse(cls,data):
        values=[data.get(k) for k in ('frameId','currentFrame','totalFramesInCycle','totalElapsedFrames')]
        if any(type(n) is not int or n<0 for n in values):
            raise CostBarError('费用尺没有有效的循环帧读数')
        _,tick,period,_=values
        if not 2<=period<=MAX_CYCLE+1 or tick>=period:
            raise CostBarError(f'费用尺循环帧异常 {tick}/{period}，请核对回费配置')
        debug=data.get('timingDebug')
        if not isinstance(debug,dict):
            raise CostBarError('费用尺未提供有效计时数据，请检查费用条是否冻结')
        acc=debug.get('accumulatorFp')
        speed=debug.get('speedFp')
        required=debug.get('requiredFp')
        k=scale(data.get('captureWidth') or 1920,data.get('captureHeight') or 1080)
        if type(speed) is not int or speed<=0 or type(acc) is not int:
            raise CostBarError('费用尺计时参数无效')
        # totalFramesInCycle is authoritative for this cycle. requiredFp
        # describes the base rate, including fractional (e.g. 37.5f) profiles.
        if required is not None:
            if type(required) is not int or required<=0:
                raise CostBarError('费用尺校准参数无效')
            model=Recovery(required,speed,k)
            if abs(period-model.nominal)>1:
                raise CostBarError(f'费用尺周期 {period} 与校准参数不符，请检查费用尺')
        else:
            model=recovery(period,k)
        span=model.empty_span(acc) if tick==0 else 1
        return cls(*values,span=span,model=model,calibrated=required is not None)

    def advance(self,previous):
        delta=self.elapsed-previous.elapsed
        wrapped=self.tick<previous.tick
        expected=self.tick-previous.tick+(previous.period if wrapped else 0)
        if self.calibrated and previous.calibrated and self.model!=previous.model:
            raise CostBarError('费用尺校准、回费速度或窗口尺寸在执行期间改变，请重新同步')
        if (self.frame_id<previous.frame_id or delta!=expected or not 0<=delta<=16
                or (self.period!=previous.period and (not wrapped or abs(self.period-previous.period)>1))):
            raise CostBarError(f'费用尺读数不连续 {previous.tick} → {self.tick}，请检查是否重置或丢帧')
        return delta


class CostBar:
    """Consume the latest pushed snapshot, never send a ruler command."""

    def __enter__(self):
        self.last_id=None
        self.ws=WSConnection(ConnectionType.CLIENT)
        self.buf=''
        try:
            self.conn=socket.create_connection(('127.0.0.1',2606),timeout=.4)
        except OSError as exc:
            raise CostBarError('无法连接费用尺，请启动 ArknightsCostBarRuler 并检查本机接口 127.0.0.1:2606') from exc
        try:
            self.conn.sendall(self.ws.send(events.Request(host='127.0.0.1:2606',target='/')))
            self.initial=self.latest(time.monotonic()+.5)
            return self
        except BaseException:
            self.conn.close()
            raise

    def __exit__(self,*exc):
        self.conn.close()

    def latest(self,deadline):
        # W/T/R and mouse gestures can leave a backlog in the socket.
        # Drain the queue so a previous pause never authorizes a new action.
        newest=None
        try:
            while newest is None or select.select([self.conn],[],[],0)[0]:
                remaining=deadline-time.monotonic()
                if remaining<=0:raise TimeoutError
                self.conn.settimeout(remaining)
                chunk=self.conn.recv(65536)
                if not chunk:raise CostBarError('费用尺连接已关闭')
                self.ws.receive_data(chunk)
                for event in self.ws.events():
                    if isinstance(event,events.Ping):
                        self.conn.sendall(self.ws.send(event.response()))
                    elif isinstance(event,events.TextMessage):
                        self.buf+=event.data
                        if len(self.buf)>65536:raise CostBarError('费用尺消息过长')
                        if event.message_finished:
                            newest=json.loads(self.buf)
                            self.buf=''
                            if not isinstance(newest,dict) or newest.get('apiVersion')!=2:
                                raise CostBarError('费用尺接口版本不匹配，需要 API v2')
                    elif not isinstance(event,(events.AcceptConnection,events.Pong)):
                        raise CostBarError('费用尺连接关闭或消息格式不匹配')
        except TimeoutError as exc:
            raise CostBarError('费用尺采集未更新，请检查捕获状态') from exc
        except (OSError,ProtocolError,ValueError) as exc:
            raise CostBarError('费用尺连接中断或消息无效') from exc
        return newest

    def check_capture(self):
        # A leftover process can serve a cached handshake after its overlay
        # has closed. Capture IDs advance even on the squad screen.
        deadline=time.monotonic()+1
        first=self.initial.get('frameId')
        while time.monotonic()<deadline:
            try:
                data=self.latest(deadline)
            except CostBarError as exc:
                if not isinstance(exc.__cause__,TimeoutError):raise
                break
            fid=data.get('frameId')
            if type(fid) is int:
                if type(first) is int and fid>first:
                    return data
                first=fid
        raise CostBarError('费用尺 2606 接口采集未更新，尚未操作。请检查游戏捕获，若有残留进程请退出所有 ruler-app.exe 后只启动一份费用尺')

    def read(self,hud,shape,*,confirmed_selection=False):
        # A paused capture must be newer than the start of this read. The
        # previous paused frame may predate a complete W, T or R operation.
        deadline=time.monotonic()+(.35 if hud.paused else .115)
        after=self.last_id
        first=True
        reason='采集未更新'
        # Selecting a card or a field unit disables the speed button. The
        # ruler labels both sides of a pause in bullet time as 0.2x.
        states=('1x_paused','0.2x_paused') if hud.paused else ('1x_running','0.2x_running')
        # This state has no pause bit. Use it only if the game itself
        # positively shows the pause/run glyph and an open selection panel.
        if confirmed_selection:states+=('deploying_operator',)
        while True:
            try:
                data=self.latest(deadline)
            except CostBarError as exc:
                if isinstance(exc.__cause__,TimeoutError):raise CostBarError('费用尺'+reason) from exc
                raise
            fid=data.get('frameId')
            state=data.get('battleState')
            if data.get('cursorBlocked'):
                reason='检测到鼠标遮挡费用区，请移开鼠标'
            elif data.get('costIsNegative'):
                reason='检测到负费用，无法确认刻度'
            elif not state or state=='not_in_battle':
                reason='尚未捕获战斗，请检查费用尺的窗口和采集状态'
            elif data.get('isRunning') is not True:
                width=data.get('rawPixelWidth')
                reason=(f'已识别战斗状态 {state}，但循环刻度冻结（采集编号 {fid}，'
                        f'条宽 {width if width is not None else "不可读"}，累计 {data.get("totalElapsedFrames")} 帧）。'
                        '请核对费用尺全局时间和刻度后再续打')
            elif (data.get('captureHeight'),data.get('captureWidth'))!=shape[:2]:
                raise CostBarError('费用尺与游戏客户区尺寸不同，请核对捕获窗口')
            elif data.get('battleState') not in states:
                reason=f"状态 {data.get('battleState')} 与游戏{'暂停' if hud.paused else '运行'}不匹配（支持 1 倍速和子弹时间）"
                if not first:raise StateMismatch('费用尺'+reason)
            elif type(fid) is not int:
                raise CostBarError('费用尺缺少采集编号')
            elif self.last_id is not None and fid<self.last_id:
                raise CostBarError('费用尺采集编号回退，请重新同步')
            elif hud.paused and first:
                after=fid
                reason='采集未更新'
            elif after is None or fid>after:
                sample=Sample.parse(data)
                self.last_id=fid
                return replace(hud,tick=sample.tick,external=sample)
            else:
                reason='采集未更新'
            first=False
            if time.monotonic()>=deadline:raise CostBarError('费用尺'+reason)
