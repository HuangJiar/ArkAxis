"""Install the pinned upstream ArkAxis runtime as a local, unmodified dependency."""

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from arkdot.distribution import DIST

LOCK = json.loads(Path(__file__).with_name("axis.lock.json").read_text(encoding="utf-8"))
COMMIT = LOCK["commit"]
RUNTIME = DIST.engine / ("arkaxis-" + COMMIT[:10])
REPO = "HuangJiar/ArkAxis"


def check_file(path, name):
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != LOCK["files"][name]:
        raise ValueError(f"ArkAxis 文件缺失或版本不符 · {name}。请在设置中重新安装操作轴。")


def verify(directory=RUNTIME):
    for name in LOCK["files"]:
        check_file(directory / name, name)


def download(name, target):
    url = f"https://raw.githubusercontent.com/{REPO}/{COMMIT}/{urllib.parse.quote(name)}"
    target.parent.mkdir(exist_ok=True, parents=True)
    with urllib.request.urlopen(url, timeout=30) as response, target.open("wb") as dest:
        shutil.copyfileobj(response, dest)
    check_file(target, name)


def install(archive=None, progress=None):
    """Only copy the runtime modules, models and data the integration actually uses."""
    if DIST.packaged:
        verify()
        return
    RUNTIME.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=RUNTIME.parent, prefix="arkaxis-install-") as staging:
        tmp = Path(staging)
        names = list(LOCK["files"])
        if not archive:
            try:
                with ThreadPoolExecutor(max_workers=5) as pool:
                    jobs = [pool.submit(download, name, tmp / name) for name in names]
                    for i, job in enumerate(jobs, 1):
                        job.result()
                        if progress:
                            progress(f"正在安装操作轴 · {i}/{len(names)}")
            except (OSError, ValueError) as error:
                if progress:
                    progress("正在从 GitHub 读取完整归档…")
                archive = tmp / "upstream.zip"
                try:
                    with (
                        urllib.request.urlopen(
                            f"https://codeload.github.com/{REPO}/zip/{COMMIT}", timeout=100
                        ) as response,
                        archive.open("wb") as dest,
                    ):
                        shutil.copyfileobj(response, dest)
                except OSError as exc:
                    raise RuntimeError(f"无法下载 ArkAxis。请检查 GitHub 连接。\n{error}\n{exc}") from exc
        if archive:
            with zipfile.ZipFile(archive) as source:
                for name in names:
                    target = tmp / name
                    target.parent.mkdir(exist_ok=True, parents=True)
                    target.write_bytes(source.read(f"ArkAxis-{COMMIT}/{name}"))
        verify(tmp)
        for name in names:
            target = RUNTIME / name
            target.parent.mkdir(exist_ok=True, parents=True)
            (tmp / name).replace(target)
    verify(RUNTIME)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, help="本地 GitHub 源码归档")
    parser.add_argument("--verify", action="store_true")
    opts = parser.parse_args()
    if opts.verify:
        verify()
    else:
        install(opts.archive, print)
    print(f"ArkAxis {COMMIT[:7]} 已就绪。")
