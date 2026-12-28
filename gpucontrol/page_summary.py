"""Página «Resumen»: medidores, especificaciones y relojes."""
from __future__ import annotations

from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango

from . import APP_ID
from .backend import Sample, StaticInfo
from .common import (badge, clear, fan_count_text, fan_tooltip, fmt, icon, icon_button, icon_pill, label,
                     page_box, panel, set_badge, stack_when_narrow, temp_level)
from .i18n import tk, tr
from .widgets import ACCENT, BLUE, ORANGE, PINK, VIOLET, RingGauge

if TYPE_CHECKING:
    from .app import MainWindow


class SummaryPage(Gtk.ScrolledWindow):
    def __init__(self, win: MainWindow):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.win = win
        self.spec_values: dict[str, Gtk.Label] = {}
        self._limiter_state: tuple[str, str] | None = None
        root = page_box()
        self.set_child(root)
        root.append(self._build_hero())
        root.append(self._build_gauges())
        bottom = self.bottom = Gtk.Box(spacing=16)
        bottom.append(self._build_specs())
        bottom.append(self._build_clocks())
        root.append(bottom)

    def set_layout(self, layout: str) -> None:
        side, image = (84, 64) if layout == "wide" else (60, 46)
        self.glow.set_size_request(side, side)
        self.app_icon.set_pixel_size(image)
        for g in self.gauges:
            g.set_layout(layout)
        stack_when_narrow(self.bottom, layout)

    def _build_hero(self) -> Gtk.Box:
        head = Gtk.Box(spacing=20, css_classes=["hero"])
        logo = Gtk.Overlay()
        glow = self.glow = Gtk.Box(css_classes=["hero-glow"])
        logo.set_child(glow)
        app_icon = self.app_icon = icon(APP_ID)
        app_icon.set_halign(Gtk.Align.CENTER)
        app_icon.set_valign(Gtk.Align.CENTER)
        logo.add_overlay(app_icon)
        head.append(logo)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True, valign=Gtk.Align.CENTER)
        self.kicker = label("", ["kicker"])
        self.title = label("", ["gpu-title"], ellipsize=Pango.EllipsizeMode.END)
        self.pills = Adw.WrapBox(child_spacing=6, line_spacing=4, margin_top=4)
        col.append(self.kicker)
        col.append(self.title)
        col.append(self.pills)
        head.append(col)
        btns = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        copy = icon_button(tr("Copiar info"), "gpuc-copy-symbolic", ["big-button"])
        copy.connect("clicked", lambda *_: self.win.copy_report())
        export = icon_button(tr("Exportar reporte"), "gpuc-export-symbolic", ["big-button", "suggested-action"])
        export.connect("clicked", lambda *_: self.win.export_report())
        btns.append(copy)
        btns.append(export)
        head.append(btns)
        return head

    def _build_gauges(self) -> Gtk.Grid:
        gauges = Gtk.Grid(column_spacing=12, column_homogeneous=True)
        self.g_temp = RingGauge(tr("Temperatura"), ORANGE, "gpuc-temp-symbolic")
        self.g_util = RingGauge(tr("Uso GPU"), ACCENT, "gpuc-util-symbolic")
        self.g_vram = RingGauge("VRAM", BLUE, "gpuc-vram-symbolic")
        self.g_power = RingGauge(tr("Consumo"), PINK, "gpuc-power-symbolic")
        self.g_fan = RingGauge(tr("Ventilador"), VIOLET, "gpuc-fan-symbolic")
        self.gauges = (self.g_temp, self.g_util, self.g_vram, self.g_power, self.g_fan)
        for i, g in enumerate(self.gauges):
            gauges.attach(g, i, 0, 1, 1)
        return gauges

    def _build_specs(self) -> Gtk.Box:
        specs = panel(tr("Especificaciones"), icon_name="gpuc-chip-symbolic")
        specs.set_hexpand(True)
        self.spec_grid = Gtk.Grid(column_spacing=28, column_homogeneous=True)
        specs.append(self.spec_grid)
        return specs

    def _build_clocks(self) -> Gtk.Box:
        clocks = panel(tr("Relojes"), spacing=14, icon_name="gpuc-clock-symbolic")
        clocks.set_size_request(340, -1)
        self.c_core = self._clock_row(clocks, tr("Núcleo"), "", "gpuc-chip-symbolic")
        self.c_mem = self._clock_row(clocks, tr("Memoria"), "blue", "gpuc-vram-symbolic")
        self.c_vid = self._clock_row(clocks, tr("Video (NVENC/NVDEC)"), "violet", "gpuc-codec-symbolic")
        clocks.append(Gtk.Box(vexpand=True))
        lim = Gtk.Box(spacing=12, css_classes=["limiter"])
        self.limiter_badge = badge("gpuc-idle-symbolic", "idle", 16, ["small-badge"])
        lim.append(self.limiter_badge)
        self.limiter = label("", wrap=True, hexpand=True, valign=Gtk.Align.CENTER)
        lim.append(self.limiter)
        self.limiter_box = lim
        clocks.append(lim)
        return clocks

    def _set_limiter(self, kind: str, icon_name: str, markup: str) -> None:
        # se llama cada muestra: solo se toca la interfaz si el estado cambió
        if self._limiter_state == (kind, markup):
            return
        self._limiter_state = (kind, markup)
        set_badge(self.limiter_badge, icon_name, kind)
        self.limiter_box.set_css_classes(["limiter", kind])
        self.limiter.set_markup(markup)

    def _clock_row(self, parent, name, css, icon_name):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        top = Gtk.Box(spacing=8)
        top.append(icon(icon_name, 14, ["clock-icon"]))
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
        self.static = s
        self.kicker.set_label(f"{s.vendor.upper()} · {s.chip if s.chip != '—' else s.architecture}")
        self.title.set_label(s.name.removeprefix("NVIDIA "))
        clear(self.pills)
        for icon_name, text, css in (
                ("gpuc-chip-symbolic", f"Driver {s.driver}", ""), ("gpuc-compute-symbolic", f"CUDA {s.cuda}", ""),
                ("gpuc-pstate-symbolic", f"VBIOS {s.vbios}", ""), ("gpuc-link-symbolic", s.kernel_module, ""),
                ("gpuc-ok-symbolic" if s.persistence else "gpuc-warn-symbolic",
                 tr("Persistencia ON") if s.persistence else tr("Persistencia OFF"),
                 "ok" if s.persistence else "warn")):
            self.pills.append(icon_pill(icon_name, text, css))

        self._show_specs([
            (tk("Arquitectura"), s.architecture), (tk("Tipo de memoria"), s.mem_type),
            ("Chip", s.chip), (tk("Tamaño"), fmt(s.mem_total_mb, " MB")),
            (tk("Proceso"), s.process), (tk("Ancho de bus"), fmt(s.bus_width, " bit")),
            (tk("Transistores"), s.transistors), (tk("Ancho de banda"), fmt(s.bandwidth_gbs, " GB/s", digits=1)),
            (tk("Tamaño del die"), s.die), (tk("Bus PCIe"), s.pcie_max),
            (tk("Shaders CUDA"), fmt(s.cuda_cores)), ("Bus ID", s.bus_id),
            ("ROPs / TMUs", f"{fmt(s.rops)} / {fmt(s.tmus)}"), ("Device ID", s.device_id),
            ("Tensor / RT cores", f"{fmt(s.tensor)} / {fmt(s.rt)}"), (tk("Subsistema"), s.subsystem),
            (tk("Lanzamiento"), s.release), (tk("Temp. reducción"), fmt(s.temp_slowdown, " °C")),
            (tk("Boost de fábrica"), fmt(s.clock_base_boost, " MHz")),
            (tk("Temp. apagado"), fmt(s.temp_shutdown, " °C")),
        ])

    def _show_specs(self, rows: list[tuple[str, str]]) -> None:
        clear(self.spec_grid)
        self.spec_values.clear()
        for i, (k, v) in enumerate(rows):
            row = Gtk.Box(css_classes=["spec-row"])
            row.append(label(tr(k), ["spec-key"], hexpand=True))
            val = label(tr(v), ["mono"], xalign=1, selectable=True, ellipsize=Pango.EllipsizeMode.END)
            row.append(val)
            self.spec_values[k] = val
            self.spec_grid.attach(row, i % 2, i // 2, 1, 1)

    def update(self, x: Sample):
        s = self.static
        tmax = s.temp_max or s.temp_slowdown or 100
        self.g_temp.set(x.temp / tmax if x.temp is not None else None, fmt(x.temp, "°"),
                        tr("Límite {value}", value=fmt(s.temp_slowdown, "°")))
        self.g_temp.set_level(temp_level(x.temp, s.temp_slowdown))
        self.g_util.set(x.gpu_util / 100 if x.gpu_util is not None else None, fmt(x.gpu_util, "%"),
                        f"P-State P{x.pstate}" if x.pstate is not None else "")
        if x.vram_used_mb is not None and x.vram_total_mb:
            self.g_vram.set(x.vram_used_mb / x.vram_total_mb, f"{100 * x.vram_used_mb / x.vram_total_mb:.0f}%",
                            f"{x.vram_used_mb / 1024:.1f} / {x.vram_total_mb / 1024:.1f} GB")
        else:
            self.g_vram.set(None, "—", "")
        self.g_power.set(x.power / x.power_limit if x.power and x.power_limit else None,
                         fmt(x.power, "W"), tr("Límite {value}", value=fmt(x.power_limit, " W")))
        fan = x.fan_percent[0] if x.fan_percent else None
        self.g_fan.set(fan / 100 if fan is not None else None, fmt(fan, "%"),
                       fan_count_text(len(x.fan_channels)))
        self.g_fan.set_tooltip_text(fan_tooltip(x.fan_channels))

        self._set_clock(self.c_core, x.clock_core, s.clock_max_core,
                        tr("Boost {boost} · Máx {top}", boost=fmt(s.clock_base_boost), top=fmt(s.clock_max_core)))
        eff = tr("{rate} Gbps efectivos", rate=f"{x.clock_mem * 2 / 1000:.1f}") if x.clock_mem else ""
        self._set_clock(self.c_mem, x.clock_mem, s.clock_max_mem, tr("{rate} · Máx {top}",
                                                                     rate=eff, top=fmt(s.clock_max_mem)))
        self._set_clock(self.c_vid, x.clock_video, s.clock_max_core, "")
        self._update_limiter(x)
        if x.pcie_link:
            self.spec_values["Bus PCIe"].set_label(f"{x.pcie_link} @ {s.pcie_max}")

    @staticmethod
    def _set_clock(row, current, maximum, sub: str) -> None:
        value, bar, detail = row
        value.set_label(fmt(current, " MHz"))
        bar.set_fraction(min(1.0, current / maximum) if current and maximum else 0)
        detail.set_label(sub)

    def _update_limiter(self, x: Sample) -> None:
        reasons = [r for r in x.reasons if r != "Inactiva"]
        if "Inactiva" in x.reasons and not reasons:
            self._set_limiter("idle", "gpuc-idle-symbolic", tr("Estado: <b>en reposo</b>"))
        elif reasons:
            self._set_limiter("warn", "gpuc-warn-symbolic",
                              tr("Limitado por: <b>{reasons}</b>",
                                 reasons=GLib.markup_escape_text(", ".join(map(tr, reasons)))))
        else:
            self._set_limiter("ok", "gpuc-ok-symbolic", tr("Limitado por: <b>nada</b> — rinde al máximo"))
