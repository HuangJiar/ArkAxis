"""PC controls for an explicitly armed Assistant. Never infer success from a timer."""

import time

from arkdot.battle.keys import BattleKeys
from arkdot.battle.trial import require


def piece_on_tile(image, xy, *, paused):
    """Conservative vacancy check after a rejected drop, never a card locator.

    The PC client darkens the whole board when paused. Measure only the core
    of the sphere to avoid plank seams and shadows on surrounding tiles.
    """
    import numpy as np

    h, w = image.shape[:2]
    x, y = round(w * xy[0]), round(h * xy[1])
    radius = max(2, round(0.011 * h))
    if x < radius or y < radius or x + radius >= w or y + radius >= h:
        return True
    patch = image[y - radius : y + radius + 1, x - radius : x + radius + 1, :3]
    iy, ix = np.ogrid[-radius : radius + 1, -radius : radius + 1]
    core = patch[ix * ix + iy * iy <= radius * radius]
    threshold = 81 if paused else 125
    return bool((core.max(axis=1) < threshold).mean() >= 0.55)


def upper_release(point, *, automatic):
    """A second landing inside a projected top-row tile, never a new target."""
    x, y = point
    if automatic and y < 0.30:
        return (x + max(-0.004, min(0.004, 0.5 - x)), y + 0.010)
    return point


def confirm_unspent_card(image, start, name, chip):
    """Allow one retry only when the same named card is still in the same slot."""
    import cards
    import portraits

    if chip:
        point, score = cards.locate(image, chip)
    elif name and portraits.known(name):
        point, score = portraits.resolve(image, name)
    else:
        raise RuntimeError("未进入选向，暂无头像证据可以安全重试")
    require(
        score >= 0.74 and abs(point[0] - start[0]) < 0.018 and abs(point[1] - start[1]) < 0.035,
        "卡片位置已改变或头像不明确，未重复拖动",
    )


def pause_visible(reading):
    # On bright maps, scenery can show through the speed icon while a
    # selection panel is open. The pause button is independently readable.
    return not reading.mode.aiming and reading.mode.paused is not None


