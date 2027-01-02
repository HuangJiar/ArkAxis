"""Plain-language timing labels and local-draft support for the Qt editor."""

from copy import deepcopy

MIN_DP = -99
MAX_DP = 99


def pretty(engine, when):
    return "待补时机" if when is None else engine.studio.pretty(when)


def describe(when, plan):
    if when is None:
        return "请补填时机，满费或遮挡时无法直接辨帧"
    if isinstance(when, int):
        seconds = f"{when / 30:.2f}".rstrip("0").rstrip(".")
        ref = "相对轴" if plan.get("sync") == "relative" else "游戏"
        return f"{ref}逻辑帧 {when}  ·  {seconds} 秒"
    if "seconds" in when:
        return f"费用尺第 {when['seconds']} 秒  ·  循环帧 {when['tick']}"
    if "cd" in when:
        return f"再部署剩余 {when['cd'] / 10:.1f} 秒  ·  每 0.1 秒约 3 帧"
    if "pct" in when:
        unit = f"条长 {when['pct']:g}%"
    else:
        unit = ("费用尺循环帧 " if plan.get("external_ruler") else "条内刻度 ") + str(when.get("tick", 0))
    return f"当前 {when['dp']} 费  ·  {unit}" + ("  ·  负费半速" if when["dp"] < 0 else "")


def step_unit(when):
    if when is None:
        return ""
    if isinstance(when, int):
        return "帧"
    if "cd" in when:
        return "0.1 秒"
    return "费" if "dp" in when else "格"


def shift_fee(engine, plan, when, change):
    """Step the integer DP without shifting the recorded position on its bar."""
    dp = when["dp"] + change
    if not MIN_DP <= dp <= MAX_DP:
        raise ValueError(f"费用应在 {MIN_DP}～{MAX_DP} 之间。")
    result = dict(when, dp=dp)
    if when["dp"] < 0 <= dp and "tick" in when and not plan.get("external_ruler"):
        # Negative DP has twice as many ticks. Only clip a tick that cannot
        # exist on the shorter, non-negative bar.
        result["tick"] = min(when["tick"], engine.ruler.plan_cycle(plan) - 1)
    return result


def adjust(engine, plan, raw, change):
    item = engine.studio.expand(raw)
    when = item.get("at")
    if when is None:
        raise ValueError("请先填写时机。")
    if isinstance(when, int):
        if when + change < 0:
            raise ValueError("逻辑帧不能小于 0。")
        item["at"] = when + change
    elif "cd" in when:
        value = when["cd"] - change
        if not 1 <= value <= 999:
            raise ValueError("再部署计时超出范围。")
        when["cd"] = value
    elif "dp" in when:
        item["at"] = shift_fee(engine, plan, when, change)
        item.pop("_dp_long_tick", None)
    else:
        cycle = 181 if plan.get("external_ruler") else engine.ruler.plan_cycle(plan)
        value = when.get("tick", 0) + change
        if not 0 <= value < cycle:
            raise ValueError("跨越回费边界需核对实际费用，请双击编辑。")
        when["tick"] = value
    return item


def is_negative(when):
    return isinstance(when, dict) and isinstance(when.get("dp"), (int, float)) and when["dp"] < 0


def has_negative(plan):
    for raw in plan["actions"]:
        if isinstance(raw, dict):
            when = raw.get("at")
        elif isinstance(raw, (tuple, list)) and raw:
            when = raw[0]
        else:
            continue
        if is_negative(when):
            return True
    return False


def local_reason(when):
    return "请补填时机" if when is None else ""


def check_playable(engine, plan, *, external=False):
    for i, raw in enumerate(plan["actions"], 1):
        action = engine.studio.expand(raw)
        if action["op"] in ("slow_point", "pulse"):
            continue
        when = action.get("at")
        if external and is_negative(when):
            raise ValueError(f"第 {i} 步为负费。ArkLab 外部预演无法表示负费，请使用步骤预览或原生接管。")
        reason = local_reason(when)
        if reason:
            raise ValueError(f"第 {i} 步{reason}。")


def preview(engine, plan):
    """Mask draft and signed timestamps only while compiling the upstream geometry."""
    replacements = {}
    for index, raw in enumerate(plan["actions"]):
        obj = engine.plan.unpack_action(raw)
        when = obj.get("at")
        if "at" not in obj or (when is not None and not is_negative(when)):
            continue
        if when is not None:
            if type(when["dp"]) is not int or when["dp"] < MIN_DP or set(when) - {"dp", "pct", "tick"}:
                raise ValueError("请核对负费用时机。")
            if "pct" in when:
                if type(when["pct"]) not in (int, float) or not 0 <= when["pct"] < 100 or "tick" in when:
                    raise ValueError("费用条长度应在 0～99.99% 之间。")
            else:
                engine.plan.integer(when.get("tick", 0), 0, 2 * engine.ruler.plan_cycle(plan) - 1)
        if not replacements:
            plan = deepcopy(plan)
        replacements[index] = when
        plan["actions"][index] = dict(obj, at={"dp": 0, "tick": 0})
    return plan, replacements


def restore_timings(steps, changes):
    """Use the same signed time in the editor, execution, logs and prompts."""
    for i, when in changes.items():
        step = steps[i]
        step.dp = None if when is None else when["dp"]
        step.tick = 0 if when is None else when.get("tick", 0)
        step.pct = None if when is None else when.get("pct")
    return steps


def compile_editor(engine, plan):
    display, changes = preview(engine, plan)
    return restore_timings(engine.plan.compile_plan(display, False), changes)
