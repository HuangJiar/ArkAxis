"""Native PC battle controls. All coordinates and keys are gated by the foreground game."""

from contextlib import contextmanager
import time

from arkdot.battle.trial import require


# Only inspect keys that conflict with the game gesture, after foreground validation.
_CONFLICTS = (
    (1, "鼠标左键"),
    (2, "鼠标右键"),
    (4, "鼠标中键"),
    (16, "Shift"),
    (17, "Ctrl"),
    (18, "Alt"),
    (27, "Esc"),
    (32, "空格"),
    (69, "E"),
    (81, "Q"),
    (91, "左 Win"),
    (92, "右 Win"),
)


class BattleKeys:
    """Do not use global remaps. Always release our own keys on stop or focus loss."""

    def __init__(self, pointer):
        self.p = pointer
        self.io = pointer.io
        self.pause_count = 0

    def ready(self):
        import pc

        require(self.io.write, "只读会话不能按键。")
        self.io.check(True)
        for vk, name in _CONFLICTS:
            if pc.key(vk):
                raise RuntimeError(f"检测到{name}仍按下，请先松开并检查暂停状态。")

    @contextmanager
    def down(self, vk):
        import win32api
        import win32con

        require(vk in (27, 32, 69, 81), "未知战斗按键。")
        self.io.check(True)
        # F2 can interrupt a long wait after we have unpaused. Only a drag
        # or E/Q can have applied an operator action at that point.
        if vk in (27, 32):
            self.pause_count += 1
        else:
            self.p.strokes += 1
        scan = win32api.MapVirtualKey(vk, 0)
        win32api.keybd_event(vk, scan, 0, 0)
        try:
            yield
        finally:
            win32api.keybd_event(vk, scan, win32con.KEYEVENTF_KEYUP, 0)

    def tap(self, key, hold=0.042):
        self.ready()
        with self.down({"space": 32, "esc": 27, "skill": 69, "retreat": 81}[key]):
            self.p.delay(hold)

    def pair(self, interval_ms, point=None, *, command=None, reverse=False):
        """Measure actual down-to-down interval, not DP ticks. Caller must verify pause."""
        import win32api
        import win32con
        import win32gui

        require(8 <= interval_ms <= 180, "双键间隔超出范围。")
        require(command is None or (point is None and command in ("skill", "retreat")), "战斗按键无效。")
        self.ready()
        if point is not None:
            xy = self.p.move(point)
            self.p.delay(0.040)
            self.ready()
        first, last = (27, 32) if reverse else (32, 27)
        gap = interval_ms / 1000
        with self.down(first):
            start = time.perf_counter()
            self.p.delay(min(0.021, gap * (0.30 if point is not None else 0.72)))
        if command:
            with self.down(69 if command == "skill" else 81):
                self.p.delay(0.031)
        if point is not None:
            self.io.check(True)
            require(
                win32api.GetCursorPos() == xy and win32gui.WindowFromPoint(xy) == self.io.h,
                "选中位置变化，已停止。",
            )
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            try:
                self.p.delay(min(0.030, gap * 0.48))
            finally:
                win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        self.p.delay(max(0, start + gap - time.perf_counter()))
        with self.down(last):
            elapsed = time.perf_counter() - start
            self.p.delay(0.035)
        return elapsed * 1000
