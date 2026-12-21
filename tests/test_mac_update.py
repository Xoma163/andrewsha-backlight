import plistlib
import sys
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from andrewsha_light.core import updates
from andrewsha_light.macos.update import APP, extract_app


class MacUpdateTest(unittest.TestCase):
    def test_editor_acknowledges_only_sibling_update_workspace(self):
        from andrewsha_light.__main__ import confirm_mac_update

        with TemporaryDirectory() as folder:
            root = Path(folder)
            work = root / ".light-update-sample-ready"
            work.mkdir()
            exe = root / APP / "Contents/MacOS/andrewsha-light"
            with patch.object(sys, "executable", str(exe)):
                for name in (folder, ".light-update-ignored/../.light-update-sample-ready", work.name):
                    with patch.object(sys, "argv", [str(exe), "--update-ready", name]):
                        confirm_mac_update()
                    self.assertFalse((root / "started").exists())
                    self.assertEqual((work / "started").exists(), name == work.name)

    def test_only_installed_apps_can_update(self):
        with patch.object(updates, "MAC", True), patch.object(sys, "frozen", True, create=True):
            for folder in ("Applications", "Downloads"):
                app = Path.home() / folder / APP
                with patch.object(sys, "executable", str(app / "Contents/MacOS/andrewsha-light")):
                    self.assertEqual(updates.installation(), app if folder == "Applications" else None)

    def extract(self, extra=None, version="8"):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        stage = Path(temp.name) / "new"
        buf = BytesIO()
        prefix = APP + "/Contents/"
        with ZipFile(buf, "w") as archive:
            archive.writestr(prefix + "Info.plist", plistlib.dumps({
                "CFBundleIdentifier": "local.andrewsha.light", "CFBundleVersion": version,
                "CFBundleExecutable": "andrewsha-light",
            }))
            exe = ZipInfo(prefix + "MacOS/andrewsha-light")
            exe.external_attr = 0o100755 << 16
            archive.writestr(exe, b"binary")
            archive.writestr(prefix + "Resources/update-mac.sh", b"helper")
            if extra:
                name, target = extra
                item = ZipInfo(prefix + name)
                item.external_attr = (0o120777 if target else 0o100644) << 16
                archive.writestr(item, target or b"extra")
        with ZipFile(buf) as archive, patch("subprocess.run") as verify:
            extract_app(archive, stage, 8)
            verify.assert_called_once()
        return stage / APP / "Contents"

    def test_rejects_traversal_and_wrong_build(self):
        for extra in (("../../outside", None), ("../../my-profiles.json", None),
                      ("MacOS/ANDREWSHA-LIGHT", None), ("Frameworks/link", "/tmp")):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.extract(extra)
        with self.assertRaises(ValueError):
            self.extract(version="7")

    @unittest.skipUnless(sys.platform == "darwin", "macOS permissions and symlinks")
    def test_preserves_internal_links_and_executable_bits(self):
        contents = self.extract(("Frameworks/link", "../Resources/update-mac.sh"))
        self.assertEqual((contents / "Frameworks/link").read_bytes(), b"helper")
        self.assertTrue((contents / "MacOS/andrewsha-light").stat().st_mode & 0o111)
        with self.assertRaises(ValueError):
            self.extract(("Frameworks/link", "../../.."))
