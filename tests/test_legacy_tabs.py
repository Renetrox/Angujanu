"""Headless regression tests for GnoMenu Tab markup and label geometry."""
import unittest
from pathlib import Path

try:
    from legacy_tab_style import icon_only_markup, tab_caption_style, tab_text_geometry
    from gi.repository import Pango
    import gi
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import PangoCairo
except ImportError:
    Pango = None


@unittest.skipIf(Pango is None, "PyGObject / Pango is required")
class LegacyTabsTests(unittest.TestCase):
    def test_literal_caption_keeps_font_and_selection_colors(self):
        caption, normal, selected = tab_caption_style(
            "<span foreground='#000000' font_desc='sans 6'>Recently Used</span>",
            "Recently Used", True, "#f2f2f2")
        self.assertEqual(caption, "Recently Used")
        self.assertIn("font_desc='sans 6'", normal)
        self.assertIn("foreground='#ffffff'", normal)
        self.assertIn("foreground='#000000'", selected)

    def test_alignment_and_symmetric_text_insets(self):
        self.assertEqual(tab_text_geometry(68, 4, 0), (58, 0))
        self.assertEqual(tab_text_geometry(68, 4, 1), (58, 0.5))
        self.assertEqual(tab_text_geometry(68, 4, 2), (58, 1))
        self.assertEqual(tab_text_geometry(10, 9, 1), (1, 0.5))

    def test_placeholder_escape_and_invalid_markup(self):
        caption, normal, selected = tab_caption_style("<b>[TEXT]</b>", "A & B")
        self.assertEqual(caption, "A & B")
        self.assertIn("A &amp; B", normal)
        self.assertIn("<b>", selected)
        caption, normal, selected = tab_caption_style("<s><>", "Gray & tab", True)
        self.assertEqual(caption, "Gray & tab")
        self.assertIn("Gray &amp; tab", normal)
        self.assertEqual(normal, selected)

    def test_noninverted_theme_preserves_declared_colors(self):
        _, normal, selected = tab_caption_style(
            "<span foreground='white' font_desc='Sans 8'>Favorites</span>",
            "Favorites")
        self.assertEqual(normal, selected)
        self.assertIn("foreground='white'", normal)

    def test_known_legacy_theme_tabs_have_valid_pango_markup(self):
        from legacy_loader import load_menu_theme
        themes = Path(__file__).resolve().parents[1] / "themes/Menu"
        for name in ("Dock", "Gray", "Kde", "Lancelot", "Menu", "Slab", "iTheme"):
            theme = load_menu_theme(str(themes / name))
            self.assertTrue(theme.tabs)
            for tab in theme.tabs:
                with self.subTest(theme=name, tab=tab.name):
                    caption, normal, selected = tab_caption_style(
                        tab.markup, tab.name, bool(tab.invert_text_color_on_sel),
                        has_visual=bool(tab.tab_icon or tab.image or tab.image_sel))
                    for markup in (normal, selected):
                        ok, _, plain, _ = Pango.parse_markup(markup, -1, chr(0))
                        self.assertTrue(ok)
                        self.assertEqual(plain, caption)

    def test_icon_only_markup_preserves_intentional_captions(self):
        for markup in ("", "<><>", "<s><>", "< >< >", "<span>  </span>"):
            self.assertTrue(icon_only_markup(markup, True))
        self.assertFalse(icon_only_markup("", False))
        self.assertFalse(icon_only_markup("<b>[TEXT]</b>", True))
        self.assertFalse(icon_only_markup("<b>Applications</b>", True))

    def test_gray_visual_controls_are_icon_only(self):
        from types import SimpleNamespace
        from legacy_loader import load_menu_theme
        from xfcemenu import XFCEMenuWindow
        theme = load_menu_theme(str(Path(__file__).resolve().parents[1] / "themes/Menu/Gray"))
        self.assertEqual(len(theme.tabs), 7)
        self.assertEqual(len(theme.buttons), 6)
        for tab in theme.tabs:
            self.assertEqual(tab_caption_style(tab.markup, tab.name, True, has_visual=True),
                             ("", "", ""))
        window = SimpleNamespace(theme=theme)
        for button in theme.buttons:
            self.assertEqual(XFCEMenuWindow.extract_label_text(window, button), "")
            self.assertTrue(button.name)

    def test_kde_theme_captions_fit_at_96_dpi(self):
        # Test the original XML geometry and markup, not edited theme assets.
        from legacy_loader import load_menu_theme
        theme = load_menu_theme(str(Path(__file__).resolve().parents[1] / "themes/Menu/Kde"))
        self.assertEqual(len(theme.tabs), 5)
        ctx = PangoCairo.FontMap.get_default().create_context()
        PangoCairo.context_set_resolution(ctx, 96)
        layout = Pango.Layout.new(ctx)
        for tab in theme.tabs:
            with self.subTest(tab=tab.name):
                caption, normal, selected = tab_caption_style(
                    tab.markup, tab.name, bool(tab.invert_text_color_on_sel))
                for markup in (normal, selected):
                    layout.set_markup(markup, -1)
                    self.assertEqual(layout.get_text(), caption)
                    width, _ = layout.get_pixel_size()
                    self.assertLessEqual(width, tab_text_geometry(68, tab.text_x, tab.text_alignment)[0])


if __name__ == "__main__":
    unittest.main()
