"""A single, explicitly requested start, sample and pause on the PC client."""

import time
from functools import lru_cache
from types import SimpleNamespace

import cv2 as cv
import numpy as np

from arkdot.appdata import save_json
from arkdot.battle.clock import HudReader, controls, hud_view
from arkdot.battle.screen import prebattle, squad_layout
from arkdot.operators.cards import match_cards


def require(state, message):
    if not state:
        raise RuntimeError(message)


def current_ticket(engine, client=None):
    """Wait for matching complete squad frames, including after a black transition."""
    if client is None:
        client = engine.pc.Client("FramePool", write=False)
    previous = None
    until = time.monotonic() + 3.0
    for _ in range(22):
        image = client.grab()
        page = prebattle(engine, image) if squad_layout(engine.paths.RESOURCE, image) else None
        if page and "编队" in page.kind and page.members:
            ticket = dict(window=client.h, pid=client.pid, kind=page.kind, members=list(page.members))
            if previous == ticket:
                return ticket
            previous = ticket
        else:
            previous = None
        if time.monotonic() >= until:
            break
        time.sleep(0.08)
    raise RuntimeError("未能连续确认编队和开始按钮，请等待编队载入。")


def valid_formation(root, image, request, *, names=True):
    layout = squad_layout(root, image)
    if not layout:
        return None
    score, practice, _, x, y = layout
    if score < 0.92 or practice != (request["kind"] == "演习编队"):
        return None
    if names:
        page = prebattle(SimpleNamespace(paths=SimpleNamespace(RESOURCE=root)), image)
        if (
            not page
            or not page.members
            or page.kind != request["kind"]
            or list(page.members) != request["members"]
        ):
            return None
    return (round(x / 1920 * image.shape[1]), round(y / 1080 * image.shape[0]))


def wait_ready(io, log, *, timeout=300):
    """No background input. Tolerate temporary loss of focus during UAC and loading."""
    import pc

    start = time.monotonic()
    announced = False
    stable = 0
    requested = False
    while time.monotonic() - start < timeout:
        io.check()
        if pc.gui.GetForegroundWindow() == io.h:
            stable += 1
            if stable >= 3:
                return
        else:
            stable = 0
            if not requested:
                try:
                    pc.gui.SetForegroundWindow(io.h)
                except Exception:
                    pass
                requested = True
            if not announced:
                announced = True
                log("等待游戏前台 · 请切回明日方舟，已保留本次授权")
        time.sleep(0.055)
    raise RuntimeError("等待游戏切回前台超时。")


def click_start(io, point, request, root, log):
    import pc
    import win32api
    import win32con

    require(io.write, "只读会话")
    for _ in range(8):
        wait_ready(io, log)
        dest = pc.gui.ClientToScreen(io.h, point)
        require(pc.gui.WindowFromPoint(dest) == io.h, "开始按钮被遮挡。")
        if any(pc.key(k) for k in (1, 2, 4, 16, 17, 18, 32)):
            time.sleep(0.14)
            continue
        win32api.SetCursorPos(dest)
        time.sleep(0.09)
        if pc.gui.GetForegroundWindow() != io.h:
            continue
        frame = io.grab()
        require(valid_formation(root, frame, request) == point, "开始前编队或按钮位置已改变。")
        if pc.gui.GetForegroundWindow() != io.h or pc.gui.ClientToScreen(io.h, point) != dest:
            continue
        if pc.gui.WindowFromPoint(dest) != io.h or win32api.GetCursorPos() != dest:
            continue
        io.check(True)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        try:
            time.sleep(0.10)
        finally:
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        log("已发出开始点击 · 正在核对是否离开编队")
        return
    raise RuntimeError("鼠标或窗口移动，未点击开始。")


@lru_cache(maxsize=4)
def _glyphs(root, name):
    path = root / "template" / "Battle" / "BattleFlag" / (name + ".png")
    if not path.is_file():
        return ()
    source = cv.imdecode(np.fromfile(str(path), np.uint8), cv.IMREAD_GRAYSCALE)
    if source is None:
        return ()
    return tuple(
        cv.resize(source, None, fx=s, fy=s) for s in (1.5, 1.35, 1.20, 1.43, 1.27, 1.55, 1.12, 1.6, 1.0)
    )


def running_glyphs(root, image):
    """Backup evidence for pausing when a PC HUD has a different UI scale."""
    h, w = image.shape[:2]

    def match(x, y, u, v, name, minimum):
        roi = image[round(y * h / 1080) : round(v * h / 1080), round(x * w / 1920) : round(u * w / 1920), :3]
        patch = cv.cvtColor(cv.resize(roi, (u - x, v - y)), cv.COLOR_BGR2GRAY)
        return any(
            cv.minMaxLoc(cv.matchTemplate(patch, t, cv.TM_CCOEFF_NORMED))[1] >= minimum
            for t in _glyphs(root, name)
        )

    return match(1630, 0, 1900, 185, "BattleOfficiallyBegin", 0.83) and match(
        1480, 632, 1918, 924, "BattleCostFlag", 0.72
    )


