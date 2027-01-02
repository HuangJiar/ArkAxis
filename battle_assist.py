"""A single battle session. Manual mode never generates game input."""

import queue
import threading
import time
from dataclasses import dataclass

from arkdot.assist.cursor import Cursor, describe_action, progress_label, time_label
from arkdot.plan.audit import audit, deployment_warnings
from arkdot.battle.clock import read_hud
from arkdot.battle.trial import Trial, require
from arkdot.battle.replay import Pointer, Replay, compile_replay
from arkdot.operators.catalog import lookup
from arkdot.assist.timing import input_text, parse_time, retimed, sample_time


@dataclass(frozen=True)
class Guide:
    index: int
    auto: bool
    title: str
    timing: str
    status: str
    warning: str = ""
    adjusted: bool = False
    time_input: str | None = None
    continuous: bool = False
    capture_ready: bool = False
    formation: bool = False


class Controls:
    """Mode and ownership are independent. F2 release never waits on screen capture."""

    def __init__(self, automatic=False):
        self.closed = threading.Event()
        self.yielding = threading.Event()
        self.automatic = automatic
        self.continuous = False
        self.quit_requested = False
        self.capture_ready = False
        self.capture_pending = False
        self.manual = queue.SimpleQueue()
        self._lock = threading.Lock()
        self.pending_start = False
        # A single reserved slot prevents an edit, hotkey or delayed mouse
        # click from accidentally applying to the following row.
        self.step_index = None
        self.request = None

    def send(self, action, index=None):
        with self._lock:
            if action in ("quit", "stop"):
                if action == "quit":
                    self.quit_requested = True
                self.closed.set()
            if self.closed.is_set() or self.yielding.is_set():
                return
            if action == "mode" and self.step_index is not None:
                self.continuous = not self.continuous
                return True
            if action == "sample" and self.automatic:
                if self.capture_ready and index in (None, self.step_index):
                    self.capture_pending = True
                    return True
                return False
            if action == "toggle" and self.automatic:
                self.yielding.set()
            elif self.step_index is not None:
                if self.automatic or (index is not None and self.step_index != index):
                    return False
                if action == "toggle" and self.pending_start:
                    self.pending_start = False
                    if self.request in (("toggle", None), ("nudge", None)):
                        self.request = None
                    return False
                if self.request or action not in (
                    "toggle",
                    "back",
                    "next",
                    "edit",
                    "capture",
                    "sample",
                    "nudge",
                ):
                    return False
                self.pending_start = action in ("toggle", "nudge")
                self.request = (action, None)
                return True
            elif action == "toggle":
                # Two taps before the next captured frame cancel each other.
                self.pending_start = not self.pending_start
                if self.pending_start:
                    self.manual.put(action)
            elif not self.automatic and action in ("back", "next"):
                self.manual.put(action)

    def finish_edit(self, index, text):
        with self._lock:
            if self.request != ("edit", None) or index != self.step_index or self.closed.is_set():
                return False
            self.request = None if text is None else ("set", text)
            return True

    def take_request(self, *, edits_only=False):
        with self._lock:
            item = self.request
            if not item or item[0] in ("edit", "busy") or (edits_only and item[0] != "set"):
                return None
            self.request = ("busy", None)
            return item

    def ready(self, index):
        with self._lock:
            self.step_index = index
            self.request = None
            self.pending_start = False
            self.capture_ready = self.capture_pending = False

    def allow_capture(self, index):
        with self._lock:
            self.capture_ready = self.automatic and self.step_index == index and not self.cancelled()

    def consume_capture(self, *, finish=False):
        with self._lock:
            pending = self.capture_pending and self.capture_ready and not self.cancelled()
            self.capture_pending = False
            if finish:
                self.capture_ready = False
            return pending

    def following(self):
        with self._lock:
            return not self.automatic and not self.request and not self.closed.is_set()

    def cancelled(self):
        return self.closed.is_set() or self.yielding.is_set()

    def change(self, automatic):
        with self._lock:
            if automatic and (not self.pending_start or self.closed.is_set()):
                return False
            self.automatic = automatic
            self.pending_start = False
            self.yielding.clear()
            while not self.manual.empty():
                self.manual.get_nowait()
            return True

    def listen(self, io, pc, follower=None):
        keys = {0x79: "stop", 0x77: "toggle", 0x76: "next", 0x75: "back"}
        if self.step_index is not None:
            keys = {
                0x73: "quit",
                0x79: "stop",
                0x71: "toggle",
                0x70: "mode",
                0x72: "sample",
                0x74: "nudge",
                0x75: "back",
                0x76: "next",
            }
        last = set(keys)
        while not self.closed.wait(0.008):
            if follower and self.following():
                follower.poll()
            if pc.gui.GetForegroundWindow() != io.h:
                last = set(keys)
                continue
            current = {vk for vk in keys if pc.key(vk)}
            for vk in keys:
                if vk in current and vk not in last:
                    if vk == 0x73 and pc.key(0x12):  # Alt+F4 belongs to the foreground window.
                        continue
                    self.send(keys[vk])
                    break
            last = current


