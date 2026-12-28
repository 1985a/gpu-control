"""Ventana principal y arranque (GTK4 + libadwaita). Solo Wayland: no se usa nada de X11."""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import shutil
import sys
import time

os.environ["GDK_BACKEND"] = "wayland"  # nunca X11/XWayland

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from . import APP_ID, __version__
from .backend import Sample, open_backend
from .common import fmt, hb_chip, icon, label, set_hb_chip, temp_level
from .csvlog import CsvLog
from .i18n import LANGUAGES, resolve, setup, tk, tr, tr_message
from .page_control import ControlPage
from .page_processes import ProcessesPage
from .page_screens import ScreensPage
from .page_sensors import SAMPLE_MS, History, SensorsPage
from .page_summary import SummaryPage
from .profile import gpu_status, load_language, save_language
from .style import CSS, CSS_ACCENT_OLD, CSS_ACCENT_VARS

HELPER = "/usr/lib/gpu-control/gpu-control-helper"


def helper_result(status: int, out: str, err: str) -> tuple[str | None, list[str]]:
    """Traduce lo que devolvió pkexec: (mensaje de error o None, ajustes que la tarjeta rechazó)."""
    if status == 126:
        return tr("Autenticación cancelada"), []
    if status == 127:
        if "agent" in err:
            return tr("No se puede pedir la contraseña: no hay ningún agente de polkit en marcha"), []
        return tr("Sin autorización para cambiar los ajustes"), []
    try:
        result = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        result = {"error": err.strip() or tr("sin respuesta")}
    if not result.get("ok"):
        return tr("No se aplicó: {error}", error=tr_message(str(result.get("error")))), []
    return None, result.get("errors", [])


