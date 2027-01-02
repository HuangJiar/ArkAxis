"""Adapter for the upstream ArkAxis compiler, resource tables, reader and sim bridge."""

import os
import sys
from copy import deepcopy
from pathlib import Path

from arkdot.appdata import DATA, PLANS, maa_root, read_json, save_json
from arkdot.distribution import DIST
from arkdot.engine.install import RUNTIME, verify
from arkdot.plan.timing import check_playable, has_negative, preview
from arkdot.battle.screen import confirm_squad, prebattle
from arkdot.plan.fees import fee_delta
from arkdot.operators.cards import install as install_operator_index
from arkdot.operators.cards import match_cards

OPS = {
    "deploy": "部署",
    "skill": "技能",
    "retreat": "撤退",
    "wait": "空操作",
    "slow_point": "子弹时间选点",
    "pulse": "过 1 帧",
}
FACES = dict(zip("RLUDN", "右左上下无", strict=True))
SAMPLE = RUNTIME / "plans/practice.json"


def configure_modules(maa, options, *, write_config=False):
    """Keep upstream files intact. Its modules use absolute imports and cached globals."""
    verify()
    if str(RUNTIME) not in sys.path:
        sys.path.insert(0, str(RUNTIME))
    import paths

    if DIST.packaged:
        paths.CONFIG = DATA / "engine" / "config" / "paths.json"
    paths.RESOURCE = maa_root(maa) / "resource"
    paths.GAME = paths.gamedata(paths.resolve(options.get("game_data") or ""))
    paths.LAB = paths.resolve(options.get("arklab") or os.getenv("ARKLAB_ROOT", ""))
    if write_config:
        # Upstream optional command-line utilities load these paths in their own process.
        config = {
            "maa": str(maa_root(maa)),
            "arklab": str(paths.LAB or ""),
            "game_data": str(paths.GAME or ""),
        }
        if paths.read_config() != config:
            save_json(paths.CONFIG, config)
    import bridge
    import plan
    import portraits
    import ruler

    plan.TILES = portraits.TILES = paths.RESOURCE / "Arknights-Tile-Pos"
    portraits.BOOK = DATA / "portraits.json"
    install_operator_index(portraits)
    import cooldown

    from arkdot.engine.cooldown import install as install_cooldown

    install_cooldown(cooldown)
    bridge.ROOT = DATA
    bridge.LAB = paths.LAB
    ruler.GAME = paths.GAME
    if DIST.packaged:
        # The upstream capture toolkit and runner write below their respective ROOT globals.
        import pc
        import runner

        pc.ROOT = DATA / "engine"
        option = pc.ROOT / "config" / "maa_option.json"
        if not option.is_file():
            save_json(option, read_json(RUNTIME / "config" / "maa_option.json"))
        runner.ROOT = DATA
        portraits.LOCAL_INDEX = DATA / "local" / "avatars" / "index.npz"
    for cached in (plan.level, plan.codes, portraits.catalog, portraits.template, ruler.economy):
        cached.cache_clear()
    return paths


