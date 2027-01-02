"""Replay short DP-based recordings on a paused PC battle using only visible UI.

The original ArkAxis executor remains responsible for AFA, CD and frame scripts.
This mode never clicks a formation/start button and never derives a time from a
wall-clock delay. Deadlines stop a stalled session, they cannot fire a gesture.
"""

import time
from dataclasses import dataclass
from types import SimpleNamespace

from arkdot.plan.timing import describe, preview, restore_timings
from arkdot.battle.clock import read_hud
from arkdot.battle.trial import require
from arkdot.operators.catalog import canonical, lookup


@dataclass(frozen=True)
class Target:
    step: object
    when: dict | None
    base: int
    skill: int | None

    def distance(self, r):
        """Signed distance in nominal ticks. A negative cycle takes twice as long."""
        if self.when is None or r is None or r.pixels is None:
            return None
        dp = self.when["dp"]
        period = self.base * (2 if dp < 0 else 1)
        observed = self.base * (2 if r.dp < 0 else 1)
        if "pct" in self.when:
            want = self.when["pct"] * period / 100
            now = r.percent * observed / 100
        else:
            want = self.when.get("tick", 0)
            now = r.tick(observed)
        return dp * period + want - (r.dp * observed + now)


def compile_replay(payload, *, native=False, stepwise=False):
    import plan
    import ruler

    if payload.get("external_ruler") or payload.get("clock", "bar") != "bar":
        raise ValueError("按费用回放需要画面费用条。外部尺或估时轴请用原版执行。")
    engine = SimpleNamespace(plan=plan, ruler=ruler)
    safe, changes = preview(engine, payload)
    steps = restore_timings(plan.compile_live(safe), changes)
    base = ruler.plan_cycle(payload)
    if not 2 <= base <= 180:
        raise ValueError("请指定关卡的基础回费周期。")
    targets = []
    for i, (step, raw) in enumerate(zip(steps, payload["actions"], strict=True), plan.first_step(payload)):
        row = plan.unpack_action(raw)
        at = row.get("at")
        if native and step.kind == "pulse":
            targets.append(Target(step, None, base, None))
            continue
        if (
            step.kind not in ("deploy", "retreat", "skill", "wait")
            or step.slow_after
            or step.step_after
            or step.slow_before
            or step.step_before
        ):
            raise ValueError(f"第 {i} 步有逐帧或选点设置，请使用原版执行。")
        # A step session can fill a missing time before arming the row. Normal
        # replay still rejects drafts and never treats a missing time as zero.
        if not (native and stepwise and at is None):
            if not isinstance(at, dict) or "dp" not in at:
                raise ValueError(f"第 {i} 步请先指定当前费用和刻度或条长。逻辑帧和冷却轴使用原版执行。")
            if "pct" in at and (type(at["pct"]) not in (int, float) or not 0 <= at["pct"] < 100):
                raise ValueError(f"第 {i} 步条长无效。")
        skill = row.get("_skill")
        if skill is not None and (type(skill) is not int or skill <= 0):
            raise ValueError(f"第 {i} 步技能序号无效。")
        unit = lookup(step.name) if step.name else None
        if skill and unit and skill > len(unit["skills"]):
            raise ValueError(f"第 {i} 步所选技能不在这名干员的资料中。")
        if step.kind == "skill" and unit and skill and unit["skills"][skill - 1]["trigger"] != "手动触发":
            raise ValueError(f"第 {i} 步标注的是自动或被动技能，请核对。")
        if step.kind == "deploy" and not step.path[0] and not step.name:
            raise ValueError(f"第 {i} 步缺少干员或卡位。")
        targets.append(Target(step, at, base, skill))
    return targets


def preflight(payload, *, native=False):
    import plan

    from axis_engine import OPS

    targets = compile_replay(payload, native=native)
    first = targets[0]
    if native:
        return (
            f"{payload['stage']}    ·    {len(targets)} 步    ·    从第 {plan.first_step(payload)} 步开始\n"
            f"首步    {OPS[first.step.kind]} {first.step.name}    ·    {describe(first.when, payload) if first.when else '按顺序'}\n\n"
            f"原生接管，负费半速。负费每费 {2 * first.base} 刻度，回到 0 费后每费 {first.base} 刻度。"
        )
    return (
        f"{payload['stage']}    ·    {len(targets)} 步    ·    从第 {plan.first_step(payload)} 步开始\n"
        f"首步    {OPS[first.step.kind]} {first.step.name}    ·    {describe(first.when, payload)}\n\n"
        "请先在对应关卡暂停，核对格位、干员和技能。只操作当前战斗，按屏幕上的费用与条长回放，结束后自动暂停。\n\n"
        "支持负费。无需 AFA，实际生效可能偏差数帧。读数异常、费用越过目标或目标不明时会停止。"
    )


