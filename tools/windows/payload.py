"""Assemble an offline Windows runtime from verified archives. Never copy a virtual environment."""

import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CACHE = ROOT / ".arkdot" / "release" / "cache"
CONFIG = json.loads((HERE / "windows.lock.json").read_text("utf-8"))
VERSION = CONFIG["version"]
TAG = "desktop-v" + VERSION
REPO = "https://github.com/HuangJiar/ArkAxis"


def digest(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify(file, expected):
    if not file.is_file() or digest(file) != expected:
        raise ValueError(f"文件缺失或 SHA-256 不符 · {file.name}")
    return file


def acquire(asset):
    """Cache only exact, preselected artifacts. Resume interrupted large downloads."""
    name = asset["file"]
    target = CACHE / name
    if target.parent.resolve() != CACHE.resolve() or not asset["url"].startswith("https://"):
        raise ValueError(name)
    if target.exists():
        return verify(target, asset["sha256"])
    partial = target.with_suffix(target.suffix + ".download")
    for attempt in range(4):
        start = partial.stat().st_size if partial.exists() else 0
        request = urllib.request.Request(asset["url"], headers={"User-Agent": "ArkDot desktop build"})
        if start:
            request.add_header("Range", f"bytes={start}-")
        try:
            with urllib.request.urlopen(request, timeout=90) as source:
                part = source.status == 206
                if part and not source.getheader("Content-Range", "").startswith(f"bytes {start}-"):
                    raise ValueError("下载起点不匹配")
                with partial.open("ab" if part else "wb") as dest:
                    shutil.copyfileobj(source, dest, 1024 * 512)
            if digest(partial) == asset["sha256"]:
                partial.replace(target)
                return target
            if attempt == 3:
                raise ValueError(f"下载校验失败 · {name}")
        except OSError:
            if attempt == 3:
                raise
        time.sleep(2**attempt)
    raise RuntimeError(name)


def dependencies():
    CACHE.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(acquire, [*CONFIG["archives"], *CONFIG["wheels"]]))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8", newline="\n")


def copy(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)


