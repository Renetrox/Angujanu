#!/usr/bin/env python3
"""GnoMenu legacy Tab caption compatibility for GTK3.

MenuTab in GnoMenu uses the literal Pango markup, a label width of
image_width - 2 * TextX - 2, and left/centre/right alignment. The selected
state uses the declared foreground; InvertTextColorOnSel inverts it in
the normal state. Only Tab captions use these rules.
"""
import html
import re

import gi

gi.require_version("Pango", "1.0")
from gi.repository import GLib, Pango

_SPAN = re.compile(r"<span\b[^<>]*>", re.IGNORECASE)
_FOREGROUND = re.compile(r"(?P<attr>\b(?:foreground|fgcolor|color)\s*=\s*)(?P<q>['\"])(?P<value>[^'\"]*)(?P=q)", re.IGNORECASE)


def tab_text_geometry(image_width, text_x, alignment):
    """Return the original bounded label width and horizontal alignment."""
    return max(1, int(image_width) - 2 * int(text_x) - 2), {0: 0.0, 1: 0.5}.get(int(alignment), 1.0)


def _plain_markup(markup):
    """Validate with Pango before Gtk.Label.set_markup (which can just warn)."""
    try:
        ok, _, plain, _ = Pango.parse_markup(markup, -1, chr(0))
        return plain if ok else None
    except (GLib.Error, ValueError, TypeError):
        return None


def _invert_color(value):
    color = Pango.Color()
    if not color.parse(value):
        return value
    # Pango components are 16-bit, while the original GnoMenu inverse is RGB8.
    return "#{:02x}{:02x}{:02x}".format(
        255 - (color.red >> 8), 255 - (color.green >> 8), 255 - (color.blue >> 8)
    )


def icon_only_markup(markup, has_visual):
    """Legacy controls with visual assets and no printable caption use tooltips."""
    if not has_visual:
        return False
    # Handle both empty markup and historical tag-only placeholders such as
    # <><>, <s><>, and < ><>, without treating [TEXT] as empty.
    text = re.sub(r"<[^>]*>", "", str(markup or ""))
    return not html.unescape(text).strip()


def tab_caption_style(markup, name, invert=False, fallback_color="#202020", has_visual=False):
    """Return caption, normal and selected Pango markup, always valid.

    Tag-only decorative markup denotes an icon-only tab when a visual asset
    exists. Keep the readable plain-name fallback for controls without a
    visual and malformed markup with printable text.
    """
    if icon_only_markup(markup, has_visual):
        return "", "", ""
    name = str(name or "")
    markup = str(markup or "").replace("[TEXT]", html.escape(name))
    caption = _plain_markup(markup) if markup else None
    if not caption or not caption.strip():
        caption = name
        markup = html.escape(name)

    has_foreground = any(_FOREGROUND.search(span.group()) for span in _SPAN.finditer(markup))
    if not has_foreground:
        markup = "<span foreground='{}'>{}</span>".format(html.escape(fallback_color, quote=True), markup)

    normal = markup
    if invert and has_foreground:
        def invert_span(span):
            def replace(match):
                q = match.group("q")
                return match.group("attr") + q + _invert_color(match.group("value")) + q
            return _FOREGROUND.sub(replace, span.group())
        normal = _SPAN.sub(invert_span, markup)

    # A supplied fallback color must not make a previously valid label invalid.
    if _plain_markup(markup) is None or _plain_markup(normal) is None:
        markup = normal = html.escape(caption)
    return caption, normal, markup
