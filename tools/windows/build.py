"""Create a relocatable ZIP and a per-user Inno Setup EXE from the same Windows payload."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.windows.native import check_link, installer, launcher, shell_link, verify_exe
from tools.windows.payload import (
    CACHE,
    CONFIG,
    HERE,
    REPO,
    ROOT,
    TAG,
    VERSION,
    application,
    copy,
    dependencies,
    digest,
    mark_edition,
    runtime,
    safe_member,
    write,
)

WORK = CACHE.parent
ARTIFACTS = ROOT / "dist" / TAG
STEM = f"ArkDot-{VERSION}-windows-x64"
PORTABLE = f"{STEM}-portable.zip"
SETUP = f"{STEM}-setup.exe"


def tutorial(edition):
    start = (
        "请完整解压 ZIP。双击最外层的“方舟助手”快捷方式，也可以直接运行 ArkDot\\ArkDot.exe。\n"
        "请勿在压缩软件里直接运行。移动时请一起移动 ArkDot、UserData 和快捷方式。\n"
        "更新时先退出助手，备份 UserData，然后替换 ArkDot 文件夹和快捷方式。\n"
        "个人数据保存在外层的 UserData 文件夹。"
        if edition == "portable"
        else "从开始菜单或桌面启动方舟助手。更新时退出助手，在原位置运行新版安装程序。\n"
        "个人数据保存在 %LOCALAPPDATA%\\ArkDot。可在 Windows 已安装的应用中卸载，个人数据会保留。"
    )
    return (
        f"方舟助手  {VERSION}  ·  Windows x64\n\n{start}\n\n"
        "每次启动请确认一次 Windows 管理员权限，退出后失效。取消确认会取消启动。\n"
        "左键展开浮窗，中键识别公招，右键可以打开设置或退出。\n"
        "已附国服公招、OCR、地图和操作轴数据。需要更新时，可在设置中选择已有的 MAA 目录。\n"
        "录制及接管只在明日方舟 PC 端游戏窗口处于前台时使用。请先在演习中核对方案。\n"
        "默认手动、逐步。F1 切换逐步和连续，F2 切换接管，F3 取当前时机，F4 退出。\n"
        "如需备份，请保存个人数据及另存到其他位置的方案。运行记录中可能含游戏截图。\n\n"
        f"完整使用说明  {REPO}/tree/{TAG}\n问题反馈  {REPO}/issues\n"
    )


def notices(payload):
    folder = payload / "licenses"
    for item in CONFIG["archives"]:
        if item["file"].endswith((".md", ".txt")):
            copy(CACHE / item["file"], folder / item["file"])
    with zipfile.ZipFile(CACHE / CONFIG["resources"]) as resources:
        top = resources.namelist()[0].split("/", 1)[0]
        for name in ("LICENSE", "README.md"):
            (folder / ("MaaResource-" + name)).write_bytes(resources.read(top + "/" + name))
    entries = [
        f"ArkDot {VERSION}    {REPO}/tree/{TAG}",
        "方舟助手为独立制作的辅助工具。游戏名称、美术和数据归各自权利人所有。",
        "程序使用独立动态库，保留其许可和版权声明。对应的源代码与构建资料可通过下列链接查阅。",
        "",
        "CPython 3.14.6   https://www.python.org/downloads/release/python-3146/",
        "Python 及随附库的许可见 runtime/LICENSE.txt 和 runtime/tcl。",
        "Qt 6.11.3 / PySide6 / Shiboken6   LGPL v3",
        "https://download.qt.io/archive/qt/6.11/6.11.3/submodules/",
        "https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v6.11.3",
        "MaaFramework 6.0.0   https://github.com/MaaXYZ/MaaFramework/tree/v6.0.0",
        "MAA 6.24.0 国服模板和模型、MaaResource 2026-12-18 地图与数据   AGPL v3",
        "见 MAA6-LICENSE.txt、MAA6-README.md 和 MaaResource-LICENSE。",
        "https://github.com/MaaAssistantArknights/MaaResource/tree/34a33699c37b21bf1e698902a1dc8a8df1db0bc7",
        "https://github.com/MaaAssistantArknights/MaaAssistantArknights/tree/v6.24.0",
        "PaddleOCR   https://github.com/PaddlePaddle/PaddleOCR",
        "ArkAxis 上游引擎及原始文件清单见 app/arkdot/engine/axis.lock.json。",
        REPO
        + "/tree/"
        + json.loads((payload / "app/arkdot/engine/axis.lock.json").read_text("utf-8"))["commit"],
        "PRTS 干员资料及各条记录来源见 app/data/README.md 和 app/data/prts_operators.json。",
        "Inno Setup   https://jrsoftware.org/inno-setup",
        "",
        "以下组件的原始许可和声明保存在 runtime/Lib/site-packages 的各组件及 .dist-info 目录中。",
    ]
    for wheel in CONFIG["wheels"]:
        entries.append(
            f"{wheel['package']} {wheel['version']}   https://pypi.org/project/{wheel['package']}/{wheel['version']}/"
        )
    write(folder / "第三方组件.txt", "\n".join(entries) + "\n")
    copy(HERE / "windows.lock.json", folder / "windows.lock.json")


def isolated_environment(home):
    keep = {
        "SystemRoot",
        "WINDIR",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "COMSPEC",
        "PROCESSOR_ARCHITECTURE",
        "SYSTEMDRIVE",
        "PROGRAMDATA",
    }
    env = {key: os.environ[key] for key in keep if key in os.environ}
    system = Path(env["SystemRoot"])
    env.update(
        LOCALAPPDATA=str(home / "Local"),
        APPDATA=str(home / "Roaming"),
        PATH=os.pathsep.join([str(system / "System32"), str(system)]),
        QT_QPA_PLATFORM="offscreen",
        QT_QPA_FONTDIR=str(system / "Fonts"),
        QT_SCALE_FACTOR="1",
    )
    return env


def smoke(payload, edition):
    """Fail if the package writes any user settings into the immutable application directory."""

    def files():
        return {
            f.relative_to(payload): (info.st_size, info.st_mtime_ns)
            for f, info in walk(payload)
            if info is not None
        }

    verify_exe(payload / "ArkDot.exe", VERSION)
    baseline = files()
    with tempfile.TemporaryDirectory(dir=WORK) as profile:
        env = isolated_environment(Path(profile))
        data = payload.parent / "UserData" if edition == "portable" else Path(env["LOCALAPPDATA"]) / "ArkDot"
        cmd = [str(payload / "runtime/python.exe"), "-I", "-B", "-X", "utf8"]
        subprocess.run(
            cmd + [str(payload / "app/main.py"), "--help"],
            cwd=profile,
            env=env,
            check=True,
            stdout=subprocess.PIPE,
            timeout=45,
        )
        subprocess.run(
            cmd + [str(HERE / "smoke.py"), edition, str(data)], cwd=profile, env=env, check=True, timeout=150
        )
        helper = payload / "app/arkdot/engine/live.py"
        job = subprocess.run(
            cmd + [str(helper)], cwd=profile, env=env, capture_output=True, encoding="utf-8", timeout=45
        )
        if job.returncode != 1 or "请从操作轴编辑器启动" not in job.stderr:
            raise RuntimeError(job.stderr or "未授权启动的执行子进程没有正常退出")
    if baseline != files():
        raise RuntimeError("程序目录有运行时写入，请检查设置或缓存位置")


def walk(folder):
    # Reuse the directory enumeration metadata for thousands of small stage files on NTFS.
    with os.scandir(folder) as listing:
        for entry in listing:
            path = Path(entry.path)
            if entry.is_symlink() or entry.is_junction():
                raise ValueError(f"发行目录禁止重定向链接 · {path}")
            if entry.is_dir():
                yield path, None
                yield from walk(path)
            else:
                yield path, entry.stat()


def check_payload(folder):
    markers = (str(ROOT).encode().lower(), str(Path.home()).encode().lower())
    for path, info in walk(folder):
        rel = path.relative_to(folder)
        if set(rel.parts) & {
            ".arkdot",
            ".venv",
            ".git",
            "__pycache__",
            "UserData",
            "runs",
            "settings.json",
            "paths.json",
        } or path.suffix.lower() in (".lnk", ".log", ".pyc", ".pfx", ".pem", ".key", ".reg"):
            raise ValueError(f"不应打包的文件 · {rel}")
        if (
            info
            and not rel.is_relative_to("app/resources")
            and path.suffix.lower() in (".py", ".md", ".ini", ".json", ".txt")
        ):
            text = path.read_bytes().lower()
            for private in markers:
                if (
                    private in text
                    or private.replace(b"\\", b"/") in text
                    or private.replace(b"\\", b"\\\\") in text
                ):
                    raise ValueError(f"文件包含构建机器上的个人路径 · {rel}")


def portable_zip(portable, output):
    package = portable / "ArkDot"
    link = shell_link(portable)
    guide = portable / "使用说明.txt"
    write(guide, tutorial("portable"))
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in (link, guide, *sorted(package.rglob("*"))):
            if path.is_file():
                z.write(path, path.relative_to(portable).as_posix())
    return output


def verify_archive(archive):
    with tempfile.TemporaryDirectory(dir=WORK, prefix="中文 便携检查 ") as tmp:
        extracted = Path(tmp)
        with zipfile.ZipFile(archive) as z:
            paths = z.namelist()
            if len(paths) != len(set(paths)) or any(not safe_member(f) for f in paths):
                raise ValueError("压缩包包含重复或无效路径")
            if {f.split("/")[0] for f in paths} != {"方舟助手.lnk", "使用说明.txt", "ArkDot"}:
                raise ValueError("便携包根目录与预期不符")
            z.extractall(extracted)
        check_link(extracted)
        smoke(extracted / "ArkDot", "portable")


def build(iscc, output):
    if sys.version_info[:3] != (3, 14, 6) or sys.platform != "win32" or sys.maxsize <= 2**32:
        raise RuntimeError("请使用包含 Tcl/Tk 的 Windows x64 Python 3.14.6 构建")
    if not iscc.is_file():
        raise FileNotFoundError(f"请安装 Inno Setup 并通过 --iscc 指定 ISCC.exe · {iscc}")
    if output.exists() and any(output.iterdir()):
        raise FileExistsError(f"输出目录已有文件，请指定新的 --output · {output}")
    dependencies()
    with tempfile.TemporaryDirectory(dir=WORK, prefix="build-") as tmp:
        folder = Path(tmp)
        portable, art, packages = folder / "portable", folder / "art", folder / "out"
        payload = portable / "ArkDot"
        app = payload / "app"
        payload.mkdir(parents=True)
        packages.mkdir()
        launcher(art, payload, VERSION)
        runtime(payload / "runtime")
        application(app)
        notices(payload)
        mark_edition(app, "portable")
        check_payload(payload)
        print("构建并解压检查便携包", flush=True)
        portable_zip(portable, packages / PORTABLE)
        verify_archive(packages / PORTABLE)
        print("编译安装向导", flush=True)
        mark_edition(app, "installed")
        write(payload / "使用说明.txt", tutorial("installed"))
        smoke(payload, "installed")
        setup = installer(iscc, payload, art, CACHE / "ChineseSimplified.isl", packages, VERSION)
        if setup.name != SETUP or not setup.is_file():
            raise RuntimeError("安装包输出路径不正确")
        checksums = "".join(f"{digest(packages / name)}  {name}\n" for name in (PORTABLE, SETUP))
        write(packages / "SHA256SUMS.txt", checksums)
        output.mkdir(parents=True, exist_ok=True)
        for item in (PORTABLE, SETUP, "SHA256SUMS.txt"):
            copy(packages / item, output / item)
            if digest(output / item) != digest(packages / item):
                raise RuntimeError(f"复制校验失败 · {item}")
    print(output, checksums, sep="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="构建方舟助手 Windows x64 发行包")
    parser.add_argument("--output", type=Path, default=ARTIFACTS)
    parser.add_argument("--iscc", type=Path, default=WORK / "tools/Inno/ISCC.exe")
    args = parser.parse_args()
    build(args.iscc.resolve(), args.output.resolve())
