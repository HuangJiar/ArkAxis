"""The explicitly armed execution process. Opening a plan never launches this helper."""

import datetime
import subprocess
import sys
import time
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from arkdot.appdata import DATA, ROOT, read_json, save_json
from arkdot.engine.adapter import configure_modules
from arkdot.plan.timing import has_negative

RUNS = DATA / "runs"


class LiveJob:
    def __init__(self, plan, maa, options, *, trial=None, automatic=None):
        self.path = RUNS / datetime.datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f")
        self.path.mkdir(exist_ok=False, parents=True)
        save_json(self.path / "plan.json", plan)
        save_json(self.path / "resources.json", {"maa": str(maa), "game_data": options.get("game_data", "")})
        self.trial = trial
        self.automatic = automatic
        if trial:
            save_json(self.path / "trial-request.json", trial)
        elif automatic:
            save_json(self.path / "start.json", automatic)
        self.handle = None

    def launch(self, owner=0):
        import ctypes

        import pywintypes
        import win32con
        from win32com.shell import shell, shellcon

        mode = "--trial" if self.trial else "--automatic" if self.automatic else "--live"
        params = subprocess.list2cmdline(
            ["-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), mode, self.path.name]
        )
        try:
            result = shell.ShellExecuteEx(
                hwnd=int(owner),
                lpVerb="open" if ctypes.windll.shell32.IsUserAnAdmin() else "runas",
                lpFile=str(Path(sys.executable).with_name("python.exe")),
                lpParameters=params,
                lpDirectory=str(ROOT),
                nShow=win32con.SW_HIDE,
                fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
            )
        except pywintypes.error as error:
            if error.winerror == 1223:
                raise RuntimeError("已取消管理员授权，未启动执行。") from error
            raise
        self.handle = result["hProcess"]

    def poll(self):
        import win32con
        import win32process

        result = win32process.GetExitCodeProcess(self.handle)
        if result == win32con.STILL_ACTIVE:
            return None
        self.handle.Close()
        self.handle = None
        return result

    def status(self):
        try:
            return (self.path / "run.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def stop(self):
        (self.path / "stop").touch()


class Journal:
    def __init__(self, path):
        self.path = path
        self.start = time.perf_counter()

    def __call__(self, message):
        with (self.path / "run.log").open("a", encoding="utf-8") as stream:
            stream.write(f"{time.perf_counter() - self.start:7.2f} s   {message}\n")

    def save(self, name, image):
        import cv2

        cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tofile(str(self.path / (name + ".jpg")))


@contextmanager
def signed_cost_guard():
    """Block an unexpected overdraft before the stock runner can read it as positive.

    The pinned engine imports Reader by name in both entry and action code.
    Only the separate execution process uses the overrides.
    """
    import effect
    import paths
    import runner
    from hud import Reader

    from arkdot.battle.clock import hud_view, minus_sign, obscured_scale, read_hud
    from arkdot.battle.screen import squad_layout

    class GuardedReader(Reader):
        @staticmethod
        def check_sign(image):
            if minus_sign(image):
                raise RuntimeError("检测到负费，已停止。请核对战斗状态，当前执行引擎无法按负费计时。")

        def read(self, im):
            reading = read_hud(im)
            if reading is None and obscured_scale(im):
                return None
            scale = reading.ui_scale if reading else 1.0
            bottom = hud_view(im, scale)
            sample = super().read(bottom)
            if sample is not None:
                self.check_sign(bottom)
                if scale != 1:
                    top = hud_view(im, scale, upper=True)
                    sample = replace(sample, paused=Reader.is_paused(top))
            return sample

        def read_cost(self, im):
            reading = read_hud(im)
            if reading is None and obscured_scale(im):
                return None
            bottom = hud_view(im, reading.ui_scale if reading else 1.0)
            cost = super().read_cost(bottom)
            if cost is not None:
                self.check_sign(bottom)
            return cost

    original = runner.Reader, effect.Reader, runner.squad_button, runner.battle_pause_state

    def squad(im):
        info = squad_layout(paths.RESOURCE, im)
        if info and info[0] >= 0.92:
            _, practice, _, x, y = info
            return practice, (x / 1920, y / 1080)
        return original[2](im)

    def pause_state(im):
        reading = read_hud(im)
        if reading and reading.ui_scale != 1:
            state = original[3](hud_view(im, reading.ui_scale, upper=True))
            return state if state == reading.mode.paused else None
        return original[3](im)

    try:
        runner.Reader = effect.Reader = GuardedReader
        runner.squad_button = squad
        runner.battle_pause_state = pause_state
        yield
    finally:
        runner.Reader, effect.Reader, runner.squad_button, runner.battle_pause_state = original


def native_recording(payload, request):
    # The editor can outlive an in-place upgrade. Older "from start" jobs
    # have only an HWND/PID, even when the timeline was entirely recorded.
    return bool(
        request
        and request.get("mode") is None
        and (
            has_negative(payload)
            or any(isinstance(row, dict) and row.get("_record") for row in payload["actions"])
        )
    )


def old_editor_session(io, payload, targets, log, pressed):
    from types import SimpleNamespace

    import hud
    import paths
    import pc
    import plan
    import portraits

    from arkdot.assist.panel import inspect_entry
    from arkdot.assist.controller import Assistant, Controls

    engine = SimpleNamespace(pc=pc, paths=paths, plan=plan, hud=hud, portraits=portraits)
    entry = inspect_entry(engine, plan.first_step(payload) == 1 and not payload.get("_resume"))
    if (io.h, io.pid) != (entry["window"], entry["pid"]):
        raise RuntimeError("读取时游戏窗口已改变。")
    opts = dict(index=0, policy="late", native=True, formation=entry.get("formation"))
    session = Assistant(io, payload, targets, log, opts, Controls(True), lambda _: None, lambda _: None, engine)
    io.cancel = pressed.is_set
    log("录制轴使用游戏原生按键与鼠标，不依赖 AFA。更新后的跟轴提示需重开助手。")
    return session


def run_authorized(payload, log, request, *, targets=None):
    """Single explicitly confirmed plan, with the same engine and F10 stop as manual starts."""
    import threading

    import pc
    import runner
    import win32api
    import win32event

    from arkdot.battle.trial import wait_ready

    lock = win32event.CreateMutex(None, False, r"Local\ArkAxisSingleLive")
    running = win32api.GetLastError() == 183
    done = threading.Event()
    pressed = threading.Event()
    io = None
    session = None
    try:
        if running:
            log("已有执行器运行，未启动第二个。")
            return False
        mouse = payload.get("mouse", "Seize")
        io = pc.Client(payload.get("capture", "FramePool"), mouse, write=True)
        if io.h != request["window"] or ("pid" in request and io.pid != request["pid"]):
            raise RuntimeError("确认后游戏窗口已改变，未执行。")
        io.log = log
        io.cancel = pressed.is_set
        threading.Thread(target=runner.watch_stop, args=(done, pressed), daemon=True).start()
        if targets is not None and request.get("manual"):
            log("请切回关内暂停画面，按 F8 开始，F10 急停。")
            until = time.monotonic() + 180
            released = False
            while time.monotonic() < until:
                io.check()
                if not pc.key(0x77):
                    released = True
                elif released and pc.gui.GetForegroundWindow() == io.h:
                    break
                time.sleep(0.01)
            else:
                raise RuntimeError("等待 F8 超时。")
        wait_ready(io, log)
        if targets is not None and native_recording(payload, request):
            session = old_editor_session(io, payload, targets, log, pressed)
            session.execute()
            io.check(True)
            return True
        if targets is not None:
            from arkdot.battle.replay import Replay

            log(f"输入 前台鼠标 · 客户区 {io.check(True)} · 按费用回放")
            session = Replay(io, payload, targets, log)
            session.expected = request.get("paused_at")
            session.run()
            io.check(True)
            return True
        io.center()
        log(f"输入 {mouse} 客户区 {io.check(True)} · 已确认本轮授权，自动开始")
        effective = runner.prepare_battle(io, payload, log)
        try:
            runner.execute(io, effective, log)
        except runner.costbar.CostBarError as error:
            runner.pause_on_stop(io, log, str(error))
            return False
        io.check(True)
        return True
    except pc.EmergencyStop:
        if targets is None and io:
            runner.pause_on_stop(io, log)
        log("已急停，请核对暂停状态。")
        return False
    finally:
        done.set()
        if session:
            session.stop()
        if io:
            io.release()
        lock.Close()


def run_job(folder, *, check=False, trial=False, automatic=False):
    log = Journal(folder)
    try:
        options = read_json(folder / "resources.json")
        configure_modules(options["maa"], options)
        import pc
        import plan
        import runner

        if trial:
            if check or (folder / "stop").exists():
                log("开局测试未启动。")
                return 1
            from arkdot.battle.trial import run_trial

            return run_trial(read_json(folder / "trial-request.json"), log)

        payload = read_json(folder / "plan.json")
        request = read_json(folder / "start.json") if automatic else {}
        targets = None
        native = native_recording(payload, request) or (check and has_negative(payload))
        if request.get("mode") == "cost" or native:
            from arkdot.battle.replay import compile_replay

            targets = compile_replay(payload, native=native)
        elif has_negative(payload):
            raise ValueError("请通过操作轴的「从头执行」或「局中接管」执行负费步骤。")
        steps = targets or plan.compile_live(payload)
        if check:
            log(f"校验通过，{len(steps)} 步。")
            return 0
        if (folder / "stop").exists():
            log("已取消，未启动。")
            return 1

        # The same stop event is used by the upstream F10 poller and the UI stop button.
        def watch_stop(done, pressed):
            while not done.wait(0.008):
                if pc.key(0x79) or (folder / "stop").exists():
                    pressed.set()
                    return

        original = runner.watch_stop
        try:
            runner.watch_stop = watch_stop
            with signed_cost_guard() if targets is None else nullcontext():
                success = (
                    run_authorized(payload, log, request, targets=targets)
                    if automatic
                    else runner.run(payload, log)
                )
                if success:
                    log("执行完成，请核对战斗画面。")
                    return 0
        finally:
            runner.watch_stop = original
    except Exception as error:
        log(f"停止 · {error}")
    return 1


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("--live", "--check", "--trial", "--automatic"):
        sys.exit("请从操作轴编辑器启动。")
    directory = (RUNS / sys.argv[2]).resolve()
    if directory.parent != RUNS.resolve() or not directory.is_dir():
        sys.exit("无效的任务目录。")
    sys.exit(
        run_job(
            directory,
            check=sys.argv[1] == "--check",
            trial=sys.argv[1] == "--trial",
            automatic=sys.argv[1] == "--automatic",
        )
    )
