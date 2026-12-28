"""Página «Sensores»: historial en vivo y grabación a CSV."""
from __future__ import annotations

import time
from collections import deque
from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, Pango

from .backend import Sample
from .common import badge, fmt, label, page_box, page_header
from .i18n import tr
from .widgets import ACCENT, BLUE, ORANGE, PINK, VIOLET, LineChart

if TYPE_CHECKING:
    from .app import MainWindow


SAMPLE_MS = 500
HISTORY_SECONDS = 30 * 60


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


class SensorsPage(Gtk.ScrolledWindow):
    WINDOWS = (("1 min", 60), ("5 min", 300), ("30 min", 1800))

    def __init__(self, win: MainWindow):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.win = win
        self.window_s = 300
        root = page_box(14)
        self.set_child(root)
        root.append(self._build_toolbar())
        root.append(self._build_charts())
        root.append(self._build_tiles())

    def set_layout(self, layout: str) -> None:
        for chart, _val, _unit in self.charts.values():
            chart.set_content_height(130 if layout == "wide" else 92)

    def _build_toolbar(self) -> Gtk.Box:
        bar = Gtk.Box(spacing=10)
        bar.append(page_header(tr("Sensores"), tr("Historial en vivo de la tarjeta"), "gpuc-sensors-symbolic"))
        seg = Gtk.Box(css_classes=["linked"], valign=Gtk.Align.CENTER)
        first = None
        for text, secs in self.WINDOWS:
            b = Gtk.ToggleButton(label=text, group=first, active=secs == self.window_s)
            b.connect("toggled", self._window_changed, secs)
            first = first or b
            seg.append(b)
        bar.append(seg)
        self.rec = Gtk.ToggleButton(valign=Gtk.Align.CENTER)
        self.rec.set_child(Adw.ButtonContent(icon_name="gpuc-record-symbolic", label=tr("Grabar CSV")))
        self.rec.connect("toggled", lambda b: self.win.toggle_csv(b.get_active()))
        bar.append(self.rec)
        return bar

    def _build_charts(self) -> Gtk.Grid:
        grid = Gtk.Grid(column_spacing=12, row_spacing=12, column_homogeneous=True)
        self.charts = {}
        specs = [
            ("temp", tr("Temperatura"), ORANGE, "°C", 100, "gpuc-temp-symbolic", "orange"),
            ("clock", tr("Reloj del núcleo"), ACCENT, "MHz", None, "gpuc-clock-symbolic", "accent"),
            ("power", tr("Consumo"), PINK, "W", None, "gpuc-power-symbolic", "pink"),
            ("fan", tr("Ventilador"), VIOLET, "%", 100, "gpuc-fan-symbolic", "violet"),
            ("util", tr("Uso de GPU"), ACCENT, "%", 100, "gpuc-util-symbolic", "accent"),
            ("vram", tr("VRAM usada"), BLUE, "MB", None, "gpuc-vram-symbolic", "blue"),
        ]
        for i, (key, title, color, unit, fixed, icon_name, kind) in enumerate(specs):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["panel"])
            head = Gtk.Box(spacing=10)
            head.append(badge(icon_name, kind, 14, ["small-badge"]))
            head.append(label(title, ["section-title"], hexpand=True))
            val = label("—", ["chart-value"])
            head.append(val)
            card.append(head)
            chart = LineChart(color, unit, fixed)
            card.append(chart)
            grid.attach(card, i % 2, i // 2, 1, 1)
            self.charts[key] = (chart, val, unit)
        return grid

    def _build_tiles(self) -> Gtk.FlowBox:
        tiles = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                            min_children_per_line=2, max_children_per_line=6,
                            column_spacing=10, row_spacing=10)
        self.tiles = {}
        for key, title, icon_name, kind in (
                ("memctl", tr("Controlador de memoria"), "gpuc-vram-symbolic", "blue"),
                ("pstate", "P-State", "gpuc-pstate-symbolic", "accent"),
                ("link", tr("Enlace PCIe"), "gpuc-link-symbolic", "violet"),
                ("rx", "PCIe RX", "gpuc-rx-symbolic", "blue"),
                ("tx", "PCIe TX", "gpuc-tx-symbolic", "pink"),
                ("codec", tr("Codificador / Decodificador"), "gpuc-codec-symbolic", "orange")):
            t = Gtk.Box(spacing=10, css_classes=["tile"])
            t.append(badge(icon_name, kind, 14, ["small-badge"]))
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
            col.append(label(title, ["tile-title"], ellipsize=Pango.EllipsizeMode.END))
            v = label("—", ["big-value"])
            col.append(v)
            t.append(col)
            self.tiles[key] = v
            tiles.append(t)
        return tiles

    def _window_changed(self, btn, secs):
        if btn.get_active():
            self.window_s = secs
            self.redraw()

    def redraw(self):
        h, now, s = self.win.history, time.monotonic(), self.win.static
        last = self.win.last_sample
        lim = last.power_limit if last else None
        data = {
            "temp": (h.get("temp"), s.temp_slowdown, tr("reducción")),
            "clock": (h.get("clock"), None, ""),
            "power": (h.get("power"), lim, tr("límite")),
            "fan": (h.get("fan"), None, ""),
            "util": (h.get("util"), None, ""),
            "vram": (h.get("vram"), s.mem_total_mb, "total"),
        }
        for key, (pts, limit, llabel) in data.items():
            chart, val, unit = self.charts[key]
            if key == "clock" and s.clock_max_core:
                chart.fixed_max = LineChart.nice_ceil(s.clock_max_core * 1.05)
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
