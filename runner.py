"""Input sequencer. No keyboard or mouse is used by the preview and audit paths."""
import json, time, datetime, sys, traceback
import cv2 as cv
from pathlib import Path
from plan import compile_live,uses_cd, first_step, ROOT, integer, deployment_mode
from hud import Reader,battle_pause_state
import costbar
from ruler import validate_recovery
import threading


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

def squad_button(im):
    """Match the formation screen's vertical start button in the MAA 720p ROI."""
    from paths import RESOURCE
    import numpy as np
    folder=RESOURCE/'template'/'Battle'/'StartButton'
    roi=cv.resize(im,(1280,720),interpolation=cv.INTER_AREA)[350:690,1000:1220]
    for kind in ('Exercise','Normal','Adverse','Raid','Trials','TrialsRaid'):
        path=folder/f'BattleStart{kind}.png'
        if not path.is_file():continue
        tmpl=cv.imdecode(np.fromfile(str(path),np.uint8),cv.IMREAD_COLOR)
        if tmpl is None:continue
        h,w=tmpl.shape[:2]
        if not (100<=w<=220 and 220<=h<=340):continue
        _,score,_,(x,y)=cv.minMaxLoc(cv.matchTemplate(roi,tmpl,cv.TM_CCOEFF_NORMED))
        if score<.87:continue
        b,_,r,_=cv.mean(roi[y:y+h,x:x+w])
        exercise=kind=='Exercise'
        if (b-r if exercise else r-b)<35:continue
        return exercise,((1000+x+w/2)/1280,(350+y+h/2)/720)


def display_hint(im):
    h,w=im.shape[:2]
    return f'当前客户区 {w}×{h}，请将游戏 UI 缩放设为 100%，推荐 1920×1080，1280×720 为试验支持'


def prepare_battle(io,plan,log):
    cycle=30 if uses_cd(plan) or plan.get('clock')=='time' else validate_recovery(plan)
    reader=Reader(cycle)
    external=plan.get('external_ruler') and not uses_cd(plan)
    if external:
        # Check the API before clicking Start. The stream for play opens
        # after the loading screen, with no old lobby snapshots queued.
        with costbar.CostBar() as meter:
            fresh=meter.check_capture()
            profile=next((p.get('totalFrames') for p in fresh.get('profiles',[]) if p.get('isActive')),None)
            log(f"接入外部费用尺 {meter.initial.get('appVersion','')} · 校准 {profile or '未知'} · 循环帧从 0 起算")
            if cycle!=30 and profile and profile.endswith('f') and profile[:-1].isdigit() and int(profile[:-1])!=cycle:
                raise costbar.CostBarError(f'关卡预计 {cycle} 帧/费，接口校准为 {profile}。请核对校准档及是否有多份费用尺占用 2606 端口，尚未操作')
    elif not uses_cd(plan) and plan.get('clock')!='time':
        log(f'按画面费用条计时 · {cycle} 帧/费')
    reader.ignore_bar=uses_cd(plan) or bool(external)
    im=io.grab(True)
    h=reader.read(im)
    if h:
        if not h.paused:raise RuntimeError('战斗正在运行，请先暂停')
        return plan
    button=None if uses_cd(plan) or plan.get("_resume") else squad_button(im)
    if not button and Reader.is_paused(im):
        log.save('entry-unknown',im)
        raise RuntimeError('检测到暂停图标，但无法读取费用区。'+display_hint(im))
    if uses_cd(plan):raise RuntimeError('再部署计时须从已显示冷却倒计时的关内暂停画面开始')
    if plan.get('_resume'):
        raise RuntimeError('从选中操作执行需要在关内暂停，不会点击开始行动')
    if not button:
        log.save('entry-unknown',im)
        raise RuntimeError('请停在编队界面或已暂停的战斗画面，编队页请检查 MAA 的 Battle/StartButton 模板。'+display_hint(im))
    exercise,point=button
    io.begin_action()
    try:
        time.sleep(.15)
        check=io.grab(True)
        again=squad_button(check)
        if not again or again[0]!=exercise or max(abs(a-b) for a,b in zip(again[1],point))>.004:
            raise RuntimeError('编队开始按钮发生变化，未点击')
        log.save('entry-squad',check)
        log(('演习' if exercise else '正式战斗')+'编队，点击一次开始行动，等待 AFA 开局暂停')
        # Keep the pointer on the control until Unity processes the release.
        # Active captures can park the cursor away from this same HUD area.
        io.settle_button(point)
        stroke(io,point,ms=110,rest=250)
    finally:
        io.end_action()
    started=time.monotonic()
    deadline=started+90
    first_sample=True
    pending=True
    previous=None
    running_since=None
    while time.monotonic()<deadline:
        time.sleep(.12)
        im=io.grab(True)
        if first_sample:
            log.save('entry-after',im)
            first_sample=False
        if pending:
            if not squad_button(im):
                log('开始按钮已消失，等待开局暂停')
                pending=False
            elif time.monotonic()-started>3:
                log.save('entry-still-squad',im)
                log('点击 3 秒后仍在编队页，继续等待，可手动点击开始行动。程序不会重复点击。')
                pending=False
        h=reader.read(im)
        if h and h.paused:
            sample=(h.dp,h.tick)
            if previous==sample:
                log('已确认开局暂停 · '+(f'{h.dp} 费，等待外部费用尺同步' if external else str(h)))
                return plan
            previous=sample
        else:
            previous=None
        if h and not h.paused:
            if running_since is None:running_since=time.monotonic()
            if time.monotonic()-running_since>2:
                log.save('entry-running',im)
                raise RuntimeError('战斗仍在运行，请立即手动暂停并检查 AFA 开局暂停，未执行操作轴')
        else:running_since=None
    log.save('entry-timeout',im)
    raise RuntimeError('90 秒内未确认开局暂停，请检查游戏和 AFA。未再次点击开始行动。'+display_hint(im))


