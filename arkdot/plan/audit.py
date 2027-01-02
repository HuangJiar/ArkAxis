"""Cross-check captured gestures against the other actions and the local stage tiles."""

from dataclasses import dataclass

from arkdot.operators.catalog import lookup


@dataclass(frozen=True)
class Issue:
    message: str
    tile: tuple | None = None
    duplicate: bool = False


def deployment_warnings(plan, steps):
    """Static advice only. The game can remove or stack units between actions."""
    first = plan.get("_resume", {}).get("first", 1)
    placed = {name: (tuple(tile), None) for name, tile in plan.get("on_field", {}).items()}
    warnings = {}
    for i, step in enumerate(steps):
        if step.kind not in ("deploy", "retreat"):
            continue
        name, tile = step.name, tuple(step.tile or ())
        if step.kind == "retreat":
            if name and name in placed and (not tile or placed[name][0] == tile):
                del placed[name]
            elif not name and tile:
                here = [n for n, (cell, _) in placed.items() if tile == cell]
                if len(here) == 1:
                    del placed[here[0]]
            continue
        if not name or not tile:
            continue
        for other, (cell, number) in placed.items():
            if cell == tile and other != name:
                ref = f"第 {number} 步的" if number is not None else "开局的"
                warnings[i] = f"与{ref}{other}同格 ({tile[0]}, {tile[1]})，请核对是否已空"
                break
        placed[name] = (tile, first + i)
    return warnings


def audit(engine, plan):
    """Never rewrite the input. Special stages can override ordinary placement rules."""
    rows = plan["actions"]
    if not any(isinstance(row, dict) and row.get("_record") for row in rows):
        return {}
    tiles = engine.plan.level(plan["stage"])["tiles"]
    issues = {}
    active = {}

    def terrain(tile):
        x, y = tile
        return tiles[y][x].get("buildableType")

    def action(i):
        return rows[i] if i < len(rows) and isinstance(rows[i], dict) else {}

    for i in range(len(rows)):
        a = action(i)
        name = a.get("name")
        record = a.get("_record")
        if not isinstance(record, dict) or not a.get("tile"):
            continue
        tile = tuple(a["tile"])
        op = a.get("op")
        evidence = record.get("evidence")
        following = action(i + 1)
        if op == "deploy":
            unit = lookup(name) if name else None
            kind = {"近战位": 1, "远程位": 2}.get(unit.get("position")) if unit else None
            next_record = following.get("_record")
            repeated = (
                following.get("op") == "deploy"
                and following.get("name") == name
                and following.get("at") == a.get("at")
                and following.get("face") != "N"
                and isinstance(next_record, dict)
                and next_record.get("evidence")
            )
            same_drop = (following.get("tile"), following.get("face")) == (a.get("tile"), a.get("face"))
            if not evidence and (a.get("face") == "N" or same_drop) and repeated and unit:
                issues[i] = Issue(f"{name} 未见扣费，下一步同一时机再次部署，疑似取消", duplicate=True)
                continue
            if kind and terrain(tile) in (1, 2) and terrain(tile) != kind and "drop" not in a:
                message = f"{name}为{unit['position']}，录制格位不符"
                other = following.get("tile")
                if (
                    following.get("name") == name
                    and following.get("op") in ("skill", "retreat")
                    and other
                    and terrain(other) in (kind, 3)
                    and isinstance(next_record, dict)
                    and next_record.get("evidence")
                ):
                    issues[i] = Issue(message + f"，下一步在 {other[0]}, {other[1]}", tuple(other))
                else:
                    issues[i] = Issue(message)
            elif not evidence and name and name.startswith("@卡片") and a.get("cost") is None:
                issues[i] = Issue("未确定卡片且未见扣费，可能是取消的拖动")
            if unit:
                active[name] = (i, tile)
        elif op in ("skill", "retreat"):
            previous = active.get(name)
            if previous and previous[1] != tile and previous[0] not in issues and "select" not in a:
                x, y = previous[1]
                issues[i] = Issue(f"{name}的操作格与部署格 {x}, {y} 不符", (x, y))
            if op == "retreat":
                if not name and not evidence:
                    issues[i] = Issue("未确认撤退目标或返费，请核对是否取消操作")
                active.pop(name, None)
    return issues
