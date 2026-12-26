"""The only live input backend. No process memory, ADB or application hooks."""
import ctypes
def dpi_init():
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
dpi_init()
import time
from pathlib import Path
import win32gui as gui
import win32process
import win32api
from maa.define import MaaWin32ScreencapMethodEnum as Capture, MaaWin32InputMethodEnum as Input
from maa.controller import Win32Controller
from maa.toolkit import Toolkit

ROOT = Path(__file__).resolve().parent

def game():
    windows = []
    def visit(h, _):
        if (gui.IsWindowVisible(h) and gui.GetClassName(h) == 'UnityWndClass'
                and gui.GetWindowText(h) == '明日方舟'):
            windows.append(h)
        return True
    gui.EnumWindows(visit, None)
    if len(windows) != 1:
        raise RuntimeError(f'需要唯一的明日方舟 PC 游戏窗口，找到 {len(windows)} 个')
    return windows[0]

def key(code):
    return win32api.GetAsyncKeyState(code) < 0

class EmergencyStop(InterruptedError):
    pass

def center_target(screen,outer,origin,size):
    # Keep the usual outer-frame center unless the title bar would push
    # game pixels off screen on a small monitor.
    target=[]
    for i in (0,1):
        lo,hi=screen[i],screen[i+2]
        pos=(lo+hi)//2-(outer[i+2]-outer[i])//2
        offset=origin[i]-outer[i]
        if size[i]<=hi-lo:
            pos=max(lo-offset,min(pos,hi-size[i]-offset))
        target.append(pos)
    return tuple(target)