def watch_stop(done,pressed):
    import pc
    while not done.wait(.008):
        if pc.key(0x79):
            pressed.set()
            return


def pause_on_stop(io,log,reason='F10 急停'):
    # Called only after unwinding execution. Ignore held F10 for cleanup,
    # but keep the normal focus, window identity and size checks.
    io.stopping=True
    io.saved_cursor=None
    try:
        io.release()
        delay=io.settle_until-time.monotonic()
        if delay>0:time.sleep(delay)
        running=0
        for _ in range(6):
            state=battle_pause_state(io.grab(True))
            if state is True:
                log(f'停止：{reason}，游戏已暂停，未发送空格')
                return
            running=running+1 if state is False else 0
            if running==2:break
            time.sleep(.035)
        else:
            log(f'停止：{reason}，未识别战斗暂停按钮，请手动核对')
            return
        io.press(32,.035)
        for _ in range(8):
            time.sleep(.065)
            if battle_pause_state(io.grab(True)) is True:
                log(f'停止：{reason}，已自动暂停并确认')
                return
        log(f'停止：{reason}，已发送一次空格但未确认暂停，请手动检查')
    except Exception as exc:
        log(f'停止：{reason}，无法确认暂停，请手动检查。{exc}')


def run(plan,armed_log=None):
    import pc
    import win32event, win32api
    log=armed_log or Journal()
    lock=win32event.CreateMutex(None,False,r'Local\ArkAxisSingleLive')
    if win32api.GetLastError()==183:
        log('停止：已有执行窗口，请先结束上一条轴')
        return False
    io=None
    done=threading.Event()
    pressed=threading.Event()
    try:
        (log.path/'plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf8')
        steps=compile_live(plan)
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
        io.cancel=pressed.is_set
        threading.Thread(target=watch_stop,args=(done,pressed),daemon=True).start()
        where='已暂停的战斗' if plan.get('_resume') else '编队界面或已暂停的战斗'
        log(f'请切回游戏，停在{where}，按 F8 开始执行，F10 急停。等待 180 秒。')
        deadline=time.monotonic()+180
        released=False
        while time.monotonic()<deadline:
            io.check()
            if not pc.key(0x77):released=True
            elif released and pc.gui.GetForegroundWindow()==io.h:
                io.center()
                log(f'输入 {mouse} 屏幕 {io.screen} 客户区 {io.check(True)} 窗口 {pc.gui.GetWindowRect(io.h)} 鼠标 {pc.gui.GetCursorPos()}')
                effective=prepare_battle(io,plan,log)
                try:
                    execute(io,effective,log)
                except costbar.CostBarError as exc:
                    pause_on_stop(io,log,str(exc))
                    return False
                io.check(True)
                return True
            time.sleep(.015)
        raise RuntimeError('等待 F8 超时')
    except pc.EmergencyStop:
        pause_on_stop(io,log)
        return False
    except Exception as e:
        log(f'停止：{e}')
        traceback.print_exc()
        return False
    finally:
        done.set()
        if io:io.release()
        lock.Close()

if __name__=='__main__':
    data=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig'))
    if sys.argv[2:]==['--live']:
        sys.exit(0 if run(data) else 1)
    for a in compile_live(data):print(a)