def placement_seen(frame, point):
    """Evidence while the mouse is held, separate from post-release verification."""
    import numpy as np

    h, w = frame.shape[:2]
    x, y = round(point[0] * w), round(point[1] * h)
    rx, ry = max(2, round(0.022 * w)), max(2, round(0.028 * h))
    tile = frame[max(0, y - ry) : y + ry + 1, max(0, x - rx) : x + rx + 1, :3]
    panel = frame[round(0.425 * h) : round(0.525 * h), : w // 7, :3]
    if not tile.size or not panel.size:
        return False
    b, g, r = np.moveaxis(tile.astype(np.int16), -1, 0)
    highlighted = ((g > 90) & (g - r >= 20) & (g - b >= 14)).mean()
    b, g, r = np.moveaxis(panel.astype(np.int16), -1, 0)
    hp = ((b > 175) & (b - g > 20) & (g - r > 50)).mean(axis=1)
    if highlighted < 0.06 or hp.max() < 0.65:
        return False
    # Green means the tile is legal. The attack-range hatch appears when the
    # dragged operator actually snaps to it. Check a local neighbourhood only.
    dx, dy = round(0.20 * w), round(0.19 * h)
    region = frame[max(0, y - dy) : y + dy, max(0, x - dx) : x + dx, :3]
    shift = max(1, round(0.010 * h))
    if min(region.shape[:2]) <= shift:
        return False
    b, g, r = np.moveaxis(region.astype(np.int16), -1, 0)
    orange = (r > 155) & (r - g > 41) & (g > 65) & (g - b > 43) & (b < 128)
    along = np.count_nonzero(orange[shift:, :-shift] & orange[:-shift, shift:])
    across = np.count_nonzero(orange[shift:, shift:] & orange[:-shift, :-shift])
    return bool(along - across > orange.size * 0.006)


def hover_check(pointer, point, log):
    checked = False

    def check():
        nonlocal checked
        pointer.io.check(True)
        frame = pointer.io.grab(False)
        pointer.io.check(True)
        ok = placement_seen(frame, point)
        if ok:
            log("已看到落点和攻击范围" + (" · 同格微调后" if checked else ""))
        elif checked:
            # Devices and some operators have no visible attack-range overlay.
            log("未看到攻击范围，松手后继续核对选向")
        checked = True
        return ok

    return check


class Pointer:
    """Foreground-only gestures. Do not park the pointer before Unity handles up."""

    def __init__(self, io):
        import win32gui

        require(io.write, "只读会话不接受输入。")
        self.io = io
        self.origin = win32gui.ClientToScreen(io.h, (0, 0))
        self.size = io.check(True)
        self.strokes = 0

    def delay(self, seconds):
        """Respond to a handoff even while the game is processing the last gesture."""
        end = time.monotonic() + seconds
        while True:
            self.io.check(True)
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, 0.012))

    def move(self, point):
        import win32api
        import win32gui

        io = self.io
        require(
            io.check(True) == self.size and win32gui.ClientToScreen(io.h, (0, 0)) == self.origin,
            "窗口已移动或改变大小，回放已停止。",
        )
        require(len(point) == 2 and all(0.002 < v < 0.998 for v in point), "操作位置越界。")
        pos = tuple(v + round(n * f) for v, n, f in zip(self.origin, self.size, point, strict=True))
        require(win32gui.WindowFromPoint(pos) == io.h, "目标被其他窗口遮挡。")
        win32api.SetCursorPos(pos)
        return pos

    def uncover_bar(self):
        """Move an idle cursor off the cards before taking a matching frame."""
        import pc
        import win32api

        self.io.check(True)
        x, y = (v - o for v, o in zip(win32api.GetCursorPos(), self.origin, strict=True))
        w, h = self.size
        if not (0 <= x < w and 0 <= y < h and (y >= 0.80 * h or (x >= 0.86 * w and y >= 0.68 * h))):
            return False
        require(not any(pc.key(k) for k in (1, 2, 4)), "鼠标仍按下，已交还。")
        self.move((0.805, 0.38))
        self.delay(0.055)
        return True

    def stroke(self, start, end=None, *, quick=False, placement=False, hover=None):
        import pc
        import win32api
        import win32con
        import win32gui

        xy = self.move(start)
        self.delay(0.013 if quick else 0.046)
        require(
            win32api.GetCursorPos() == xy
            and win32gui.WindowFromPoint(xy) == self.io.h
            and win32gui.ClientToScreen(self.io.h, (0, 0)) == self.origin,
            "鼠标或窗口位置发生变化。",
        )
        require(not any(pc.key(k) for k in (1, 2, 4, 16, 17, 18, 32)), "请松开鼠标、修饰键和空格。")
        self.io.check(True)
        self.strokes += 1
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        try:
            if end:
                hold, count, interval, settle = (
                    (0.050, 14, 0.008, 0.038) if quick else (0.08, 14, 0.012, 0.055)
                )
                if placement and not quick:
                    # A verified retry allows the tilted placement camera to settle.
                    hold, count, interval, settle = 0.12, 22, 0.012, 0.32
                elif placement and end[1] < 0.30:
                    # A release on the upper edge can precede the tile highlight.
                    hold, count, interval, settle = 0.075, 18, 0.009, 0.13
                self.delay(hold)
                for i in range(1, count + 1):
                    dest = self.move(tuple(a + (b - a) * i / count for a, b in zip(start, end, strict=True)))
                    self.delay(interval)

                def still_here():
                    require(
                        win32api.GetCursorPos() == dest
                        and win32gui.WindowFromPoint(dest) == self.io.h
                        and win32gui.ClientToScreen(self.io.h, (0, 0)) == self.origin,
                        "松手前指针或窗口发生变化，已停止。",
                    )

                if hover is None:
                    self.delay(settle)
                else:
                    # Allow Unity to finish tilting the board. A final tiny movement
                    # within the tile refreshes hit-testing after a late camera shift.
                    self.delay(min(settle, 0.085))
                    still_here()
                    if not hover():
                        # The high tile can be lit even when the operator has
                        # not snapped into it. Stay well inside the same tile.
                        self.delay(max(0.035, settle - 0.085))
                        vertical = 1 if end[1] < 0.5 else -1
                        for dx, dy in ((-0.002, 0.007), (0.002, 0.006), (0, 0)):
                            still_here()
                            dest = self.move((max(0.003, min(0.997, end[0] + dx)), end[1] + vertical * dy))
                            self.delay(0.034)
                        hover()
                still_here()
            else:
                self.delay(0.050 if quick else 0.088)
            self.io.check(True)
        finally:
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        self.delay(0.045 if quick else (0.14 if end else 0.18))


