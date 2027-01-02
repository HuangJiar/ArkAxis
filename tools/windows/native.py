"""Build the Windows launcher and create the portable Shell link."""

import os
import struct
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
MUTEX = r"Local\ArkDot.Desktop.Bundle.642D9171"
# Windows uses a PIDL to decide if a file link should be resolved. Use a never-installed
# staging name, not the developer's drive, volume ID, computer name or home directory.
LINK_BASE = r"C:\Program Files\ArkDot.Portable\{642D9171-9D66-4EE6-946F-9C753F74D378}"


def shell_link(folder):
    """Persist a file link with a relative target. Never save a developer's existing shortcut."""
    import pythoncom
    from win32com.shell import shell

    target = folder / "ArkDot" / "ArkDot.exe"
    link = folder / "方舟助手.lnk"
    if not target.is_file() or Path(LINK_BASE).exists():
        raise RuntimeError("快捷方式的目标不存在或临时标识路径已被占用")
    instance = pythoncom.CoCreateInstance(
        shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink
    )
    instance.SetPath(LINK_BASE + r"\ArkDot\ArkDot.exe")
    instance.SetRelativePath(LINK_BASE + r"\方舟助手.lnk", 0)
    instance.SetDescription("方舟助手 · 公招识别与操作轴")
    instance.QueryInterface(pythoncom.IID_IPersistFile).Save(str(link), 1)
    raw = link.read_bytes()
    flags = struct.unpack_from("<I", raw, 20)[0]
    if not flags & 8 or flags & 0x32 or r".\ArkDot\ArkDot.exe".encode("utf-16-le") not in raw:
        raise ValueError("快捷方式缺少相对路径，或带有未预期的卷信息、工作目录或参数")
    check_link(folder)
    return link


def check_link(folder):
    import pythoncom
    from win32com.shell import shell

    instance = pythoncom.CoCreateInstance(
        shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink
    )
    instance.QueryInterface(pythoncom.IID_IPersistFile).Load(str(folder / "方舟助手.lnk"), 0)
    instance.Resolve(0, 0x39)  # No UI, update, search or distributed link tracking.
    resolved = Path(instance.GetPath(0)[0])
    if resolved != folder / "ArkDot" / "ArkDot.exe" or instance.GetArguments():
        raise RuntimeError("快捷方式没有指向解压目录中的启动器")


def artwork(folder):
    """Render the application's own Qt mark at shell and installer resolutions."""
    from PIL import Image
    from PySide6.QtCore import Qt, QRectF, QPointF
    from PySide6.QtGui import QColor, QImage, QPainter, QLinearGradient, QPen
    from arkdot.desktop.theme import mark, MINT

    side = QImage(328, 628, QImage.Format_RGB32)
    with QPainter(side) as painter:
        gradient = QLinearGradient(0, 0, 240, 620)
        gradient.setColorAt(0, QColor("#0e1218"))
        gradient.setColorAt(0.6, QColor("#19272c"))
        gradient.setColorAt(1, QColor("#1a3938"))
        painter.fillRect(side.rect(), gradient)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(143, 218, 200, 37), 2))
        for y in range(0, 740, 38):
            painter.drawLine(QPointF(0, y), QPointF(328, y - 115))
        painter.setPen(QPen(QColor(216, 255, 243, 64), 2))
        painter.setBrush(QColor("#141b21"))
        painter.drawEllipse(QPointF(164, 285), 103, 103)
        mark(painter, QRectF(90, 212, 148, 148))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(MINT))
        painter.drawRoundedRect(QRectF(130, 466, 68, 5), 2.5, 2.5)
    side.save(str(folder / "WizardSide.png"))
    image = QImage(512, 512, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor("#131920"))
        painter.setPen(QPen(QColor("#3e5559"), 8))
        painter.drawRoundedRect(QRectF(15, 15, 482, 482), 114, 114)
        mark(painter, QRectF(58, 58, 396, 396))
    image.save(str(folder / "logo.png"))
    with Image.open(folder / "logo.png") as icon:
        icon.resize((116, 116), Image.Resampling.LANCZOS).save(folder / "WizardSmall.png")
        icon.save(folder / "ArkDot.ico", sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)])


def launcher(art, payload, version):
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    art.mkdir(parents=True, exist_ok=True)
    artwork(art)
    for name in ("Launcher.cs", "app.manifest"):
        text = (HERE / name).read_text("utf-8-sig").replace("@VERSION@", version)
        (art / name).write_text(text, encoding="utf-8-sig")
    target = payload / "ArkDot.exe"
    subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/optimize+",
            "/platform:x64",
            "/target:winexe",
            "/reference:System.Windows.Forms.dll",
            "/win32icon:ArkDot.ico",
            "/win32manifest:app.manifest",
            "/out:" + str(target),
            "Launcher.cs",
        ],
        cwd=art,
        check=True,
    )
    verify_exe(target, version)


def verify_exe(path, version):
    import win32api

    handle = win32api.LoadLibraryEx(str(path), 0, 0x02)  # LOAD_LIBRARY_AS_DATAFILE
    try:
        manifest = win32api.LoadResource(handle, 24, 1).decode("utf-8-sig")
    finally:
        win32api.FreeLibrary(handle)
    if 'level="requireAdministrator"' not in manifest or 'uiAccess="false"' not in manifest:
        raise ValueError("启动器的权限声明不正确")
    info = win32api.GetFileVersionInfo(str(path), "\\")
    ms, ls = info["FileVersionMS"], info["FileVersionLS"]
    if (ms >> 16, ms & 65535, ls >> 16, ls & 65535) != (*map(int, version.split(".")), 0):
        raise ValueError("启动器版本与发布版本不一致")


def installer(iscc, payload, art, chinese, output, version):
    major, minor, patch = map(int, version.split("."))
    subprocess.run(
        [
            str(iscc),
            "/Qp",
            "/DVersion=" + version,
            f"/DVersionMS={major * 65536 + minor}",
            f"/DVersionLS={patch * 65536}",
            "/DArt=" + str(art),
            "/DChinese=" + str(chinese),
            "/DPayload=" + str(payload),
            "/DOutput=" + str(output),
            str(HERE / "setup.iss"),
        ],
        check=True,
    )
    return output / f"ArkDot-{version}-windows-x64-setup.exe"
