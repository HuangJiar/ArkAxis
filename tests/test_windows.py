"""Offline tests for both Windows release formats. No elevation, installs or game input."""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main
from arkdot import appdata
from arkdot.distribution import ROOT, discover
from tools.windows.native import check_link, shell_link
from tools.windows.payload import CONFIG, VERSION, mark_edition, safe_member, wheel_file


class WindowsDistribution(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()
        self.app = self.folder / "ArkDot" / "app"
        self.app.mkdir(parents=True)
        self.local = self.folder / "Local"

    def test_choices_and_upgrade_preserve_user_data(self):
        self.assertEqual(discover(self.app).data, self.app / ".arkdot")
        mark_edition(self.app, "installed")
        first = discover(self.app, self.local)
        self.assertEqual(first.data, self.local / "ArkDot")
        self.assertEqual(first.version, VERSION)
        self.assertTrue(first.maa.is_relative_to(self.app))
        self.assertTrue(first.engine.is_relative_to(self.app))
        self.assertFalse(first.data.is_relative_to(self.app))
        other = self.folder / "Other" / "app"
        mark_edition(other, "installed")
        self.assertEqual(discover(other, self.local).data, first.data)

    def test_portable_settings_relocate_and_preserve_external_files(self):
        mark_edition(self.app, "portable")
        dist = discover(self.app, self.local)
        self.assertEqual(dist.data, self.folder / "UserData")
        prefs = dist.data / "settings.json"
        external = str(self.local / "custom")
        with patch.multiple(appdata, DIST=dist, DATA=dist.data, PREFS=prefs, DEFAULT_MAA=dist.maa):
            appdata.remember(
                maa=str(dist.maa),
                last=str(dist.data / "plans" / "测试.json"),
                open_dir=str(dist.data / "plans"),
                save_dir=external,
            )
            raw = json.loads(prefs.read_text("utf-8"))
            self.assertEqual(raw["last"], "@UserData/plans/测试.json")
            self.assertNotIn("maa", raw)
            self.assertEqual(raw["save_dir"], external)
            after = self.folder / "新 位置" / "UserData"
            with patch.object(appdata, "DATA", after):
                options = appdata.preferences()
                self.assertEqual(options["last"], str(after / "plans/测试.json"))
                self.assertEqual(options["open_dir"], str(after / "plans"))
                self.assertEqual(options["save_dir"], external)

    def test_invalid_distribution_cannot_select_an_arbitrary_directory(self):
        (self.app / "distribution.json").write_text('{"product":"ArkDot","edition":"../other"}', "utf8")
        with self.assertRaises(ValueError):
            discover(self.app, self.local)

    def test_closed_or_denied_elevation_does_not_start_or_retry(self):
        args = SimpleNamespace(elevated_child=False, maa_dir=Path("sample"), previous=0, handoff=None)
        with (
            patch("arkdot.session.authorized", return_value=False),
            patch("arkdot.session.launch", return_value=False) as launch,
            patch("arkdot.desktop.ball.run") as run,
        ):
            self.assertEqual(main.desktop(args), 1)
            launch.assert_called_once_with(args.maa_dir)
            args.elevated_child = True
            with self.assertRaisesRegex(RuntimeError, "管理员"):
                main.desktop(args)
            launch.assert_called_once()
            run.assert_not_called()

    def test_elevated_launcher_reuses_its_token(self):
        args = SimpleNamespace(elevated_child=True, maa_dir=Path("sample"), previous=0, handoff=None)
        with (
            patch("arkdot.session.authorized", return_value=True),
            patch("arkdot.session.launch") as launch,
            patch("arkdot.desktop.ball.run", return_value=0) as run,
        ):
            self.assertEqual(main.desktop(args), 0)
            run.assert_called_once_with(args.maa_dir, open_studio=False, handoff=None)
            launch.assert_not_called()

    def test_link_resolves_after_extracting_to_a_different_location(self):
        (self.folder / "ArkDot" / "ArkDot.exe").write_bytes(Path(sys.executable).read_bytes())
        shortcut = shell_link(self.folder)
        self.assertNotIn(str(self.folder).encode("utf-16-le"), shortcut.read_bytes())
        moved = self.folder / "解压 位置"
        (moved / "ArkDot").mkdir(parents=True)
        shutil.copyfile(shortcut, moved / shortcut.name)
        shutil.copyfile(self.folder / "ArkDot/ArkDot.exe", moved / "ArkDot/ArkDot.exe")
        check_link(moved)

    def test_dependencies_and_installer_options(self):
        for asset in CONFIG["wheels"] + CONFIG["archives"]:
            self.assertRegex(asset["sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(asset["url"].startswith("https://"))
            self.assertTrue(safe_member(asset["file"]))
        for wrong in ("../local/settings.json", "/windows/x", r"C:\other", r"u\..\other"):
            self.assertFalse(safe_member(wrong))
        self.assertTrue(wheel_file("win32/_win32sysloader.pyd"))
        self.assertFalse(wheel_file("PySide6/designer.exe"))
        self.assertFalse(wheel_file("numpy/tests/data.npy"))
        script = (ROOT / "tools/windows/setup.iss").read_text("utf-8-sig")
        for switch in ("PrivilegesRequired=lowest", "DisableDirPage=no", "Tasks: desktopicon", "{userdesktop}"):
            self.assertIn(switch, script)
        self.assertNotIn("[UninstallDelete]", script)
        manifest = (ROOT / "tools/windows/app.manifest").read_text("utf-8")
        self.assertIn('level="requireAdministrator" uiAccess="false"', manifest)


if __name__ == "__main__":
    unittest.main()
