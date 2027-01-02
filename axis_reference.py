"""Offline deployment and timing reference, with links back to PRTS revisions."""

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QListWidget, QListWidgetItem, QTextBrowser

from arkdot.operators.catalog import cost_hint, roster, search, talent_hint
from arkdot.desktop.theme import (
    MINT,
    MUTED,
    TEXT,
    Dialog,
    button,
    column,
    combo,
    entry,
    label,
    line,
    row,
)

RANKS = ("等级 1", "等级 2", "等级 3", "等级 4", "等级 5", "等级 6", "等级 7", "专精一", "专精二", "专精三")


class Reference(Dialog):
    def __init__(self, window, name="", pick=False, *, squad=()):
        super().__init__(window, "干员资料 · PRTS 离线库", 735)
        self.resize(768, min(584, self.screen().availableGeometry().height() - 50))
        self.chosen = ""
        self.units, date = roster()
        self.squad = tuple(squad)
        tools = row()
        self.find = entry("", "搜索干员、职业、技能、天赋或模组")
        self.find.setClearButtonEnabled(True)
        tools.addWidget(self.find, 1)
        self.profession = combo(
            {"": "全部职业", **{p: p for p in sorted({u["profession"] for u in self.units.values()})}}
        )
        self.stars = combo({0: "全部星级", **{n: f"{n} ★" for n in range(6, 0, -1)}})
        tools.addWidget(self.profession)
        tools.addWidget(self.stars)
        self.filter = combo(
            {
                "": "全部机制",
                **{x: x for x in ("自然回费", "费用下限", "获得费用", "返费", "费用变化", "再部署", "技力")},
            }
        )
        tools.addWidget(self.filter)
        self.rank = combo({i: t for i, t in enumerate(RANKS)}, 9)
        tools.addWidget(self.rank)
        self.content.addLayout(tools)
        main = row(18)
        self.list = QListWidget()
        self.list.setFixedWidth(182)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        main.addWidget(self.list)
        right = column(None, 6)
        self.title = label("", 18, TEXT, True)
        self.brief = label("", 13, MINT, True)
        self.tags = label("", 12, MUTED, wrap=True)
        for widget in (self.title, self.brief, self.tags, line()):
            right.addWidget(widget)
        self.body = QTextBrowser()
        self.body.setStyleSheet("QTextBrowser{background:transparent;border:none;padding:0;}")
        right.addWidget(self.body, 1)
        main.addLayout(right, 1)
        self.content.addLayout(main, 1)
        self.content.addWidget(line())
        foot = row()
        self.current_team = QCheckBox(f"仅已识别的 {len(self.squad)} 人")
        self.current_team.setVisible(bool(self.squad))
        self.current_team.setChecked(bool(self.squad))
        self.current_team.setToolTip("仅作为本次查看的筛选条件。取消可查看全部干员。")
        foot.addWidget(self.current_team)
        self.stats = label("", 12, MUTED)
        self.date = date
        foot.addWidget(self.stats, 1)
        self.link = button("PRTS 原页", self.source, "link")
        foot.addWidget(self.link)
        foot.addWidget(button("关闭", self.reject))
        if pick:
            self.use = button("填入干员", self.select, kind="primary")
            foot.addWidget(self.use)
            self.list.itemDoubleClicked.connect(self.select)
        self.content.addLayout(foot)
        self.list.currentRowChanged.connect(self.display)
        self.rank.currentIndexChanged.connect(self.display)
        self.find.textChanged.connect(self.refilter)
        self.filter.currentIndexChanged.connect(self.refilter)
        self.profession.currentIndexChanged.connect(self.refilter)
        self.stars.currentIndexChanged.connect(self.refilter)
        self.current_team.toggled.connect(self.refilter)
        self.refilter()
        items = self.list.findItems(name, Qt.MatchExactly)
        if items:
            self.list.setCurrentItem(items[0])
        self.find.setFocus()

    def refilter(self):
        self.list.blockSignals(True)
        self.list.clear()
        names = search(
            self.find.text(), self.filter.currentData(), self.profession.currentData(), self.stars.currentData()
        )
        if self.current_team.isChecked():
            found = set(names)
            names = (name for name in self.squad if name in found)
        for name in names:
            li = QListWidgetItem(name)
            li.setToolTip(cost_hint(name))
            self.list.addItem(li)
        self.list.blockSignals(False)
        self.stats.setText(
            f"{self.list.count()} / {len(self.units)} 条    ·    {self.date}    ·    PRTS 贡献者  CC BY-NC-SA 4.0"
        )
        self.list.setCurrentRow(0)
        self.display()

    def select(self):
        if self.list.currentItem():
            self.chosen = self.list.currentItem().text()
            self.accept()

    def source(self):
        if self.list.currentItem():
            u = self.units[self.list.currentItem().text()]
            QDesktopServices.openUrl(QUrl(f"https://prts.wiki/w/Special:PermanentLink/{u['revision']}"))

    def display(self):
        li = self.list.currentItem()
        self.link.setEnabled(bool(li))
        if hasattr(self, "use"):
            self.use.setEnabled(bool(li))
        if not li:
            self.title.setText("没有匹配的干员" if self.units else "本地资料缺失，请运行 tools/prts_sync.py")
            self.brief.clear()
            self.tags.clear()
            self.body.clear()
            return
        name = li.text()
        unit = self.units[name]
        self.title.setText(f"{name}    {unit['stars']}★   {unit['profession']} · {unit['branch']}")
        self.title.setToolTip(unit["id"])
        self.brief.setText(cost_hint(name))
        self.tags.setText(
            "  /  ".join(
                [unit["position"], *unit["tags"], "阻挡 " + unit["block"], "攻击间隔 " + unit["interval"]]
            )
        )
        # All imported data is presented as plain text.
        sections = []
        notes = []
        if "费用下限" in unit["affects"]:
            notes.append("费用低于 0 时，自然回费速度再减半。回到 0 后恢复。")
        if "自然回费" in unit["affects"]:
            notes.append("在场加速与关卡回费倍率相乘。使用实际练度及模组。")
        for t in unit["talents"]:
            detail = talent_hint(t)
            if detail:
                notes.append(f"{t['name']}  ·  {t['condition']}    {detail}")
        if notes:
            sections.append("影响计时的天赋\n" + "\n".join(dict.fromkeys(notes)))
        rank = self.rank.currentData()
        skills = []
        for i, s in enumerate(unit["skills"], 1):
            idx = min(rank, len(s["levels"]) - 1)
            cost, sp, duration, points = s["levels"][idx]
            desc = "  ·  ".join(dict.fromkeys(filter(None, [s["charge"], s["trigger"], RANKS[idx]])))
            info = []
            if sp is not None:
                info.append(f"初始 {cost if cost is not None else '—'}  /  消耗 {sp} 技力")
            if duration is not None:
                info.append(f"持续 {duration:g} 秒")
            if points:
                info.append("回费数值 " + "、".join(map(str, points)))
            elif s["affects"]:
                info.append("、".join(s["affects"]))
            skills.append(f"S{i}  {s['name']}    {desc}" + ("\n" + "    ·    ".join(info) if info else ""))
        sections.append("\n\n".join(skills) if skills else "无主动或被动技能")
        potential = []
        for n, change in unit["potentials"].items():
            for key, value in change.items():
                potential.append(
                    f"潜能 {n}   费用 {value:+}" if key == "cost" else f"潜能 {n}   再部署 {value:+} 秒"
                )
        if potential:
            sections.append("  /  ".join(potential))
        mods = []
        for m in unit["modules"]:
            item = [m["name"], m["type"]]
            for k, title in (("cost", "部署费"), ("redeploy", "再部署")):
                if m.get(k):
                    item.append(title + " → ".join(filter(None, m[k])))
            item.extend(m.get("affects", []))
            mods.append("  ·  ".join(item))
        if mods:
            sections.append("模组\n" + "\n".join(mods))
        sections.append("费用和再部署为基础值。回费数值可能分次、按击杀或附带条件，仅用于核对。")
        self.body.setPlainText("\n\n".join(sections))
