"""Opt-in, read-only Windows capture. No input injection, system hooks or desktop stream."""

import ctypes
import queue
import threading
import time

import numpy as np
import win32gui as gui
import win32process
from PySide6.QtCore import QThread, Signal

from arkdot.battle.capture import BattleCapture
from arkdot.recording.gestures import BattleTake

_key_state = ctypes.WinDLL("user32", use_last_error=True).GetAsyncKeyState
_key_state.argtypes = (ctypes.c_int,)
_key_state.restype = ctypes.c_short


def button_down(key):
    # Zero also means "not pressed". Only a fresh error from this exact
    # query can establish access denial. Never use the low / recent bit.
    ctypes.set_last_error(0)
    state = _key_state(key)
    if state == 0 and ctypes.get_last_error() == 5:
        raise PermissionError(
            "Windows 拒绝读取游戏前台输入（错误 5）。请使用「操作轴 → 更多 → 本次会话授权」后重录。"
        )
    return bool(state & 0x8000)


class Game:
    def __init__(self, engine, options):
        self.engine, self.options = engine, options
        self.h = engine.pc.game()
        self.pid = win32process.GetWindowThreadProcessId(self.h)[1]
        self.client = None
        self.capture = options.capture
        self.black_frames = 0
        self.fallback = False
        self.read_panel = False
        self.size = self.check_size()

    def check_size(self):
        w, h = gui.GetClientRect(self.h)[2:]
        if abs(9 * w - 16 * h) > 16 or w < 960:
            raise ValueError(f"当前客户区 {w} × {h}。请用宽度至少 960 像素的 16∶9 游戏窗口。")
        return w, h

    def active(self):
        if not gui.IsWindow(self.h):
            raise RuntimeError("游戏窗口已关闭")
        if gui.GetForegroundWindow() != self.h or gui.IsIconic(self.h):
            return False
        if (
            win32process.GetWindowThreadProcessId(self.h)[1] != self.pid
            or gui.GetWindowText(self.h) != "明日方舟"
        ):
            raise RuntimeError("游戏窗口已变化")
        if gui.GetClientRect(self.h)[2:] != self.size:
            raise RuntimeError("游戏分辨率已变化，请重新录制")
        return True

    def grab(self):
        if not self.active():
            return None
        if self.capture == "local":
            try:
                if self.client is None:
                    self.client = BattleCapture(self.h, self.size)
                self.client.read_labels = self.read_panel
                frame = self.client.grab()
                if not self.active():
                    return None
                # Some Unity swap chains expose a valid, completely black GDI surface.
                # Look only at the HUD rectangles that were actually captured.
                h, w = frame.shape[:2]
                blank = not np.any(frame[: h // 8 : 5, -w // 6 :: 5, :3]) and not np.any(
                    frame[round(h * 0.682) : round(h * 0.82) : 4, -w // 10 :: 4, :3]
                )
                self.black_frames = self.black_frames + 1 if blank else 0
                if self.black_frames < 3:
                    return None if blank else frame
                if not self.client.visible:
                    self.client.visible = True
                    self.client.next_strip = 0
                    self.black_frames = 0
                    return None
            except (OSError, RuntimeError, gui.error):
                if not self.active():
                    return None
            if self.client is not None:
                self.client.close()
            self.client = None
            self.capture = "FramePool"
            self.fallback = True
        if self.client is None:
            self.client = self.engine.pc.Client(self.capture, write=False)
            if (self.client.h, self.client.pid) != (self.h, self.pid):
                raise RuntimeError("游戏窗口已变化，已停止采集")
        if not self.active():
            return None
        # The upstream active=True option may move the pointer in write sessions.
        # The recorder never requests a writable session, focus or cursor changes.
        frame = self.client.grab(active=False)
        return frame if self.active() else None

    def buttons(self):
        # The selected-panel keys are polled separately, only during a confirmed selection.
        return tuple(button_down(key) for key in (1, 2, 0x76, 0x78))

    def panel_keys(self):
        return tuple(button_down(k) for k in (0x45, 0x51))

    def position(self):
        pos = gui.GetCursorPos()
        hit = gui.WindowFromPoint(pos)
        if hit != self.h and not gui.IsChild(self.h, hit):
            return None
        x, y = gui.ScreenToClient(self.h, pos)
        w, h = self.size
        if 0 <= x < w and 0 <= y < h:
            return x / w, y / h
        return None


class InputSampler:
    """Sample edges independently of screenshot latency. Never retain mouse paths."""

    def __init__(self, game, stop):
        self.game = game
        self.stop = stop
        self.events = queue.SimpleQueue()
        self.last = None
        self.listen_panel = False
        self.previous_panel = None
        self.error = ""
        self.presses = 0
        self.left_in_game = False
        self.inside = 0
        self.releases = 0
        self.hotkeys = 0
        self.by_key = False

    @property
    def inputs(self):
        return self.inside + self.hotkeys

    def empty_reason(self, take):
        if not take or not take.reads:
            return "没有读到战斗费用。请保持游戏在前台，确认费用区无遮挡，或换用兼容模式。"
        if not self.presses:
            if self.by_key:
                return "收到了 F9，未收到游戏内左键。请在费用出现后从底栏拖动部署。"
            return "已读到费用，但未收到左键或 F9。请检查会话授权，切回游戏后用 F7 测试输入。"
        if not self.inside:
            return "检测到鼠标按下，但没有命中游戏客户区。请移开遮挡游戏的浮层。"
        if not self.releases:
            return "收到了按下，未收到游戏内松开。请在游戏窗口内完成拖动再切出。"
        if take.gaps:
            return f"收到 {self.inside} 次左键，采样中断 {take.gaps} 次。请在游戏前台完成操作，核对费用是否持续可见。"
        return (
            f"收到 {self.inside} 次左键，没有匹配到部署、技能或撤退。请核对关卡和落点。暂停和倍速不单独计步。"
        )

    def poll(self, at):
        if not self.game.active():
            self.left_in_game = False
            self.previous_panel = None
            self.listen_panel = False
            if self.last is not None:
                self.events.put(("gap", None, at))
                self.last = None
            return False
        current = self.game.buttons()
        previous, self.last = self.last, current
        if previous is None:
            return True
        left, right, mark, finish = current
        if finish and not previous[3]:
            self.by_key = True
            self.stop.set()
            return False
        if right and not previous[1]:
            if self.left_in_game or self.game.position() is not None:
                self.events.put(("cancel", None, at))
            self.left_in_game = False
        elif left != previous[0] and not right:
            self.presses += int(left)
            point = self.game.position()
            # The non-activating strip can be dragged while the game remains
            # foreground. Its release must not cancel a pending deployment.
            if left:
                self.left_in_game = point is not None
                if self.left_in_game:
                    self.inside += 1
                    self.events.put(("down", point, at))
            elif self.left_in_game:
                self.left_in_game = False
                if point is None:
                    self.events.put(("cancel", None, at))
                else:
                    self.releases += 1
                    self.events.put(("up", point, at))
        if self.listen_panel and not right and not left:
            keys = self.game.panel_keys()
            if self.previous_panel is not None and sum(keys) == 1:
                for i, kind in enumerate(("skill", "retreat")):
                    if keys[i] and not self.previous_panel[i]:
                        self.hotkeys += 1
                        self.events.put((kind, None, at))
            self.previous_panel = keys
        else:
            self.previous_panel = None
        if mark and not previous[2]:
            self.hotkeys += 1
            self.events.put(("mark", None, at))
        return True

    def run(self):
        try:
            while not self.stop.is_set():
                try:
                    active = self.poll(time.monotonic())
                except PermissionError:
                    # A foreground switch in between the active check and
                    # the OS query is a normal gap, not a permission failure.
                    if self.game.active():
                        raise
                    active = False
                    self.left_in_game = False
                    self.last = self.previous_panel = None
                    self.listen_panel = False
                    self.events.put(("gap", None, time.monotonic()))
                # Keep the edge sampler independent of native capture and OCR.
                time.sleep(0.004 if active else 0.04)
        except Exception as exc:
            self.error = str(exc)
            self.stop.set()

    def drain(self, take):
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                return
            take.input(*event)


class RecordJob(QThread):
    update_status = Signal(str, int)

    def __init__(self, window, options, game=None):
        super().__init__(window)
        self.take = BattleTake(window.engine, options)
        self.game = game or Game(window.engine, options)
        self.halt = threading.Event()
        self.sampler = InputSampler(self.game, self.halt)
        self.result = None
        self.error = ""

    def stop(self):
        self.halt.set()

    def run(self):
        sampler = self.sampler
        mouse = threading.Thread(target=sampler.run, name="ArkDot-gestures", daemon=True)
        mouse.start()
        try:
            self.capture(sampler)
        except Exception as exc:
            self.error = str(exc) or "画面采集已停止"
        finally:
            self.halt.set()
            mouse.join()
            if isinstance(getattr(self.game, "client", None), BattleCapture):
                self.game.client.close()
            self.game.client = None
        try:
            sampler.drain(self.take)
            self.error = self.error or sampler.error
            self.update_status.emit("正在核对操作和头像", len(self.take.events))
            self.result = self.take.finish(self.error)
        except Exception as exc:
            self.error = str(exc) or "整理录制时发生错误"

    def capture(self, sampler):
        last_display = 0
        active = False
        connected = 0
        take = self.take
        while not self.halt.is_set():
            if not self.game.active():
                if active or not last_display:
                    sampler.drain(take)
                    take.gap()
                    self.update_status.emit(
                        "已挂起  ·  请切回游戏" if active else "切回游戏后开始", len(take.events)
                    )
                    last_display = time.monotonic()
                active = False
                self.halt.wait(0.06)
                continue
            if not active:
                self.update_status.emit("连接游戏画面", len(take.events))
                active = True
                connected = time.monotonic()
            sampler.drain(take)
            before = time.monotonic()
            try:
                if isinstance(self.game, Game):
                    self.game.read_panel = bool(take.field or (take.start and take.start[0][1] >= 0.815))
                image = self.game.grab()
            except Exception:
                if not self.game.active():
                    continue
                raise
            after = time.monotonic()
            # Release events are paired only with already-observed frames.
            # A new capture may already include the DP deduction/refund.
            sampler.drain(take)
            if image is not None and not self.halt.is_set():
                if after - before > 0.22:
                    take.gap()
                take.observe(image, after)
                panel = take.latest
                sampler.listen_panel = bool(
                    take.field
                    and panel
                    and after - panel.at < 0.145
                    and panel.mode.speed == 0.2
                    and not panel.mode.aiming
                )
            if after - last_display >= 0.12:
                status = take.status(after)
                if getattr(self.game, "fallback", False) and not take.latest:
                    status = "已切换到 FramePool · 等待费用"
                if after - connected > 3 and not take.latest:
                    status = "未读到费用 · 请核对战斗界面"
                if after - before > 0.22:
                    status = "采集过慢 · 请换局部采集"
                count = len(take.events) + int(take.drop is not None)
                self.update_status.emit(status, count)
                last_display = after
            delay = 1 / 64 - (time.monotonic() - before)
            if delay > 0:
                time.sleep(delay)