class NativePlay:
    def __init__(self, session):
        self.s = session
        self.pointer = session.pointer
        self.keys = BattleKeys(self.pointer)
        self.log = session.log
        self.last_verified = None
        self.origins = {}
        self.capture = None
        self.fallback = False
        self.paused_seconds = 0.0
        self.late = None
        self.status = ""

    def close(self):
        if self.capture is not None:
            self.capture.close()
            self.capture = None

    def live(self, predicate, message, timeout=1.35):
        """Use only the visible foreground HUD for latency-sensitive reads.
        Full-window frames still verify every paused state, card and panel.
        """
        import win32gui
        from arkdot.battle.capture import BattleCapture

        if self.fallback:
            return self.read(predicate, message, timeout)
        until = time.monotonic() + timeout
        io = self.s.io
        while time.monotonic() < until:
            if self.s.deadline and time.monotonic() >= self.s.deadline:
                raise RuntimeError("回放超时，已停止。")
            size = io.check(True)
            try:
                if self.capture is None:
                    self.capture = BattleCapture(io.h, size)
                    # Unity's window DC may expose a stale non-black texture.
                    self.capture.visible = True
                    self.capture.next_strip = float("inf")
                frame = self.capture.grab()
                r = self.s.frame_reading(frame)
            except (RuntimeError, OSError, win32gui.error):
                io.check(True)
                self.close()
                self.fallback = True
                self.log("局部采集不可用，已切换至窗口读取")
                return self.read(predicate, message, timeout)
            io.check(True)
            if r and r.ui_scale == self.s.scale and r.pixels is not None:
                self.s.observe(r)
                if predicate(r):
                    return frame, r
            time.sleep(0.002)
        return self.read(predicate, message, 0.28)

    def read(self, predicate, message, timeout=1.35):
        return self.s.sample(predicate, message, timeout)

    def paused(self, message="未确认暂停，请立即核对游戏"):
        im, a = self.read(lambda r: r.mode.paused is True and r.mode.speed, message)
        im, b = self.read(lambda r: r.mode.paused is True and r.mode.speed == a.mode.speed, message)
        require((a.dp, a.pixels) == (b.dp, b.pixels), "暂停后的费用读数仍有变化")
        return im, b

    def freeze(self, r):
        if r.mode.paused is False and not r.mode.aiming:
            self.keys.tap("space")
        return self.paused()

    def pause_on_error(self):
        """Avoid leaving a battle running on a failed wait, never on a voluntary handoff."""
        s = self.s
        if not s.armed or not s.controls.automatic or s.controls.cancelled():
            return
        s.deadline = None
        try:
            for _ in range(2):
                s.io.check(True)
                _, r = self.read(pause_visible, "无法确认战斗状态", 0.32)
                if r.mode.paused:
                    return
                if s.controls.cancelled():
                    return
            self.freeze(r)
            self.log("自动操作中断，已核对暂停")
        except (RuntimeError, ValueError, OSError) as exc:
            if not s.controls.cancelled():
                self.log(f"未能核对暂停，请检查游戏 · {exc}")

    def after_pair(self):
        # A short input pulse can be consumed by a single Unity frame. Never
        # send another pair unless the previous pause was positively confirmed.
        self.pointer.delay(0.088)
        _, r = self.read(pause_visible, "未能确认双键结果")
        if r.mode.paused is False:
            self.pointer.delay(0.055)
            _, r = self.read(pause_visible, "请检查暂停状态")
            if r.mode.paused is False:
                self.log("双键后战斗仍在运行，已补按一次空格")
                return self.freeze(r)
        return self.paused()

    def check_time(self, target, r):
        remaining = target.distance(r)
        require(not r.capped or remaining <= 0, "费用已满，无法等待更高费用或条内刻度，已交还")
        tolerance = max(3, self.s.plan.get("late", 0))
        if self.s.cursor.policy != "exact":
            tolerance = max(tolerance, target.base)
            # An observed DP burst may straddle a verified action. Only allow
            # catch-up on the immediate successor, never infer skipped rows.
            verified = self.last_verified == self.s.cursor.index - 1 or self.late == self.s.cursor.index
            if verified and remaining < -tolerance:
                if self.late != self.s.cursor.index:
                    from arkdot.assist.cursor import time_label

                    self.log(
                        f"上一步已确认，当前 {r.dp} 费 · 条长 {r.percent:g}% 已过目标 {time_label(target)} · 核对后立即执行"
                    )
                    self.late = self.s.cursor.index
                return remaining
        require(remaining >= -tolerance, f"目标已过，现 {r.dp} 费 {r.percent:g}%，请核对步骤后接管")
        return remaining

    def battle_time(self):
        return time.monotonic() - self.paused_seconds

    def running(self, probe, same, message):
        """This read follows a running HUD. A player pause never sends a resume key.

        Assistant-generated freezes, pulse pairs and skill selection use their own
        paused() path. A stale paused frame just after Space is re-read here too.
        """
        im, r = probe(same, message)
        if r.mode.paused is False:
            return im, r
        require(r.mode.paused is True and not r.mode.aiming, message)
        return self.wait_for_resume(same, message)

    def wait_for_resume(self, same, message):
        import pc

        s = self.s
        started = time.monotonic()
        last_valid = started
        old_status, previous_deadline = self.status, s.deadline
        s.deadline = None
        announced = False
        release_start = None
        try:
            while True:
                # No active grab or pointer parking while the user has paused.
                s.io.check(True)
                im = s.io.grab(False)
                s.io.check(True)
                r = s.frame_reading(im)
                now = time.monotonic()
                if r and r.pixels is not None and r.ui_scale == s.scale and same(r):
                    last_valid = now
                    if r.mode.paused is False:
                        if not pc.key(0x20) and not pc.key(0x1B):
                            if announced:
                                self.log("手动恢复 · 从当前动作继续接管")
                            return im, r
                        release_start = release_start or now
                        require(now - release_start < 0.8, "请松开空格或 Esc 后再接管")
                    else:
                        release_start = None
                        if not announced and now - started >= 0.06:
                            self.log("手动暂停 · 保持接管，等游戏恢复")
                            announced = True
                        self.status = "手动暂停 · 恢复游戏后继续"
                        s.observe(r)
                else:
                    require(now - last_valid < 1.4, message)
                s.controls.closed.wait(0.012)
        finally:
            elapsed = time.monotonic() - started
            self.paused_seconds += elapsed
            self.status = old_status
            s.deadline = None if previous_deadline is None else previous_deadline + elapsed

    def active_target(self, target):
        # F3 can replace the timing while waiting, never the action or its index.
        if getattr(self.s, "interactive", False) is True:
            return self.s.cursor.current
        return target

    def seek(self, target, lead, selected=False):
        def same(r):
            return (
                not r.mode.aiming
                and r.mode.paused is not None
                and (r.mode.speed == 0.2 if selected else r.mode.speed in (1, 2))
            )

        interactive = getattr(self.s, "interactive", False) is True
        if interactive:
            self.s.controls.allow_capture(self.s.cursor.index)
        im, r = self.read(same, "战斗或面板已改变")
        stalls = 0
        pulses = 0
        while True:
            require(same(r), "战斗或选中状态已改变")
            target = self.active_target(target)
            distance = self.check_time(target, r) - lead
            if r.mode.paused:
                if distance < 0.7:
                    if interactive:
                        self.s.capture_during_wait(r, finish=True)
                    return im, r
                speed = r.mode.speed
                if distance <= 4 * speed and not selected:
                    require(pulses < 5 and stalls < 2, "双键后费用条未稳定推进，已保留暂停，未执行动作")
                    interval = 32 if distance <= 1.5 * speed else 55
                    elapsed = self.keys.pair(interval)
                    im, now = self.after_pair()
                    pulses += 1
                    unchanged = (now.dp, now.pixels) == (r.dp, r.pixels)
                    stalls = stalls + 1 if unchanged else 0
                    self.log(
                        f"空格 → Esc {elapsed:.1f} ms · {r.dp} 费 {r.pixels}px → {now.dp} 费 {now.pixels}px"
                        + (" · 未观测到推进" if unchanged else "")
                    )
                    r = now
                    continue
                self.keys.tap("space")
                im, r = self.running(self.live, same, "未确认游戏继续")
                continue
            # This edge is triggered by the HUD, including on 2x, negative DP
            # and during bullet time. The nominal delay is only a capture margin.
            if distance <= max(1, 3 * r.mode.speed):
                im, r = self.freeze(r)
            else:
                self.pointer.delay(0.005)
                im, r = self.running(self.live, same, "等待费用时游戏状态改变")

    def advance_once(self, target):
        """One deliberate pause pair. Its measured effect can differ from one tick."""
        _, before = self.paused("请先在常速战斗中暂停，再试过帧。")
        require(before.mode.speed == 1 and not before.mode.aiming, "双键过帧请先切至常速并收起面板")
        require(not before.capped and before.dp < 99, "满费无法验证过帧，未按键")
        self.s.armed = True
        elapsed = self.keys.pair(32)
        _, after = self.after_pair()
        require(not after.capped, "双键后已满费，无法确认推进了几帧")

        def position(reading):
            scale = target.base * (2 if reading.dp < 0 else 1)
            return reading.dp * scale + reading.tick(scale)

        delta = position(after) - position(before)
        self.log(f"空格 → Esc {elapsed:.1f} ms · 费用尺变化 {delta:+d} 格")
        require(after.mode.speed == 1 and not after.mode.aiming, "过帧后战斗状态已改变，请检查暂停。")
        return delta

    def pulse(self, target):
        delta = self.advance_once(target)
        require(
            delta == 1,
            f"已发出一次双键，费用尺变化 {delta:+d} 格 · 核对后 F7 跳至下一步",
        )

    def act(self, target):
        step = target.step
        selected = self.s.selected
        if step.kind == "pulse":
            self.pulse(target)
        elif step.kind == "wait":
            self.seek(target, 0)
        elif step.kind == "deploy":
            self.deploy(target)
        else:
            self.activate(target, selected)
        self.s.selected = False
        self.last_verified = self.s.cursor.index

    def activate(self, target, selected):
        import cards

        step = target.step
        im, r = self.seek(target, 0 if selected else 1, selected)
        target = self.active_target(target)
        if not selected:
            for ms in (42, 76):
                elapsed = self.keys.pair(ms, step.path[0])
                im, panel = self.after_pair()
                self.log(
                    f"空格 · 选中 · Esc {elapsed:.1f} ms · {r.dp} 费 {r.pixels}px → {panel.dp} 费 {panel.pixels}px"
                )
                if panel.mode.speed == 0.2 or self.s.cursor.policy == "exact" or ms == 76:
                    break
                require(panel.mode.speed in (1, 2) and panel.mode.paused, "选中状态不明，已停止")
                self.pointer.delay(0.13)
                _, r = self.paused()
                if r.mode.speed == 0.2:
                    im, panel = self.paused()
                    break
                self.log("确认战场仍为暂停且未选中 · 仅重试一次选人")
            require(panel.mode.speed == 0.2 and not panel.mode.aiming, "未选中场上干员，未发送操作键")
            r = panel
        self.s.check_panel(target, im, r)
        im, r = self.paused()
        require(r.mode.speed == 0.2 and not r.mode.aiming, "选中面板已改变")
        if step.kind == "skill":
            require(cards.ready(im, step.path[1]), "尚未看到技能就绪，未按 E")
        self.check_time(target, r)
        elapsed = self.keys.pair(75, command=step.kind)
        self.log(f"空格 · {'E 开技能' if step.kind == 'skill' else 'Q 撤退'} · Esc {elapsed:.1f} ms")
        im, after = self.after_pair()
        require(after.mode.speed in (1, 2), "操作后面板仍在，未重复按键")
        self.log(f"确认面板已收起 · {r.dp} → {after.dp} 费 · {r.pixels}px → {after.pixels}px")

    def cooling(self, target, image):
        import cooldown
        import cards

        step = target.step
        # Never bind a new identity by cooldown alone. For a recently used
        # charge, only wait for a short timer, then match the ready card again.
        seen = self.s.targets[max(0, self.s.cursor.index - 5) : self.s.cursor.index]
        if not step.name or not any(t.step.kind == "deploy" and t.step.name == step.name for t in seen):
            return None
        chip = self.s.plan.get("portraits", {}).get(step.name)
        if not chip:
            return None
        try:
            point, confidence = cards.locate(image, chip)
            if confidence >= 0.88 and (
                step.name != "棋子" or abs(point[1] - (1 - 0.076 * self.s.scale)) < 0.022
            ):
                return None
        except (ValueError, RuntimeError):
            pass
        small = [(cooldown.center(dot, v) / 1920, v) for dot, v in cooldown.timers(image) if 0 <= v <= 25]
        previous = self.origins.get(step.name)
        if previous is not None:
            close = [v for x, v in small if abs(x - previous[0]) < 0.027]
            if len(close) == 1:
                return close[0]
        # If another deployment shifted the stack, the leftmost short
        # timer is only a reason to wait. Never use it as a drag origin.
        if step.name == "棋子" and small and min(small)[0] < 0.45:
            return min(small)[1]
        return None

    def available(self, target, im, r):
        value = self.cooling(target, im)
        if value is None:
            return im, r
        require(self.s.cursor.policy != "exact", "卡片仍在冷却，未按严格时机执行")
        self.log(f"{target.step.name} 冷却剩余 {value / 10:.1f} 秒 · 等待卡片可用")
        self.status = f"等待冷却 · {value / 10:.1f} 秒"
        self.keys.tap("space")
        until = self.battle_time() + 3.2
        missing = 0
        while True:
            im, running = self.running(
                self.read,
                lambda a: a.mode.speed in (1, 2) and a.mode.paused is not None and not a.mode.aiming,
                "等待召唤物冷却失败",
            )
            left = self.cooling(target, im)
            missing = missing + 1 if left is None else 0
            if missing >= 2 or self.battle_time() >= until:
                self.status = ""
                return self.freeze(running)
            if left is not None:
                self.status = f"等待冷却 · {left / 10:.1f} 秒"
            self.pointer.delay(0.045)

    def wait_for_tile(self, target, image, start, before):
        """A failed repeat drop can meet a previous copy on the same tile.
        Retry only the same named stack, after an unchanged count and a visible vacancy.
        """
        import cards
        import cv2 as cv
        import plan

        step = target.step
        i = self.s.cursor.index
        if self.s.cursor.policy == "exact" or step.name != "棋子" or not step.tile:
            return False
        previous = [t.step for t in self.s.targets[:i] if t.step.tile == step.tile]
        repeated = previous and previous[-1].name == step.name and previous[-1].kind == "deploy"
        chip = self.s.plan.get("portraits", {}).get(step.name)
        if not chip:
            return False
        try:
            point, score = cards.locate(image, chip)
        except (ValueError, RuntimeError):
            return False
        if score < 0.86 or abs(start[0] - point[0]) > 0.015:
            return False

        def count(frame):
            h, w = frame.shape[:2]
            x = round(start[0] * w)
            return frame[round(h * 0.966) : round(h * 0.993), x + round(w * 0.010) : x + round(w * 0.040), :3]

        a, b = count(before), count(image)
        if not a.size or a.shape != b.shape or a.std() < 15 or cv.absdiff(a, b).mean() > 10:
            return False
        xy = plan.project(plan.level(self.s.plan["stage"]), *step.tile, False)
        if not repeated or not piece_on_tile(image, xy, paused=True):
            self.log("棋子库存未变且冷却未开始 · 同一格放慢拖动重试一次")
            return True
        self.log(f"棋子数量未变，格位 {step.tile} 可能仍有棋子 · 等待格位变化")
        self.status = "等待原棋子触发"
        self.s.draw(status=self.status, force=True)
        self.keys.tap("space")
        # The same tile took over 22 s to become free in an OF-7 trial.
        started = self.battle_time()
        until = started + 36
        vacant = 0
        # Recheck after the pause overlay settles. A brief flash during an
        # attack can brighten the piece without actually freeing its tile.
        mismatches = 0
        while True:
            im, running = self.running(
                self.read,
                lambda a: a.mode.speed in (1, 2) and a.mode.paused is not None and not a.mode.aiming,
                "等待格位时游戏状态已改变",
            )
            self.status = f"等待原棋子触发 · {int(self.battle_time() - started)} 秒"
            vacant = 0 if piece_on_tile(im, xy, paused=False) else vacant + 1
            if vacant >= 3 or self.battle_time() >= until:
                im, _ = self.freeze(running)
                if vacant >= 3 and not piece_on_tile(im, xy, paused=True):
                    self.status = ""
                    self.log("确认原格位已空，复核头像后再试一次")
                    return True
                if self.battle_time() >= until or mismatches >= 2:
                    self.status = ""
                    raise RuntimeError(f"未确认 {step.tile} 的棋子消失，已暂停，请核对后再接管")
                self.log("暂停复核时原格位仍被占用，继续等待")
                mismatches += 1
                vacant = 0
                self.keys.tap("space")
            self.pointer.delay(0.070)

    def deploy(self, target, retry=True):
        import cards
        import portraits
        from arkdot.battle.replay import hover_check
        from arkdot.operators.cards import match_cards

        step = target.step
        face = len(step.path) > 2
        lead = (8 if step.path[1][1] < 0.30 else 6) if face else 3
        self.pointer.uncover_bar()
        im, r = self.seek(target, lead)
        target = self.active_target(target)
        im, r = self.available(target, im, r)
        start = self.s.origin(target, im, r)
        self.origins[step.name] = start
        before = im
        # Keep OCR/template work outside the running portion of the gesture.
        self.pointer.move(start)
        self.pointer.delay(0.035)
        _, check = self.paused()
        require(
            check.mode.speed in (1, 2) and (check.dp, check.pixels) == (r.dp, r.pixels),
            "底栏识别后战斗现场已改变",
        )
        self.keys.tap("space", 0.03 if retry else 0.042)
        self.running(
            self.live,
            lambda a: a.mode.speed in (1, 2) and a.mode.paused is not None and not a.mode.aiming,
            "未确认恢复，未开始拖动",
        )
        if not retry:
            self.pointer.delay(0.12)
        endpoint = step.path[1]
        if face and not retry and step.tile:
            raw = self.s.plan["actions"][self.s.cursor.index]
            endpoint = upper_release(endpoint, automatic=not isinstance(raw, dict) or "drop" not in raw)
        hover = (
            hover_check(self.pointer, endpoint, self.log)
            if face and (not retry or endpoint[1] < 0.30)
            else None
        )
        self.pointer.stroke(start, endpoint, quick=retry, placement=True, hover=hover)
        if face:
            im, aim = self.live(
                lambda a: a.mode.aiming or (a.mode.speed in (1, 2) and a.mode.paused is False),
                "未进入选向，请核对卡片、费用和格位",
                0.65,
            )
            if not aim.mode.aiming:
                # A delayed frame may still be the old board. A true deploy
                # with a facing cannot spend DP before the second drag.
                self.pointer.delay(0.095)
                _, aim = self.read(
                    lambda a: a.mode.aiming or (a.mode.speed in (1, 2) and a.mode.paused is False),
                    "无法确认选向",
                    0.43,
                )
                if not aim.mode.aiming:
                    im, now = self.freeze(aim)
                    if not retry or self.s.cursor.policy == "exact" or now.dp < r.dp:
                        hint = self.s.overlaps.get(self.s.cursor.index)
                        message = f"未确认选向，已暂停核对 · {step.name} {step.tile}"
                        if hint:
                            message += f" · {hint}"
                        raise RuntimeError(message)
                    chip = self.s.plan.get("portraits", {}).get(step.name)
                    confirm_unspent_card(im, start, step.name, chip)
                    self.log(f"{step.name} 仍在原卡位且未扣费 · 在同一格放慢拖动重试一次")
                    self.late = self.s.cursor.index
                    return self.deploy(target, retry=False)
            # Once in direction mode, an attempted pause is ignored on PC.
            # Complete only the already-armed gesture, even on a small clock overrun.
            until = time.monotonic() + 2.0
            while target.distance(aim) > 1.5 and time.monotonic() < until:
                im, aim = self.live(lambda a: a.mode.aiming, "选向已结束，请核对部署", 0.38)
            self.log(f"确认选向 · {aim.dp} 费 {aim.pixels}px")
            self.pointer.stroke(endpoint, step.path[2], quick=True)
        im, live = self.live(
            lambda a: a.mode.speed in (1, 2) and a.mode.paused is False, "部署后未回到战场，请核对操作", 0.95
        )
        im, after = self.freeze(live)
        require(after.mode.speed in (1, 2), "部署后面板未收起")
        if step.name == "指挥中心" or step.cost == 0:
            chip = self.s.plan.get("portraits", {}).get(step.name)
            if chip:
                try:
                    cards.locate(im, chip)
                except (RuntimeError, ValueError):
                    pass
                else:
                    raise RuntimeError(f"{step.name} 仍在底栏，未确认部署")
            hits = match_cards(portraits, im, scale=after.ui_scale)
            require(
                any(h.name for h in hits) and not any(step.name in h.choices for h in hits),
                f"未确认{step.name}已从底栏移除",
            )
            self.log(f"已确认{step.name}离开底栏")
        elif after.dp >= r.dp and not step.skip_deploy_check:
            import cooldown

            charged = not face and any(
                abs(cooldown.center(dot, v) / 1920 - start[0]) < 0.025 and 0 < v <= 25
                for dot, v in cooldown.timers(im)
            )
            if not charged and retry and self.wait_for_tile(target, im, start, before):
                self.late = self.s.cursor.index
                return self.deploy(target, retry=False)
            require(charged, f"未确认{step.name}扣费，已暂停核对")
            self.log("费用同时回升，已确认原卡片进入冷却")
        self.log(f"部署确认 · {r.dp} → {after.dp} 费 · {r.pixels}px → {after.pixels}px")