class Trial:
    def __init__(self, io, request, engine, log):
        self.io, self.request, self.engine, self.log = io, request, engine, log
        self.reader = HudReader(engine)
        self.root = engine.paths.RESOURCE
        self.series = []
        self.active_frame = None

    def observe(self, image):
        import runner

        now = time.monotonic()
        reading = self.reader.read(image, now)
        h, w = image.shape[:2]
        mode = reading.mode if reading else controls(image[: round(h * 144 / 1080), -round(w * 360 / 1920) :])
        if mode.aiming or mode.speed == 0.2:
            return None, reading
        state = runner.battle_pause_state(hud_view(image, self.reader.ui_scale, upper=True))
        if state is None or state != mode.paused:
            if mode.paused is not True and running_glyphs(self.root, image):
                return False, reading
            return None, reading
        if state is True and reading is None:
            return None, None
        if reading is None and mode.speed not in (1, 2):
            return None, None
        return state, reading

    def start(self):
        request = self.request
        log = self.log
        io = self.io
        require(io.h == request["window"] and io.pid == request["pid"], "游戏窗口已改变，请重新读取。")
        require(request["kind"] in ("行动编队", "演习编队") and request["members"], "无有效编队信息。")
        stable = 0
        last = None
        for _ in range(12):
            wait_ready(io, log)
            image = io.grab()
            layout = valid_formation(self.root, image, request)
            stable = stable + 1 if layout and layout == last else int(bool(layout))
            last = layout
            if stable >= 2:
                break
            time.sleep(0.1)
        else:
            raise RuntimeError("两帧未能确认同一编队和开始按钮，已停止。")
        log(f"确认当前{request['kind']} · {len(request['members'])} 名干员")
        click_start(io, last, request, self.root, log)
        end = time.monotonic() + 9
        absent = 0
        while time.monotonic() < end:
            time.sleep(0.09)
            image = io.grab()
            still_shown = valid_formation(self.root, image, request, names=False)
            absent = 0 if still_shown else absent + 1
            if absent >= 2:
                log("已离开编队 · 等待战斗界面")
                return
        raise RuntimeError("仍在编队页。未确认进入关卡，未重复点击。")

    def measure(self):
        io = self.io
        started = None
        end = time.monotonic() + 75
        while time.monotonic() < end:
            frame = io.grab()
            state, sample = self.observe(frame)
            if state is True and sample:
                time.sleep(0.09)
                if self.observe(io.grab())[0] is True:
                    self.log("已识别到开局暂停，未发送暂停键。")
                    return
            if state is False:
                now = time.monotonic()
                if started is None:
                    started = now
                    self.log("确认战斗运行 · 采样费用条")
                if sample:
                    self.series.append(
                        dict(
                            ms=round((now - started) * 1000, 2),
                            dp=sample.dp,
                            pixels=sample.pixels,
                            mode=sample.mode.text,
                        )
                    )
                self.active_frame = frame
                if now - started >= (0.55 if sample and sample.mode.speed == 2 else 1.05):
                    self.pause()
                    return
            elif started is not None and time.monotonic() - started > 1.4:
                self.pause()
                return
            time.sleep(0.007)
        raise RuntimeError("未识别到完整的战斗界面，请检查是否有提示窗或剧情。")

    def pause(self):
        io = self.io
        for _ in range(2):
            wait_ready(io, self.log)
            for _i in range(2):
                state, _sample = self.observe(io.grab())
                if state is True:
                    return
                require(state is False, "暂停图标不明确，已停止操作。")
                time.sleep(0.022)
            io.check(True)
            io.press(32, 0.065)
            self.log("已发送暂停 · 正在核对")
            time.sleep(0.23)
            paused = 0
            running = 0
            for _i in range(16):
                state, sample = self.observe(io.grab())
                paused = paused + 1 if state is True and sample else 0
                running = running + 1 if state is False else 0
                if paused >= 2:
                    return
                time.sleep(0.075)
            require(running >= 5, "未确认暂停状态，请在游戏内核对。")
        raise RuntimeError("游戏仍在运行，请检查暂停键设置。")

    def result(self):
        readings = []
        for _ in range(4):
            frame = self.io.grab()
            state, sample = self.observe(frame)
            require(state is True and sample, "尚未确认暂停，请检查游戏。")
            readings.append((sample.dp, sample.pixels))
            time.sleep(0.06)
        require(len(set(readings[-3:])) == 1, "暂停后费用仍在变化，请检查游戏。")
        dp, pixels = readings[-1]
        self.log(f"已确认暂停 · {dp} 费 · 费用条 {pixels if pixels is not None else '未识别'} 像素")
        cards = match_cards(self.engine.portraits, frame)
        if self.active_frame is not None:
            moving = match_cards(self.engine.portraits, self.active_frame)
            if len(moving) > len(cards):
                cards = moving
        return dict(
            formation=self.request["members"],
            samples=self.series,
            paused=True,
            dp=dp,
            pixels=pixels,
            cards=[{"position": m.point, "score": round(m.score, 4), "candidates": m.choices} for m in cards],
        )


def run_trial(ticket, log):
    import hud
    import paths
    import pc
    import portraits
    import runner
    import win32api
    import win32event

    lock = win32event.CreateMutex(None, False, r"Local\ArkAxisSingleLive")
    if win32api.GetLastError() == 183:
        lock.Close()
        raise RuntimeError("已有执行器运行。")
    try:
        client = pc.Client("FramePool", "Seize", write=True)
        client.cancel = lambda: (log.path / "stop").exists()
        trial = Trial(client, ticket, SimpleNamespace(hud=hud, paths=paths, portraits=portraits), log)
        trial.start()
        try:
            trial.measure()
        except pc.EmergencyStop:
            if trial.active_frame is not None:
                runner.pause_on_stop(client, log)
            raise
        result = trial.result()
        save_json(log.path / "trial.json", result)
        log(f"已确认暂停 · {result['dp']} 费 · 读取 {len(result['cards'])} 张卡 · 未执行当前操作轴")
        return 0
    finally:
        lock.Close()
