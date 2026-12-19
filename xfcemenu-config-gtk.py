#!/usr/bin/env python3
"""Angujanú GTK3 settings, using the existing XFCEMenu configuration."""
import configparser
import io
import os
from pathlib import Path
import subprocess
import sys
import shutil
import tarfile
import uuid
import tempfile
import xml.etree.ElementTree as ET

BASE = Path(__file__).resolve().parent
CONFIG = Path.home() / ".config/xfcemenu/config.ini"
PREVIEW_STEMS = ("themepreview", "theme-preview", "preview", "screenshot")
KINDS = ("menu", "button", "icon", "sound")
KIND_DIR = dict(zip(KINDS, ("Menu", "Button", "Icon", "Sound")))


def parse_config(data):
    config = configparser.ConfigParser(interpolation=None)
    if data is not None:
        config.read_string(data.decode("utf-8"))
    return config


def read_bytes(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def atomic_write(path, data):
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def apply_values(path, before, selected):
    """Only write changed settings, refusing to overwrite concurrent edits."""
    if not selected:
        return None
    old = read_bytes(path)
    if old != before:
        raise RuntimeError("config.ini changed externally. Reload before applying.")
    config = parse_config(old)
    for (section, key), value in selected.items():
        if not config.has_section(section):
            config.add_section(section)
        config.set(section, key, value)
    result = io.StringIO()
    config.write(result)
    new = result.getvalue().encode("utf-8")
    if old is not None:
        atomic_write(path.with_name(path.name + ".gui-backup"), old)
    atomic_write(path, new)
    return (old, new)


def button_theme_changed(receipt):
    """Kesú reads its button theme once when the XFCE panel loads the plugin."""
    old, new = receipt
    def get(data):
        return parse_config(data).get("theme", "button_theme", fallback="Win2-7")
    return get(old) != get(new)


def undo_apply(path, receipt):
    old, new = receipt
    if read_bytes(path) != new:
        raise RuntimeError("config.ini changed externally. Undo was cancelled.")
    if old is None:
        path.unlink()
    else:
        atomic_write(path, old)


def preview_file(path, kind):
    """Find an explicit preview; for button/icon packages use an image asset."""
    files = sorted((p for p in path.iterdir() if p.is_file()), key=lambda p: p.name.lower())
    images = [p for p in files if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")]
    for stem in PREVIEW_STEMS:
        for image in images:
            if image.stem.lower() == stem:
                return image
    if kind == "button":
        # Prefer the normal button image rather than hover/pressed states.
        try:
            xml = ET.parse(path / "themedata.xml").getroot()
            for node in xml.iter():
                for key in ("Image", "ImageBack", "Normal", "image"):
                    value = node.get(key, "")
                    if value and Path(value).name == value and path / value in images:
                        return path / value
        except (ET.ParseError, OSError):
            pass
        for image in images:
            if not any(v in image.stem.lower() for v in ("hover", "press", "selected", "active", "top", "mask")):
                return image
    if kind == "icon":
        return next((i for i in images if i.stem.lower() in ("computer", "home", "folder", "start-here")), None)
    return None


def install_archive(archive, themes_dir, kind):
    """Install one trusted legacy theme without overwriting any existing package."""
    target_root = themes_dir / KIND_DIR[kind]
    target_root.mkdir(parents=True, exist_ok=True)
    # Stage on the same filesystem as the final target.
    with tempfile.TemporaryDirectory(prefix=".import-", dir=themes_dir) as directory:
        staging = Path(directory)
        with tarfile.open(archive, "r:*") as tar:
            count = total = 0
            for member in tar:
                count += 1
                total += member.size
                if count > 10000 or total > 128 * 1024 * 1024:
                    raise ValueError("Theme archive exceeds the import limits.")
                name = Path(member.name)
                if name.is_absolute() or ".." in name.parts or not (member.isdir() or member.isfile()):
                    raise ValueError("Unsafe archive entry: " + member.name)
                target = staging / name
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(member) as source, target.open("xb") as destination:
                        shutil.copyfileobj(source, destination)
        candidates = list(staging.rglob("themedata.xml"))
        if len(candidates) != 1:
            raise ValueError("The archive must contain exactly one themedata.xml.")
        xml = ET.parse(candidates[0]).getroot()
        if xml.get("type", "").strip().lower() != kind:
            raise ValueError("The archive has a different theme type.")
        data = xml.find(".//ContentData")
        folder = candidates[0].parent
        name = (data.get("Name", "") if data is not None else "").strip()
        if not name:
            name = folder.name if folder != staging else Path(archive).name.split(".tar")[0]
        if not name or name.startswith(".") or Path(name).name != name or name in (".", ".."):
            raise ValueError("Invalid theme name.")
        target = target_root / name
        if target.exists() or target.is_symlink():
            raise FileExistsError("Theme already exists: " + name)
        (folder / ".angujanu-imported").touch()
        # Reserve the destination so an existing package cannot be replaced.
        target.mkdir()
        try:
            for item in folder.iterdir():
                shutil.move(str(item), target / item.name)
        except Exception:
            shutil.rmtree(target)
            raise
    return name


def remove_package(themes_dir, kind, name, protected):
    """Move a non-active theme into a recoverable directory, never delete it."""
    if name in protected or not name or Path(name).name != name or name.startswith("."):
        raise ValueError("Cannot remove an active or invalid theme.")
    source = themes_dir / KIND_DIR[kind] / name
    if source.is_symlink() or not source.is_dir():
        raise ValueError("Theme directory is unavailable.")
    # Do not silently remove bundled source files from a development checkout.
    if (themes_dir.parent / ".git").exists() and not (source / ".angujanu-imported").is_file():
        raise ValueError("Bundled themes can only be removed from the installed copy.")
    backup = themes_dir / ".removed" / KIND_DIR[kind]
    backup.mkdir(parents=True, exist_ok=True)
    target = backup / (name + "-" + uuid.uuid4().hex[:8])
    source.rename(target)
    return target


def theme_license(path):
    try:
        data = ET.parse(path / "themedata.xml").getroot().find(".//ContentData")
        if data is not None:
            return data.get("License") or data.get("Copyright") or ""
    except (OSError, ET.ParseError):
        pass
    return ""


def main():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GdkPixbuf, Gio, GLib
    from xfcemenu import DEFAULT_CONFIG, list_theme_packages, resolve_theme_choice

    if not Gtk.init_check()[0]:
        raise SystemExit("GTK3 display unavailable / No hay pantalla GTK3.")
    before = read_bytes(CONFIG)
    config = parse_config(before)
    lang = config.get("interface", "config_language", fallback="").lower()
    if lang not in ("en", "es"):
        lang = "en" if os.environ.get("LANG", "").lower().startswith("en") else "es"

    def tr(es, en):
        return en if lang == "en" else es

    defaults = {(section, key): value for section, entries in DEFAULT_CONFIG.items()
                for key, value in entries.items()}
    defaults[("interface", "config_language")] = ""
    widgets = {}
    options = {}
    package_data = {kind: {info["folder"]: info for info in list_theme_packages(kind)}
                    for kind in KINDS}
    baseline = {}
    receipt = None
    loading = True

    window = Gtk.Window(title=tr("Configuración de Angujanú", "Angujanú Settings"))
    window.set_default_size(720, 610)
    window.set_position(Gtk.WindowPosition.CENTER)
    if (BASE / "Settings.png").is_file():
        try:
            window.set_icon_from_file(str(BASE / "Settings.png"))
        except Exception:
            pass
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    outer.set_border_width(12)
    window.add(outer)
    notebook = Gtk.Notebook()
    outer.pack_start(notebook, True, True, 0)

    def tab(es, en):
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(12)
        scroll.add(box)
        notebook.append_page(scroll, Gtk.Label(label=tr(es, en)))
        return box

    def small_button(box, es, en, callback):
        button = Gtk.Button(label=tr(es, en))
        button.connect("clicked", callback)
        box.pack_start(button, False, False, 0)
        return button

    def combo(key, choices):
        widget = Gtk.ComboBoxText()
        widget.set_hexpand(True)
        options[key] = choices
        widgets[key] = widget
        widget.connect("changed", changed)
        return widget

    def set_combo(key, value):
        widget = widgets[key]
        widget.remove_all()
        choices = options[key]
        for name, label in choices:
            widget.append(name, label)
        if value not in dict(choices):
            widget.append(value, (value or tr("Sin definir", "Not set")) + " " + tr("(actual)", "(current)"))
        widget.set_active_id(value)

    def read_selection():
        return {key: ("true" if widget.get_active() else "false")
                if isinstance(widget, Gtk.CheckButton) else widget.get_active_id()
                for key, widget in widgets.items()}

    def changed(*_):
        if loading:
            return
        dirty = read_selection() != baseline
        apply_button.set_sensitive(dirty)
        test_button.set_sensitive(not dirty)
        status.set_text(tr("Hay cambios sin guardar.", "Unsaved changes.") if dirty else "")

    themes = tab("Temas", "Themes")
    theme_grid = Gtk.Grid(column_spacing=8, row_spacing=8)
    theme_grid.set_column_homogeneous(True)
    themes.pack_start(theme_grid, True, True, 0)
    labels = {"menu": tr("Tema del menú", "Menu theme"),
              "button": tr("Botón Kesú", "Kesú button"),
              "icon": tr("Tema de iconos", "Icon theme"),
              "sound": tr("Tema de sonidos", "Sound theme")}

    def theme_card(kind, x, y, width, large=False):
        frame = Gtk.Frame(label=labels[kind])
        theme_grid.attach(frame, x, y, width, 1)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        box.set_border_width(9)
        frame.add(box)
        body = Gtk.Box(spacing=12)
        box.pack_start(body, True, True, 0)
        image = Gtk.Image()
        if kind != "sound":
            image.set_size_request(210 if large else 75, 200 if large else 66)
            body.pack_start(image, False, False, 0)
        description = Gtk.Label(xalign=0, yalign=0.5)
        description.set_line_wrap(True)
        description.set_max_width_chars(36 if large else 25)
        body.pack_start(description, True, True, 0)
        key = ("theme", kind + "_theme")
        choices = [(name, name) for name in package_data[kind]]
        selector = combo(key, choices)
        box.pack_start(selector, False, False, 0)

        def update(*_):
            current = selector.get_active_id()
            info = package_data[kind].get(current)
            image.clear()
            if not info:
                description.set_text(tr("Tema no disponible", "Theme unavailable"))
                return
            path = Path(info["path"])
            parts = [info.get("name") or current]
            if info.get("author"):
                parts.append(tr("Autor: ", "Author: ") + info["author"])
            license_text = theme_license(path)
            if license_text:
                parts.append(license_text)
            if kind != "sound":
                try:
                    preview = preview_file(path, kind)
                    if preview:
                        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(preview), 210 if large else 80,
                                                                       210 if large else 72, True)
                        image.set_from_pixbuf(pixbuf)
                    else:
                        image.set_from_icon_name("image-missing", Gtk.IconSize.DIALOG)
                        parts.append(tr("Sin vista previa", "No preview"))
                except Exception:
                    image.set_from_icon_name("image-missing", Gtk.IconSize.DIALOG)
            description.set_text("\n".join(parts))

        selector.connect("changed", update)

        def refresh_themes(value):
            package_data[kind] = {info["folder"]: info for info in list_theme_packages(kind)}
            options[key] = [(name, name) for name in package_data[kind]]
            set_combo(key, value)
            changed()

        def install_clicked(_):
            chooser = Gtk.FileChooserDialog(title=tr("Instalar un tema", "Install theme"),
                                            transient_for=window, action=Gtk.FileChooserAction.OPEN)
            chooser.add_buttons(tr("Cancelar", "Cancel"), Gtk.ResponseType.CANCEL,
                                tr("Instalar", "Install"), Gtk.ResponseType.OK)
            filters = Gtk.FileFilter()
            filters.set_name(tr("Paquetes TAR", "TAR packages"))
            for pattern in ("*.tar", "*.tar.gz", "*.tgz", "*.tar.bz2", "*.tar.xz"):
                filters.add_pattern(pattern)
            chooser.add_filter(filters)
            response = chooser.run()
            filename = chooser.get_filename()
            chooser.destroy()
            if response != Gtk.ResponseType.OK or not filename:
                return
            warning = Gtk.MessageDialog(transient_for=window, modal=True, message_type=Gtk.MessageType.QUESTION,
                                        buttons=Gtk.ButtonsType.YES_NO,
                                        text=tr("¿Confías en el autor del tema? Los temas legacy pueden incluir comandos.",
                                                "Do you trust this theme's author? Legacy themes may contain commands."))
            confirmed = warning.run() == Gtk.ResponseType.YES
            warning.destroy()
            if not confirmed:
                return
            try:
                name = install_archive(Path(filename), BASE / "themes", kind)
                refresh_themes(name)
                status.set_text(tr("Tema instalado. Aplica para seleccionarlo.", "Theme installed. Apply to select it."))
            except Exception as exc:
                report_error(exc)

        def remove_clicked(_):
            name = selector.get_active_id()
            # Respect settings changed by other tools since this window opened.
            try:
                current = parse_config(read_bytes(CONFIG))
                active_menu = resolve_theme_choice("menu", current.get("theme", "menu_theme",
                                                        fallback=defaults[("theme", "menu_theme")]),
                                                        defaults[("theme", "menu_theme")])
                active = resolve_theme_choice(kind, current.get(*key, fallback=defaults[key]),
                                              defaults[key], active_menu)
                protected = {current.get(*key, fallback=defaults[key]), active, baseline[key], defaults[key]}
                if not name or name in protected:
                    raise ValueError(tr("No se puede retirar el tema activo o predeterminado.",
                                        "Cannot remove an active or default theme."))
                dialog = Gtk.MessageDialog(transient_for=window, modal=True, message_type=Gtk.MessageType.QUESTION,
                                           buttons=Gtk.ButtonsType.YES_NO,
                                           text=tr("¿Retirar este tema? Se conservará una copia recuperable.",
                                                   "Remove this theme? A recoverable copy will be kept."))
                confirmed = dialog.run() == Gtk.ResponseType.YES
                dialog.destroy()
                if confirmed:
                    destination = remove_package(BASE / "themes", kind, name, protected)
                    refresh_themes(baseline[key])
                    status.set_text(tr("Tema retirado: ", "Theme moved to: ") + str(destination))
            except Exception as exc:
                report_error(exc)

        controls = Gtk.Box(spacing=6)
        box.pack_start(controls, False, False, 0)
        small_button(controls, "Instalar…", "Install…", install_clicked)
        small_button(controls, "Desinstalar", "Uninstall", remove_clicked)

    theme_card("menu", 0, 0, 2, True)
    theme_card("button", 0, 1, 1)
    theme_card("icon", 1, 1, 1)
    theme_card("sound", 0, 2, 2)

    preferences = tab("Preferencias", "Preferences")
    grid = Gtk.Grid(column_spacing=15, row_spacing=12)
    preferences.pack_start(grid, False, False, 0)

    def preference_row(row, label, key, choices):
        grid.attach(Gtk.Label(label=label, xalign=0), 0, row, 1, 1)
        grid.attach(combo(key, choices), 1, row, 1, 1)

    preference_row(0, tr("Origen de iconos", "Icon source"), ("icons", "source"),
                   [("auto", tr("Automático", "Automatic")), ("theme", tr("Del tema", "Theme")),
                    ("system", tr("Del sistema", "System"))])
    preference_row(1, tr("Tamaño de iconos (px)", "Icon size (px)"), ("interface", "icon_size"),
                   [(str(i), str(i)) for i in (16, 20, 24, 28, 32, 36, 40, 48, 64)])
    preference_row(2, tr("Idioma del configurador", "Settings language"), ("interface", "config_language"),
                   [("", tr("Automático", "Automatic")), ("es", "Español"), ("en", "English")])
    for key, es, en in [
        ("play_sounds", "Reproducir sonidos", "Play sounds"),
        ("show_avatar", "Mostrar avatar", "Show avatar"),
        ("close_on_focus_out", "Cerrar al perder el foco", "Close when focus is lost"),
    ]:
        check = Gtk.CheckButton(label=tr(es, en))
        widgets[("behavior", key)] = check
        check.connect("toggled", changed)
        preferences.pack_start(check, False, False, 0)
    note = Gtk.Label(label=tr("El idioma del configurador cambia al volver a abrirlo.",
                              "Settings language changes on reopening."), xalign=0)
    note.set_line_wrap(True)
    preferences.pack_start(note, False, False, 0)

    config_page = tab("Configuración", "Configuration")
    paths = Gtk.Label(label=tr("Archivo de configuración:", "Configuration file:") + "\n" + str(CONFIG) +
                      "\n\n" + tr("Carpeta de temas:", "Themes directory:") + "\n" + str(BASE / "themes"),
                      xalign=0)
    paths.set_selectable(True)
    paths.set_line_wrap(True)
    config_page.pack_start(paths, False, False, 0)

    def report_error(exc):
        status.set_text(str(exc))

    def open_path(path):
        try:
            Gio.AppInfo.launch_default_for_uri(path.as_uri(), None)
        except Exception as exc:
            report_error(exc)

    small_button(config_page, "Abrir config.ini", "Open config.ini", lambda _: open_path(CONFIG))
    small_button(config_page, "Abrir carpeta de temas", "Open themes directory", lambda _: open_path(BASE / "themes"))

    def load_widgets(data):
        nonlocal loading, baseline
        loading = True
        for key, widget in widgets.items():
            value = data.get(*key, fallback=defaults[key])
            if isinstance(widget, Gtk.CheckButton):
                try:
                    widget.set_active(data.getboolean(*key, fallback=defaults[key] == "true"))
                except ValueError:
                    widget.set_active(defaults[key] == "true")
            else:
                set_combo(key, value)
        baseline = read_selection()
        loading = False
        changed()

    def reload_config(_=None):
        nonlocal before, config, receipt
        try:
            raw = read_bytes(CONFIG)
            data = parse_config(raw)
            before, config, receipt = raw, data, None
            load_widgets(config)
            undo_button.set_sensitive(False)
            status.set_text(tr("Configuración recargada.", "Configuration reloaded."))
        except Exception as exc:
            report_error(exc)

    def restore_defaults(_):
        nonlocal loading
        loading = True
        for key, widget in widgets.items():
            value = defaults[key]
            if key[0] == "theme":
                kind = key[1].removesuffix("_theme")
                value = resolve_theme_choice(kind, value) or baseline[key]
            if isinstance(widget, Gtk.CheckButton):
                widget.set_active(value == "true")
            else:
                set_combo(key, value)
        loading = False
        changed()

    small_button(config_page, "Recargar desde disco", "Reload from disk", reload_config)
    small_button(config_page, "Seleccionar valores predeterminados", "Select defaults", restore_defaults)

    panel_restart_process = None

    def restart_panel(_=None):
        nonlocal panel_restart_process
        try:
            if panel_restart_process is not None and panel_restart_process.poll() is None:
                return
            panel_restart_process = subprocess.Popen(["xfce4-panel", "-r"])
            process = panel_restart_process
            status.set_text(tr("Se solicitó reiniciar el panel XFCE.", "XFCE panel restart requested."))

            def check_restart():
                rc = process.poll()
                if rc is None:
                    return True
                if rc != 0:
                    status.set_text(tr("El comando de reinicio del panel falló. Puedes reintentar desde Configuración.",
                                       "Panel restart command failed. You can retry from Configuration."))
                return False

            GLib.timeout_add(250, check_restart)
        except OSError as exc:
            report_error(exc)

    def offer_panel_restart():
        dialog = Gtk.MessageDialog(transient_for=window, modal=True,
                                   message_type=Gtk.MessageType.QUESTION,
                                   buttons=Gtk.ButtonsType.YES_NO,
                                   text=tr("¿Reiniciar el panel XFCE para actualizar Kesú?",
                                           "Restart the XFCE panel to update Kesú?"))
        dialog.format_secondary_text(tr(
            "El tema del botón está guardado. Kesú lo carga al iniciar el panel. "
            "El panel desaparecerá brevemente durante el reinicio.",
            "The button theme is saved. Kesú loads it when the panel starts. "
            "The panel will briefly disappear during restart."))
        dialog.set_default_response(Gtk.ResponseType.NO)
        answer = dialog.run()
        dialog.destroy()
        if answer == Gtk.ResponseType.YES:
            restart_panel()
        else:
            status.set_text(tr("Guardado. Puedes recargar Kesú más tarde desde Configuración.",
                               "Saved. You can reload Kesú later from Configuration."))

    small_button(config_page, "Reiniciar el panel XFCE (Kesú)", "Restart XFCE panel (Kesú)", restart_panel)

    about = tab("Acerca de", "About")
    logo = Gtk.Image()
    if (BASE / "XFCEmenu.png").is_file():
        try:
            logo.set_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_scale(str(BASE / "XFCEmenu.png"), 96, 96, True))
        except Exception:
            pass
    about.pack_start(logo, False, False, 8)
    label = Gtk.Label(label=tr("Angujanú\nMenú para XFCE compatible con temas históricos de GnoMenu.\nPython 3 · GTK3 · Cairo",
                               "Angujanú\nXFCE menu compatible with historical GnoMenu themes.\nPython 3 · GTK3 · Cairo"))
    label.set_line_wrap(True)
    about.pack_start(label, False, False, 0)
    about.pack_start(Gtk.LinkButton.new_with_label("https://github.com/Renetrox/Angujanu", "GitHub · Renetrox/Angujanu"),
                     False, False, 0)

    status = Gtk.Label(xalign=0)
    status.set_line_wrap(True)
    outer.pack_start(status, False, False, 0)
    row = Gtk.Box(spacing=7)
    outer.pack_start(row, False, False, 0)

    def on_apply(_):
        nonlocal before, config, receipt
        try:
            selection = read_selection()
            delta = {key: value for key, value in selection.items() if value != baseline[key]}
            result = apply_values(CONFIG, before, delta)
            if result:
                receipt = result
                before = result[1]
                config = parse_config(before)
                load_widgets(config)
                undo_button.set_sensitive(True)
                status.set_text(tr("Configuración guardada.", "Settings saved."))
                if button_theme_changed(result):
                    offer_panel_restart()
        except Exception as exc:
            report_error(exc)

    def on_undo(_):
        nonlocal before, config, receipt
        try:
            if receipt:
                reload_button = button_theme_changed(receipt)
                undo_apply(CONFIG, receipt)
                before = read_bytes(CONFIG)
                config = parse_config(before)
                receipt = None
                load_widgets(config)
                undo_button.set_sensitive(False)
                status.set_text(tr("Configuración anterior restaurada.", "Previous settings restored."))
                if reload_button:
                    offer_panel_restart()
        except Exception as exc:
            report_error(exc)

    def test_menu(_):
        try:
            subprocess.Popen([sys.executable, "-B", str(BASE / "xfcemenu.py")], cwd=BASE)
        except OSError as exc:
            report_error(exc)

    undo_button = small_button(row, "Deshacer", "Undo", on_undo)
    undo_button.set_sensitive(False)
    test_button = small_button(row, "Probar menú", "Test menu", test_menu)
    apply_button = Gtk.Button(label=tr("Aplicar", "Apply"))
    apply_button.get_style_context().add_class("suggested-action")
    apply_button.connect("clicked", on_apply)
    close_button = Gtk.Button(label=tr("Cerrar", "Close"))
    row.pack_end(close_button, False, False, 0)
    row.pack_end(apply_button, False, False, 0)

    def confirm_close(*_):
        if read_selection() != baseline:
            dialog = Gtk.MessageDialog(transient_for=window, modal=True, message_type=Gtk.MessageType.QUESTION,
                                       buttons=Gtk.ButtonsType.YES_NO,
                                       text=tr("¿Descartar los cambios sin guardar?", "Discard unsaved changes?"))
            result = dialog.run()
            dialog.destroy()
            return result != Gtk.ResponseType.YES
        return False

    close_button.connect("clicked", lambda _: None if confirm_close() else window.destroy())
    window.connect("delete-event", confirm_close)
    window.connect("destroy", Gtk.main_quit)
    load_widgets(config)
    window.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
