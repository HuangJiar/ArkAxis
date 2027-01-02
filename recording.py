"""Translate deliberate in-client mouse gestures into an editable, read-only take."""

from collections import Counter
from dataclasses import dataclass, field
from math import hypot

import cv2 as cv
import numpy as np

from arkdot.battle.clock import BarProgress, HudReader, Rate, RateProbe, Reading
from arkdot.operators.cards import match_cards
from arkdot.operators.catalog import cost_hint, lookup

Point = tuple[float, float]


@dataclass(frozen=True)
class Options:
    stage: str
    base: float | None = None
    cap: int = 99
    capture: str = "local"
    variable: bool = False
    no_regen: bool = False


@dataclass(slots=True)
class Mark:
    read: Reading | None
    rate: Rate | None = None
    reason: str = ""
    progress: tuple | None = None


@dataclass(slots=True)
class Candidate:
    op: str
    time: float
    mark: Mark
    tile: tuple | None = None
    face: str = "N"
    point: Point | None = None
    strip: object = None
    note: str = ""
    outcome: str = ""
    paid: int | None = None
    after: int | None = None
    selected: bool = False
    confirmed: bool = False
    keep: bool = True
    labels: tuple | None = None

    def observe(self, s):
        r = self.mark.read
        if not r or not 0 < s.at - self.time <= 0.48:
            return
        if self.confirmed:
            # A fee-generating skill can grant DP several frames after the
            # panel closed. Describe the observation, never assume the cause.
            if self.op == "skill" and self.paid is None and s.dp > r.dp + 1 and s.pixels is not None:
                if self.after == s.dp:
                    self.outcome += f"  ·  费用 {r.dp} → {s.dp}"
                    self.paid = s.dp - r.dp
                self.after = s.dp
            return
        diff = s.dp - r.dp
        # Natural regeneration can also increase the integer by one. Require
        # corroborating visual evidence for a small refund near a wrap.
        if self.op == "deploy" and diff < 0 or self.op == "retreat" and diff > 0:
            if (
                self.op == "retreat"
                and diff == 1
                and (r.pixels is None or s.pixels is None or s.pixels < r.pixels)
            ):
                return
            if self.after == s.dp:
                self.confirmed = True
                self.paid = abs(diff)
                self.outcome = ("扣费" if diff < 0 else "返费") + f"  {r.dp} → {s.dp}"
            self.after = s.dp
        elif self.op == "skill" and self.selected and s.mode.speed in (1, 2):
            self.confirmed = True
            self.outcome = "技能面板已收起"
        else:
            self.after = None


@dataclass
class ReviewRow:
    action: dict
    source: str
    notes: list[str] = field(default_factory=list)
    keep: bool = True
    binding: tuple | None = None
    card: object = None
    choices: tuple[str, ...] = ()


@dataclass
class Take:
    options: Options
    rows: list[ReviewRow]
    base: float | None
    rates: tuple
    reads: int
    warning: str = ""

    def plan(self, selected=True):
        rows = [row for row in self.rows if row.keep or not selected]
        data = {
            "stage": self.options.stage,
            "clock": "bar",
            "sync": "opening",
            "pause_end": True,
            "actions": [r.action for r in rows],
        }
        if self.base and float(self.base).is_integer() and 2 <= self.base <= 180:
            data["cycle"] = int(self.base)
        for row in rows:
            a = row.action
            if row.binding and a["op"] == "deploy" and not a.get("slot"):
                point, chip = row.binding
                if chip:
                    data.setdefault("portraits", {}).setdefault(a["name"], chip)
                    data.setdefault("cards", {}).setdefault(a["name"], list(point))
        return data


def distance(p, q):
    return hypot(p[0] - q[0], (p[1] - q[1]) * 9 / 16)


class Geometry:
    """The field view, tilted drop view and skill menu have different cameras."""

    def __init__(self, engine, stage):
        p = engine.plan
        m = p.level(stage)
        self.locations = [[], []]
        for y, line in enumerate(m["tiles"]):
            for x, tile in enumerate(line):
                for side in (False, True):
                    if side and not tile["buildableType"]:
                        continue
                    xy = p.project(m, x, y, side)
                    if 0 < xy[0] < 1 and 0 < xy[1] < 1:
                        self.locations[side].append(((x, y), xy))
        # Compile field actions to obtain the exact button coordinates used by the runner.
        self.buttons = {}
        for op in ("skill", "retreat"):
            plan = {"stage": stage, "actions": [{"at": 0, "op": op, "tile": list(self.locations[0][0][0])}]}
            self.buttons[op] = p.compile_plan(plan, False)[0].path[1]

    def nearest(self, point, side):
        if not self.locations[side]:
            return None
        dist, tile = min((distance(point, xy), t) for t, xy in self.locations[side])
        return tile if dist < (0.049 if side else 0.056) else None

    def command(self, point):
        return next((key for key, xy in self.buttons.items() if distance(point, xy) < 0.055), None)


