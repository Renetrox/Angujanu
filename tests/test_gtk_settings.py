"""Headless tests for Angujanú's GTK settings backend."""
import importlib.util
import io
from pathlib import Path
import tarfile
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("settings", Path(__file__).resolve().parents[1] /
                                              "xfcemenu-config-gtk.py")
settings = importlib.util.module_from_spec(spec)
spec.loader.exec_module(settings)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / "config.ini"
        self.original = b"[theme]\nmenu_theme = Gray\n[kesu-button]\nlabel_offset_x = 10\n[custom]\ncommand = test %i\n"
        self.config.write_bytes(self.original)

    def test_apply_only_selected_and_undo(self):
        receipt = settings.apply_values(self.config, self.original, {("theme", "menu_theme"): "Vista"})
        data = settings.parse_config(self.config.read_bytes())
        self.assertEqual(data.get("theme", "menu_theme"), "Vista")
        self.assertEqual(data.get("kesu-button", "label_offset_x"), "10")
        self.assertEqual(data.get("custom", "command"), "test %i")
        self.assertEqual(self.config.with_name("config.ini.gui-backup").read_bytes(), self.original)
        settings.undo_apply(self.config, receipt)
        self.assertEqual(self.config.read_bytes(), self.original)

    def test_no_changes_and_concurrent_edit(self):
        self.assertIsNone(settings.apply_values(self.config, self.original, {}))
        self.assertEqual(self.config.read_bytes(), self.original)
        self.config.write_bytes(b"[theme]\nmenu_theme = Other\n")
        with self.assertRaises(RuntimeError):
            settings.apply_values(self.config, self.original, {("theme", "menu_theme"): "Vista"})

    def test_undo_respects_external_changes(self):
        receipt = settings.apply_values(self.config, self.original, {("theme", "menu_theme"): "Vista"})
        self.config.write_bytes(self.original)
        with self.assertRaises(RuntimeError):
            settings.undo_apply(self.config, receipt)

    def archive(self, name="Demo", kind="Menu", extra=None):
        path = self.root / "package.tar.gz"
        xml = ('<content type="%s"><ContentData Name="%s" Author="Example"/></content>' %
               (kind, name)).encode()
        with tarfile.open(path, "w:gz") as tar:
            for filename, data in [("demo/themedata.xml", xml), ("demo/themepreview.png", b"example")]:
                item = tarfile.TarInfo(filename)
                item.size = len(data)
                tar.addfile(item, io.BytesIO(data))
            if extra is not None:
                tar.addfile(extra, io.BytesIO(b"x" * extra.size))
        return path

    def test_install_preview_and_recoverable_removal(self):
        themes = self.root / "themes"
        archive = self.archive()
        name = settings.install_archive(archive, themes, "menu")
        self.assertEqual(name, "Demo")
        path = themes / "Menu/Demo"
        self.assertEqual(settings.preview_file(path, "menu").name, "themepreview.png")
        with self.assertRaises(FileExistsError):
            settings.install_archive(archive, themes, "menu")
        with self.assertRaises(ValueError):
            settings.remove_package(themes, "menu", name, {name})
        moved = settings.remove_package(themes, "menu", name, set())
        self.assertFalse(path.exists())
        self.assertTrue((moved / "themedata.xml").is_file())

    def test_reject_wrong_type_and_traversal(self):
        themes = self.root / "themes"
        with self.assertRaises(ValueError):
            settings.install_archive(self.archive(kind="Button"), themes, "menu")
        entry = tarfile.TarInfo("../outside")
        entry.size = 1
        with self.assertRaises(ValueError):
            settings.install_archive(self.archive(extra=entry), themes, "menu")
        self.assertFalse((self.root / "outside").exists())

    def test_button_reload_only_for_button_theme_changes(self):
        unchanged = b"[theme]\nbutton_theme = Win2-7\nmenu_theme = Gray\n"
        menu_only = b"[theme]\nbutton_theme = Win2-7\nmenu_theme = Vista\n"
        button = b"[theme]\nbutton_theme = GnoMenu\nmenu_theme = Vista\n"
        self.assertFalse(settings.button_theme_changed((unchanged, menu_only)))
        self.assertFalse(settings.button_theme_changed((None, unchanged)))
        self.assertTrue(settings.button_theme_changed((unchanged, button)))
        self.assertTrue(settings.button_theme_changed((button, unchanged)))

    def test_reject_links(self):
        entry = tarfile.TarInfo("demo/link")
        entry.type = tarfile.SYMTYPE
        entry.linkname = "/etc/passwd"
        with self.assertRaises(ValueError):
            settings.install_archive(self.archive(extra=entry), self.root / "themes", "menu")


if __name__ == "__main__":
    unittest.main()