class Client:
    stopping=False
    settle_until=0

    def __init__(self, capture='FramePool', mouse='Seize', *, write=False):
        dpi_init()
        self.h = game()
        self.pid = win32process.GetWindowThreadProcessId(self.h)[1]
        self.write = write
        if write and not ctypes.windll.shell32.IsUserAnAdmin():
            raise RuntimeError('实操需要管理员权限，请在操作轴点「从头执行」或「从选中操作执行」并确认授权')
        Toolkit.init_option(str(ROOT))
        self.dev = Win32Controller(self.h, getattr(Capture, capture),
                                   getattr(Input, mouse), Input.Seize)
        if not self.dev.set_screenshot_use_raw_size(True):
            raise RuntimeError('无法启用原始分辨率')
        if not self.dev.post_connection().wait().succeeded:
            raise RuntimeError('连接失败，请检查游戏权限')
        self.size = None
        self.down = False
        self.cancel = lambda: False
        self.screen = None
        self.saved_cursor = None
        self.log = lambda message: None

    def check(self, active=False):
        if not self.stopping and (self.cancel() or key(0x79)):
            raise EmergencyStop('F10 急停')
        if not gui.IsWindow(self.h) or gui.IsIconic(self.h) or gui.GetWindowText(self.h) != '明日方舟' or win32process.GetWindowThreadProcessId(self.h)[1] != self.pid:
            raise RuntimeError('游戏窗口消失、改变或最小化')
        if active and gui.GetForegroundWindow() != self.h:
            raise InterruptedError('游戏已失去焦点')
        size = gui.GetClientRect(self.h)[2:]
        if abs(size[0]*9-size[1]*16)>16 or size[0]<960:
            raise RuntimeError(f'需要 16:9 窗口，当前 {size}')
        if self.size and size != self.size:
            raise RuntimeError('游戏窗口尺寸已改变')
        return size

    def center(self):
        """Keep one monitor for the run. Never move a drag in progress."""
        if not self.write:raise PermissionError('只读会话')
        self.check(True)
        if self.down:return
        if self.screen is None:
            monitor=win32api.MonitorFromWindow(self.h,2)
            self.screen=win32api.GetMonitorInfo(monitor)['Monitor']
        for _ in range(4):
            size=self.check(True)
            x,y,u,v=gui.GetWindowRect(self.h)
            target=center_target(self.screen,(x,y,u,v),gui.ClientToScreen(self.h,(0,0)),size)
            # A maximized window is managed by Windows. Keep its size and state.
            if gui.GetWindowPlacement(self.h)[1]==3 or (x,y)==target:break
            gui.SetWindowPos(self.h,0,*target,0,0,0x0001|0x0004|0x0010)
            time.sleep(.025)
        else:raise RuntimeError('游戏窗口未能稳定居中')
        self.check(True)

    def begin_action(self):
        self.center()
        self.saved_cursor=gui.GetCursorPos()

    def end_action(self):
        pos=self.saved_cursor
        self.saved_cursor=None
        if pos is None or self.down:return
        self.center()
        if gui.GetCursorPos()!=pos:win32api.SetCursorPos(pos)
        if gui.GetCursorPos()!=pos:raise RuntimeError('无法恢复操作前的鼠标位置')

    def check_pause_points(self):
        w,h=self.check(True)
        l,t,r,b=self.screen
        pts=[gui.ClientToScreen(self.h,(round(w*x),round(h*.07))) for x in (.940,.965)]
        for x,y in pts:
            if not (l<=x<r and t<=y<b) or gui.WindowFromPoint((x,y))!=self.h:
                raise RuntimeError(f'AFA 暂停点 {(x,y)} 在屏幕外或被遮挡，窗口 {gui.GetWindowRect(self.h)}')
        return pts

    def _clear_pointer(self,w,h,bounds,reason,target):
        # Only move between gestures within an action. end_action restores it.
        if not self.write or self.saved_cursor is None or self.down:return False
        x,y=gui.ScreenToClient(self.h,gui.GetCursorPos())
        left,top,right,bottom=bounds
        if not (left*w<=x<right*w and top*h<=y<bottom*h):return False
        pos=gui.ClientToScreen(self.h,target)
        if gui.WindowFromPoint(pos)!=self.h:
            raise InterruptedError(f'游戏被遮挡，无法移开{reason}附近的鼠标')
        win32api.SetCursorPos(pos)
        self.log(f'截图前移开{reason}附近的鼠标，客户区落点 {(x,y)}')
        time.sleep(.035)
        self.check(True)
        return True

    def clear_ready_pointer(self,button):
        w,h=self.check(True)
        x,y=button
        # The cursor sprite extends below and to the right of its hotspot.
        bounds=(x-.12,y-.05,x+.07,y+.17)
        return self._clear_pointer(w,h,bounds,'READY',(w//4 if x>=.5 else 3*w//4,h//2))

    def grab(self, active=False):
        w,h = self.check(active)
        if active:self._clear_pointer(w,h,(.84,.56,1,.80),'费用条',(w//2,h//2))
        job = self.dev.post_screencap().wait()
        frame = job.get() if job.succeeded else None
        if frame is None or frame.shape[:2] != (h,w):
            raise RuntimeError(f'未取得有效客户区 {w}×{h}，尝试另一截图方式')
        self.size = (w,h)
        return frame

    def send(self, kind, point):
        if not self.write:
            raise PermissionError('只读会话')
        self.check(True)
        x,y = [round(u*n) for u,n in zip(point,self.size)]
        if not (0 <= x < self.size[0] and 0 <= y < self.size[1]):
            raise ValueError('输入坐标越界')
        if kind == 'down':
            self.center()
            self.down = True
            job = self.dev.post_touch_down(x,y)
        elif kind == 'move' and self.down:
            job = self.dev.post_touch_move(x,y)
        elif kind == 'up' and self.down:
            return self.release()
        else:
            raise RuntimeError('无效输入序列')
        if not job.wait().succeeded:
            raise RuntimeError('输入失败，已停止')
    
    def release(self):
        if self.down:
            self.down = False
            if not self.dev.post_touch_up().wait().succeeded:
                raise RuntimeError('抬起鼠标失败，请检查游戏窗口')
            if not self.stopping:self.center()

    def settle_button(self,point):
        if not self.write or self.down or self.saved_cursor is None:
            raise RuntimeError('未准备好点击编队按钮')
        w,h=self.check(True)
        pos=(round(w*point[0]),round(h*point[1]))
        xy=gui.ClientToScreen(self.h,pos)
        if gui.WindowFromPoint(xy)!=self.h:raise RuntimeError('开始行动按钮被遮挡')
        win32api.SetCursorPos(xy)
        time.sleep(.15)
        self.check(True)
        if gui.GetCursorPos()!=xy or gui.ClientToScreen(self.h,pos)!=xy or gui.WindowFromPoint(xy)!=self.h:
            raise RuntimeError('点击前窗口或鼠标发生移动，未点击开始行动')
        self.log(f'开始行动按钮已定位，客户区 {pos}，屏幕 {xy}')

    def afa_select(self,point,*,hold=.035):
        """AFA's W hotkey reads the current physical cursor position."""
        if not self.write:raise PermissionError('只读会话')
        if self.down:raise RuntimeError('拖动期间不能发送 W')
        self.center()
        w,h=self.check(True)
        xy=gui.ClientToScreen(self.h,(round(point[0]*w),round(point[1]*h)))
        if gui.WindowFromPoint(xy)!=self.h:raise RuntimeError('选人格被遮挡')
        # A previous drag can still be restoring the window/cursor. Settle
        # before W, never repeat the hotkey after an uncertain result.
        for _ in range(4):
            self.check(True)
            xy=gui.ClientToScreen(self.h,(round(point[0]*w),round(point[1]*h)))
            if gui.WindowFromPoint(xy)!=self.h:raise RuntimeError('选人格被遮挡')
            win32api.SetCursorPos(xy)
            time.sleep(.055)
            self.check(True)
            if gui.GetCursorPos()==xy and gui.WindowFromPoint(xy)==self.h and gui.ClientToScreen(
                    self.h,(round(point[0]*w),round(point[1]*h)))==xy:break
        else:raise RuntimeError(f'选人前鼠标位置变化 {xy} → {gui.GetCursorPos()}')
        pts=self.check_pause_points()
        self.log(f'W 前窗口 {gui.GetWindowRect(self.h)} 鼠标 {xy} 暂停点 {pts}')
        start=time.monotonic()
        self.press(0x57,hold)
        return start

    def space(self, seconds=.034):
        if not self.down:self.center()
        self.check_pause_points()
        self.press(32,seconds)
        if not self.down:self.center()

    def press(self,code,seconds):
        if not self.write:
            raise PermissionError('只读会话')
        self.check(True)
        if not self.dev.post_key_down(code).wait().succeeded:
            raise RuntimeError(f'未能按下按键 {code}')
        # Let in-flight AFA pulses and pause toggles finish before inspecting F10.
        self.settle_until=time.monotonic()+(.30 if code in (ord('T'),ord('W'),ord('R')) else .14)
        try:
            time.sleep(seconds)
        finally:
            if not self.dev.post_key_up(code).wait().succeeded:
                raise RuntimeError(f'未能松开按键 {code}')

if __name__ == '__main__':
    import sys, cv2, numpy as np
    client = Client(sys.argv[1] if len(sys.argv)>1 else 'FramePool')
    for i in range(4):
        start=time.perf_counter()
        im=client.grab()
        print(client.size, round((time.perf_counter()-start)*1000,2), 'ms', round(float(im[::10,::10].mean()),2))
    out = ROOT/'local'
    out.mkdir(exist_ok=True)
    cv2.imencode('.png',im)[1].tofile(str(out/'pc.png'))