def extract(archive, member, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(member) as source, dest.open("xb") as out:
        shutil.copyfileobj(source, out, length=512 * 1024)


def safe_member(name):
    path = PurePosixPath(name)
    return (
        bool(path.parts) and ".." not in path.parts and not path.is_absolute() and not re.search(r"[:\\]", name)
    )


def wheel_file(name):
    """Retain library code, Qt's desktop plugins and notices. Omit SDKs, video plugins and demos."""
    if not safe_member(name):
        raise ValueError(name)
    file = PurePosixPath(name)
    top = file.parts[0]
    if ".dist-info" in top or re.search("license|copyright|copying|notice", name, re.I):
        return file.name not in ("RECORD", "direct_url.json")
    if set(file.parts) & {"__pycache__", "tests", "test", "examples", "demos", "include"}:
        return False
    if top.endswith(".data") or file.suffix.lower() in {".exe", ".lib", ".chm", ".pyi", ".pdb", ".pyc"}:
        return False
    if top == "PySide6":
        if len(file.parts) == 2:
            return (
                file.suffix == ".py"
                or file.name == "pyside6.abi3.dll"
                or re.fullmatch(r"Qt(Core|Gui|Widgets|Network|Svg)\.pyd", file.name)
                or re.fullmatch(r"Qt6(Core|Gui|Widgets|Network|Svg|OpenGL)\.dll", file.name)
            )
        return (
            name.startswith("PySide6/support/")
            or name.startswith("PySide6/plugins/styles/")
            or name.startswith("PySide6/plugins/iconengines/")
            or name
            in (
                "PySide6/plugins/platforms/qwindows.dll",
                "PySide6/plugins/platforms/qoffscreen.dll",
                "PySide6/plugins/imageformats/qico.dll",
                "PySide6/plugins/imageformats/qjpeg.dll",
                "PySide6/plugins/imageformats/qsvg.dll",
                "PySide6/plugins/imageformats/qwebp.dll",
                "PySide6/translations/qtbase_zh_CN.qm",
            )
        )
    if top == "shiboken6":
        return file.suffix in (".py", ".pyd") or file.name == "shiboken6.abi3.dll"
    if top == "cv2":
        return file.suffix in (".py", ".pyd")
    if top == "onnxruntime":
        return file.name == "__init__.py" or name.startswith(("onnxruntime/capi/", "onnxruntime/validation/"))
    if top == "win32comext":
        return name.startswith("win32comext/shell/")
    if top == "win32" and file.suffix == ".pyd":
        return file.stem in {
            "_win32sysloader",
            "win32api",
            "win32event",
            "win32gui",
            "win32process",
            "win32security",
            "win32file",
            "win32trace",
        }
    return top not in {"adodbapi", "isapi", "pythonwin", "pywin32.pth"}


def runtime(target):
    """Use CPython's isolated search path, including the Win32 extensions needed by the game client."""
    target.mkdir(parents=True)
    with zipfile.ZipFile(CACHE / CONFIG["python"]) as z:
        for i in z.infolist():
            if not i.is_dir() and safe_member(i.filename) and i.filename != "python314._pth":
                extract(z, i, target / i.filename)
    base = Path(sys.base_prefix)
    for file, sha in CONFIG["tk"].items():
        dest = file.removeprefix("DLLs/")
        copy(verify(base / file, sha), target / dest)
    site = target / "Lib/site-packages"
    for wheel in CONFIG["wheels"]:
        with zipfile.ZipFile(CACHE / wheel["file"]) as z:
            for i in z.infolist():
                if i.is_dir():
                    continue
                name = i.filename
                if re.fullmatch(r"PySide6/(msvcp140[^/]*|concrt140|vcomp140)\.dll", name):
                    extract(z, i, target / PurePosixPath(name).name)
                elif wheel_file(name):
                    extract(z, i, site / name)
    # pywin32 normally arranges this through a .pth file. No site hook or global site-packages are needed.
    for name in ("pythoncom314.dll", "pywintypes314.dll"):
        copy(site / "pywin32_system32" / name, target / name)
    write(
        target / "python314._pth",
        "\n".join(
            (
                "python314.zip",
                ".",
                "Lib",
                "Lib/site-packages",
                "Lib/site-packages/win32",
                "Lib/site-packages/win32/lib",
                "Lib/site-packages/pywin32_system32",
                "",
            )
        ),
    )


def template_names():
    return (
        "template/avatar",
        "template/Battle/StartButton",
        "template/Battle/BattleFlag",
        "template/Battle/OperRole",
    )


def local_templates(folder):
    files = {}
    for key in ("PaddleOCR/rec/inference.onnx", "PaddleOCR/rec/keys.txt", "PaddleOCR/rec/version.txt"):
        files[key] = (folder / key).read_bytes()
    for name in template_names():
        for path in (folder / name).glob("*.png"):
            files[path.relative_to(folder).as_posix()] = path.read_bytes()
    return files


def archive_templates(path):
    with zipfile.ZipFile(path) as z:
        folder = "MaaAssistantArknights-" + CONFIG["maa"]["commit"] + "/resource/"
        keep = {folder + "PaddleOCR/rec/" + f for f in ("inference.onnx", "keys.txt", "version.txt")}
        prefixes = tuple(folder + name + "/" for name in template_names())
        return {
            n[len(folder) :]: z.read(n)
            for n in z.namelist()
            if n in keep or (n.startswith(prefixes) and n.endswith(".png") and safe_member(n))
        }


def verified_templates(files):
    if len(files) != CONFIG["maa"]["count"]:
        return False
    manifest = hashlib.sha256()
    for name in sorted(files):
        if not safe_member(name):
            return False
        if name.endswith(".txt"):
            files[name] = files[name].replace(b"\r\n", b"\n")
        sha = hashlib.sha256(files[name]).hexdigest()
        manifest.update(f"{sha}  {name}\n".encode())
    return manifest.hexdigest() == CONFIG["maa"]["manifest"]


def templates():
    # Only accept the exact 515 public files checked against the official Git tree.
    from arkdot.appdata import maa_path, maa_root

    try:
        existing = local_templates(maa_root(maa_path()) / "resource")
        if verified_templates(existing):
            return existing
    except OSError:
        pass
    commit = CONFIG["maa"]["commit"]
    cached = CACHE / f"MAA-{commit[:8]}.zip"
    if not cached.exists():
        url = "https://codeload.github.com/MaaAssistantArknights/MaaAssistantArknights/zip/" + commit
        partial = cached.with_suffix(".download")
        with urllib.request.urlopen(url, timeout=120) as source, partial.open("wb") as target:
            shutil.copyfileobj(source, target, length=512 * 1024)
        files = archive_templates(partial)
        if not verified_templates(files):
            raise ValueError("官方 MAA 归档中的模板或模型与锁定清单不一致")
        partial.replace(cached)
        return files
    files = archive_templates(cached)
    if not verified_templates(files):
        raise ValueError("缓存的 MAA 归档与锁定清单不一致")
    return files


def maa_data(dest):
    # The CN recruitment pool, roster and map snapshot are distributed separately from OCR and templates.
    folder = dest / "resource"
    for name, contents in templates().items():
        file = folder / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(contents)
    maps = 0
    with zipfile.ZipFile(CACHE / CONFIG["resources"]) as z:
        prefix = z.namelist()[0].split("/", 1)[0] + "/resource/"
        for member in z.infolist():
            if not member.filename.startswith(prefix) or member.is_dir():
                continue
            name = member.filename[len(prefix) :]
            if not safe_member(name):
                raise ValueError(name)
            if name.startswith("Arknights-Tile-Pos/") and name.endswith(".json"):
                maps += 1
            elif name not in ("recruitment.json", "battle_data.json", "version.json"):
                continue
            extract(z, member, folder / name)
    for name in ("recruitment.json", "battle_data.json", "Arknights-Tile-Pos/overview.json"):
        if not (folder / name).is_file() or maps != 4394:
            raise ValueError(f"国服招募池、战斗数据或关卡数据不完整 · {name}")


def engine(dest):
    from arkdot.engine.install import LOCK, RUNTIME, install, verify as verify_engine

    if not RUNTIME.is_dir():
        install()
    verify_engine()
    for relative, sha in LOCK["files"].items():
        if not safe_member(relative):
            raise ValueError(relative)
        copy(verify(RUNTIME / relative, sha), dest / RUNTIME.name / relative)


def application(dest):
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode("utf-8").split("\0")
    for name in tracked:
        if name in {
            "main.py",
            "data/README.md",
            "data/prts_operators.json",
            "arkdot/engine/axis.lock.json",
        } or (name.startswith("arkdot/") and name.endswith(".py")):
            copy(ROOT / name, dest / name)
    engine(dest / "engine")
    maa_data(dest / "resources/MAA")


def mark_edition(app, edition):
    if edition not in ("portable", "installed"):
        raise ValueError(edition)
    marker = dict(product="ArkDot", version=VERSION, edition=edition)
    write(app / "distribution.json", json.dumps(marker, indent=2) + "\n")
