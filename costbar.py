"""Read-only adapter for ArknightsCostBarRuler v2.3.2, local API v2."""
from dataclasses import dataclass, replace
import json
import select
import socket
import time

from wsproto import WSConnection, ConnectionType, events
from wsproto.utilities import ProtocolError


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
    ambiguous:bool

    @classmethod
    def parse(cls,data):
        values=[data.get(k) for k in ('frameId','currentFrame','totalFramesInCycle','totalElapsedFrames')]
        if any(type(n) is not int or n<0 for n in values):
            raise CostBarError('费用尺没有有效的循环帧读数')
        _,tick,period,_=values
        if period not in (30,31) or tick>=period:
            raise CostBarError(f'费用尺循环帧异常 {tick}/{period}，请使用正常回费配置')
        # The early empty bar can represent either of two logical frames.
        # After the 31-frame boundary the accumulator starts near one step.
        debug=data.get('timingDebug')
        if not isinstance(debug,dict):
            raise CostBarError('费用尺未提供有效计时数据，请检查费用条是否冻结')
        acc=debug.get('accumulatorFp')
        speed=debug.get('speedFp')
        unique=type(acc) is int and type(speed) is int and speed>0 and acc*2>=speed
        return cls(*values,ambiguous=tick==0 and not unique)

    def advance(self,previous):
        delta=self.elapsed-previous.elapsed
        expected=(self.tick-previous.tick)%previous.period
        if (self.frame_id<previous.frame_id or delta!=expected or not 0<=delta<=16
                or (self.period!=previous.period and self.tick>=previous.tick)):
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

    def read(self,hud,shape):
        # A paused capture must be newer than the start of this read. The
        # previous paused frame may predate a complete W, T or R operation.
        deadline=time.monotonic()+(.35 if hud.paused else .115)
        after=self.last_id
        first=True
        reason='采集未更新'
        while True:
            try:
                data=self.latest(deadline)
            except CostBarError as exc:
                if isinstance(exc.__cause__,TimeoutError):raise CostBarError('费用尺'+reason) from exc
                raise
            fid=data.get('frameId')
            if data.get('isRunning') is not True or data.get('battleState')=='not_in_battle':
                reason='尚未捕获战斗，请检查费用尺的窗口和采集状态'
            elif data.get('cursorBlocked') or data.get('costIsNegative'):
                reason='费用区被遮挡或费用为负'
            elif (data.get('captureHeight'),data.get('captureWidth'))!=shape[:2]:
                raise CostBarError('费用尺与游戏客户区尺寸不同，请核对捕获窗口')
            elif data.get('battleState')!=('1x_paused' if hud.paused else '1x_running'):
                if not first:raise StateMismatch('费用尺与游戏暂停状态不一致，请保持 1 倍速')
                reason='与游戏暂停状态不一致，请保持 1 倍速'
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
