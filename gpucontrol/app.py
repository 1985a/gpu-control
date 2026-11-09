"""Interfaz GTK4 + libadwaita. Solo Wayland: no se carga ni se usa nada de X11."""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import shutil
import sys
import time
from collections import deque

os.environ["GDK_BACKEND"] = "wayland"  # nunca X11/XWayland

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from . import APP_ID, __version__
from .backend import Sample, StaticInfo, open_backend
from .profile import (ACTIVE_FILE, Profile, ValidationError, load_user_profiles,
                      read_status, save_user_profiles, validate)
from .widgets import (ACCENT, BLUE, ORANGE, PINK, VIOLET, FanCurveEditor, LineChart,
                      RingGauge)

HELPER = "/usr/lib/gpu-control/gpu-control-helper"
SAMPLE_MS = 500
HISTORY_SECONDS = 30 * 60

CSS = """
window.gpu, .gpu-bg { background-color: #0e1014; color: #e8ecf1; }
.gpu headerbar { background-color: #12151a; box-shadow: inset 0 -1px #252b34; }
.sidebar { background-color: #101318; border-right: 1px solid #252b34; }
.sidebar row { border-radius: 8px; padding: 10px 12px; margin: 2px 0; color: #b4bdc9; }
.sidebar row:selected { background-color: #1b2028; color: #e8ecf1; font-weight: 600; }
.sidebar row:selected image { color: #3ddc97; }
.panel { background-color: #161a20; border: 1px solid #252b34; border-radius: 14px; padding: 16px 18px; }
.tile { background-color: #161a20; border: 1px solid #252b34; border-radius: 12px; padding: 12px 14px; }
.tile-title { color: #9aa4b2; font-size: 12px; }
.tile-sub { color: #c7cfda; font-size: 13px; }
.ring-value { font-family: "JetBrains Mono", monospace; font-weight: 600; font-size: 15px; }
.mono { font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace; }
.kicker { color: #9aa4b2; font-size: 12px; letter-spacing: 1px; }
.gpu-title { font-size: 26px; font-weight: 700; }
.section-title { font-size: 14px; font-weight: 600; color: #c7cfda; }
.pill { background-color: #1f252e; color: #c7cfda; border-radius: 999px; padding: 3px 10px;
        font-family: "JetBrains Mono", monospace; font-size: 12px; }
.pill.ok { background-color: #15241d; color: #7ff0bd; }
.pill.warn { background-color: #2a2116; color: #ffc77a; }
.spec-key { color: #9aa4b2; }
.spec-row { border-bottom: 1px solid #222831; padding: 7px 0; }
.big-value { font-family: "JetBrains Mono", monospace; font-weight: 600; }
.bar trough { min-height: 8px; border-radius: 4px; background-color: #252b34; }
.bar progress { min-height: 8px; border-radius: 4px; background-color: #3ddc97; }
.bar.blue progress { background-color: #6aa8ff; }
.bar.violet progress { background-color: #a78bfa; }
.small-dim { color: #8b95a3; font-size: 11px; }
.limiter { background-color: #1b2028; border-radius: 10px; padding: 10px 12px; }
.statusbar { background-color: #101318; border-top: 1px solid #252b34; padding: 6px 16px;
             color: #8b95a3; font-size: 12px; }
.chart-value { font-family: "JetBrains Mono", monospace; font-size: 13px; }
.proc-row { padding: 8px 4px; border-bottom: 1px solid #222831; }
.warn-text { color: #ffc77a; }
.err-text { color: #f87171; }
"""

# libadwaita 1.6+ usa variables CSS para el color de acento; versiones previas, @define-color.
CSS_ACCENT_OLD = """
@define-color accent_bg_color #3ddc97;
@define-color accent_color #3ddc97;
@define-color accent_fg_color #0b1410;
"""
CSS_ACCENT_VARS = """
:root { --accent-bg-color: #3ddc97; --accent-color: #3ddc97; --accent-fg-color: #0b1410; }
"""


# --- utilidades ----------------------------------------------------------
def fmt(v, suffix="", none="—", digits=0):
    if v is None:
        return none
    if isinstance(v, float):
        v = round(v, digits) if digits else round(v)
    s = f"{v:,}".replace(",", " ") if isinstance(v, int) and abs(v) >= 1000 else str(v)
    return f"{s}{suffix}"


def label(text="", css=(), xalign=0.0, **kw) -> Gtk.Label:
    return Gtk.Label(label=text, xalign=xalign, css_classes=list(css), **kw)


def panel(title: str | None = None, spacing=12) -> tuple[Gtk.Box, Gtk.Box]:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing, css_classes=["panel"])
    if title:
        box.append(label(title, ["section-title"]))
    return box, box


def proc_name(pid: int) -> str:
    try:
        with open(f"/proc/{pid}/comm") as f:
            return f.read().strip()
    except OSError:
        return "?"


class History:
    def __init__(self):
        maxlen = HISTORY_SECONDS * 1000 // SAMPLE_MS + 10
        self.series: dict[str, deque] = {}
        self.maxlen = maxlen

    def add(self, name: str, t: float, v):
        if v is None:
            return
        self.series.setdefault(name, deque(maxlen=self.maxlen)).append((t, float(v)))

    def get(self, name: str):
        return list(self.series.get(name, ()))


