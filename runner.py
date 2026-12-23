"""Input sequencer. No keyboard or mouse is used by the preview and audit paths."""
import json, time, datetime, sys, traceback
import cv2 as cv
from pathlib import Path
from plan import first_step, ROOT, compile_plan, integer, deployment_mode
from hud import Reader


PAUSE=(.944,.072)

def gestures(a):
    # A stroke consists of a down point, an optional end point and its duration.
    if a.kind=='wait':return []
    p=a.path
    if a.kind!='deploy':return [(p[0],None,40,300),(p[1],None,45,180)]
    strokes=[(p[0],p[1],260,170)]
    if len(p)>2:strokes.append((p[1],p[2],160,180))
    return strokes

def stroke(io, start, end=None, ms=45, rest=0):
    try:
        io.send('down',start)
        t=time.monotonic()
        if end is not None:
            n=max(3,ms//14)
            for i in range(1,n+1):
                time.sleep(max(0,t+.001*ms*i/n-time.monotonic()))
                io.send('move',tuple(x+(y-x)*i/n for x,y in zip(start,end)))
            time.sleep(.043)
        else:time.sleep(ms*.001)
        io.send('up',end or start)
    finally:
        io.release()
    if rest:time.sleep(rest*.001)

class Journal:
    def __init__(self):
        self.path=ROOT/'local'/datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        self.path.mkdir(parents=True)
        self.start=time.perf_counter()
    def __call__(self,s):
        line=f'{time.perf_counter()-self.start:8.3f} s   {s}'
        with (self.path/'run.log').open('a',encoding='utf8') as f:f.write(line+'\n')
        print(line,flush=True)
    def save(self,name,im):
        cv.imencode('.jpg',im,[cv.IMWRITE_JPEG_QUALITY,90])[1].tofile(str(self.path/(name+'.jpg')))

def execute(io,plan,log):
    from effect import execute_effects
    return execute_effects(io,plan,log)

def run(plan,armed_log=None):
    import pc
    import win32event, win32api
    log=armed_log or Journal()
    lock=win32event.CreateMutex(None,False,r'Local\ArkAxisSingleLive')
    if win32api.GetLastError()==183:
        log('停止：已有执行窗口，请先结束上一条轴')
        return False
    io=None
    try:
        (log.path/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf8')
        steps=compile_plan(plan)
        if plan.get('_resume'):
            log(f'从第 {first_step(plan)} 步按费用续打 · 初始选点 {steps[0].slow_label}')
            if plan['_resume'].get('stop'):log(plan['_resume']['stop'])
        elif any(a.kind=='deploy' for a in steps):log(deployment_mode(plan))
        for i,a in enumerate(steps,first_step(plan)):
            if a.kind=='slow_point':log(f'{i}. 子弹时间选点修改 → {a.slow_label}')
            else:log(f'{i}. {a.when} {a.name} {a.kind} {a.tile} {a.face}')
        mouse=plan.get('mouse','Seize')
        io=pc.Client(plan.get('capture','FramePool'),mouse,write=True)
        io.log=log
        start=io.grab()
        h=Reader(plan.get('cycle',30)).read(start)
        if not h or not h.paused or (plan.get('practice',True) and not h.practice):
            raise RuntimeError('请在游戏演习中暂停再启动')
        log(f'{h}。请切回游戏，按 F8 开始执行，F10 急停。等待 180 秒。')
        deadline=time.monotonic()+180
        released=False
        while time.monotonic()<deadline:
            io.check()
            if not pc.key(0x77):released=True
            elif released and pc.gui.GetForegroundWindow()==io.h:
                io.center()
                log(f'输入 {mouse} 屏幕 {io.screen} 窗口 {pc.gui.GetWindowRect(io.h)} 鼠标 {pc.gui.GetCursorPos()}')
                execute(io,plan,log)
                return True
            time.sleep(.015)
        raise RuntimeError('等待 F8 超时')
    except Exception as e:
        log(f'停止：{e}')
        traceback.print_exc()
        return False
    finally:
        if io:io.release()
        lock.Close()

if __name__=='__main__':
    data=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig'))
    if sys.argv[2:]==['--live']:
        sys.exit(0 if run(data) else 1)
    for a in compile_plan(data):print(a)
