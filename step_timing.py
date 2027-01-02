"""Edit one unconfirmed battle action without moving later actions."""

import re

from arkdot.plan.timing import MAX_DP, MIN_DP
from arkdot.battle.clock import read_hud
from arkdot.plan.fees import with_time


def input_text(target):
    if target.step.kind == "pulse":
        return None
    when = target.when
    if when is None:
        return ""
    phase = f"{when['pct']}%" if "pct" in when else str(when.get("tick", 0))
    return f"{when['dp']}+{phase}"


def parse_time(text, base):
    """A bare integer here means whole DP. This field never accepts frame or CD times."""
    text = text.strip().translate(str.maketrans("−－＋％。", "--+%."))
    match = re.fullmatch(r"(-?\d{1,2})(?:\s*\+\s*(\d{1,3}(?:\.\d+)?%|\d{1,3}))?", text)
    if not match:
        raise ValueError("请输入费用+刻度或费用+条长，如 18+17、-1+48、16+32%。")
    dp, phase = int(match[1]), match[2] or "0"
    if not MIN_DP <= dp <= MAX_DP:
        raise ValueError(f"费用应在 {MIN_DP}～{MAX_DP} 之间。")
    if phase.endswith("%"):
        pct = float(phase[:-1])
        if not 0 <= pct < 100:
            raise ValueError("条长应大于等于 0% 且小于 100%。")
        return dict(dp=dp, pct=pct)
    cycle = base * (2 if dp < 0 else 1)
    if int(phase) >= cycle:
        raise ValueError(f"{dp} 费的刻度范围是 0～{cycle - 1}。")
    return dict(dp=dp, tick=int(phase))


def sample_time(io, target, *, running=False, first=None):
    """Read one live position or verify two paused readings. Never park the pointer."""

    def sample(r=None):
        io.check(True)
        if r is None:
            r = read_hud(io.grab(False))
        io.check(True)
        if not r or r.mode.aiming or r.mode.speed not in (1, 2, 0.2) or r.mode.paused is None:
            raise ValueError("请先完成选向，确认战斗画面和费用清晰。")
        if r.capped:
            raise ValueError("满费无法读取条内刻度，请手动改时机。")
        if r.pixels is None:
            raise ValueError("费用条不可读，请移开遮挡后再取时。")
        return r

    def position(r):
        return r.dp, r.pixels, r.native, r.ui_scale, r.mode, r.k

    r = sample(first)
    if r.mode.paused:
        if position(r) != position(sample()):
            raise ValueError("暂停读数有变化，请等画面稳定后再取时。")
    elif not running:
        raise ValueError("请先暂停游戏，再取当前时机。")
    if "pct" in (target.when or {}):
        return dict(dp=r.dp, pct=r.percent)
    return dict(dp=r.dp, tick=r.tick(target.base * (2 if r.dp < 0 else 1)))


def paused_time(io, target):
    return sample_time(io, target)


def retimed(plan, index, when):
    """Preserve compact rows and every unrelated field, including already-applied DP deltas."""
    rows = plan["actions"].copy()
    row = rows[index]
    rows[index] = [when, *row[1:]] if isinstance(row, list) else with_time(row, when)
    return dict(plan, actions=rows)