# --- Página: Resumen -----------------------------------------------------
class SummaryPage(Gtk.ScrolledWindow):
    def __init__(self, win: MainWindow):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.win = win
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                       margin_top=20, margin_bottom=20, margin_start=24, margin_end=24)
        self.set_child(root)

        # Encabezado
        head = Gtk.Box(spacing=20, css_classes=["panel"])
        icon = Gtk.Image.new_from_icon_name(APP_ID)
        icon.set_pixel_size(64)
        head.append(icon)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True, valign=Gtk.Align.CENTER)
        self.kicker = label("", ["kicker"])
        self.title = label("", ["gpu-title"], ellipsize=Pango.EllipsizeMode.END)
        self.pills = Gtk.Box(spacing=6)
        col.append(self.kicker)
        col.append(self.title)
        col.append(self.pills)
        head.append(col)
        btns = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        copy = Gtk.Button(label="Copiar info")
        copy.connect("clicked", lambda *_: win.copy_report())
        export = Gtk.Button(label="Exportar reporte", css_classes=["suggested-action"])
        export.connect("clicked", lambda *_: win.export_report())
        btns.append(copy)
        btns.append(export)
        head.append(btns)
        root.append(head)

        # Medidores
        gauges = Gtk.Grid(column_spacing=12, column_homogeneous=True)
        self.g_temp = RingGauge("Temperatura", ORANGE)
        self.g_util = RingGauge("Uso GPU", ACCENT)
        self.g_vram = RingGauge("VRAM", BLUE)
        self.g_power = RingGauge("Consumo", PINK)
        self.g_fan = RingGauge("Ventilador", VIOLET)
        for i, g in enumerate((self.g_temp, self.g_util, self.g_vram, self.g_power, self.g_fan)):
            gauges.attach(g, i, 0, 1, 1)
        root.append(gauges)

        # Especificaciones + relojes
        bottom = Gtk.Box(spacing=16)
        specs, _ = panel("Especificaciones")
        specs.set_hexpand(True)
        self.spec_grid = Gtk.Grid(column_spacing=28, column_homogeneous=True)
        specs.append(self.spec_grid)
        self.spec_values: dict[str, Gtk.Label] = {}
        bottom.append(specs)

        clocks, _ = panel("Relojes", spacing=14)
        clocks.set_size_request(340, -1)
        self.c_core = self._clock_row(clocks, "Núcleo", "")
        self.c_mem = self._clock_row(clocks, "Memoria", "blue")
        self.c_vid = self._clock_row(clocks, "Video (NVENC/NVDEC)", "violet")
        spacer = Gtk.Box(vexpand=True)
        clocks.append(spacer)
        self.limiter = label("", ["limiter"], wrap=True)
        clocks.append(self.limiter)
        bottom.append(clocks)
        root.append(bottom)

    def _clock_row(self, parent, name, css):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        top = Gtk.Box()
        top.append(label(name, ["spec-key"], hexpand=True))
        val = label("—", ["big-value"])
        top.append(val)
        box.append(top)
        bar = Gtk.ProgressBar(css_classes=["bar"] + ([css] if css else []))
        box.append(bar)
        sub = label("", ["small-dim", "mono"])
        box.append(sub)
        parent.append(box)
        return val, bar, sub

    def set_static(self, s: StaticInfo):
        self.kicker.set_label(f"{s.vendor.upper()} · {s.chip if s.chip != '—' else s.architecture}")
        self.title.set_label(s.name.removeprefix("NVIDIA "))
        child = self.pills.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.pills.remove(child)
            child = nxt
        for text, css in ((f"Driver {s.driver}", ""), (f"CUDA {s.cuda}", ""), (f"VBIOS {s.vbios}", ""),
                          (s.kernel_module, ""),
                          ("Persistencia ON" if s.persistence else "Persistencia OFF",
                           "ok" if s.persistence else "warn")):
            self.pills.append(label(text, ["pill"] + ([css] if css else [])))

        rows = [
            ("Arquitectura", s.architecture), ("Tipo de memoria", s.mem_type),
            ("Chip", s.chip), ("Tamaño", fmt(s.mem_total_mb, " MB")),
            ("Proceso", s.process), ("Ancho de bus", fmt(s.bus_width, " bit")),
            ("Transistores", s.transistors), ("Ancho de banda", fmt(s.bandwidth_gbs, " GB/s", digits=1)),
            ("Tamaño del die", s.die), ("Bus PCIe", s.pcie_max),
            ("Shaders CUDA", fmt(s.cuda_cores)), ("Bus ID", s.bus_id),
            ("ROPs / TMUs", f"{fmt(s.rops)} / {fmt(s.tmus)}"), ("Device ID", s.device_id),
            ("Tensor / RT cores", f"{fmt(s.tensor)} / {fmt(s.rt)}"), ("Subsistema", s.subsystem),
            ("Lanzamiento", s.release), ("Temp. reducción", fmt(s.temp_slowdown, " °C")),
            ("Boost de fábrica", fmt(s.clock_base_boost, " MHz")), ("Temp. apagado", fmt(s.temp_shutdown, " °C")),
        ]
        child = self.spec_grid.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.spec_grid.remove(child)
            child = nxt
        self.spec_values.clear()
        for i, (k, v) in enumerate(rows):
            row = Gtk.Box(css_classes=["spec-row"])
            row.append(label(k, ["spec-key"], hexpand=True))
            val = label(v, ["mono"], xalign=1, selectable=True)
            row.append(val)
            self.spec_values[k] = val
            self.spec_grid.attach(row, i % 2, i // 2, 1, 1)
        self.static = s

    def update(self, x: Sample):
        s = self.static
        tmax = s.temp_max or s.temp_slowdown or 100
        self.g_temp.set(x.temp / tmax if x.temp is not None else None, fmt(x.temp, "°"),
                        f"Límite {fmt(s.temp_slowdown, '°')}")
        self.g_util.set(x.gpu_util / 100 if x.gpu_util is not None else None, fmt(x.gpu_util, "%"),
                        f"P-State P{x.pstate}" if x.pstate is not None else "")
        if x.vram_used_mb is not None and x.vram_total_mb:
            self.g_vram.set(x.vram_used_mb / x.vram_total_mb, f"{100 * x.vram_used_mb / x.vram_total_mb:.0f}%",
                            f"{x.vram_used_mb / 1024:.1f} / {x.vram_total_mb / 1024:.1f} GB")
        else:
            self.g_vram.set(None, "—", "")
        self.g_power.set(x.power / x.power_limit if x.power and x.power_limit else None,
                         fmt(x.power, "W"), f"Límite {fmt(x.power_limit, ' W')}")
        fan = x.fan_percent[0] if x.fan_percent else None
        self.g_fan.set(fan / 100 if fan is not None else None, fmt(fan, "%"),
                       f"{len(x.fan_percent)} ventil." if x.fan_percent else "Sin control")

        def clock(row, cur, mx, sub):
            val, bar, lab = row
            val.set_label(fmt(cur, " MHz"))
            bar.set_fraction(min(1.0, cur / mx) if cur and mx else 0)
            lab.set_label(sub)

        clock(self.c_core, x.clock_core, s.clock_max_core,
              f"Boost {fmt(s.clock_base_boost)} · Máx {fmt(s.clock_max_core)}")
        eff = f"{x.clock_mem * 2 / 1000:.1f} Gbps efectivos" if x.clock_mem else ""
        clock(self.c_mem, x.clock_mem, s.clock_max_mem, f"{eff} · Máx {fmt(s.clock_max_mem)}")
        clock(self.c_vid, x.clock_video, s.clock_max_core, "")
        reasons = [r for r in x.reasons if r != "Inactiva"]
        if "Inactiva" in x.reasons and not reasons:
            self.limiter.set_markup("Estado: <b>en reposo</b>")
        elif reasons:
            self.limiter.set_markup(f"Limitado por: <b>{GLib.markup_escape_text(', '.join(reasons))}</b>")
        else:
            self.limiter.set_markup("Limitado por: <b>nada</b> — rinde al máximo")
        if x.pcie_link and "Bus PCIe" in self.spec_values:
            self.spec_values["Bus PCIe"].set_label(f"{x.pcie_link} @ {s.pcie_max}")


# --- Página: Sensores ----------------------------------------------------
class SensorsPage(Gtk.ScrolledWindow):
    WINDOWS = (("1 min", 60), ("5 min", 300), ("30 min", 1800))

    def __init__(self, win: MainWindow):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.win = win
        self.window_s = 300
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                       margin_top=20, margin_bottom=20, margin_start=24, margin_end=24)
        self.set_child(root)

        bar = Gtk.Box(spacing=10)
        bar.append(label("Historial", ["section-title"], hexpand=True))
        seg = Gtk.Box(css_classes=["linked"])
        first = None
        for text, secs in self.WINDOWS:
            b = Gtk.ToggleButton(label=text, group=first, active=secs == self.window_s)
            b.connect("toggled", self._window_changed, secs)
            first = first or b
            seg.append(b)
        bar.append(seg)
        self.rec = Gtk.ToggleButton(label="Grabar CSV")
        self.rec.connect("toggled", lambda b: win.toggle_csv(b.get_active()))
        bar.append(self.rec)
        root.append(bar)

        grid = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
        self.charts = {}
        specs = [
            ("temp", "Temperatura", ORANGE, "°C", 100),
            ("clock", "Reloj del núcleo", ACCENT, "MHz", None),
            ("power", "Consumo", PINK, "W", None),
            ("fan", "Ventilador", VIOLET, "%", 100),
            ("util", "Uso de GPU", ACCENT, "%", 100),
            ("vram", "VRAM usada", BLUE, "MB", None),
        ]
        for i, (key, title, color, unit, fixed) in enumerate(specs):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["panel"])
            head = Gtk.Box()
            head.append(label(title, ["section-title"], hexpand=True))
            val = label("—", ["chart-value"])
            head.append(val)
            card.append(head)
            chart = LineChart(color, unit, fixed)
            card.append(chart)
            grid.attach(card, i % 2, i // 2, 1, 1)
            self.charts[key] = (chart, val, unit)
        root.append(grid)

        tiles = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                            min_children_per_line=2, max_children_per_line=6,
                            column_spacing=10, row_spacing=10)
        self.tiles = {}
        for key, title in (("memctl", "Controlador de memoria"), ("pstate", "P-State"),
                           ("link", "Enlace PCIe"), ("rx", "PCIe RX"), ("tx", "PCIe TX"),
                           ("codec", "Codificador / Decodificador")):
            t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, css_classes=["tile"])
            t.append(label(title, ["tile-title"]))
            v = label("—", ["big-value"])
            t.append(v)
            self.tiles[key] = v
            tiles.append(t)
        root.append(tiles)

    def _window_changed(self, btn, secs):
        if btn.get_active():
            self.window_s = secs
            self.redraw()

    def redraw(self):
        h, now, s = self.win.history, time.monotonic(), self.win.static
        last = self.win.last_sample
        lim = last.power_limit if last else None
        data = {
            "temp": (h.get("temp"), s.temp_slowdown, "reducción"),
            "clock": (h.get("clock"), None, ""),
            "power": (h.get("power"), lim, "límite"),
            "fan": (h.get("fan"), None, ""),
            "util": (h.get("util"), None, ""),
            "vram": (h.get("vram"), s.mem_total_mb, "total"),
        }
        for key, (pts, limit, llabel) in data.items():
            chart, val, unit = self.charts[key]
            if key == "clock" and s.clock_max_core:
                chart.fixed_max = LineChart._nice_ceil(s.clock_max_core * 1.05)
            chart.set_data(pts, now, self.window_s, limit, llabel)
            val.set_label(fmt(pts[-1][1], f" {unit}") if pts else "—")

    def update(self, x: Sample):
        self.redraw()
        self.tiles["memctl"].set_label(fmt(x.mem_ctrl_util, " %"))
        self.tiles["pstate"].set_label(f"P{x.pstate}" if x.pstate is not None else "—")
        self.tiles["link"].set_label(x.pcie_link or "—")
        self.tiles["rx"].set_label(fmt(x.pcie_rx_mbs, " MB/s", digits=1))
        self.tiles["tx"].set_label(fmt(x.pcie_tx_mbs, " MB/s", digits=1))
        self.tiles["codec"].set_label(f"{fmt(x.encoder, '%')} / {fmt(x.decoder, '%')}")


