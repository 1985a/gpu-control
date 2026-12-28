"""Página «Procesos»: qué programas usan la GPU."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, ClassVar

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Pango

from .backend import process_name
from .common import badge, clear, icon, icon_pill, label, page_box, page_header, panel
from .i18n import tk, tr

if TYPE_CHECKING:
    from .app import MainWindow


class ProcessesPage(Gtk.ScrolledWindow):
    # tipo de proceso según NVML → (icono, texto, color)
    KINDS: ClassVar[dict[str, tuple[str, str, str]]] = {
        "C": ("gpuc-compute-symbolic", tk("Cómputo"), "violet"),
        "G": ("gpuc-graphics-symbolic", tk("Gráfico"), "blue"),
        "CG": ("gpuc-chip-symbolic", tk("Ambos"), "accent")}

    def __init__(self, win: MainWindow):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.win = win
        root = page_box(12)
        self.set_child(root)
        top = Gtk.Box(spacing=10)
        top.append(page_header(tr("Procesos"), tr("Programas que están usando la GPU ahora"),
                               "gpuc-processes-symbolic"))
        self.count = label("—", ["count-chip"], valign=Gtk.Align.CENTER)
        top.append(self.count)
        root.append(top)
        box = panel(None, spacing=4)
        head = self._row("PID", tr("Nombre"), tr("Tipo"), "VRAM", header=True)
        box.append(head)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.list)
        box.append(label(tr("Cómputo = CUDA · Gráfico = Vulkan/OpenGL · Ambos = los dos. Algunos procesos de "
                            "otros usuarios pueden no mostrarse sin permisos."), ["small-dim"], wrap=True))
        root.append(box)
        self._last = 0.0

    def _row(self, pid, name, kind, mem, header=False):
        r = Gtk.Box(spacing=12, css_classes=["proc-row"] + (["proc-head"] if header else []))
        css = [] if header else ["mono"]
        if header:
            r.append(Gtk.Box(width_request=26))
        else:
            icon_name, _, tone = self.KINDS.get(kind, ("gpuc-chip-symbolic", kind, ""))
            r.append(badge(icon_name, tone, 13, ["small-badge"]))
        r.append(label(pid, css, width_chars=8, valign=Gtk.Align.CENTER))
        r.append(label(name, [] if header else ["proc-name"], hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                       valign=Gtk.Align.CENTER))
        if header or kind not in self.KINDS:
            r.append(label(kind, css, width_chars=10, valign=Gtk.Align.CENTER))
        else:
            icon_name, text, tone = self.KINDS[kind]
            chip = icon_pill(icon_name, tr(text), tone)
            chip.set_size_request(96, -1)
            r.append(chip)
        r.append(label(mem, css, xalign=1, width_chars=10, valign=Gtk.Align.CENTER))
        return r

    def update(self):
        now = time.monotonic()
        if now - self._last < 2:
            return
        self._last = now
        procs = self.win.backend.processes(self.win.gpu_index)
        clear(self.list)
        self.count.set_label(tr("1 proceso") if len(procs) == 1 else tr("{n} procesos", n=len(procs)))
        if not procs:
            empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=20, margin_bottom=20)
            empty.append(icon("gpuc-processes-symbolic", 40, ["empty-icon"]))
            empty.append(label(tr("Ningún proceso está usando la GPU."), ["tile-sub"], xalign=0.5))
            self.list.append(empty)
        for pid, mem, kind in procs:
            self.list.append(self._row(str(pid), process_name(pid), kind, f"{mem / 1048576:.0f} MB"))
