import hashlib
import subprocess
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from PySide6.QtWidgets import QApplication

from andrewsha_light.core import updates
from andrewsha_light.core.automation import Settings
from andrewsha_light.core.library import Library
from andrewsha_light.core.profiles import Scene
from andrewsha_light.ui.app import Editor
from andrewsha_light.ui.tray import RulesPage, SettingsDialog


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.multiple(updates, BUILD=8, REPOSITORY="example/light"))

    def test_check_uses_numeric_build_and_rejects_unexpected_tags(self):
        with patch.object(updates, "_read", side_effect=[b'{"tag_name":"build-10"}', b'{"tag_name":"../next"}']):
            self.assertEqual(updates.latest(), 10)
            with self.assertRaises(ValueError):
                updates.latest()
        with self.assertRaises(ValueError):
            updates.prepare(8, self.root)

    def download(self, extra=None, mac=False, tag="build-10", corrupt=False):
        prefix = "andrewsha-light-mac/" if mac else "andrewsha-light/"
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            for name in (updates.MAC_FILES if mac else updates.WINDOWS_FILES):
                archive.writestr(prefix + name, b"test")
            if extra:
                archive.writestr(prefix + extra, b"unexpected")
        content = data.getvalue()
        platform = "macos" if mac else "windows-x64"
        sums = f"# {tag}\n{hashlib.sha256(content).hexdigest()}  andrewsha-light-build-10-{platform}.zip\n"
        with (patch.object(updates, "MAC", mac),
              patch.object(updates, "_read", side_effect=[sums.encode(), content + b"!" if corrupt else content])):
            return updates.prepare(10, self.root)

    def test_download_checks_integrity_and_limits_extraction(self):
        for kwargs in ({"tag": "build-11"}, {"corrupt": True}, {"extra": "user/automation.json"},
                       {"extra": "_internal/../../outside"}, {"extra": "_internal/CON.txt"},
                       {"extra": "_internal/PYTHON311.dll"}, {"mac": True, "extra": "my-profiles.json"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.download(**kwargs)
        self.assertEqual(list(self.root.iterdir()), [])
        for mac in (False, True):
            with self.download(mac=mac) as directory:
                self.assertTrue((Path(directory) / "new" / ("uv.lock" if mac else updates.EDITOR)).is_file())

    def test_handoff_failure_preserves_editor(self):
        editor = self.root / updates.EDITOR
        editor.write_bytes(b"old")
        work = self.download()
        with (patch.object(updates, "installation", return_value=self.root),
              patch.object(updates, "_start_helper", side_effect=OSError), self.assertRaises(OSError)):
            updates.launch(work, self.root, 10)
        self.assertEqual(list(self.root.iterdir()), [editor])
        self.assertEqual(editor.read_bytes(), b"old")

    def test_check_is_manual_and_install_preserves_unsaved_changes(self):
        self.app = QApplication.instance() or QApplication([])
        scenes = {"base": Scene.solid("#123456")}
        editor = Editor(self.root / "profiles", scenes)
        self.addCleanup(editor.deleteLater)
        library = Library(scenes, Settings("base"), editor.recent)
        with (patch.object(updates, "installation", return_value=self.root),
              patch.object(updates, "latest", return_value=10) as check):
            dialog = SettingsDialog(editor, library, RulesPage(editor, library.settings, []), None)
            self.addCleanup(dialog.deleteLater)
            controls = dialog.updates
            check.assert_not_called()
            controls.action.click()
            controls.pending.result(timeout=3)
            controls.poll()
            self.assertEqual(controls.build, 10)
            self.assertTrue(controls.clean())
            dialog.fields["live"].toggle()
            self.assertFalse(controls.clean())
            dialog.fields["live"].toggle()
            editor.dirty = True
            self.assertFalse(controls.clean())
            dialog.reject()

    def test_windows_transactions_with_mock_service_manager(self):
        subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        "tests/update.ps1", str(self.root)], check=True, timeout=40)
