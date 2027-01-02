"""Offline ID and card coverage check. Nothing is captured or sent to the client."""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2 as cv
import numpy as np

from arkdot.appdata import ROOT, maa_path, maa_root, preferences
from arkdot.engine.adapter import Axis
from arkdot.editor.preview import steps_for
from arkdot.battle.replay import compile_replay
from arkdot.operators.cards import match_cards, source_id
from arkdot.operators.catalog import by_id, lookup, roster


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_roster(engine):
    """Verify ID mapping, portrait ownership, previews and external serialization."""
    units = roster()[0]
    chars = json.loads((engine.paths.RESOURCE / "battle_data.json").read_bytes())["chars"]
    expected = {uid for uid in chars if uid.startswith("char_")}
    missing = expected - set(by_id())
    extra = set(by_id()) - expected
    require(
        units and len(units) == len(by_id()) and not missing and not extra,
        f"ID 不一致，缺 {sorted(missing)}，多 {sorted(extra)}。",
    )
    p = engine.portraits
    ids = p.extracted()[1]
    stage = engine.plan.level("OF-7")
    cells = {
        typ: next(
            [x, y]
            for y, row in enumerate(stage["tiles"])
            for x, t in enumerate(row)
            if t["buildableType"] == typ
        )
        for typ in (1, 2)
    }
    samples = []
    for name, unit in units.items():
        uid = unit["id"]
        require(lookup(uid) == unit and p.known(name) and p.lookup(uid) == name, f"{name} 名称或 ID 不匹配")
        models = p.catalog()[name]
        require(all(source_id(i, ids) in (None, uid) for i in models), f"{name} 的头像来自其他 ID")
        stock = [(name, i) for i in models if isinstance(i, int)]
        require(stock, f"{name} 无内置头像")
        samples.extend(stock)
        tile = cells[2 if "远程" in unit["position"] else 1]
        manual = next((i for i, s in enumerate(unit["skills"], 1) if s["trigger"] == "手动触发"), None)
        deploy = {"op": "deploy", "at": 190, "name": name, "tile": tile, "face": "R"}
        actions = [deploy]
        if manual:
            deploy["_skill"] = manual
            actions.append([311, "skill", name])
        actions.append([504, "retreat", name])
        plan = {"stage": "OF-7", "actions": actions}
        live = engine.plan.compile_live(plan)
        by_fee = dict(
            plan,
            actions=[
                engine.plan.unpack_action(item) | {"at": {"dp": amount, "tick": 8}}
                for item, amount in zip(actions, [45, 15, 18][: len(actions)], strict=True)
            ],
        )
        require(len(compile_replay(by_fee)) == len(actions), f"{name} 按费用回放编译失败")
        exported = engine.bridge.export_plan(plan)
        review = steps_for(engine, plan)
        require(
            len(live) == len(review) == len(actions)
            and exported["actions"][0][2] == name
            and name in exported["units"],
            f"{name} 编译或导出异常",
        )
        require(
            review[0].units[0].name == name and not review[-1].units and not any(s.note for s in review),
            f"{name} 本地预览异常",
        )
        for index, skill in enumerate(unit["skills"], 1):
            test = {"stage": "OF-7", "actions": [dict(deploy, _skill=index), [311, "skill", name]]}
            step = steps_for(engine, test)[1]
            require(
                step.skill == index
                and skill["name"] in step.summary
                and bool(step.note) == (skill["trigger"] != "手动触发"),
                f"{name} S{index} 触发方式异常",
            )
    return samples


def strip_fixture(chips, group, start=0, width=960):
    im = np.zeros((540, 960, 3), np.uint8)
    for col, (_, index) in enumerate(group):
        x = 61 + col * 92
        y = 432 + 67 + (start + col) % 8
        im[y - 22 : y + 22, x - 27 : x + 28] = chips[index][:, :, None]
    if width != 960:
        im = cv.resize(im, (width, round(width * 9 / 16)), interpolation=cv.INTER_AREA)
        im = cv.convertScaleAbs(im, alpha=0.62, beta=21)
    return im


def pc_fixture(chips, group, start=0, *, badge=False):
    # Resample the normalized faces like a 1920 × 1080 client at 90% UI,
    # then draw a synthetic red fee symbol at the observed PC position.
    image = np.zeros((1080, 1920, 3), np.uint8)
    band = np.zeros((108, 1067), np.uint8)
    for col, (_, index) in enumerate(group):
        x, y = 1022 - 89 * col, 67 + (start + col) % 8
        band[y - 22 : y + 22, x - 27 : x + 28] = chips[index]
    image[-194:] = cv.resize(band, (1920, 194), interpolation=cv.INTER_LINEAR)[:, :, None]
    if badge:
        for col in range(len(group)):
            x, y = round((1022 - 89 * col) * 1920 / 1067), 968
            cv.fillConvexPoly(
                image, np.array([[x, y - 16], [x + 16, y], [x, y + 16], [x - 16, y]], np.int32), (40, 39, 178)
            )
            cv.circle(image, (x, y), 7, (248, 248, 249), 2)
    return image


