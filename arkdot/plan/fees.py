"""Explicit, signed DP corrections to the *following* steps of a saved timeline.

The JSON always contains final, playable times. A change is applied once while
editing, never during load, compilation, resumption or playback.
"""

from arkdot.plan.timing import MAX_DP, MIN_DP, shift_fee


def fee_delta(action):
    value = action.get("_dp_delta", 0) if isinstance(action, dict) else 0
    if type(value) is not int or not MIN_DP <= value <= MAX_DP:
        raise ValueError(f"操作后费用变化应为 {MIN_DP}～{MAX_DP} 的整数。")
    return value


def parse_delta(text):
    value = text.strip().replace("−", "-").replace("－", "-").replace("＋", "+") or "0"
    digits = value[1:] if value[:1] in ("+", "-") else value
    if not digits.isdecimal() or len(digits) > 3:
        raise ValueError("费用变化请填整数，如 -12、+5 或 0。")
    return fee_delta({"_dp_delta": int(value)})


def with_delta(action, value):
    result = dict(action)
    if value:
        result["_dp_delta"] = value
        fee_delta(result)
    else:
        result.pop("_dp_delta", None)
    return result


def with_time(action, when):
    result = dict(action, at=when)
    if when != action.get("at"):
        result.pop("_dp_long_tick", None)
    return result


def shift_rows(engine, plan, start, amount, stop=None):
    """Prepare a complete change set before writing anything, including on errors."""
    changed = {}
    if not amount:
        return changed
    rows = plan["actions"]
    for i in range(start, len(rows) if stop is None else stop):
        raw = rows[i]
        a = engine.plan.unpack_action(raw)
        when = a.get("at")
        if not isinstance(when, dict) or "dp" not in when:
            continue
        try:
            new = shift_fee(engine, plan, when, amount)
        except ValueError as exc:
            raise ValueError(f"第 {i + 1} 步平移 {amount:+d} 费后超出范围，未应用。{exc}") from None
        row = dict(a, at=new)
        # A bulk shift is an integral DP offset, so keep the fractional bar
        # position across zero. A negative bar has two ticks per normal tick.
        # Retain the odd half-tick so removing this edit is lossless.
        if "tick" in when and not plan.get("external_ruler"):
            if when["dp"] < 0 <= new["dp"]:
                base = engine.ruler.plan_cycle(plan)
                tick = when["tick"]
                new["tick"] = min(base - 1, (tick + 1) // 2)
                if tick % 2:
                    row["_dp_long_tick"] = tick
            elif new["dp"] < 0 <= when["dp"]:
                base = engine.ruler.plan_cycle(plan)
                saved = row.pop("_dp_long_tick", None)
                new["tick"] = 2 * when["tick"]
                if (
                    type(saved) is int
                    and 0 <= saved < 2 * base
                    and min(base - 1, (saved + 1) // 2) == when["tick"]
                ):
                    new["tick"] = saved
        if isinstance(raw, list) and "_dp_long_tick" not in row:
            changed[i] = [new, *raw[1:]]
        else:
            changed[i] = row
    return changed


def edit_rows(engine, plan, index, item, *, replacing=False):
    """Insert, replace or remove one action on a private plan snapshot."""
    rows = plan["actions"]
    old = rows[index] if replacing else None
    diff = fee_delta(item) - fee_delta(old)
    changes = shift_rows(engine, plan, index + int(replacing), diff)
    for i, changed in changes.items():
        rows[i] = changed
    rows[index : index + int(replacing)] = [item] if item is not None else []
    return diff, len(changes)


def move_rows(engine, plan, index, dest):
    """Moving an action changes only the rows whose order relative to it changed."""
    if dest == index:
        return
    rows = plan["actions"]
    start, stop = (index + 1, dest + 1) if dest > index else (dest, index)
    direction = 1 if dest > index else -1
    across = sum(fee_delta(row) for row in rows[start:stop])
    changes = shift_rows(engine, plan, start, -direction * fee_delta(rows[index]), stop)
    changes.update(shift_rows(engine, plan, index, direction * across, index + 1))
    for i, changed in changes.items():
        rows[i] = changed
    rows.insert(dest, rows.pop(index))