class MainWindow(Adw.ApplicationWindow):
    PAGES = (("summary", tk("Resumen"), "gpuc-chip-symbolic"),
             ("sensors", tk("Sensores"), "gpuc-sensors-symbolic"),
             ("control", tk("Control y OC"), "gpuc-control-symbolic"),
             ("screens", tk("Monitores"), "gpuc-monitor-symbolic"),
             ("procs", tk("Procesos"), "gpuc-processes-symbolic"))

    def __init__(self, app, backend):
        super().__init__(application=app, title="GPU Control", width_request=880, height_request=480)
        self.set_default_size(*self._initial_size())
        self.add_css_class("gpu")
        self.backend = backend
        self.gpu_index = 0
        self.history = History()
        self.last_sample: Sample | None = None
        self.csv: CsvLog | None = None
        self.helper_running = False
        self.session_start = time.monotonic()

        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        view.add_top_bar(self._build_headerbar())
        view.set_content(self._build_body())
        self.statusbar = Gtk.Box(spacing=8, css_classes=["statusbar"])
        self.statusbar.append(icon("gpuc-live-symbolic", 12))
        self.status_text = label("", ["mono"])
        self.statusbar.append(self.status_text)
        view.add_bottom_bar(self.statusbar)
        self.toasts.set_child(view)
        self.set_content(self.toasts)
        self._add_breakpoints()

        self._load_gpu(0)
        self._timer = GLib.timeout_add(SAMPLE_MS, self._tick)
        self.connect("close-request", self._on_close)

    @staticmethod
    def _initial_size() -> tuple[int, int]:
        """1280 por 820, o lo que quepa en la pantalla más pequeña (no se sabe en cuál se abrirá)."""
        w, h = 1280, 820
        for monitor in Gdk.Display.get_default().get_monitors():
            area = monitor.get_geometry()
            w, h = min(w, area.width - 40), min(h, area.height - 80)
        return max(w, 880), max(h, 480)

    def _add_breakpoints(self) -> None:
        self._layouts = {}
        # si valen los dos, manda el último añadido
        for layout, condition in (("compact", "max-width: 1500px or max-height: 900px"),
                                  ("narrow", "max-width: 1240px")):
            bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(condition))
            self._layouts[bp] = layout
            self.add_breakpoint(bp)
        self.connect("notify::current-breakpoint", lambda *_: self._set_layout())
        self._set_layout()

    def _set_layout(self) -> None:
        layout = self._layouts.get(self.get_current_breakpoint(), "wide")
        narrow = layout == "narrow"
        for name, on in (("compact", layout != "wide"), ("narrow", narrow)):
            if on:
                self.add_css_class(name)
            else:
                self.remove_css_class(name)
        self.side_col.set_size_request(64 if narrow else 210, -1)
        for w in (self.side_title, self.side_card, self.live.txt, self.rec_chip.txt, *(r.text for r in self.rows)):
            w.set_visible(not narrow)
        for row in self.rows:
            row.icon.set_hexpand(narrow)   # sin texto, el icono va centrado
        for page in (self.summary, self.sensors, self.control):
            page.set_layout(layout)

    def _build_headerbar(self) -> Adw.HeaderBar:
        header = Adw.HeaderBar()
        title = Gtk.Box(spacing=10)
        title.append(icon(APP_ID, 26))
        brand = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        brand.append(label("GPU Control", ["brand"]))
        brand.append(label(tr("versión {version}", version=__version__), ["brand-sub"]))
        title.append(brand)
        header.set_title_widget(title)

        cards = [self.backend.static(i) for i in range(self.backend.count())]
        self.gpu_dd = Gtk.DropDown(model=Gtk.StringList.new([f"[{c.index}] {c.name} — {c.bus_id}" for c in cards]),
                                   css_classes=["flat"])
        # el nombre se acorta en el botón si falta sitio; en la lista desplegada sale entero
        self.gpu_dd.set_list_factory(self.gpu_dd.get_factory())
        self.gpu_dd.set_factory(self._short_name_factory())
        self.gpu_dd.update_property([Gtk.AccessibleProperty.LABEL], ["GPU"])
        self.gpu_dd.connect("notify::selected", self._gpu_changed)
        gpu_box = Gtk.Box(spacing=4)
        gpu_box.append(icon("gpuc-chip-symbolic", 16, ["section-icon"]))
        gpu_box.append(self.gpu_dd)
        header.pack_start(gpu_box)
        self.live = hb_chip("gpuc-live-symbolic", "", "ok")
        self.live.set_tooltip_text(f"{tr('Origen de los datos y frecuencia de lectura')}: {self._source()}")
        header.pack_end(self._language_button())
        header.pack_end(self.live)
        self.temp_chip = hb_chip("gpuc-temp-symbolic", "—", "ok")
        self.temp_chip.set_tooltip_text(tr("Temperatura de la GPU"))
        header.pack_end(self.temp_chip)
        self.rec_chip = hb_chip("gpuc-record-symbolic", tr("Grabando CSV"), "fail")
        self.rec_chip.set_tooltip_text(tr("Grabando CSV"))
        self.rec_chip.set_visible(False)
        header.pack_end(self.rec_chip)
        return header

    def _language_button(self) -> Gtk.MenuButton:
        """Botón «ES» o «EN» con los idiomas disponibles."""
        self.language = load_language()
        menu = Gio.Menu()
        for key, name in LANGUAGES.items():
            menu.append(tr(name), f"win.language::{key}")
        action = Gio.SimpleAction.new_stateful("language", GLib.VariantType.new("s"), GLib.Variant("s", self.language))
        # en idle: cambiar de idioma cierra esta ventana, y antes debe cerrarse el menú
        action.connect("activate", lambda _a, value: GLib.idle_add(self.switch_language, value.get_string()))
        self.add_action(action)
        button = Gtk.MenuButton(menu_model=menu, tooltip_text=tr("Idioma"), always_show_arrow=True)
        button.set_child(Adw.ButtonContent(icon_name="gpuc-globe-symbolic", label=resolve(self.language).upper()))
        button.update_property([Gtk.AccessibleProperty.LABEL], [tr("Idioma")])
        return button

    def switch_language(self, setting: str) -> None:
        """Guarda el idioma y vuelve a crear la ventana tal como estaba: tarjeta, página, historial y ajustes."""
        if setting == self.language:
            return
        if self.helper_running or self.screens.changing:
            self.toast(tr("Espera: todavía se están aplicando los cambios anteriores"))
            return
        try:
            save_language(setting)
        except OSError as e:
            self.toast(tr("No se pudo guardar el idioma: {error}", error=e.strerror))
            return
        setup(setting)
        app = self.get_application()
        new = MainWindow(app, self.backend)
        new.set_default_size(self.get_width(), self.get_height())
        new.gpu_dd.set_selected(self.gpu_index)
        new.history, new.session_start = self.history, self.session_start
        new.control.copy_from(self.control)
        new.csv, self.csv = self.csv, None   # la grabación sigue en el mismo archivo
        new.sensors.rec.set_active(new.csv is not None)
        new.side.select_row(new.rows[[r.page_key for r in self.rows].index(self.stack.get_visible_child_name())])
        if self.is_maximized():
            new.maximize()
        new.present()
        self.close()

    @staticmethod
    def _short_name_factory() -> Gtk.SignalListItemFactory:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda _f, item: item.set_child(
            label(ellipsize=Pango.EllipsizeMode.END, width_chars=18)))
        factory.connect("bind", lambda _f, item: item.get_child().set_label(item.get_item().get_string()))
        return factory

    def _build_body(self) -> Gtk.Box:
        body = Gtk.Box()
        # hexpand explícito: si no, hereda el de sus etiquetas y se estira en pantallas anchas
        side_col = self.side_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["sidebar"], hexpand=False)
        self.side_title = label(tr("SECCIONES"), ["side-title"])
        side_col.append(self.side_title)
        side = self.side = Gtk.ListBox(css_classes=["navigation-sidebar"], selection_mode=Gtk.SelectionMode.SINGLE,
                           vexpand=True)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, hexpand=True)
        self.summary = SummaryPage(self)
        self.sensors = SensorsPage(self)
        self.control = ControlPage(self)
        self.screens = ScreensPage(self)
        self.procs = ProcessesPage(self)
        self.rows = []
        pages = (self.summary, self.sensors, self.control, self.screens, self.procs)
        for (key, text, icon_name), page in zip(self.PAGES, pages, strict=True):
            self.stack.add_named(page, key)
            self.rows.append(self._side_row(key, tr(text), icon_name))
            side.append(self.rows[-1])
        side.connect("row-selected", lambda _list, row: row and self.stack.set_visible_child_name(row.page_key))
        side.select_row(side.get_row_at_index(0))
        side_col.append(side)
        self.side_card = self._build_side_card()
        side_col.append(self.side_card)
        body.append(side_col)
        body.append(self.stack)
        return body

    @staticmethod
    def _side_row(key: str, text: str, icon_name: str) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow(tooltip_text=text)
        box = Gtk.Box(spacing=10)
        row.icon = icon(icon_name)
        row.text = label(text)
        box.append(row.icon)
        box.append(row.text)
        row.set_child(box)
        row.page_key = key
        return row

    def _build_side_card(self) -> Gtk.Box:
        """Resumen en vivo al pie de la barra lateral, visible en cualquier página."""
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["side-card"])
        self.side_stats = {}
        for key, name, icon_name, tone in (("temp", tr("Temp."), "gpuc-temp-symbolic", "tone-orange"),
                                           ("util", tr("Uso"), "gpuc-util-symbolic", "tone-accent"),
                                           ("power", tr("Consumo"), "gpuc-power-symbolic", "tone-pink"),
                                           ("fan", tr("Ventilador"), "gpuc-fan-symbolic", "tone-violet")):
            row = Gtk.Box(spacing=8)
            row.append(icon(icon_name, 12, [tone]))
            row.append(label(name, ["side-stat-key"], hexpand=True))
            val = label("—", ["side-stat"], xalign=1)
            row.append(val)
            self.side_stats[key] = val
            card.append(row)
        return card

    def _update_chrome(self, x: Sample) -> None:
        """Barra de título y pie lateral: solo presentación de la última muestra."""
        fan = x.fan_percent[0] if x.fan_percent else None
        for key, text in (("temp", fmt(x.temp, " °C")), ("util", fmt(x.gpu_util, " %")),
                          ("power", fmt(x.power, " W")), ("fan", fmt(fan, " %"))):
            if self.side_stats[key].get_label() != text:
                self.side_stats[key].set_label(text)
        level = temp_level(x.temp, self.static.temp_slowdown)
        set_hb_chip(self.temp_chip, text=fmt(x.temp, " °C"), kind=level or "ok")
        self.rec_chip.set_visible(self.csv is not None)
        if self.csv is not None:
            self.statusbar.add_css_class("recording")
        else:
            self.statusbar.remove_css_class("recording")

    # --- datos ---
    def _load_gpu(self, i: int):
        self.gpu_index = i
        self.history = History()
        self.static = self.backend.static(i)
        self.summary.set_static(self.static)
        self._tick()
        self.control.set_limits(self.backend.limits(i), self.last_sample)
        self.control.show_errors(gpu_status(self.static.uuid).get("errors", []))

    def _gpu_changed(self, dd, _pspec):
        i = dd.get_selected()
        if 0 <= i < self.backend.count() and i != self.gpu_index:
            self.sensors.rec.set_active(False)   # no mezclar dos tarjetas en el mismo CSV
            self._load_gpu(i)

    def _tick(self):
        x = self.backend.sample(self.gpu_index)
        self.last_sample = x
        h = self.history
        h.add("temp", x.t, x.temp)
        h.add("clock", x.t, x.clock_core)
        h.add("power", x.t, x.power)
        h.add("fan", x.t, x.fan_percent[0] if x.fan_percent else None)
        h.add("util", x.t, x.gpu_util)
        h.add("vram", x.t, x.vram_used_mb)
        page = self.stack.get_visible_child_name()
        if page == "summary":
            self.summary.update(x)
        elif page == "sensors":
            self.sensors.update(x)
        elif page == "control":
            self.control.update(x)
        elif page == "screens":
            self.screens.update()
        elif page == "procs":
            self.procs.update()
        if self.csv:
            self._record(x)
        set_hb_chip(self.live, text=self._source(), kind="violet" if self.backend.mock else "ok")
        self._update_chrome(x)
        self._update_statusbar()
        return True

    def _source(self) -> str:
        return f"{tr('SIMULADO') if self.backend.mock else 'NVML'} · {SAMPLE_MS} ms"

    def _update_statusbar(self) -> None:
        s = self.static
        up = int(time.monotonic() - self.session_start)
        self.status_text.set_label(
            f"Wayland · NVML {s.nvml} · Driver {s.driver} · "
            + (tr("Persistencia ON") if s.persistence else tr("Persistencia OFF"))
            + (f" · ● {tr('grabando CSV')}" if self.csv else "")
            + f"   ·   {tr('Sesión')} {up // 3600:02d}:{up % 3600 // 60:02d}:{up % 60:02d}")

    # --- CSV ---
    def toggle_csv(self, on: bool):
        if on and not self.csv:
            folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOCUMENTS) or GLib.get_home_dir()
            try:
                self.csv = CsvLog(folder)
            except OSError as e:
                self.toast(tr("No se pudo crear el CSV: {error}", error=e.strerror))
                self.sensors.rec.set_active(False)
                return
            self.toast(tr("Grabando en {path}", path=self.csv.path))
        elif not on and self.csv:
            log, self.csv = self.csv, None
            try:
                log.close()
            except OSError as e:
                self.toast(tr("CSV incompleto: {error}", error=e.strerror))
                return
            self.toast(tr("CSV guardado: {path}", path=log.path))

    def _record(self, x: Sample):
        try:
            self.csv.write(x)
        except OSError:   # disco lleno: se deja de grabar y el monitor sigue
            self.sensors.rec.set_active(False)

    # --- reporte ---
    def report(self) -> str:
        s, x = self.static, self.last_sample
        lines = [tr("GPU Control {version} — reporte {date}",
                    version=__version__, date=f"{dt.datetime.now():%Y-%m-%d %H:%M}"), ""]
        lines += [f"{k:>18}: {tr(v) if isinstance(v, str) else v}" for k, v in vars(s).items()]
        if x:
            lines += ["", tr("Lectura actual:")]
            reading = vars(x) | {"reasons": [tr(reason) for reason in x.reasons]}
            lines += [f"{k:>18}: {v}" for k, v in reading.items() if k != "t"]
        return "\n".join(lines) + "\n"

    def copy_report(self):
        self.get_clipboard().set_content(Gdk.ContentProvider.new_for_bytes(
            "text/plain;charset=utf-8", GLib.Bytes.new(self.report().encode())))
        self.toast(tr("Información copiada al portapapeles"))

    def export_report(self):
        dialog = Gtk.FileDialog(title=tr("Exportar reporte"), initial_name=tr("gpu-control-reporte.txt"))

        def done(d, res):
            try:
                f = d.save_finish(res)
            except GLib.Error:   # cancelado
                return
            try:
                f.replace_contents(self.report().encode(), None, False, Gio.FileCreateFlags.NONE, None)
            except GLib.Error as e:
                self.toast(tr("No se pudo guardar el reporte: {error}", error=e.message))
                return
            self.toast(tr("Reporte guardado en {path}", path=f.get_parse_name()))

        dialog.save(self, None, done)

    # --- helper con privilegios ---
    def run_helper(self, args, stdin_text, ok_msg, on_ok):
        if self.backend.mock:
            self.toast(f"({tr('simulado')}) {ok_msg}")
            on_ok()
            return
        if self.helper_running:
            self.toast(tr("Espera: todavía se están aplicando los cambios anteriores"))
            return
        if not shutil.which("pkexec"):
            self.toast(tr("Falta pkexec (paquete polkit)"))
            return
        if not os.path.exists(HELPER):
            self.toast(tr("El helper no está instalado; instala el paquete gpu-control"))
            return
        flags = Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE
        if stdin_text is not None:
            flags |= Gio.SubprocessFlags.STDIN_PIPE
        try:
            proc = Gio.Subprocess.new(["pkexec", HELPER, *args], flags)
        except GLib.Error as e:
            self.toast(tr("No se pudo ejecutar pkexec: {error}", error=e.message))
            return
        self.helper_running = True

        def done(p, res):
            self.helper_running = False
            try:
                _, out, err = p.communicate_utf8_finish(res)
            except GLib.Error as e:
                self.toast(tr("Error: {error}", error=e.message))
                return
            error, rejected = helper_result(p.get_exit_status() if p.get_if_exited() else -1, out or "", err or "")
            if error:
                self.toast(error)
                return
            self.toast(ok_msg if not rejected else tr("Aplicado en parte: la tarjeta rechazó algún ajuste"))
            on_ok()
            self.control.show_errors(rejected)

        proc.communicate_utf8_async(stdin_text, None, done)

    def toast(self, text: str):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=4))

    def _on_close(self, *_):
        GLib.source_remove(self._timer)
        self.screens.revert_now()
        if self.csv:
            with contextlib.suppress(OSError):
                self.csv.close()
        return False


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.backend = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        provider = Gtk.CssProvider()
        accent = CSS_ACCENT_VARS if Gtk.get_minor_version() >= 16 else CSS_ACCENT_OLD
        provider.load_from_string(CSS + accent)
        display = Gdk.Display.get_default()
        Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        theme = Gtk.IconTheme.get_for_display(display)
        # data/ tiene el logo y data/icons los iconos simbólicos propios (gpuc-*), en el
        # repositorio y en /usr/lib/gpu-control una vez instalado
        here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
        for d in (here, os.path.join(here, "icons")):
            if os.path.isdir(d):
                theme.add_search_path(d)

    def do_activate(self):
        win = self.props.active_window
        if win:
            win.present()
            return
        try:
            self.backend = self.backend or open_backend()
            if self.backend.count() == 0:
                raise RuntimeError(tr("No se detectó ninguna GPU NVIDIA"))
            win = MainWindow(self, self.backend)
        except Exception as e:
            win = Adw.ApplicationWindow(application=self, title="GPU Control", default_width=640,
                                        default_height=420)
            reason = GLib.markup_escape_text(tr_message(str(e)))   # la descripción admite marcas
            page = Adw.StatusPage(icon_name="dialog-warning-symbolic", title=tr("No se pudo leer la GPU"),
                                  description=tr("{reason}\n\nRevisa que el driver NVIDIA esté cargado (nvidia-utils "
                                                 "instalado y `nvidia-smi` funcionando).",
                                                 reason=reason))
            tv = Adw.ToolbarView()
            tv.add_top_bar(Adw.HeaderBar())
            tv.set_content(page)
            win.set_content(tv)
        win.present()

    def do_shutdown(self):
        if self.backend:
            self.backend.close()
        Adw.Application.do_shutdown(self)


def main(argv=None) -> int:
    setup(load_language())
    if not os.environ.get("WAYLAND_DISPLAY"):
        print(tr("GPU Control requiere una sesión Wayland (WAYLAND_DISPLAY no está definido)."), file=sys.stderr)
        return 1
    return App().run(argv or sys.argv)