class Assistant(Replay):
    """Run only the current target, then commit its index after verification."""

    def __init__(
        self, io, payload, targets, log, options, controls, publish, checkpoint, engine=None, save_draft=None
    ):
        # Construct Pointer lazily. A hint-only session does not even park the cursor.
        super().__init__(io, payload, targets, log, pointer=False)
        self.interactive = bool(options.get("stepwise"))
        self.nudging = False
        if self.interactive:
            require(io.write, "接管需要本次会话授权。")
            ticket = options.get("formation")
            if ticket:
                require(
                    options["index"] == 0 and ticket.get("window") == io.h and ticket.get("pid") == io.pid,
                    "编队只允许从第一步开始，且必须是当前窗口。",
                )
            controls.continuous = False
            controls.change(False)
            controls.ready(options["index"])
        self.cursor = Cursor(targets, options["index"], "exact" if self.interactive else options["policy"])
        self.controls, self.publish, self.checkpoint = controls, publish, checkpoint
        self.engine = engine
        self.save_draft = save_draft
        self.feedback = ""
        self.issues = audit(engine, payload) if engine else {}
        self.overlaps = deployment_warnings(payload, (t.step for t in targets))
        self.formation = options.get("formation")
        self.use_native = self.interactive or options.get("native", False)
        self.native = None
        self.first = payload.get("_resume", {}).get("first", 1)
        self.note = ""
        self.previous = None
        self.last_draw = 0.0
        self.entered = False
        self.in_gesture = False
        self.begun = False
        self.selected = False
        self.reviewed = None
        self.follower = None
        if options.get("follow") and io.write:
            from arkdot.assist.manual_follow import Follower

            try:
                self.follower = Follower(io, controls, engine, payload["stage"], targets[0].base)
            except Exception as exc:
                self.log(f"无法启用手动识别 · {exc}")
                self.note = "手动识别不可用，请用 F7 标记完成"
        self.io.cancel = controls.cancelled

    def draw(self, reading=None, status="", *, force=False):
        c = self.cursor
        now = time.monotonic()
        if not force and now - self.last_draw < 0.055:
            return
        self.last_draw = now
        if c.done:
            hint = Guide(c.index, False, "本轴已完成", "", status or "F6 返回上一步", self.note)
        else:
            try:
                t = c.current
            except ValueError as exc:
                t = c.original
                self.note = str(exc)
            issue = self.issues.get(c.index)
            if (
                self.interactive
                and not status
                and not self.controls.automatic
                and reading
                and reading.mode.paused
                and not reading.mode.aiming
                and not reading.capped
                and t.distance(reading) == 0
                and not self.note
                and not issue
            ):
                status = f"{reading.mode.text} · F2 接管"
            hint = Guide(
                c.index,
                self.controls.automatic,
                describe_action(t),
                self.feedback + time_label(t),
                status or progress_label(t, reading),
                self.note or (issue.message if issue else self.overlaps.get(c.index, "")),
                t.when != c.original.when,
                input_text(t) if self.interactive else None,
                self.controls.continuous,
                self.controls.capture_ready,
                bool(self.formation),
            )
        if hint != self.previous:
            self.previous = hint
            self.publish(hint)

    def frame_reading(self, image):
        from arkdot.battle.clock import native_position

        reading = super().frame_reading(image)
        return native_position(reading) if self.use_native else reading

    def capture_during_wait(self, reading, *, finish=False):
        if not self.controls.consume_capture(finish=finish):
            return
        try:
            self.update_time(None, running=True, reading=reading)
        except ValueError as exc:
            self.feedback = ""
            self.note = str(exc)
            self.log("未更新时机 · " + self.note)

    def observe(self, reading):
        if self.controls.capture_pending:
            self.capture_during_wait(reading)
        self.draw(reading, status=self.native.status if self.native else "")

    def move_cursor(self, advance, *, redraw=True):
        c = self.cursor
        if advance:
            c.index += 1
        else:
            c.jump(max(0, c.index - 1))
        if self.interactive:
            self.controls.ready(c.index)
        self.checkpoint(c.index)
        self.reviewed = None
        self.note = self.feedback = ""
        if redraw:
            self.draw(force=True)

    def hand_back(self, reason=""):
        # On a normal handoff send no pause/unpause, escape or extra click. A
        # gesture that ended without verification still owns its original row.
        if self.follower:
            self.follower.reset()
        if self.interactive:
            self.nudging = False
            self.cursor.offset = 0.0
            self.controls.ready(self.cursor.index)
        self.controls.change(False)
        self.formation = None
        self.deadline = None
        self.armed = False
        self.scale = None
        self.pointer = False
        self.note = reason
        self.log(f"手动 · 下一步 {self.first + self.cursor.index} · {reason or '控制已交还'}")
        self.draw(force=True)

    def wait(self, target, lead, *, panel=False):
        """A short burst can overlap the previous mouse-up. Never silently skip a row."""
        while True:
            im, r = self.sample(lambda s: s.mode.speed is not None, "费用或速度不可读")
            if panel:
                require(r.mode.speed == 0.2 and r.mode.paused is not True, "选中面板已改变")
            else:
                require(r.mode.speed in (1, 2) and r.mode.paused is False, "战斗已暂停或切换状态")
            diff = target.distance(r)
            tolerance = max(3, self.plan.get("late", 0))
            if self.cursor.policy != "exact":
                # Some actions are recorded at the very same tick, especially
                # while paused. Allow one short input burst, not arbitrary jumps.
                tolerance = max(tolerance, min(36, target.base))
            require(diff >= -tolerance, "费用已跳过目标，请核对步骤后再接管")
            if diff <= lead:
                return im, r
            time.sleep(0.005)

    def align_entry(self, reading):
        target = self.cursor.original
        if (
            self.interactive
            and self.cursor.policy == "exact"
            and target.when is not None
            and target.distance(reading) < -2
        ):
            raise ValueError("已过目标，请改时机或按 F3 取当前。")
        self.cursor.align(reading)

    def opening_frame(self, stable):
        """Only the one-time formation transition may briefly lose foreground.
        Read without moving the pointer. Never repeat the start click or send
        input to the background. A deliberate switch returns control to the user.
        """
        import pc

        deadline = time.monotonic() + 75
        lost = None
        while time.monotonic() < deadline:
            self.io.check()
            now = time.monotonic()
            if lost is not None and now - lost > 1.5:
                raise InterruptedError("加载时游戏离开前台，请核对战斗后再接管")
            if pc.gui.GetForegroundWindow() != self.io.h:
                if lost is None:
                    lost = now
                    self.draw(status="加载中 · 等待游戏回到前台", force=True)
                self.controls.closed.wait(0.016)
                continue
            if lost is not None:
                self.log("加载时短暂失焦 · 同一游戏窗口已回到前台")
                lost = None
            image = self.io.grab(False)
            reading = self.frame_reading(image)
            if pc.gui.GetForegroundWindow() != self.io.h:
                lost = time.monotonic()
                continue
            self.io.check(True)
            if reading and reading.pixels is not None and stable(reading):
                return reading
            self.draw(status="等待战斗画面")
            self.controls.closed.wait(0.01)
        raise RuntimeError("未等到战斗画面，已交还，请核对当前关卡")

    def enter(self):
        if self.interactive:
            self.cursor.policy = "late" if self.controls.continuous else "exact"
        self.io.check(True)
        require(self.io.write, "当前仅提示，需会话授权才能接管")
        self.check_issue()
        self.pointer = Pointer(self.io)
        self.note = ""
        self.draw(status="正在核对现场", force=True)
        from_squad = bool(self.formation)
        if from_squad:
            ticket, self.formation = self.formation, None
            require(self.cursor.index == 0 and not self.entered, "编队只允许从头开始")
            self.draw(status="已确认编队 · 等待进入战斗", force=True)
            Trial(self.io, ticket, self.engine, self.log).start()
            self.draw(status="等待战斗画面", force=True)
        self.entered = True

        first = self.cursor.original.step
        can_continue_panel = first.kind in ("skill", "retreat") and (
            bool(lookup(first.name)) or first.name == "棋子"
        )

        def stable(r):
            speed = r.mode.speed
            return (
                not r.mode.aiming
                and r.mode.paused is not None
                and (speed in (1, 2) or (speed == 0.2 and can_continue_panel))
            )

        reason = "需在战斗内，先完成选向或收起面板"
        if from_squad:
            before = self.opening_frame(stable)
        else:
            _, before = self.sample(stable, reason, 1.25)
        self.selected = before.mode.speed == 0.2
        self.scale = before.ui_scale
        if self.use_native:
            from battle_native import NativePlay

            self.native = NativePlay(self)
            if not before.mode.paused:
                self.armed = True
                _, before = self.native.freeze(before)
            self.log("原生战斗控制 · 空格 / Esc 暂停 · E 技能 · Q 撤退")

        def same_view(a):
            return (
                stable(a) and a.mode.paused == before.mode.paused and (a.mode.speed == 0.2) == self.selected
            )

        if first.kind == "deploy" and self.pointer.uncover_bar():
            self.log("已移开遮挡底栏的光标，重新核对头像")
        image, r = self.sample(same_view, reason)
        if r.mode.paused:
            require((r.dp, r.pixels) == (before.dp, before.pixels), "暂停读数不稳定")
        self.align_entry(r)
        if self.selected:
            self.check_panel(self.cursor.current, image, r)
        elif self.cursor.current.step.kind == "deploy":
            # Confirm availability before unpausing. If a ready clock is
            # running, expensive first-time matching may itself take several ticks.
            if not self.native or self.native.cooling(self.cursor.current, image) is None:
                self.origin(self.cursor.current, image, r)
        _, again = self.sample(same_view, reason)
        if r.mode.paused:
            require((again.dp, again.pixels) == (r.dp, r.pixels), "暂停现场已变化")
        self.align_entry(again)
        self.io.check(True)
        self.deadline = time.monotonic() + self.plan.get("timeout", 240)
        self.armed = True
        self.log(
            f"关内接管 · 第 {self.first + self.cursor.index} 步 · {again.dp} 费 · 偏移 {self.cursor.offset:+.3f} 费"
        )
        self.draw(again, force=True)
        if again.mode.paused and not self.native:
            self.toggle(again)
            if not self.selected:
                self.field(False)

    def check_panel(self, target, im, r):
        name = super().check_panel(target, im, r)
        if (lookup(target.step.name) or target.step.name == "棋子") and not name:
            # A click may return a frame before the text finishes sliding in.
            time.sleep(0.08)
            im, r = self.sample(lambda a: a.mode.speed == 0.2 and not a.mode.aiming, "干员面板已关闭")
            require(super().check_panel(target, im, r), "无法核实选中干员和技能，请手动确认")

    def perform(self, target):
        if self.native:
            return self.native.act(target)
        if not self.selected:
            return super().perform(target)
        self.selected = False
        # Never re-tap the tile while its skill/retreat panel is open.
        im, r = self.sample(
            lambda a: a.mode.speed == 0.2 and a.mode.paused is False and not a.mode.aiming,
            "选中面板已改变",
        )
        self.check_panel(target, im, r)
        self.complete_selection(target)

    def check_issue(self):
        i = self.cursor.index
        if self.interactive:
            t = self.cursor.original
            require(t.when is not None or t.step.kind == "pulse", "请先改时机或按 F3 取当前。")
        if i in self.issues and self.reviewed != i:
            self.reviewed = i
            key = "F2" if self.interactive else "F8"
            raise RuntimeError(key + " 确认执行，F7 跳过 · " + self.issues[i].message)

    def execute(self):
        try:
            self.execute_once()
        except (RuntimeError, ValueError, OSError) as exc:
            if self.native and not isinstance(exc, InterruptedError):
                self.native.pause_on_error()
            raise
        finally:
            if self.native:
                self.native.close()
                self.native = None

    def action_count(self, target):
        # For an explicit pulse the pause pair itself is the action. Timing
        # pulses while seeking a deployment, skill or retreat do not count.
        if self.native and target.step.kind == "pulse":
            return self.native.keys.pause_count
        return self.pointer.strokes

    def execute_once(self):
        if self.nudging:
            from battle_native import NativePlay

            self.io.check(True)
            self.pointer = Pointer(self.io)
            self.native = NativePlay(self)
            delta = self.native.advance_once(self.cursor.original)
            self.armed = False
            self.note = f"费用尺变化 {delta:+d} 格 · 未改时机，F3 取当前"
            return
        self.enter()
        c = self.cursor
        while not c.done:
            self.io.check(True)
            self.check_issue()
            target = c.current
            self.log(f"#{self.first + c.index} {describe_action(target)} · {time_label(target)}")
            previous = self.action_count(target)
            try:
                self.perform(target)
            except Exception:
                self.in_gesture = self.action_count(target) != previous
                raise
            # NativePlay confirms a paused HUD before returning, including
            # waits and pulses. Do not resume even if pause_end was disabled.
            stop_here = self.interactive and not self.controls.continuous
            self.move_cursor(True, redraw=not stop_here)
            if self.interactive:
                self.cursor.policy = "late" if self.controls.continuous else "exact"
            if stop_here:
                self.armed = False
                self.log(f"逐步 · 第 {self.first + c.index - 1} 步完成 · 已暂停")
                return
        if self.plan.get("pause_end", True):
            self.pause()
        else:
            if self.native:
                _, r = self.native.paused()
                if r.mode.paused:
                    self.native.keys.tap("space")
                    self.field(False)
            self.armed = False

    def update_time(self, text, *, running=False, reading=None):
        c = self.cursor
        require(not c.done and c.original.step.kind != "pulse", "这一步没有可修改的费用时机。")
        target = c.original
        when = (
            sample_time(self.io, target, running=running, first=reading)
            if text is None
            else parse_time(text, target.base)
        )
        if when != target.when:
            candidate = retimed(self.plan, c.index, when)
            targets = compile_replay(candidate, native=True, stepwise=True)
            issues = audit(self.engine, candidate) if self.engine else {}
            if self.save_draft:
                self.save_draft(candidate)
            self.plan["actions"] = candidate["actions"]
            self.targets[:] = targets
            self.issues = issues
            self.reviewed = None
        self.cursor.offset = 0.0
        label = "已取时" if text is None else "已改为"
        self.note = ""
        self.feedback = label + " "
        self.log(
            f"调时 · 第 {self.first + c.index} 步 · {time_label(target)} → {label} {time_label(c.original)}"
        )

    def step_request(self, foreground, *, edits_only=False):
        controls = self.controls
        request = controls.take_request(edits_only=edits_only)
        if request is None:
            return
        action, text = request
        c = self.cursor
        try:
            require(controls.step_index == c.index, "下一步已变更，请重新核对。")
            # The input box owns focus. A typed edit needs no access to the game.
            if action == "set":
                self.update_time(text)
            elif not foreground:
                self.note = "请切回明日方舟再操作。"
            elif self.formation and action != "toggle":
                self.note = "请先进入战斗。"
            elif action in ("capture", "sample"):
                self.update_time(None, running=action == "sample")
            elif action in ("back", "next"):
                if self.follower:
                    if action == "next" and time.monotonic() - self.follower.last < 0.35:
                        return
                    self.follower.reset()
                if action == "back" or not c.done:
                    self.move_cursor(action == "next", redraw=False)
            elif action in ("toggle", "nudge") and not c.done:
                if action == "toggle" and c.original.when is None and c.original.step.kind != "pulse":
                    self.note = "请先改时机或按 F3 取当前。"
                elif controls.change(True):
                    if self.follower:
                        self.follower.reset()
                    self.nudging = action == "nudge"
                    self.note = self.feedback = ""
                    self.in_gesture = False
        except (OSError, RuntimeError, ValueError) as exc:
            if controls.closed.is_set() and isinstance(exc, InterruptedError):
                raise
            self.feedback = ""
            self.note = str(exc) or "未能更新时机，请重试。"
            self.log("逐步 · " + self.note)
        finally:
            if not controls.automatic:
                controls.ready(c.index)
        self.draw(force=True)

    def manual_frame(self, foreground):
        """A fee drop by itself cannot confirm a manual move."""
        if self.interactive:
            self.step_request(foreground)
            if self.controls.automatic:
                return
        if not foreground:
            self.draw(status="请切回明日方舟")
            self.controls.change(False)
            return
        if not self.controls.manual.empty():
            action = self.controls.manual.get_nowait()
            if action == "toggle" and not self.cursor.done:
                if self.io.write:
                    if self.controls.change(True):
                        self.note = ""
                        self.in_gesture = False
                    return
                self.controls.change(False)
                self.note = "仅提示模式，请使用会话授权"
            elif action == "toggle":
                self.controls.change(False)
            elif self.formation:
                self.draw(status="编队已核对 · F8 开始行动", force=True)
                return
            elif action == "back":
                if self.follower:
                    self.follower.reset()
                self.move_cursor(False)
            elif action == "next" and not self.cursor.done:
                if self.follower:
                    if time.monotonic() - self.follower.last < 0.35:
                        return  # A manual F7 and visual confirmation can arrive together.
                    self.follower.reset()
                self.move_cursor(True)
        if self.cursor.done:
            self.draw()
            return
        # Calling grab(active=True) can park the pointer. Manual play never does so.
        picture = self.io.grab(False)
        reading = read_hud(picture)
        if self.formation:
            if not reading:
                self.draw(
                    status="编队已核对 · F2 开始行动" if self.interactive else "编队已核对 · F8 开始行动"
                )
                return
            # The user entered the battle manually. Never reuse the start ticket.
            self.formation = None
            self.note = ""
        if self.follower and self.controls.following():
            try:
                if self.follower.error:
                    raise RuntimeError(self.follower.error)
                matched = self.follower.observe(picture, reading, self.cursor.original)
                if matched:
                    self.log(
                        f"手动确认 · 第 {self.first + self.cursor.index} 步 · {describe_action(self.cursor.original)}"
                    )
                    if not self.interactive and self.cursor.policy == "late" and matched.pixels is not None:
                        self.cursor.align(matched)
                    self.move_cursor(True)
            except Exception as exc:
                self.log(f"手动跟随已停用 · {exc}")
                self.follower.error = str(exc)
                self.follower = None
                self.note = "手动识别不可用，请按 F7 标记完成"
        self.draw(reading)

    def run(self):
        import pc

        self.checkpoint(self.cursor.index)
        self.draw(status="等待游戏前台", force=True)
        while not self.controls.closed.is_set():
            try:
                foreground = pc.gui.GetForegroundWindow() == self.io.h
                # Exclusive fullscreen may minimize while the timing field is
                # focused. Process edits only. Revalidate the client on return.
                if (
                    self.interactive
                    and not foreground
                    and not self.controls.automatic
                    and pc.gui.IsIconic(self.io.h)
                ):
                    self.manual_frame(False)
                    self.controls.closed.wait(0.09)
                    continue
                self.io.check()
                if not self.controls.automatic:
                    self.manual_frame(foreground)
                    self.controls.closed.wait(0.032 if foreground else 0.09)
                    continue
                if not foreground and not self.begun and not self.interactive:
                    self.draw(status="请切回明日方舟")
                    self.controls.closed.wait(0.045)
                    continue
                require(foreground, "游戏失去焦点")
                self.begun = True
                self.execute()
                if self.interactive and not self.cursor.done:
                    self.hand_back(self.note if self.nudging else "")
                    continue
                return True
            except pc.EmergencyStop:
                if self.controls.closed.is_set() or not self.controls.yielding.is_set():
                    return False
                self.hand_back("动作中断，已完成按 F7" if self.in_gesture else "")
            except (RuntimeError, ValueError, OSError) as exc:
                if not self.controls.automatic:
                    raise
                if self.controls.closed.is_set():
                    return False
                self.hand_back(str(exc))
        return False

    def finish(self):
        if self.interactive and not self.controls.automatic:
            # Enter followed immediately by F10 must retain the accepted edit.
            # Never consume a pending game command here.
            self.step_request(False, edits_only=True)
        if self.armed and self.controls.automatic and not self.controls.yielding.is_set():
            # Emergency/end cleanup is separate from the manual handoff. Only
            # try to pause an active foreground battle, never a manual session.
            self.stop()