def direction(start, end):
    dx = end[0] - start[0]
    dy = (end[1] - start[1]) * 9 / 16
    if hypot(dx, dy) < 0.034:
        return None
    return ("R" if dx > 0 else "L") if abs(dx) > abs(dy) else ("D" if dy > 0 else "U")


class BattleTake:
    """One capture session. Samples and clicks are ordered on a monotonic clock.
    Timestamps only pair input with pictures. They never become operation frames.
    """

    def __init__(self, engine, options):
        self.engine, self.options = engine, options
        self.geometry = Geometry(engine, options.stage)
        self.reader = HudReader(engine)
        self.probe = RateProbe(options.base)
        self.progress = BarProgress(options.base)
        self.counts = Counter()
        self.events = []
        self.reads = 0
        self.gaps = 0
        self.neg = False
        self.latest = None
        self.latest_image = None
        self.next_strip = 0.0
        self.changing = None
        self.stalled = False
        self.start = None
        self.press_time = 0
        self.drag_labels = None
        self.clean_strip = None
        self.drop = None
        self.field = None
        self.field_labels = None

    def flush_drop(self):
        if self.drop:
            _, candidate = self.drop
            self.events.append(candidate)
            self.drop = None

    def gap(self):
        self.flush_drop()
        self.gaps += bool(self.latest)
        self.latest = self.latest_image = self.changing = self.start = self.field = None
        self.clean_strip = self.drag_labels = self.field_labels = None
        self.next_strip = 0.0
        self.probe.clear()
        self.progress.reset()

    def observe(self, image, at):
        reading = self.reader.read(image, at)
        if reading is None:
            if self.latest and at - self.latest.at > 0.65:
                self.gap()
            return
        self.feed(reading, image)

    def feed(self, s, image=None):
        self.reads += 1
        if self.latest and s.at - self.latest.at > 0.65:
            self.gap()
        self.latest = s
        if image is not None and self.start and self.start[0][1] >= 0.815 and s.at - self.press_time >= 0.16:
            from arkdot.battle.screen import panel_patches

            self.drag_labels = panel_patches(image, s.ui_scale)
        if image is not None and self.field and s.mode.speed == 0.2 and not s.mode.aiming:
            from arkdot.battle.screen import panel_patches

            self.field_labels = panel_patches(image, s.ui_scale)
        if image is not None and s.at >= self.next_strip:
            # Keep a stable copy from BEFORE any press. The fast capture buffer is reused.
            strip = image[round(0.8 * image.shape[0]) :]
            self.clean_strip = self.latest_image
            self.latest_image = cv.resize(strip, (960, 108), interpolation=cv.INTER_AREA)[:, :, :3]
            self.next_strip = s.at + 0.07
        self.neg |= s.dp < 0
        capped = s.dp >= self.options.cap
        if capped or s.pixels is None or self.options.no_regen:
            self.changing = None
            self.probe.clear()
            self.progress.reset()
        else:
            self.progress.observe(s)
            rate = self.probe.add(s)
            if rate:
                self.counts[rate] += 1
            if s.mode.paused is not False or not self.changing or self.changing[0] != s.pixels:
                self.changing = (s.pixels, s.at)
        self.stalled = bool(self.changing and s.at - self.changing[1] > 0.72)
        if self.stalled:
            self.progress.reset()
        if self.drop:
            self.drop[1].observe(s)
            if self.drop[1].confirmed:
                self.flush_drop()
        for action in reversed(self.events):
            if s.at - action.time > 0.5:
                break
            action.observe(s)

    def mark(self, at):
        s = self.latest
        if not s or at - s.at > 0.145:
            return Mark(None, reason="没有足够近的战斗读数")
        if s.dp >= self.options.cap:
            return Mark(s, reason="费用已满")
        if self.options.no_regen or self.stalled:
            return Mark(s, reason="费用条未推进")
        if s.pixels is None:
            return Mark(s, reason="费用条被遮挡")
        return Mark(s, self.probe.fitted, progress=self.progress.point)

    def status(self, now):
        r = self.latest
        if not r or now - r.at > 0.22:
            return "等待战斗画面"
        if r.dp >= self.options.cap:
            return f"{r.dp} 费已满  ·  待补时机"
        if self.stalled or self.options.no_regen:
            return f"{r.dp} 费  ·  回费停滞"
        rate = self.probe.fitted
        if r.percent is None:
            value = "条长不明"
        else:
            value = f"{r.percent:.0f}%"
        suffix = "负费半速" if r.dp < 0 else f"约 {rate.period():.1f} 帧/费" if rate else ""
        return "  ·  ".join(filter(None, [r.mode.text, f"{r.dp} 费 {value}", suffix]))

    def input(self, kind, point, at):
        if kind == "gap":
            self.gap()
            return
        if kind == "cancel":
            self.start = self.drop = self.field = None
            return
        if kind in ("skill", "retreat"):
            mark = self.mark(at)
            if self.field and mark.read and mark.read.mode.speed == 0.2 and not mark.read.mode.aiming:
                self.events.append(
                    Candidate(kind, at, mark, self.field, selected=True, labels=self.field_labels)
                )
                self.field = self.field_labels = self.start = None
            return
        if kind == "mark":
            self.flush_drop()
            self.events.append(Candidate("wait", at, self.mark(at), outcome="手动打点", confirmed=True))
            return
        if kind == "down":
            if self.latest is None or at - self.latest.at > 0.55:
                return
            strip = self.latest_image if point[1] >= 0.815 else None
            self.press_time = at
            self.drag_labels = None
            if strip is not None and self.clean_strip is not None:
                # The game draws its own bright cursor over the face just
                # before the mouse-down. Prefer an earlier matching strip.
                x = round(point[0] * 960)
                a, b = (m[51:92, max(0, x - 23) : x + 23] for m in (strip, self.clean_strip))
                if (
                    a.shape == b.shape
                    and a.size
                    and float(cv.matchTemplate(a, b, cv.TM_CCOEFF_NORMED)[0, 0]) > 0.62
                ):
                    strip = self.clean_strip
            self.start = (point, strip, self.mark(at))
            return
        if not self.start or kind != "up":
            return
        start, strip, down = self.start
        self.start = None
        mark = self.mark(at)
        if self.drop:
            spot, candidate = self.drop
            face = direction(start, point)
            if face and distance(spot, start) < 0.118:
                candidate.time, candidate.mark, candidate.face = at, mark, face
                candidate.after = None
                self.flush_drop()
                return
            self.flush_drop()
        if start[1] >= 0.815 and point[1] < 0.81 and distance(start, point) > 0.055:
            tile = self.geometry.nearest(point, True)
            self.field = None
            if tile is not None:
                candidate = Candidate(
                    "deploy", at, mark, tile, point=start, strip=strip, labels=self.drag_labels
                )
                self.drop = (point, candidate)
            return
        if distance(start, point) > 0.035:
            self.field = None
            return
        # Do not let a pause toggle or a change of speed become a stray field tap.
        if point[1] < 0.145 and (point[0] > 0.80 or point[0] < 0.13):
            return
        if self.field:
            op = self.geometry.command(point)
            if op:
                panel = down.read or mark.read
                selected = bool(panel and panel.mode.speed == 0.2)
                candidate = Candidate(
                    op,
                    at,
                    mark,
                    self.field,
                    selected=selected,
                    labels=self.field_labels if selected else None,
                )
                if not selected:
                    candidate.note = "未见选中面板"
                self.events.append(candidate)
                self.field = None
                return
        self.field_labels = None
        self.field = self.geometry.nearest(point, False) if point[1] < 0.815 else None

    def finish(self, message=None):
        self.flush_drop()
        base = self.options.base
        if not base and self.counts:
            base = self.counts.most_common(1)[0][0].base
        rates = tuple(r for r, n in self.counts.most_common() if n >= 4)
        variable = self.options.variable or len(rates) > 1 or any(r.bonus for r in rates)
        notes = [message] if message else []
        if self.gaps:
            notes.append(f"采样中断 {self.gaps} 次，间隔内未补算")
        if self.neg:
            notes.append("负费时自然回费减半")
        rows = []
        matched = {}
        prev = None
        for i, event in enumerate(self.events):
            row = self.row(event, base, variable, i + 1, matched)
            point = event.mark.progress
            if (
                point
                and prev
                and point[0] == prev[0]
                and base
                and not variable
                and not (event.mark.rate and event.mark.rate.base != base)
            ):
                frames = round((point[1] - prev[1]) * base)
                if frames >= 0:
                    row.action["_record"]["delta"] = frames
                    row.source += f"  ·  距上一条记录约 {frames} 帧"
            prev = point
            rows.append(row)
        return Take(self.options, rows, base, rates, self.reads, "  ·  ".join(notes))

    def row(self, event, base, variable, number, matched):
        m = event.mark
        r = m.read
        notes = []
        data = {"op": event.op, "at": None}
        if event.tile is not None:
            data["tile"] = list(event.tile)
        details = []
        period = None
        if r:
            details.append(r.mode.text)
            details.append(f"{r.dp} 费" + (f"  ·  条长 {r.percent:g}%" if r.percent is not None else ""))
            if r.dp < 0:
                details.append("负费半速")
            rate = m.rate or (Rate(base) if base else None)
            if rate:
                period = rate.period(r.dp < 0)
                details.append(f"约 {period:.2f} 帧/费".replace(".00 ", " "))
            if not m.reason:
                if variable or not rate or not float(period).is_integer() or rate.base != base or rate.bonus:
                    data["at"] = {"dp": r.dp, "pct": r.percent}
                    notes.append("按实际条长记录，核对回费速度")
                else:
                    tick = r.tick(int(period))
                    data["at"] = {"dp": r.dp, "tick": tick}
                    if tick == 0:
                        notes.append("空条可能有多帧同显")
                if r.mode.speed == 2:
                    notes.append("双倍速下可能跳帧")
                if r.mode.aiming or r.mode.paused is None:
                    notes.append("选向或暂停状态待核对")
        if m.reason:
            notes.append(m.reason + "，请补时机")
        if event.note:
            notes.append(event.note)
        binding = None
        thumb = None
        choices = ()
        label, skill = "", None
        if event.labels:
            from arkdot.battle.screen import panel_identity

            try:
                label, skill = panel_identity(self.engine.paths.RESOURCE.parent, event.labels)
            except (OSError, ValueError, RuntimeError, cv.error):
                pass
        if event.op in ("skill", "retreat") and label:
            data.update(name=label, _skill=skill)
            details.append(f"选中面板已核对 {label} S{skill}")
        if event.op == "deploy":
            data["face"] = event.face
            name, point, chip, thumb, choices = self.identify(event, matched)
            if label:
                if (name and name != label) or (choices and label not in choices):
                    choices = tuple(dict.fromkeys(filter(None, (label, name, *choices))))
                    name = ""
                    notes.append("部署面板与头像不一致，请核对")
                else:
                    name = label
                    choices = ()
                    data["_skill"] = skill
                    details.append(f"部署面板已核对 S{skill}")
                    if chip:
                        matched[name] = chip
            if not name:
                name = f"@卡片{number}"
                notes.append("待确认干员，头像相近" if choices else "待确认干员名")
            if chip:
                binding = (point, chip)
            elif not self.engine.portraits.known(name):
                notes.append("请重新绑定头像")
            data["name"] = name
            info = lookup(name)
            if info and "自然回费" in info["affects"]:
                notes.append("该干员可能改变后续回费速度")
            if cost_hint(name):
                details.append(cost_hint(name))
        if event.outcome:
            details.append(event.outcome)
        if not event.confirmed:
            notes.append(
                {"deploy": "未确认扣费", "retreat": "未确认返费", "skill": "未确认技能生效"}.get(
                    event.op, "请核对"
                )
            )
        keep = event.confirmed or event.face != "N" or event.selected
        if r:
            data["_record"] = {
                "dp": r.dp,
                "percent": r.percent,
                "mode": r.mode.text,
                "period": round(period, 3) if period else None,
                "evidence": event.outcome,
            }
        if choices:
            data.setdefault("_record", {})["candidates"] = list(choices)
        return ReviewRow(data, "  ·  ".join(details), notes, keep, binding, thumb, choices)

    def identify(self, event, matched):
        if event.strip is None:
            return "", None, None, None, ()
        # Restore the stock reader's input geometry using just the bottom 20%.
        image = np.zeros((540, 960, 3), np.uint8)
        image[432:] = event.strip
        x = max(0.026, min(0.974, event.point[0]))
        point = (x, 0.924)
        name = ""
        chip = None
        choices = ()
        try:
            for label, old in matched.items():
                try:
                    pos, score = self.engine.cards.locate(image, old)
                except (ValueError, RuntimeError):
                    continue
                if abs(pos[0] - x) < 0.032 and score > 0.9:
                    name, point, chip = label, pos, old
                    break
            if not name:
                scale = event.mark.read.ui_scale if event.mark.read else 1.0
                found = match_cards(self.engine.portraits, image, point, scale=scale)
                if found:
                    best = found[0]
                    point = best.point
                    name = best.name
                    if not name:
                        choices = best.choices
                elif scale == 1:
                    # Preserve the full upstream search for uncommon manual skins.
                    name = self.engine.portraits.identify(image, point)
                if name and scale == 1:
                    try:
                        pos, score = self.engine.portraits.resolve(image, name)
                        if abs(pos[0] - x) < 0.036:
                            point = pos
                    except (ValueError, RuntimeError):
                        pass
                chip = self.engine.portraits.signature(image, point)
                if name:
                    matched[name] = chip
        except (ValueError, RuntimeError, cv.error):
            pass
        center = round(point[0] * 960)
        thumb = event.strip[:, max(0, center - 43) : center + 43].copy()
        return name, point, chip, thumb, choices