class Axis:
    def __init__(self, maa, options):
        self.paths = configure_modules(maa, options, write_config=True)
        # Use upstream data helpers only. All visible windows belong to our Qt app.
        import bridge
        import card_manager
        import cards
        import cooldown
        import costbar
        import hud
        import pc
        import plan
        import portraits
        import ruler
        import studio

        if DIST.packaged:
            studio.LOCAL = DATA / "local"
        self.studio = studio
        self.plan = plan
        self.bridge = bridge
        self.manager = card_manager
        self.cards = cards
        self.cooldown = cooldown
        self.portraits = portraits
        self.ruler = ruler
        self.costbar = costbar
        self.hud = hud
        self.pc = pc
        PLANS.mkdir(parents=True, exist_ok=True)
        self.warm()

    def warm(self):
        self.plan.codes()
        self.portraits.catalog()

    def load(self, file, rank=0, current=None, data=None):
        value = self.bridge.import_plan(read_json(file) if data is None else data)
        if "rows" in value:
            if not value["rows"]:
                raise ValueError("这份 ArkLab 报告中没有可导入的方案。")
            row = value["rows"][rank]
            value = self.bridge.report_plan(value, rank, current, resolve=not row.get("errors"))
        self.studio.validate_editor_plan(preview(self, value)[0])
        for key in ("cards", "portraits", "units", "on_field"):
            if key in value and not isinstance(value[key], dict):
                raise ValueError(f"方案中的 {key} 应为对象。")
        for raw in value["actions"]:
            fee_delta(raw)
            a = self.studio.expand(raw)
            if a["op"] not in OPS:
                raise ValueError(f"不支持的操作 {a['op']}")
            if "tile" in a and (
                not isinstance(a["tile"], (tuple, list))
                or len(a["tile"]) != 2
                or any(type(v) is not int for v in a["tile"])
            ):
                raise ValueError("格位应为整数列号、行号。")
            if not isinstance(a["name"], str):
                raise ValueError("操作中的干员名应为文本。")
        return value

    def startup(self, options):
        path = Path(options.get("last") or SAMPLE)
        try:
            return self.load(path, options.get("rank", 0)), path, ""
        except Exception as error:
            if path == SAMPLE:
                raise
            return self.load(SAMPLE), SAMPLE, f"未能恢复 {path.name}，已打开示例轴。{error}"

    def pending(self, plan):
        names = []
        for raw in plan["actions"]:
            a = self.studio.expand(raw)
            name = a["name"]
            if (
                a["op"] == "deploy"
                and name
                and "card" not in a
                and "slot" not in a
                and name not in plan.get("cards", {})
                and name not in plan.get("portraits", {})
            ):
                names.append(name)
        return list(dict.fromkeys(names))

    def binding(self, plan, step, image, matches=()):
        """Return a position in the 16:9 picture and an explanation for the selected row."""
        if not step or step.kind != "deploy":
            return None, ""
        name = step.name
        chip = plan.get("portraits", {}).get(name)
        fixed = step.path[0]
        if not chip and fixed:
            return fixed, "固定卡位"
        if not chip and not self.portraits.known(name):
            return None, "待绑定头像"
        if image is None:
            return fixed, "已绑定头像" if chip else "按名定位"
        # F5 already computed the full card list on a worker. Reusing that
        # result keeps row selection independent of the number of appearances.
        if not chip and matches:
            key = self.portraits.lookup(name)
            related = [hit for hit in matches if key in hit.choices]
            if len(related) == 1 and related[0].name == key:
                hit = related[0]
                return hit.point, f"头像匹配 {hit.score:.0%}"
            if related:
                return None, "同图多候选，请核对"
        try:
            point, score = self.cards.locate(image, chip) if chip else self.portraits.resolve(image, name)
            return point, f"头像匹配 {score:.0%}"
        except (ValueError, RuntimeError):
            return None, "本图未唯一匹配"

    def read_picture(self, plan, path=None, *, details=False):
        import cv2
        import numpy as np

        if path:
            image = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
            if image is None or abs(image.shape[1] / image.shape[0] - 16 / 9) > 0.005:
                raise ValueError("请选择不含窗口边框的 16∶9 游戏截图。")
        else:
            client = self.pc.Client(plan.get("capture", "FramePool"), write=False)
            image = client.grab(active=False)
        if not details:
            return image, self.describe(plan, image, live=not path)
        # The pre-battle panel and the in-level HUD occupy very different regions.
        from arkdot.battle.clock import obscured_scale, read_hud

        reading = read_hud(image)
        if reading is None and (covered := obscured_scale(image)):
            return (
                image,
                "费用被遮挡  ·  移开光标后按 F5 重读",
                None,
                match_cards(self.portraits, image, scale=covered),
            )
        battle = reading is not None or self.hud.Reader().read_cost(image) is not None
        page = None if battle else prebattle(self, image)
        if page:
            if not path and page.members:
                page = confirm_squad(page, prebattle(self, client.grab(active=False)))
            return image, page.description, page, []
        text = self.describe(plan, image, live=not path, check_page=False)
        matches = (
            match_cards(self.portraits, image, scale=reading.ui_scale if reading else 1.0) if battle else []
        )
        return image, text, None, matches

    def detect_stage(self):
        image = self.pc.Client("FramePool", write=False).grab(active=False)
        return prebattle(self, image)

    def describe(self, plan, image, live=False, *, check_page=True):
        from arkdot.battle.clock import HudReader

        cd = self.plan.uses_cd(plan)
        cycle = self.ruler.plan_cycle(plan)
        reading = (
            HudReader(self).read(image, 0)
            if image.shape[1] >= 960 and abs(image.shape[1] * 9 - image.shape[0] * 16) <= 16
            else None
        )
        if reading is None:
            from arkdot.battle.clock import obscured_scale

            if obscured_scale(image):
                return "费用被遮挡  ·  移开光标后按 F5 重读"

        def display_timer():
            seen = self.cooldown.timers(image)
            ref = plan.get("cd_reference")
            if ref:
                match = self.cooldown.identify(image, seen, ref)
                return ref["name"] + (f" CD{match[1] / 10:.1f} 秒" if match else " 未匹配")
            if len(seen) > 1:
                return "冷却 " + " / ".join(f"{v / 10:.1f}" for _, v in seen) + " 秒"
            if seen:
                return f"右侧冷却 {seen[-1][1] / 10:.1f} 秒"
            return ""

        if reading is not None and reading.dp < 0:
            progress = f"条长 {reading.percent:g}%" if reading.percent is not None else "条长未读出"
            return "  ·  ".join(
                filter(
                    None,
                    [
                        f"{reading.dp} 费  ·  {progress}  ·  {reading.mode.text}  ·  负费半速，基础周期 × 2",
                        display_timer(),
                    ],
                )
            )
        if reading is not None and reading.ui_scale != 1 and not plan.get("external_ruler"):
            parts = [f"{reading.dp} 费", reading.mode.text]
            if reading.percent is not None:
                parts.append(f"条长 {reading.percent:g}%")
                if (
                    not cd
                    and not plan.get("external_ruler")
                    and plan.get("clock") != "time"
                    and 2 <= cycle <= 180
                ):
                    parts.append(f"条内刻度 {reading.tick(cycle)}")
            else:
                parts.append("条长未读出")
            parts.append(f"界面 {reading.ui_scale:.0%}")
            return "  ·  ".join(filter(None, [*parts, display_timer()]))
        reader = self.hud.Reader(cycle if 2 <= cycle <= 180 and not cd and plan.get("clock") != "time" else 30)
        reader.ignore_bar = bool(plan.get("external_ruler") and not cd)
        from arkdot.battle.clock import hud_view

        sample = reader.read(hud_view(image, reading.ui_scale if reading else 1.0))
        if sample and reading and reading.ui_scale != 1 and reading.mode.paused is not None:
            from dataclasses import replace

            sample = replace(sample, paused=reading.mode.paused)
        notes = []
        if reader.ignore_bar and sample:
            if not live:
                notes.append(f"{sample.dp} 费 · 截图无外部刻度，请读取游戏")
                sample = None
            else:
                try:
                    with self.costbar.CostBar() as meter:
                        sample = meter.read(sample, image.shape)
                except self.costbar.CostBarError as exc:
                    notes.append(f"{sample.dp} 费 · {exc}")
                    sample = None
        if sample:
            state = str(sample)
            if reading and reading.mode.speed:
                state = state.replace("暂停" if sample.paused else "运行", reading.mode.text)
            notes.append(state)
            if not cd and plan.get("clock") != "time":
                try:
                    clock = self.ruler.Ruler(plan, sample)
                    if clock.external:
                        notes.append(f"{sample.external.elapsed // 30}s{sample.tick}")
                    else:
                        notes.append(f"{clock.cycle} 帧/费")
                    if not clock.fee_only:
                        notes.append(self.ruler.label(clock.frames))
                except (ValueError, RuntimeError) as exc:
                    notes.append(str(exc))
        if not notes:
            if check_page:
                page = prebattle(self, image)
                if page:
                    return page.description
            notes.append("未识别费用条")
        return "  ·  ".join(filter(None, [*notes, display_timer()]))

    def preflight(self, source, start=None):
        """Validate a snapshot of the plan. No capture or input on this path."""
        check_playable(self, source)
        plan = deepcopy(source) if start is None else self.plan.resume_plan(source, start)
        if has_negative(plan):
            from arkdot.battle.replay import preflight

            return plan, preflight(plan, native=True)
        steps = self.plan.compile_live(plan)
        first = self.plan.first_step(plan)
        target = next(s for s in steps if s.kind != "slow_point")
        cd = self.plan.uses_cd(plan)
        lines = [
            f"{plan['stage']}   ·   第 {first}–{first + len(steps) - 1} 步",
            f"首个操作   {target.when}   {OPS[target.kind]} {target.name}",
        ]
        if plan.get("_resume"):
            lines.append(f"关内暂停后续打。选点为{target.slow_label}，请核对场上状态。")
            if plan["_resume"].get("stop"):
                lines.append(plan["_resume"]["stop"])
        elif not cd:
            lines.append("可从关内暂停或编队页开始。编队页会点击「开始行动」，正式战斗可能消耗理智。")
        if cd:
            name = plan.get("cd_reference", {}).get("name", "最右侧冷却卡")
            lines.append(f"关内暂停并显示红色冷却卡。以{name}的再部署倒计时为准，精度约 3 帧。")
        elif plan.get("clock") == "time":
            lines.append("估时模式无法验证生效帧。")
        else:
            self.ruler.stage_base(plan)
            period = self.ruler.validate_recovery(plan)
            if plan.get("external_ruler"):
                lines.append("请启动一份外部费用尺，核对窗口、校准档和从 0 起算的刻度。")
            else:
                lines.append(f"按画面费用条计时，每费 {period} 帧。")
                if plan.get("sync") != "relative" and not plan.get("allow_ambiguous"):
                    for i, step in enumerate(steps, first):
                        if step.frame is not None:
                            frames = self.ruler.matches(step.frame, period)
                            if len(frames) > 1:
                                raise ValueError(
                                    f"第 {i} 步费用条同显 {self.ruler.label(frames)}，请调整时机或在轴设置中允许同显。"
                                )
        automatic = list(dict.fromkeys(s.name for s in steps if s.kind == "deploy" and s.path[0] is None))
        if automatic:
            lines.append("按名定位 " + "、".join(automatic) + "，无法唯一匹配时停止。")
        if any(s.kind == "pulse" for s in steps):
            lines.append("原生模式用空格和 Esc 尝试过 1 帧并核对费用尺。原版 AFA 按一次 T。均不保证恰好 1 帧。")
        if any(s.skip_deploy_check for s in steps):
            lines.append("已跳过部分部署确认，未扣费也会继续。")
        return plan, "\n".join(lines)