class Replay:
    def __init__(self, io, payload, targets, log, pointer=None):
        self.io, self.plan, self.targets, self.log = io, payload, targets, log
        self.pointer = pointer if pointer is not None else Pointer(io)
        self.armed = False
        self.scale = None
        self.expected = None
        self.deadline = None

    def frame_reading(self, image):
        return read_hud(image)

    def sample(self, condition, why, timeout=1.55):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.deadline is not None and time.monotonic() > self.deadline:
                raise RuntimeError("回放已超时。")
            picture = self.io.grab(True)
            reading = self.frame_reading(picture)
            self.observe(reading)
            if (
                reading
                and reading.pixels is not None
                and (self.scale is None or reading.ui_scale == self.scale)
                and condition(reading)
            ):
                return picture, reading
            time.sleep(0.009)
        raise RuntimeError(why)

    def observe(self, reading):
        """An attached live display may consume the same frame without another capture."""

    def field(self, paused):
        return self.sample(
            lambda r: r.mode.paused is paused and r.mode.speed in (1, 2),
            "未检测到稳定的战斗暂停画面。" if paused else "没有确认战斗继续，已停止。",
        )

    def toggle(self, r):
        self.pointer.stroke((1 - 0.056 * r.ui_scale, 0.074 * r.ui_scale))
        self.pointer.move((0.805, 0.38))

    def pause(self):
        self.deadline = None
        _, r = self.sample(lambda x: x.mode.paused is not None, "无法确认暂停按钮，请检查游戏。")
        if not r.mode.paused:
            self.toggle(r)
        _, r = self.sample(lambda x: x.mode.paused is True, "未确认暂停，请检查游戏。")
        _, second = self.sample(lambda x: x.mode.paused is True, "请检查暂停状态。")
        require((r.dp, r.pixels) == (second.dp, second.pixels), "暂停读数仍在变化，请检查游戏。")
        phase = "已满" if r.capped else f"条长 {r.percent:g}%"
        self.log(f"确认暂停 · {r.dp} 费 · {phase}")
        self.armed = False

    def wait(self, target, lead, *, panel=False):
        while True:
            im, r = self.sample(lambda s: s.mode.speed is not None, "无法读取费用或速度。")
            if panel:
                require(r.mode.speed == 0.2 and r.mode.paused is not True, "选中状态已改变，停止操作。")
            else:
                require(r.mode.speed in (1, 2) and r.mode.paused is False, "战斗状态已变化。")
            diff = target.distance(r)
            tolerance = max(3, self.plan.get("late", 0))
            if diff < -tolerance or r.dp > target.when["dp"]:
                raise RuntimeError(f"已越过目标费用，当前 {r.dp} 费，条长 {r.percent:g}%。")
            if diff <= lead:
                return im, r
            time.sleep(0.004)

    def origin(self, target, picture, r):
        import cards
        import portraits

        from arkdot.operators.cards import match_cards

        step = target.step
        chip = self.plan.get("portraits", {}).get(step.name)
        key = portraits.lookup(step.name)
        if chip:
            try:
                point, score = cards.locate(picture, chip)
            except (ValueError, RuntimeError):
                if not portraits.known(step.name):
                    raise
            else:
                match = match_cards(portraits, picture, point, scale=r.ui_scale)
                if step.name == "棋子":
                    require(
                        score >= 0.87 and abs(point[1] - (1 - 0.076 * r.ui_scale)) < 0.022,
                        "棋子头像尚未确认，请核对冷却与数量。",
                    )
                require(
                    not match or key in match[0].choices or not portraits.known(step.name),
                    "绑定的头像和当前卡片身份不一致。",
                )
                self.log(f"头像 {step.name} · 外观匹配 {score:.0%}")
                return point
        if portraits.known(step.name):
            return portraits.resolve(picture, step.name)[0]
        require(step.path[0] and step.path[0][1] >= 0.815, "请先绑定头像或卡位。")
        return step.path[0]

    def check_panel(self, target, im, r):
        import cards
        import paths

        from arkdot.battle.screen import _lines, panel_identity, panel_patches

        step = target.step
        patches = panel_patches(im, r.ui_scale)
        if step.name == "棋子":
            label, ability = _lines(paths.RESOURCE.parent, patches)
            if not label:
                return ""
            require(label == "棋子", f"实际选中 {label}，未确认棋子。")
            self.log(f"选中 棋子 · {ability}")
            return label
        label, skill = panel_identity(paths.RESOURCE.parent, patches)
        if label:
            if lookup(step.name):
                require(canonical(step.name) == label, f"实际选中 {label}，与计划的 {step.name} 不符。")
            if target.skill:
                require(target.skill == skill, f"{label} 当前携带 S{skill}，请核对技能。")
            self.log(f"选中 {label} S{skill}")
        if step.kind == "skill":
            if not cards.ready(im, step.path[1]):
                self.log("等待目标时机，按下前再次检查技能就绪状态。")
        return label

    def verify(self, step, r):
        picture, after = self.field(False)
        if step.kind == "deploy" and step.cost is None and step.name == "指挥中心" and after.dp >= r.dp:
            # A zero-price device produces no DP edge. Confirm that its card has
            # actually left a readable strip instead of accepting a failed drag.
            import portraits

            from arkdot.operators.cards import match_cards

            for _ in range(4):
                hits = match_cards(portraits, picture, scale=after.ui_scale)
                if any(hit.name for hit in hits) and not any(step.name in hit.choices for hit in hits):
                    self.log(f"{step.name} 已从底栏移除，未观察到扣费。")
                    break
                time.sleep(0.06)
                picture, after = self.field(False)
                if after.dp < r.dp:
                    break
            else:
                raise RuntimeError(f"未确认{step.name}离开底栏，请核对部署。")
        elif step.kind == "deploy" and step.cost != 0:
            if after.dp >= r.dp and not step.skip_deploy_check:
                _, after = self.sample(
                    lambda a: a.mode.speed in (1, 2) and a.dp < r.dp, "没有确认部署扣费，请核对画面。", 0.65
                )
        elif step.kind == "retreat" and after.dp <= r.dp:
            self.log("暂未观察到返费，请核对撤退结果。")
        self.log(f"操作前后 {r.dp} → {after.dp} 费 · 条长 {r.percent:g}% → {after.percent:g}%")

    def perform(self, target):
        step = target.step
        if step.kind == "wait":
            self.wait(target, 0)
            return
        deploy = step.kind == "deploy"
        directional = deploy and len(step.path) > 2
        lead = step.lead or (20 if deploy else 14)
        if deploy:
            self.pointer.uncover_bar()
        image, r = self.wait(target, lead)
        if deploy:
            start = self.origin(target, image, r)
            # Loading a new portrait bank may take time. Recheck after matching.
            _, r = self.wait(target, lead)
            if not directional:
                _, r = self.wait(target, 6)
            endpoint = step.path[1]
            hover = (
                hover_check(self.pointer, endpoint, self.log) if directional and endpoint[1] < 0.30 else None
            )
            self.pointer.stroke(start, endpoint, placement=hover is not None, hover=hover)
            if not directional:
                self.verify(step, r)
                return
        else:
            self.pointer.stroke(step.path[0])
        im, r = self.sample(
            lambda x: (
                x.mode.speed == 0.2
                and x.mode.paused is not True
                and (x.mode.aiming if deploy else not x.mode.aiming)
            ),
            "没有确认方向选择或干员面板。",
        )
        if not deploy:
            self.check_panel(target, im, r)
        self.complete_selection(target)

    def complete_selection(self, target):
        step = target.step
        deploy = step.kind == "deploy"
        im, r = self.wait(target, 2 if deploy else 1, panel=True)
        require(bool(r.mode.aiming) == bool(deploy), "选中面板发生变化。")
        if step.kind == "skill":
            import cards

            require(cards.ready(im, step.path[1]), "没有看到技能就绪标识。")
        if deploy:
            self.pointer.stroke(step.path[1], step.path[2])
        else:
            self.pointer.stroke(step.path[1])
        self.verify(step, r)

    def run(self):
        import plan

        from axis_engine import OPS

        # Only the explicitly started, writable mode may park the cursor.
        self.pointer.move((0.805, 0.38))
        _, paused = self.field(True)
        self.scale = paused.ui_scale
        image, again = self.field(True)
        require((paused.dp, paused.pixels) == (again.dp, again.pixels), "暂停状态不稳定。")
        require(
            self.targets[0].distance(again) >= 0 and again.dp <= self.targets[0].when["dp"],
            "已超过第一步的目标费用，未恢复游戏。",
        )
        if self.expected is not None:
            require((again.dp, again.pixels) == tuple(self.expected), "暂停现场已经变化，未恢复游戏。")
        self.log(f"已核对暂停画面 · {again.dp} 费 · {again.pixels} 像素 · 界面 {again.ui_scale:.0%}")
        if self.targets[0].step.kind == "deploy":
            # Fail before starting if the first operator isn't available at all.
            self.origin(self.targets[0], image, again)
        self.deadline = time.monotonic() + self.plan.get("timeout", 240)
        self.armed = True
        self.toggle(again)
        self.field(False)
        for i, target in enumerate(self.targets, plan.first_step(self.plan)):
            self.log(f"#{i} {OPS[target.step.kind]} {target.step.name} · {describe(target.when, self.plan)}")
            self.perform(target)
        self.pause()

    def stop(self):
        if self.armed:
            self.io.stopping = True
            try:
                self.pause()
            except Exception as exc:
                self.log(f"无法确认自动暂停 · {exc}")
            finally:
                self.io.stopping = False