# --- Página: Control -----------------------------------------------------
class ControlPage(Gtk.ScrolledWindow):
    def __init__(self, win: MainWindow):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.win = win
        self.profiles = load_user_profiles()
        self._loading = False
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                       margin_top=20, margin_bottom=20, margin_start=24, margin_end=24)
        self.set_child(root)

        # Perfiles
        prow = Gtk.Box(spacing=8, css_classes=["panel"])
        prow.append(label("Perfil", ["section-title"]))
        self.profile_model = Gtk.StringList()
        self.profile_dd = Gtk.DropDown(model=self.profile_model, hexpand=False)
        self.profile_dd.set_size_request(220, -1)
        self.profile_dd.connect("notify::selected", self._profile_selected)
        prow.append(self.profile_dd)
        save = Gtk.Button(label="Guardar como…")
        save.connect("clicked", self._save_as)
        prow.append(save)
        delete = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Eliminar perfil")
        delete.update_property([Gtk.AccessibleProperty.LABEL], ["Eliminar perfil"])
        delete.connect("clicked", self._delete_profile)
        prow.append(delete)
        prow.append(Gtk.Box(hexpand=True))
        self.status = label("", ["small-dim"], wrap=True, xalign=1)
        prow.append(self.status)
        root.append(prow)

        cols = Gtk.Box(spacing=16)
        root.append(cols)

        # Columna izquierda: potencia y relojes
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, css_classes=["panel"])
        left.set_size_request(420, -1)
        left.append(label("Potencia y relojes", ["section-title"]))
        self.power_scale, self.power_spin, self.power_box = self._slider(left, "Límite de potencia", "W")
        self.core_scale, self.core_spin, self.core_box = self._slider(left, "Offset del núcleo", "MHz")
        self.mem_scale, self.mem_spin, self.mem_box = self._slider(left, "Offset de memoria", "MHz")
        left.append(label("El offset de memoria usa las unidades de NVML: equivale a la mitad del "
                          "«transfer rate offset» de nvidia-settings. Sube en pasos pequeños y "
                          "prueba la estabilidad.", ["small-dim"], wrap=True))
        boot = Gtk.Box(spacing=12)
        boot_lbl = label("Aplicar al iniciar el sistema", hexpand=True)
        boot.append(boot_lbl)
        self.boot_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.boot_switch.update_property([Gtk.AccessibleProperty.LABEL], ["Aplicar al iniciar el sistema"])
        boot.append(self.boot_switch)
        left.append(boot)
        left.append(Gtk.Box(vexpand=True))
        btns = Gtk.Box(spacing=8, homogeneous=False)
        reset = Gtk.Button(label="Restablecer de fábrica", hexpand=True)
        reset.connect("clicked", lambda *_: self._reset())
        apply = Gtk.Button(label="Aplicar cambios", hexpand=True, css_classes=["suggested-action"])
        apply.connect("clicked", lambda *_: self._apply())
        btns.append(reset)
        btns.append(apply)
        left.append(btns)
        cols.append(left)

        # Columna derecha: ventilador
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, css_classes=["panel"], hexpand=True)
        head = Gtk.Box(spacing=10)
        head.append(label("Ventilador", ["section-title"], hexpand=True))
        modes = Gtk.Box(css_classes=["linked"])
        self.mode_btns = {}
        first = None
        for key, text in (("auto", "Automático"), ("curve", "Curva"), ("fixed", "Fijo")):
            b = Gtk.ToggleButton(label=text, group=first)
            b.connect("toggled", self._mode_changed)
            first = first or b
            self.mode_btns[key] = b
            modes.append(b)
        head.append(modes)
        right.append(head)

        self.fan_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        auto = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, valign=Gtk.Align.CENTER)
        self.auto_big = label("—", ["gpu-title", "mono"], xalign=0.5)
        auto.append(self.auto_big)
        auto.append(label("El driver controla los ventiladores según su curva de fábrica.",
                          ["tile-sub"], xalign=0.5, wrap=True))
        self.fan_stack.add_named(auto, "auto")

        curve = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.curve = FanCurveEditor()
        curve.append(self.curve)
        hrow = Gtk.Box(spacing=10)
        hrow.append(label("Histéresis al bajar", ["spec-key"], hexpand=True))
        self.hyst = Gtk.SpinButton.new_with_range(0, 15, 1)
        self.hyst.update_property([Gtk.AccessibleProperty.LABEL], ["Histéresis en grados"])
        hrow.append(self.hyst)
        hrow.append(label("°C", ["spec-key"]))
        curve.append(hrow)
        curve.append(label("Arrastra los puntos · doble clic agrega uno · clic derecho lo quita",
                           ["small-dim"]))
        self.fan_stack.add_named(curve, "curve")

        fixed = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, valign=Gtk.Align.CENTER)
        self.fixed_scale, self.fixed_spin, _ = self._slider(fixed, "Velocidad fija", "%")
        self.fixed_scale.set_range(0, 100)
        self.fixed_spin.set_range(0, 100)
        self.fan_stack.add_named(fixed, "fixed")
        right.append(self.fan_stack)
        self.fan_live = label("", ["small-dim", "mono"])
        right.append(self.fan_live)
        cols.append(right)

        self.mode_btns["auto"].set_active(True)
        self._refresh_profile_model()

    def _slider(self, parent, title, unit):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        top = Gtk.Box(spacing=8)
        top.append(label(title, ["spec-key"], hexpand=True))
        adj = Gtk.Adjustment(lower=0, upper=100, step_increment=1, page_increment=10)
        spin = Gtk.SpinButton(adjustment=adj, digits=0, numeric=True, width_chars=6)
        spin.update_property([Gtk.AccessibleProperty.LABEL], [title])
        top.append(spin)
        top.append(label(unit, ["spec-key"]))
        box.append(top)
        scale = Gtk.Scale(adjustment=adj, draw_value=False, hexpand=True)
        scale.update_property([Gtk.AccessibleProperty.LABEL], [title])
        box.append(scale)
        parent.append(box)
        return scale, spin, box

    # --- límites y valores ---
    def set_limits(self, lim, sample: Sample | None):
        self.lim = lim
        if lim.power_min is not None:
            self.power_scale.set_range(lim.power_min, lim.power_max)
            self.power_scale.clear_marks()
            if lim.power_default:
                self.power_scale.add_mark(lim.power_default, Gtk.PositionType.BOTTOM,
                                          f"Fábrica {lim.power_default:.0f}")
            self.power_scale.set_value(sample.power_limit if sample and sample.power_limit
                                       else lim.power_default or lim.power_max)
        else:
            self.power_box.set_sensitive(False)
        for scale, rng, box in ((self.core_scale, lim.core_offset, self.core_box),
                                (self.mem_scale, lim.mem_offset, self.mem_box)):
            if rng:
                cur, lo, hi = rng
                scale.set_range(lo, hi)
                scale.clear_marks()
                scale.add_mark(0, Gtk.PositionType.BOTTOM, "0")
                scale.set_value(cur)
            else:
                box.set_sensitive(False)
                box.set_tooltip_text("No soportado por este driver o tarjeta")
        self.curve.fan_min = lim.fan_min
        self.fixed_scale.set_range(lim.fan_min, lim.fan_max)
        self._load_active()

    def _load_active(self):
        try:
            with open(ACTIVE_FILE) as f:
                data = json.load(f)
            p = data.get("gpus", {}).get(self.win.static.uuid)
            if p:
                self.load_profile(Profile.from_dict(p), keep_hw=False)
                self.status.set_label(f"Perfil aplicado: {p.get('name', '?')}")
                return
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        self.curve.set_points(self.profiles[0].fan_curve if self.profiles else [(30, 30), (80, 100)])
        self.hyst.set_value(3)

    def load_profile(self, p: Profile, keep_hw=False):
        self._loading = True
        if p.power_limit is not None:
            self.power_scale.set_value(p.power_limit)
        elif getattr(self, "lim", None) and self.lim.power_default:
            self.power_scale.set_value(self.lim.power_default)
        self.core_scale.set_value(p.core_offset)
        self.mem_scale.set_value(p.mem_offset)
        self.mode_btns.get(p.fan_mode, self.mode_btns["auto"]).set_active(True)
        self.fixed_scale.set_value(p.fan_fixed)
        self.curve.set_points(p.fan_curve)
        self.hyst.set_value(p.hysteresis)
        self.boot_switch.set_active(p.apply_on_boot)
        self._loading = False

    def current_profile(self, name: str | None = None) -> Profile:
        mode = next(k for k, b in self.mode_btns.items() if b.get_active())
        lim = getattr(self, "lim", None)
        power = None
        if lim and lim.power_min is not None:
            power = round(self.power_scale.get_value())
        sel = self.profile_dd.get_selected() - 1
        default_name = self.profiles[sel].name if 0 <= sel < len(self.profiles) else "Personalizado"
        return Profile(name=name or default_name, power_limit=power,
                       core_offset=int(self.core_scale.get_value()),
                       mem_offset=int(self.mem_scale.get_value()),
                       fan_mode=mode, fan_fixed=int(self.fixed_scale.get_value()),
                       fan_curve=self.curve.get_points(), hysteresis=int(self.hyst.get_value()),
                       apply_on_boot=self.boot_switch.get_active())

    # --- perfiles de usuario ---
    def _refresh_profile_model(self, select: int | None = None):
        self._loading = True
        self.profile_model.splice(0, self.profile_model.get_n_items(),
                                  ["Ajustes actuales"] + [p.name for p in self.profiles])
        self.profile_dd.set_selected(select + 1 if select is not None else 0)
        self._loading = False

    def _profile_selected(self, dd, _pspec):
        if self._loading:
            return
        i = dd.get_selected() - 1
        if 0 <= i < len(self.profiles):
            self.load_profile(self.profiles[i])

    def _save_as(self, *_):
        dialog = Adw.AlertDialog(heading="Guardar perfil", body="Nombre del perfil:")
        entry = Gtk.Entry(text=self.current_profile().name, activates_default=True)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancelar")
        dialog.add_response("save", "Guardar")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")

        def done(d, response):
            name = entry.get_text().strip()[:40]
            if response != "save" or not name:
                return
            prof = self.current_profile(name)
            idx = next((i for i, p in enumerate(self.profiles) if p.name == name), None)
            if idx is None:
                self.profiles.append(prof)
                idx = len(self.profiles) - 1
            else:
                self.profiles[idx] = prof
            save_user_profiles(self.profiles)
            self._refresh_profile_model(idx)
            self.win.toast(f"Perfil «{name}» guardado")

        dialog.connect("response", done)
        dialog.present(self.win)

    def _delete_profile(self, *_):
        i = self.profile_dd.get_selected() - 1
        if not (0 <= i < len(self.profiles)):
            self.win.toast("Elige un perfil guardado para eliminarlo")
            return
        name = self.profiles.pop(i).name
        save_user_profiles(self.profiles)
        self._refresh_profile_model()
        self.win.toast(f"Perfil «{name}» eliminado")

    def _mode_changed(self, btn):
        if btn.get_active():
            mode = next(k for k, b in self.mode_btns.items() if b is btn)
            self.fan_stack.set_visible_child_name(mode)

    # --- aplicar ---
    def _apply(self):
        prof = self.current_profile()
        lim = self.lim
        try:
            validate(prof, (lim.power_min, lim.power_max) if lim.power_min is not None else None,
                     lim.core_offset[1:] if lim.core_offset else None,
                     lim.mem_offset[1:] if lim.mem_offset else None)
        except ValidationError as e:
            self.win.toast(str(e))
            return
        payload = json.dumps({"gpu": self.win.static.uuid, "profile": prof.to_dict()})
        self.win.run_helper(["apply"], payload, f"Perfil «{prof.name}» aplicado",
                            lambda: self.status.set_label(f"Perfil aplicado: {prof.name}"))

    def _reset(self):
        self.win.run_helper(["reset", self.win.static.uuid], None, "Valores de fábrica restaurados",
                            self._after_reset)

    def _after_reset(self):
        lim = self.lim
        self.load_profile(Profile(name="Fábrica", power_limit=lim.power_default, fan_mode="auto"))
        self.status.set_label("Valores de fábrica")

    def show_errors(self):
        st = read_status().get("gpus", {}).get(self.win.static.uuid)
        if st and st.get("errors"):
            self.status.set_label("Errores al aplicar: " + "; ".join(st["errors"]))
            self.status.set_css_classes(["err-text"])
        else:
            self.status.set_css_classes(["small-dim"])

    def update(self, x: Sample):
        fan = x.fan_percent[0] if x.fan_percent else None
        self.curve.set_live(x.temp, fan)
        self.auto_big.set_label(fmt(fan, " %"))
        self.fan_live.set_label(
            f"Ahora: {fmt(x.temp, ' °C')} · ventilador {fmt(fan, '%')} "
            f"(objetivo {fmt(x.fan_target[0] if x.fan_target else None, '%')})")


