"""One scoped game connection and stop listener for the whole Qt guidance session."""

import threading
from copy import deepcopy

from PySide6.QtCore import QThread, Signal

import axis_live
from arkdot.appdata import read_json, save_json
from arkdot.assist.cursor import prompts
from arkdot.assist.controller import Assistant, Controls
from arkdot.battle.replay import compile_replay


def last_cursor(plan):
    """A changed file, an unrelated session or a completed axis must never auto-resume."""
    try:
        base = axis_live.RUNS.resolve()
        state = read_json(base / ".last-assist.json")
        folder = (base / state["run"]).resolve()
        index = state["next"]
        if (
            folder.parent == base
            and type(index) is int
            and 0 < index < len(plan["actions"])
            and read_json(
                folder / ("step-plan.json" if (folder / "step-plan.json").is_file() else "plan.json")
            )
            == plan
        ):
            return index
    except (KeyError, OSError, TypeError, ValueError):
        pass
    return 0


class AssistJob(QThread):
    changed = Signal(object)

    def __init__(self, owner, options):
        super().__init__(owner)
        self.engine = owner.engine
        self.payload = deepcopy(owner.plan)
        self.options = deepcopy(options)
        self.controls = Controls(options["automatic"])
        self.index = options["index"]
        self.error = ""
        self.completed = False
        self.path = axis_live.LiveJob(self.payload, owner.ball.maa_dir, owner.ball.options).path
        save_json(self.path / "assist.json", self.options)
        self.log = axis_live.Journal(self.path)

    def checkpoint(self, index):
        self.index = index
        state = dict(run=self.path.name, next=index)
        save_json(self.path / "progress.json", state)
        save_json(self.path.parent / ".last-assist.json", state)

    def save_draft(self, plan):
        # Keep the launch snapshot for diagnosis and never overwrite the user's file.
        save_json(self.path / "step-plan.json", plan)

    def stop(self):
        self.controls.send("stop")

    def run(self):
        import win32api
        import win32event

        from arkdot.session import authorized

        pc = self.engine.pc
        lock = io = session = listener = None
        try:
            lock = win32event.CreateMutex(None, False, r"Local\ArkAxisSingleLive")
            if win32api.GetLastError() == 183:
                raise RuntimeError("已有执行器运行。")
            options = self.options
            stepwise = bool(options.get("stepwise"))
            if stepwise and not options["writable"]:
                raise RuntimeError("接管需要本次会话授权。")
            if options.get("prompts_only") and not options["writable"]:
                targets = prompts(self.engine, self.payload)
            else:
                targets = compile_replay(
                    self.payload,
                    native=stepwise or options.get("native", False) or not options["writable"],
                    stepwise=stepwise,
                )
            if options["writable"] and not authorized():
                raise RuntimeError("当前未获得本次会话授权。")
            if (options["automatic"] or options.get("formation")) and not options["writable"]:
                raise RuntimeError("仅提示模式无法启动自动操作。")
            if self.controls.closed.is_set():
                return
            io = pc.Client(self.payload.get("capture", "FramePool"), "Seize", write=options["writable"])
            if io.h != options["window"] or io.pid != options["pid"]:
                raise RuntimeError("确认后游戏窗口已经改变。")
            io.log = self.log
            session = Assistant(
                io,
                self.payload,
                targets,
                self.log,
                options,
                self.controls,
                self.changed.emit,
                self.checkpoint,
                self.engine,
                save_draft=self.save_draft,
            )
            listener = threading.Thread(
                target=self.controls.listen, args=(io, pc, session.follower), daemon=True
            )
            listener.start()
            if stepwise:
                self.log("手动跟轴 · F1 逐步 / 连续 · F2 接管 / 交还 · F3 取时 · F4 退出助手")
            else:
                self.log("等待当前战斗 · F8 切换接管 · F10 结束" if io.write else "仅提示 · 不发送输入")
            self.completed = session.run()
            self.log("本轴已完成" if self.completed else "已结束跟轴")
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            self.log("停止 · " + self.error)
        finally:
            self.controls.closed.set()
            if listener is not None and listener.is_alive():
                listener.join(0.5)
            try:
                if session:
                    session.finish()
            finally:
                if io:
                    io.release()
                if lock:
                    lock.Close()
