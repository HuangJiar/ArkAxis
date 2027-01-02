"""Global resource locations and floating control preferences."""

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QSlider

from arkdot.appdata import validate_paths
from arkdot.distribution import DIST
from arkdot.engine.install import COMMIT, RUNTIME, install
from arkdot.desktop.theme import (
    MINT,
    MUTED,
    TEXT,
    CheckBox,
    Dialog,
    Task,
    action,
    button,
    entry,
    label,
    line,
    notice,
    row,
)


class Preferences(Dialog):
    def __init__(self, ball):
        super().__init__(ball, "设置", 476)
        self.ball = ball
        self.installing = False
        self.original = ball.opacity
        self.original_size = ball.diameter
        self.original_pos = ball.pos()
        self.fields = {}
        self.content.addWidget(label("桌面浮窗", 16, TEXT, True))
        r = row()
        opacity = label("不透明度")
        opacity.setFixedWidth(56)
        r.addWidget(opacity)
        r.addSpacing(10)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(30, 100)
        self.slider.setValue(ball.opacity)
        self.value_label = label(f"{ball.opacity}%", 14, MINT, True, True)
        self.value_label.setFixedWidth(46)
        self.slider.valueChanged.connect(self.change_opacity)
        r.addWidget(self.slider, 1)
        r.addWidget(self.value_label)
        self.content.addLayout(r)
        size = row()
        size_label = label("大小")
        size_label.setFixedWidth(56)
        size.addWidget(size_label)
        size.addSpacing(10)
        self.diameter = QSlider(Qt.Horizontal)
        self.diameter.setRange(30, 52)
        self.diameter.setValue(ball.diameter)
        self.size_value = label(f"{ball.diameter} px", 14, MINT, True, True)
        self.size_value.setFixedWidth(46)
        self.diameter.valueChanged.connect(self.change_size)
        size.addWidget(self.diameter, 1)
        size.addWidget(self.size_value)
        self.content.addLayout(size)
        self.hotkey = CheckBox("启用 Ctrl+Alt+R 全屏公招快捷键（本次运行）")
        self.hotkey.setChecked(ball.hotkey.isChecked())
        self.content.addWidget(self.hotkey)
        self.content.addSpacing(3)
        self.content.addWidget(line())
        self.content.addWidget(label("资源目录", 16, TEXT, True))
        for key, name, value in (
            ("maa", "MAA", str(ball.maa_dir)),
            ("game_data", "关卡数据", ball.options.get("game_data", "")),
            ("arklab", "ArkLab", ball.options.get("arklab", os.getenv("ARKLAB_ROOT", ""))),
        ):
            r = row()
            title = label(name, 13, MUTED)
            title.setFixedWidth(64)
            r.addWidget(title)
            self.fields[key] = entry(value, "可选" if key != "maa" else "选择 MAA 安装目录")
            r.addWidget(self.fields[key], 1)
            r.addWidget(action("open", "选择 " + name + " 目录", lambda k=key: self.browse(k)))
            self.content.addLayout(r)
        self.content.addWidget(
            label("关卡数据用于读取初始费用和回费倍率。ArkLab 用于离线预演。", 12, MUTED, wrap=True)
        )
        self.content.addWidget(line())
        r = row()
        version = f"方舟助手 {DIST.version}  ·  " if DIST.packaged else ""
        self.version = label(version + "ArkAxis  ·  " + COMMIT[:7], 13, MUTED)
        r.addWidget(self.version, 1)
        title = "重新安装" if (RUNTIME / "plan.py").is_file() else "安装操作轴"
        self.install_btn = button("校验引擎" if DIST.packaged else title, self.install_axis, "refresh")
        self.install_btn.setEnabled(DIST.packaged or ball.engine is None)
        if ball.engine and not DIST.packaged:
            self.install_btn.setToolTip("操作轴使用中，重启后可重新安装")
        r.addWidget(self.install_btn)
        self.content.addLayout(r)
        self.content.addWidget(
            label(
                "费用轴默认使用空格 / Esc 暂停、E 开技能、Q 撤退。仅 ArkAxis 原版执行需要 AFA 的 W、T、R。",
                12,
                MUTED,
                wrap=True,
            )
        )
        self.finish(self.apply, "保存")

    def change_opacity(self, value):
        self.value_label.setText(f"{value}%")
        self.ball.opacity = value
        self.ball.update()

    def change_size(self, value):
        self.size_value.setText(f"{value} px")
        self.ball.resize_ball(value)

    def browse(self, key):
        field = self.fields[key]
        folder = QFileDialog.getExistingDirectory(self, "选择目录", field.text())
        if folder:
            field.setText(folder)

    def install_axis(self):
        self.installing = True
        self.install_btn.setEnabled(False)
        self.version.setText("正在校验内置引擎…" if DIST.packaged else "正在从 GitHub 安装…")

        def done():
            self.installing = False
            self.install_btn.setEnabled(True)

        def failed(error):
            self.version.setText("内置引擎校验失败" if DIST.packaged else "操作轴安装失败")
            notice(self, error)

        action = "校验通过" if DIST.packaged else "已安装"
        Task(self, install, lambda _: self.version.setText(f"{action}  ·  {COMMIT[:7]}"), failed, done)

    def apply(self):
        if self.installing:
            return
        values = {key: f.text().strip() for key, f in self.fields.items()}
        values.update(
            opacity=self.slider.value(),
            diameter=self.diameter.value(),
            position=[self.ball.x(), self.ball.y()],
        )
        self.ball.apply_options(validate_paths(values))
        if self.hotkey.isChecked() != self.ball.hotkey.isChecked():
            self.ball.hotkey.trigger()
        self.accept()

    def reject(self):
        if not self.installing:
            self.change_opacity(self.original)
            self.change_size(self.original_size)
            self.ball.move(self.original_pos)
            super().reject()