# --- Página: Procesos ----------------------------------------------------
class ProcessesPage(Gtk.ScrolledWindow):
    def __init__(self, win: MainWindow):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.win = win
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_top=20, margin_bottom=20, margin_start=24, margin_end=24)
        self.set_child(root)
        box, _ = panel("Procesos usando la GPU", spacing=4)
        head = self._row("PID", "Nombre", "Tipo", "VRAM", header=True)
        box.append(head)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.list)
        box.append(label("C = cómputo (CUDA) · G = gráfico (Vulkan/OpenGL). Algunos procesos de "
                         "otros usuarios pueden no mostrarse sin permisos.", ["small-dim"], wrap=True))
        root.append(box)
        self._last = 0.0

    def _row(self, pid, name, kind, mem, header=False):
        r = Gtk.Box(spacing=12, css_classes=["proc-row"])
        css = ["spec-key"] if header else ["mono"]
        r.append(label(pid, css, width_chars=8))
        r.append(label(name, ["spec-key"] if header else [], hexpand=True, ellipsize=Pango.EllipsizeMode.END))
        r.append(label(kind, css, width_chars=5))
        r.append(label(mem, css, xalign=1, width_chars=10))
        return r

    def update(self, force=False):
        now = time.monotonic()
        if not force and now - self._last < 2:
            return
        self._last = now
        procs = self.win.backend.processes(self.win.gpu_index)
        child = self.list.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.list.remove(child)
            child = nxt
        if not procs:
            self.list.append(label("Ningún proceso está usando la GPU.", ["tile-sub"],
                                   margin_top=12, margin_bottom=12))
        for pid, mem, kind in procs:
            self.list.append(self._row(str(pid), proc_name(pid), kind, f"{mem / 1048576:.0f} MB"))