def audit_cards(engine, samples, width=960, *, badge=False):
    """Check that each correct ID is preserved even when two skins look alike."""
    p = engine.portraits
    chips = p.extracted()[2]
    counts = defaultdict(Counter)
    for j in range(0, len(samples), 10):
        group = samples[j : j + 10]
        pc = width == 1920
        image = pc_fixture(chips, group, j, badge=badge) if pc else strip_fixture(chips, group, j, width)
        hits = match_cards(p, image, scale=0.9 if pc else 1.0)
        for col, (name, index) in enumerate(group):
            cx = 1022 - col * 89 if pc else 61 + col * 92
            found = [h for h in hits if abs(h.point[0] * (1067 if pc else 960) - cx) < 8]
            require(
                len(found) == 1 and name in found[0].choices,
                f"{width}px {name} 头像 {index} 漏识别或误配 {found}",
            )
            counts[name]["unique" if found[0].name else "multiple"] += 1
        require(len(hits) == len(group), f"{width}px 第 {j} 组出现额外结果")
    return counts


def summary(counts):
    return sum(c["unique"] for c in counts.values()), sum(c["multiple"] for c in counts.values())


def report(engine):
    samples = verify_roster(engine)
    entries, date = roster()
    standard = audit_cards(engine, samples)
    small = audit_cards(engine, samples, 640)
    native = audit_cards(engine, samples, 1920)
    badges = audit_cards(engine, samples, 1920, badge=True)
    skills = Counter(s["trigger"] for u in entries.values() for s in u["skills"])
    roles = Counter(u["profession"] for u in entries.values())
    a, b = summary(standard)
    c, d = summary(small)
    pc1, pc2 = summary(native)
    hit1, hit2 = summary(badges)
    lines = [
        "# 操作轴全干员校验",
        "",
        f"本地 PRTS 快照日期为 {date}。与 MAA 的 battle_data.json 按 char_ 开头的 ID 逐一比对，{len(entries)} 个干员和形态全部一致。每个 ID 都有独立的头像来源，均通过 OF-7 部署、撤退、可手动技能的原版与按费回放编译、站位预览和 ArkLab 格式导出。",
        "",
        "、".join(f"{n} {count}" for n, count in sorted(roles.items())) + "。",
        "",
        f"逐项检查了 {sum(skills.values())} 个技能，其中手动触发 {skills['手动触发']} 个、自动触发 {skills['自动触发']} 个、被动 {skills['被动']} 个。",
        "",
        "| 合成底栏 | 内置头像 | 唯一识别 | 保留多个候选 | 漏掉正确项 |",
        "|---|---:|---:|---:|---:|",
        f"| 960 × 540 | {len(samples)} | {a} | {b} | 0 |",
        f"| 缩小到 640 × 360 并降低对比度 | {len(samples)} | {c} | {d} | 0 |",
        f"| 1920 × 1080，界面 90% | {len(samples)} | {pc1} | {pc2} | 0 |",
        f"| 1920 × 1080，界面 90%，模拟红色费用标记 | {len(samples)} | {hit1} | {hit2} | 0 |",
        "",
        "头像测试用本地原模板合成底栏，每组至多 10 张，纵向位置在 8 个像素内变化。多候选表示正确干员仍在选项里，需要人工确认。这里的结果仅反映离线自检，游戏内特效、遮挡和界面缩放会影响识别。没有逐人实战，也未运行外部模拟器。",
        "",
        "操作轴支持的干员和形态包含活动限定记录。公招仍使用 MAA 的招募池。详见[本地资料与授权](../../data/README.md)及 [PRTS 干员分类](https://prts.wiki/w/分类:干员)。",
        "",
        "## 按干员核对",
        "",
        "四列头像结果均按“唯一识别 / 多候选”显示。点击名字可查看 PRTS 原始版本。",
        "",
        "| 干员 | ID | 星级 | 职业 | 技能数 | 960 宽 | 640 宽 | PC 90% | PC 90% 加费用标记 |",
        "|---|---|---:|---|---:|---:|---:|---:|---:|",
    ]
    for name, u in entries.items():
        line = f"| [{name}](https://prts.wiki/w/Special:PermanentLink/{u['revision']}) | {u['id']} | {u['stars']} | {u['profession']} | {len(u['skills'])} |"
        for item in (standard[name], small[name], native[name], badges[name]):
            line += f" {item['unique']} / {item['multiple']} |"
        lines.append(line)
    path = ROOT / "docs" / "reports" / "全干员校验.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)
    print(
        path,
        len(entries),
        len(samples),
        dict(skills),
        summary(standard),
        summary(small),
        summary(native),
        summary(badges),
    )


if __name__ == "__main__":
    report(Axis(maa_root(maa_path()), preferences()))
