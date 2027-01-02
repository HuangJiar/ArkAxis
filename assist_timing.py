"""Position and display a manual/automatic cursor without rewriting a saved axis."""

import math
from dataclasses import dataclass, replace

from arkdot.engine.adapter import FACES, OPS
from arkdot.plan.timing import compile_editor


@dataclass(frozen=True)
class Prompt:
    """Static timing for steps whose live clock requires an external tool."""

    step: object
    when: object
    skill: int | None
    base: int = 0


def prompts(engine, payload):
    targets = []
    steps = compile_editor(engine, payload)
    for step, raw in zip(steps, payload["actions"], strict=True):
        item = engine.studio.expand(raw)
        targets.append(Prompt(step, item.get("at"), item.get("_skill")))
    return targets


def describe_action(target):
    s = target.step
    name = s.name or ""
    if s.kind == "skill":
        verb = ("开 S" + str(target.skill)) if target.skill else "开技能"
        text = f"{name} {verb}".strip()
    else:
        text = f"{OPS[s.kind]} {name}".strip()
    if s.tile:
        text += f"  ({s.tile[0]}, {s.tile[1]})"
    if s.kind == "deploy" and s.face != "N":
        text += " 向" + FACES[s.face]
    return text


def time_label(target):
    t = target.when
    if t is None:
        if target.step.kind == "pulse" and not isinstance(target, Prompt):
            return "立即 · 双键尝试过 1 帧"
        return "按顺序" if target.step.kind in ("slow_point", "pulse") else "待补时机"
    if type(t) is int:
        return f"F{t} · {t / 30:.2f} 秒"
    if "cd" in t:
        return f"再部署剩 {t['cd'] / 10:g} 秒"
    if "seconds" in t:
        return f"费用尺 {t['seconds']} 秒 · {t['tick']} 帧"
    amount = f"{t['dp']} 费"
    if "pct" in t:
        return f"{amount} · 条长 {t['pct']:g}%"
    return f"{amount} · 刻度 {t.get('tick', 0)}"


def units(when, base):
    """Position in DP, using the longer period for every negative interval."""
    dp = when["dp"]
    scale = base * (2 if dp < 0 else 1)
    return dp + (when["pct"] / 100 if "pct" in when else when.get("tick", 0) / scale)


def shifted(target, offset):
    if abs(offset) < 1e-8 or target.when is None:
        return target
    value = units(target.when, target.base) + offset
    dp = math.floor(round(value, 8))
    scale = target.base * (2 if dp < 0 else 1)
    if "pct" in target.when:
        phase = min(99.99, max(0, round((value - dp) * 100, 2)))
        when = dict(dp=dp, pct=phase)
    else:
        tick = round((value - dp) * scale)
        when = dict(dp=dp + tick // scale, tick=tick % scale)
    if not -99 <= when["dp"] <= 99:
        raise ValueError("平移后费用超出可读范围，请手动操作或改用原时机。")
    step = replace(target.step, dp=when["dp"], tick=when.get("tick", 0), pct=when.get("pct"))
    return replace(target, when=when, step=step)


@dataclass
class Cursor:
    """An index always refers to the next unconfirmed action, including after a stop."""

    targets: list
    index: int
    policy: str = "late"
    offset: float = 0.0

    def __post_init__(self):
        if not 0 <= self.index < len(self.targets):
            raise ValueError("请选择有效的起始步骤。")
        if self.policy not in ("late", "now", "exact"):
            raise ValueError("无法识别接管方式。")

    @property
    def done(self):
        return self.index == len(self.targets)

    @property
    def original(self):
        return self.targets[self.index]

    @property
    def current(self):
        return shifted(self.original, self.offset)

    def jump(self, index):
        if 0 <= index <= len(self.targets):
            self.index = index
            self.offset = 0.0

    def align(self, reading):
        """Re-anchor only on explicit takeover. Never infer a step number from cash."""
        if self.policy == "exact":
            self.offset = 0.0
        target = self.original
        if target.when is None:
            return target
        if reading.pixels is None:
            raise ValueError("费用条不可读。")
        if self.policy == "now" or (self.policy == "late" and self.current.distance(reading) < 0):
            scale = target.base * (2 if reading.dp < 0 else 1)
            fraction = reading.percent / 100 if "pct" in target.when else reading.tick(scale) / scale
            self.offset = reading.dp + fraction - units(target.when, target.base)
        elif self.policy == "exact" and target.distance(reading) < -2:
            raise ValueError("已过原时机，请选下一步或切换为自动对齐。")
        return self.current


def progress_label(target, reading):
    if not reading:
        return "等待读取战斗画面"
    mode = reading.mode.text
    if reading.capped:
        return f"{mode} · {reading.dp} 费已满 · 无法计帧"
    if isinstance(target, Prompt):
        return f"{mode} · 现 {reading.dp} 费 · 手动跟轴"
    if target.when is None and target.step.kind == "pulse":
        return f"{mode} · {reading.dp} 费 · 空格 → Esc"
    if reading.pixels is None:
        return f"{mode} · {reading.dp} 费 · 条长不可读"
    cycle = target.base * (2 if reading.dp < 0 else 1)
    tick = reading.tick(cycle)
    if target.when is None:
        return f"{mode} · 现 {reading.dp} 费 刻度 {tick} · 待取时"
    phase = f"{reading.percent:g}%" if "pct" in target.when else f"刻度 {tick}"
    distance = target.distance(reading)
    if distance < -2:
        cue = "已过时机"
    elif distance <= 1:
        cue = "现在"
    elif "pct" in target.when and reading.dp == target.when["dp"]:
        cue = f"还差 {target.when['pct'] - reading.percent:.1f}%"
    elif distance <= cycle:
        cue = f"还差 {math.ceil(distance)} 格"
    else:
        cue = f"还差 {target.when['dp'] - reading.dp} 费"
    return f"{mode} · 现 {reading.dp} 费 {phase} · {cue}"