# --- Ventana -------------------------------------------------------------
class MainWindow(Adw.ApplicationWindow):
    PAGES = (("summary", "Resumen", "computer-symbolic"),
             ("sensors", "Sensores", "power-profile-balanced-symbolic"),
             ("control", "Control y OC", "preferences-system-symbolic"),
             ("procs", "Procesos", "view-list-symbolic"))

    def __init__(self, app, backend):
        super().__init__(application=app, title="GPU Control", default_width=1280, default_height=820)
        self.add_css_class("gpu")
        self.backend = backend
        self.gpu_index = 0
        self.history = History()
        self.last_sample: Sample | None = None
        self.csv_file = None
        self.csv_writer = None
        self.session_start = time.monotonic()

        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        title = Gtk.Box(spacing=10)
        icon = Gtk.Image.new_from_icon_name(APP_ID)
        icon.set_pixel_size(22)
        title.append(icon)
        title.append(label("GPU Control", ["section-title"]))
        header.set_title_widget(title)

        self.gpu_dd = Gtk.DropDown(model=Gtk.StringList.new(
            [f"[{i}] {backend.static(i).name} — {backend.static(i).bus_id}" for i in range(backend.count())]))
        self.gpu_dd.update_property([Gtk.AccessibleProperty.LABEL], ["GPU"])
        self.gpu_dd.connect("notify::selected", self._gpu_changed)
        header.pack_start(self.gpu_dd)
        self.live = label("", ["pill", "ok"])
        header.pack_end(self.live)
        view.add_top_bar(header)

        body = Gtk.Box()
        side = Gtk.ListBox(css_classes=["sidebar", "navigation-sidebar"], selection_mode=Gtk.SelectionMode.SINGLE)
        side.set_size_request(200, -1)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, hexpand=True)
        self.summary = SummaryPage(self)
        self.sensors = SensorsPage(self)
        self.control = ControlPage(self)
        self.procs = ProcessesPage(self)
        pages = (self.summary, self.sensors, self.control, self.procs)
        for (key, text, icon_name), page in zip(self.PAGES, pages, strict=True):
            self.stack.add_named(page, key)
            row = Gtk.ListBoxRow()
            rb = Gtk.Box(spacing=10)
            rb.append(Gtk.Image.new_from_icon_name(icon_name))
            rb.append(label(text))
            row.set_child(rb)
            row.page_key = key
            side.append(row)
        side.connect("row-selected", lambda lb, row: row and self.stack.set_visible_child_name(row.page_key))
        side.select_row(side.get_row_at_index(0))
        body.append(side)
        body.append(self.stack)
        view.set_content(body)

        self.statusbar = label("", ["statusbar", "mono"])
        view.add_bottom_bar(self.statusbar)
        self.toasts.set_child(view)
        self.set_content(self.toasts)

        self._load_gpu(0)
        self._timer = GLib.timeout_add(SAMPLE_MS, self._tick)
        self.connect("close-request", self._on_close)

    # --- datos ---
    def _load_gpu(self, i: int):
        self.gpu_index = i
        self.history = History()
        self.static = self.backend.static(i)
        self.summary.set_static(self.static)
        self._tick()
        self.control.set_limits(self.backend.limits(i), self.last_sample)
        self.control.show_errors()

    def _gpu_changed(self, dd, _pspec):
        i = dd.get_selected()
        if 0 <= i < self.backend.count() and i != self.gpu_index:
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
        elif page == "procs":
            self.procs.update()
        if self.csv_writer:
            self._csv_row(x)
        s = self.static
        mode = "SIMULADO" if self.backend.mock else "NVML"
        self.live.set_label(f"{mode} · {SAMPLE_MS} ms")
        up = int(time.monotonic() - self.session_start)
        self.statusbar.set_label(
            f"Wayland · NVML {s.nvml} · Driver {s.driver} · "
            f"{'Persistencia ON' if s.persistence else 'Persistencia OFF'}"
            f"{' · ● grabando CSV' if self.csv_writer else ''}"
            f"   ·   Sesión {up // 3600:02d}:{up % 3600 // 60:02d}:{up % 60:02d}")
        return True

    # --- CSV ---
    def toggle_csv(self, on: bool):
        if on and not self.csv_writer:
            folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOCUMENTS) or GLib.get_home_dir()
            path = os.path.join(folder, f"gpu-control-{dt.datetime.now():%Y%m%d-%H%M%S}.csv")
            try:
                # se queda abierto mientras se graba; se cierra al parar o al salir (_on_close)
                self.csv_file = open(path, "w", newline="")  # noqa: SIM115
            except OSError as e:
                self.toast(f"No se pudo crear el CSV: {e.strerror}")
                return
            self.csv_writer = csv.writer(self.csv_file)
            self.csv_writer.writerow(["fecha", "temp_c", "uso_gpu_pct", "uso_mem_ctrl_pct", "vram_mb",
                                      "potencia_w", "limite_w", "nucleo_mhz", "memoria_mhz", "video_mhz",
                                      "ventilador_pct", "pstate", "limitado_por"])
            self.toast(f"Grabando en {path}")
        elif not on and self.csv_writer:
            name = self.csv_file.name
            self.csv_file.close()
            self.csv_file = self.csv_writer = None
            self.toast(f"CSV guardado: {name}")

    def _csv_row(self, x: Sample):
        self.csv_writer.writerow([dt.datetime.now().isoformat(timespec="milliseconds"), x.temp, x.gpu_util,
                                  x.mem_ctrl_util, x.vram_used_mb, x.power, x.power_limit, x.clock_core,
                                  x.clock_mem, x.clock_video, x.fan_percent[0] if x.fan_percent else "",
                                  x.pstate, "|".join(x.reasons)])

    # --- reporte ---
    def report(self) -> str:
        s, x = self.static, self.last_sample
        lines = [f"GPU Control {__version__} — reporte {dt.datetime.now():%Y-%m-%d %H:%M}", ""]
        for k, v in vars(s).items():
            lines.append(f"{k:>18}: {v}")
        if x:
            lines += ["", "Lectura actual:"]
            for k, v in vars(x).items():
                if k != "t":
                    lines.append(f"{k:>18}: {v}")
        return "\n".join(lines) + "\n"

    def copy_report(self):
        self.get_clipboard().set_content(Gdk.ContentProvider.new_for_bytes(
            "text/plain;charset=utf-8", GLib.Bytes.new(self.report().encode())))
        self.toast("Información copiada al portapapeles")

    def export_report(self):
        dialog = Gtk.FileDialog(title="Exportar reporte", initial_name="gpu-control-reporte.txt")

        def done(d, res):
            try:
                f = d.save_finish(res)
            except GLib.Error:
                return
            with open(f.get_path(), "w") as out:
                out.write(self.report())
            self.toast(f"Reporte guardado en {f.get_path()}")

        dialog.save(self, None, done)

    # --- helper con privilegios ---
    def run_helper(self, args, stdin_text, ok_msg, on_ok):
        if self.backend.mock:
            self.toast(f"(simulado) {ok_msg}")
            on_ok()
            return
        if not shutil.which("pkexec"):
            self.toast("Falta pkexec (paquete polkit)")
            return
        if not os.path.exists(HELPER):
            self.toast("El helper no está instalado; instala el paquete gpu-control")
            return
        flags = Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE
        if stdin_text is not None:
            flags |= Gio.SubprocessFlags.STDIN_PIPE
        try:
            proc = Gio.Subprocess.new(["pkexec", HELPER, *args], flags)
        except GLib.Error as e:
            self.toast(f"No se pudo ejecutar pkexec: {e.message}")
            return

        def done(p, res):
            try:
                _, out, err = p.communicate_utf8_finish(res)
            except GLib.Error as e:
                self.toast(f"Error: {e.message}")
                return
            if p.get_exit_status() in (126, 127):
                self.toast("Autenticación cancelada")
                return
            try:
                result = json.loads((out or "").strip().splitlines()[-1])
            except (ValueError, IndexError):
                result = {"ok": False, "error": (err or "sin respuesta").strip()}
            if result.get("ok"):
                self.toast(ok_msg)
                on_ok()
                GLib.timeout_add(1500, lambda: (self.control.show_errors(), False)[1])
            else:
                self.toast(f"No se aplicó: {result.get('error')}")

        proc.communicate_utf8_async(stdin_text, None, done)

    def toast(self, text: str):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=4))

    def _on_close(self, *_):
        GLib.source_remove(self._timer)
        if self.csv_file:
            self.csv_file.close()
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
        here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
        if os.path.isdir(here):
            theme.add_search_path(here)

    def do_activate(self):
        win = self.props.active_window
        if win:
            win.present()
            return
        try:
            self.backend = self.backend or open_backend()
            if self.backend.count() == 0:
                raise RuntimeError("No se detectó ninguna GPU NVIDIA")
            win = MainWindow(self, self.backend)
        except Exception as e:
            win = Adw.ApplicationWindow(application=self, title="GPU Control", default_width=640,
                                        default_height=420)
            page = Adw.StatusPage(icon_name="dialog-warning-symbolic", title="No se pudo leer la GPU",
                                  description=f"{e}\n\nRevisa que el driver NVIDIA esté cargado "
                                              "(nvidia-utils instalado y `nvidia-smi` funcionando).")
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
    if not os.environ.get("WAYLAND_DISPLAY"):
        print("GPU Control requiere una sesión Wayland (WAYLAND_DISPLAY no está definido).", file=sys.stderr)
        return 1
    return App().run(argv or sys.argv)
