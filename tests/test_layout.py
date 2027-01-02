"""Verify packaged paths and isolated Windows startup without launching the game."""

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(ROOT))

from arkdot import appdata
from arkdot.engine import install, live
from arkdot.operators import catalog
from tools import prts_sync


class ProjectLayout(unittest.TestCase):
    def test_data_and_runtime_stay_at_project_root(self):
        self.assertEqual(appdata.ROOT, ROOT)
        self.assertEqual(appdata.DATA, ROOT / ".arkdot")
        self.assertEqual(appdata.PLANS, ROOT / ".arkdot" / "plans")
        self.assertEqual(live.RUNS, ROOT / ".arkdot" / "runs")
        self.assertEqual(catalog.FILE, ROOT / "data" / "prts_operators.json")
        self.assertEqual(prts_sync.OUTPUT, catalog.FILE)
        self.assertTrue(catalog.FILE.is_file())
        lock = ROOT / "arkdot" / "engine" / "axis.lock.json"
        self.assertEqual(install.LOCK, json.loads(lock.read_bytes()))
        self.assertEqual(install.RUNTIME, ROOT / ".venv" / ("arkaxis-" + install.COMMIT[:10]))

    def run_script(self, script, *args):
        # The desktop shortcuts and the elevated process may have unrelated working directories.
        return subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", str(ROOT / script), *args],
            cwd=ROOT / "tests",
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )

    def test_isolated_entrypoints(self):
        for script, expected in (
            ("main.py", "--maa-dir"),
            ("tools/prts_sync.py", "--offline-cache"),
            ("arkdot/engine/install.py", "--verify"),
        ):
            with self.subTest(script=script):
                result = self.run_script(script, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, result.stdout)

    def test_unarmed_helper_exits_without_starting_a_battle(self):
        result = self.run_script("arkdot/engine/live.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("请从操作轴编辑器启动", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_launch_uses_the_installed_helper(self):
        job = live.LiveJob.__new__(live.LiveJob)
        job.path = live.RUNS / "test-layout"
        job.trial = job.automatic = None
        with patch("win32com.shell.shell.ShellExecuteEx", return_value={"hProcess": 1}) as launch:
            job.launch()
        options = launch.call_args.kwargs
        self.assertEqual(Path(options["lpDirectory"]), ROOT)
        script = ROOT / "arkdot" / "engine" / "live.py"
        expected = subprocess.list2cmdline(["-I", "-B", "-X", "utf8", str(script), "--live", job.path.name])
        self.assertEqual(options["lpParameters"], expected)

    @unittest.skipUnless((ROOT / ".git").exists() and shutil.which("git"), "需要 Git 工作副本")
    def test_index_lists_every_tracked_file_once(self):
        tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode("utf-8").split("\0")[:-1]
        index = ROOT / "docs" / "文件索引.md"
        rows = re.findall(
            r"^\| \[`([^`]+)`\]\(([^)]+)\) \| ([^|]+) \| [^|]+ \|$", index.read_text("utf-8"), re.M
        )
        self.assertCountEqual([name for name, _, _ in rows], tracked)
        for name, link, purpose in rows:
            with self.subTest(file=name):
                self.assertEqual((index.parent / link).resolve(), ROOT / name)
                self.assertTrue((ROOT / name).is_file())
                self.assertTrue(purpose.strip())


if __name__ == "__main__":
    unittest.main()
