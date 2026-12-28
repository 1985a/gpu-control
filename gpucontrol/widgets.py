"""Widgets dibujados con cairo: medidor circular, gráfica en vivo y editor de curva."""
from __future__ import annotations

import math

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gtk, Pango, PangoCairo

from .i18n import tr


def rgb(hexstr: str, a: float = 1.0) -> tuple[float, float, float, float]:
    h = hexstr.lstrip("#")
    return (int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255, a)


ACCENT = "#3ddc97"
ORANGE = "#ffb454"
BLUE = "#6aa8ff"
PINK = "#f472b6"
VIOLET = "#a78bfa"
RED = "#f87171"
GRID = rgb("#252b34")
MUTED = rgb("#8b95a3")
TEXT = rgb("#e8ecf1")
BG_DEEP = rgb("#0e1014")
# clase CSS de cada color (definidas en style.CSS) para teñir iconos con el color de su dato
TONE = {ACCENT: "tone-accent", ORANGE: "tone-orange", BLUE: "tone-blue", PINK: "tone-pink",
        VIOLET: "tone-violet", RED: "tone-red"}


def draw_text(cr, x, y, text, size=8.5, color=MUTED, align="left", valign="center", bold=False):
    layout = PangoCairo.create_layout(cr)
    fd = Pango.FontDescription.from_string(f"JetBrains Mono,DejaVu Sans Mono,monospace {size}")
    if bold:
        fd.set_weight(Pango.Weight.SEMIBOLD)
    layout.set_font_description(fd)
    layout.set_text(text, -1)
    w, h = layout.get_pixel_size()
    if align == "right":
        x -= w
    elif align == "center":
        x -= w / 2
    if valign == "center":
        y -= h / 2
    elif valign == "bottom":
        y -= h
    cr.set_source_rgba(*color)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, layout)


class RingGauge(Gtk.Box):
    """Anillo con el valor al centro; icono, título y subtítulo a la derecha."""

    def __init__(self, title: str, color: str, icon_name: str | None = None):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.add_css_class("tile")
        self.add_css_class("gauge")
        self.color = rgb(color)
        self.frac: float | None = None

        overlay = Gtk.Overlay()
        self.area = Gtk.DrawingArea(content_width=78, content_height=78)
        self.area.set_draw_func(self._draw)
        overlay.set_child(self.area)
        self.value = Gtk.Label(label="—", css_classes=["ring-value"])
        overlay.add_overlay(self.value)
        self.append(overlay)

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, valign=Gtk.Align.CENTER)
        head = Gtk.Box(spacing=6)
        if icon_name:
            im = Gtk.Image.new_from_icon_name(icon_name)
            im.set_pixel_size(14)
            im.add_css_class(TONE.get(color, "tone-accent"))  # el icono toma el color de su medidor
            head.append(im)
        head.append(Gtk.Label(label=title, xalign=0, css_classes=["tile-title"], ellipsize=Pango.EllipsizeMode.END))
        col.append(head)
        self.sub = Gtk.Label(label="", xalign=0, css_classes=["tile-sub"], ellipsize=3, max_width_chars=16)
        col.append(self.sub)
        self.append(col)
        self.texts = (head, self.sub)
        self.update_property([Gtk.AccessibleProperty.LABEL], [title])

    def set(self, frac: float | None, text: str, sub: str = "") -> None:
        self.frac = None if frac is None else max(0.0, min(1.0, frac))
        self.value.set_label(text)
        self.sub.set_label(sub)
        self.area.queue_draw()

    def set_layout(self, layout: str) -> None:
        """En ventanas estrechas el texto va debajo del anillo, centrado."""
        narrow = layout == "narrow"
        side = 78 if layout == "wide" else 66
        self.area.set_content_width(side)
        self.area.set_content_height(side)
        self.set_orientation(Gtk.Orientation.VERTICAL if narrow else Gtk.Orientation.HORIZONTAL)
        self.set_spacing({"wide": 12, "compact": 8, "narrow": 4}[layout])
        for w in self.texts:
            w.set_halign(Gtk.Align.CENTER if narrow else Gtk.Align.FILL)

    def set_level(self, level: str) -> None:
        """Tiñe la tarjeta: '' normal, 'warn' cerca del límite, 'fail' en el límite."""
        for k in ("warn", "fail"):
            if k == level:
                self.add_css_class(k)
            else:
                self.remove_css_class(k)

    def _draw(self, area, cr, w, h):
        r = min(w, h) / 2 - 7
        cx, cy = w / 2, h / 2
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_width(8)
        cr.set_source_rgba(*GRID)
        cr.arc(cx, cy, r, 0, 2 * math.pi)
        cr.stroke()
        if not self.frac:
            return
        start = -math.pi / 2
        end = start + 2 * math.pi * self.frac
        # halo suave debajo del arco
        cr.set_line_width(13)
        cr.set_source_rgba(*self.color[:3], 0.13)
        cr.arc(cx, cy, r, start, end)
        cr.stroke()
        # arco con degradado: más claro al principio, color pleno al final
        grad = cairo.LinearGradient(cx, cy - r, cx, cy + r)
        grad.add_color_stop_rgba(0, *self.color[:3], 1.0)
        grad.add_color_stop_rgba(1, *self.color[:3], 0.65)
        cr.set_source(grad)
        cr.set_line_width(8)
        cr.arc(cx, cy, r, start, end)
        cr.stroke()


class LineChart(Gtk.DrawingArea):
    """Gráfica de una serie en una ventana de tiempo, con línea de límite opcional."""

    def __init__(self, color: str, unit: str, fixed_max: float | None = None, height: int = 130):
        super().__init__(content_height=height, hexpand=True)
        self.color = rgb(color)
        self.unit = unit
        self.fixed_max = fixed_max
        self.points: list[tuple[float, float]] = []
        self.now = 0.0
        self.window = 300.0
        self.limit: float | None = None
        self.limit_label = ""
        self.set_draw_func(self._draw)

    def set_data(self, points, now: float, window: float, limit: float | None = None,
                 limit_label: str = "") -> None:
        self.points, self.now, self.window = points, now, window
        self.limit, self.limit_label = limit, limit_label
        self.queue_draw()

    @staticmethod
    def nice_ceil(v: float) -> float:
        if v <= 0:
            return 1
        exp = 10 ** math.floor(math.log10(v))
        for m in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
            if v <= m * exp:
                return m * exp
        return 10 * exp

    def _draw(self, area, cr, w, h):
        left, right, top, bottom = 44, 8, 8, 8
        pw, ph = w - left - right, h - top - bottom
        values = [v for t, v in self.points if t >= self.now - self.window]
        ymax = self.fixed_max or self.nice_ceil(max([*values, self.limit or 0, 1]) * 1.1)

        cr.set_line_width(1)
        for i in range(5):
            y = top + ph * i / 4
            cr.set_source_rgba(*GRID)
            cr.move_to(left, y + 0.5)
            cr.line_to(w - right, y + 0.5)
            cr.stroke()
            val = ymax * (1 - i / 4)
            draw_text(cr, left - 6, y, f"{val:.0f}", align="right")

        def xy(t, v):
            return (left + (t - (self.now - self.window)) / self.window * pw,
                    top + ph * (1 - min(v, ymax) / ymax))

        if self.limit:
            _, ly = xy(self.now, self.limit)
            cr.set_source_rgba(*rgb(RED, 0.75))
            cr.set_dash([6, 5])
            cr.move_to(left, ly)
            cr.line_to(w - right, ly)
            cr.stroke()
            cr.set_dash([])
            if self.limit_label:
                draw_text(cr, w - right - 4, ly - 8, self.limit_label, color=rgb(RED, 0.9), align="right")

        pts = [xy(t, v) for t, v in self.points if t >= self.now - self.window - 2]
        if len(pts) < 2:
            draw_text(cr, left + pw / 2, top + ph / 2, tr("Recolectando datos…"), align="center")
            return
        cr.save()
        cr.rectangle(left, top, pw, ph)
        cr.clip()
        cr.move_to(pts[0][0], top + ph)
        for x, y in pts:
            cr.line_to(x, y)
        cr.line_to(pts[-1][0], top + ph)
        cr.close_path()
        fill = cairo.LinearGradient(0, top, 0, top + ph)
        fill.add_color_stop_rgba(0, *self.color[:3], 0.28)
        fill.add_color_stop_rgba(1, *self.color[:3], 0.0)
        cr.set_source(fill)
        cr.fill()
        cr.set_line_width(2)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.move_to(*pts[0])
        for p in pts[1:]:
            cr.line_to(*p)
        cr.set_source_rgba(*self.color)
        cr.stroke()
        cr.restore()
        # punto en el valor actual, con halo
        x, y = pts[-1]
        cr.arc(x, y, 6, 0, 2 * math.pi)
        cr.set_source_rgba(*self.color[:3], 0.2)
        cr.fill()
        cr.arc(x, y, 3, 0, 2 * math.pi)
        cr.set_source_rgba(*self.color)
        cr.fill()


class FanCurveEditor(Gtk.DrawingArea):
    """Editor de curva: arrastra puntos, doble clic agrega, clic derecho elimina."""

    T_MIN, T_MAX = 20, 100
    MARGIN = (40, 14, 14, 26)  # izquierda, derecha, arriba, abajo

    def __init__(self):
        super().__init__(content_height=240, hexpand=True, vexpand=True, focusable=True)
        self.points: list[list[int]] = []
        self.drag_index: int | None = None
        self.hover_index: int | None = None
        self.current_temp: float | None = None
        self.current_fan: float | None = None
        self.fan_min = 0
        self.set_draw_func(self._draw)
        self.set_tooltip_text(tr("Arrastra los puntos · doble clic agrega uno · clic derecho lo quita"))
        self.update_property([Gtk.AccessibleProperty.LABEL], [tr("Editor de curva del ventilador")])

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.add_controller(drag)

        click = Gtk.GestureClick(button=0)
        click.connect("pressed", self._clicked)
        self.add_controller(click)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        self.add_controller(motion)
        self._drag_start = (0.0, 0.0)

    # --- geometría ---
    def _plot(self):
        w, h = self.get_width(), self.get_height()
        left, right, top, bottom = self.MARGIN
        return left, top, w - left - right, h - top - bottom

    def to_xy(self, temp, pct):
        left, top, pw, ph = self._plot()
        return (left + (temp - self.T_MIN) / (self.T_MAX - self.T_MIN) * pw, top + ph * (1 - pct / 100))

    def to_tp(self, x, y):
        left, top, pw, ph = self._plot()
        temp = self.T_MIN + (x - left) / pw * (self.T_MAX - self.T_MIN)
        pct = (1 - (y - top) / ph) * 100
        return temp, pct

    def _nearest(self, x, y, radius=14):
        best, best_d = None, radius
        for i, (tp, pp) in enumerate(self.points):
            px, py = self.to_xy(tp, pp)
            d = math.hypot(px - x, py - y)
            if d <= best_d:
                best, best_d = i, d
        return best

    def set_points(self, pts) -> None:
        self.points = [[int(t), int(p)] for t, p in pts]
        self.queue_draw()

    def get_points(self) -> list[tuple[int, int]]:
        return [(t, p) for t, p in self.points]

    def set_live(self, temp, fan) -> None:
        self.current_temp, self.current_fan = temp, fan
        self.queue_draw()

    # --- eventos ---
    def _motion(self, ctrl, x, y):
        i = self._nearest(x, y)
        if i != self.hover_index:
            self.hover_index = i
            self.set_cursor(Gdk.Cursor.new_from_name("grab" if i is not None else "crosshair"))
            self.queue_draw()

    def _drag_begin(self, gesture, x, y):
        self.drag_index = self._nearest(x, y)
        self._drag_start = (x, y)
        if self.drag_index is not None:
            self.set_cursor(Gdk.Cursor.new_from_name("grabbing"))

    def _drag_update(self, gesture, dx, dy):
        i = self.drag_index
        if i is None:
            return
        temp, pct = self.to_tp(self._drag_start[0] + dx, self._drag_start[1] + dy)
        lo = self.points[i - 1][0] + 1 if i > 0 else self.T_MIN
        hi = self.points[i + 1][0] - 1 if i < len(self.points) - 1 else self.T_MAX
        self.points[i] = [round(max(lo, min(hi, temp))), round(max(0, min(100, pct)))]
        self.queue_draw()

    def _drag_end(self, gesture, dx, dy):
        self.drag_index = None
        self.set_cursor(Gdk.Cursor.new_from_name("grab" if self.hover_index is not None else "crosshair"))

    def _clicked(self, gesture, n_press, x, y):
        button = gesture.get_current_button()
        i = self._nearest(x, y)
        if button == Gdk.BUTTON_SECONDARY and i is not None and len(self.points) > 2:
            del self.points[i]
            self.queue_draw()
        elif button == Gdk.BUTTON_PRIMARY and n_press == 2 and i is None and len(self.points) < 12:
            temp, pct = self.to_tp(x, y)
            temp = round(max(self.T_MIN, min(self.T_MAX, temp)))
            if any(p[0] == temp for p in self.points):
                return
            self.points.append([temp, round(max(0, min(100, pct)))])
            self.points.sort()
            self.queue_draw()

    # --- dibujo ---
    def _draw(self, area, cr, w, h):
        self._draw_grid(cr, w, h)
        if self.fan_min:
            self._draw_fan_min(cr)
        if self.current_temp is not None:
            self._draw_current_temp(cr)
        if not self.points:
            return
        self._draw_curve(cr)
        if self.current_temp is not None and self.current_fan is not None:
            x, y = self.to_xy(max(self.T_MIN, min(self.T_MAX, self.current_temp)), self.current_fan)
            cr.arc(x, y, 4, 0, 2 * math.pi)
            cr.set_source_rgba(*rgb(ORANGE))
            cr.fill()

    def _draw_grid(self, cr, w, h):
        left, top, pw, ph = self._plot()
        cr.set_source_rgba(*rgb("#12151a"))
        cr.rectangle(0, 0, w, h)
        cr.fill()
        cr.set_line_width(1)
        for temp in range(self.T_MIN, self.T_MAX + 1, 10):
            x, _ = self.to_xy(temp, 0)
            cr.set_source_rgba(*GRID)
            cr.move_to(x + 0.5, top)
            cr.line_to(x + 0.5, top + ph)
            cr.stroke()
            draw_text(cr, x, top + ph + 13, f"{temp}°", align="center")
        for pct in range(0, 101, 20):
            _, y = self.to_xy(self.T_MIN, pct)
            cr.set_source_rgba(*GRID)
            cr.move_to(left, y + 0.5)
            cr.line_to(left + pw, y + 0.5)
            cr.stroke()
            draw_text(cr, left - 6, y, f"{pct}%", align="right")

    def _draw_fan_min(self, cr):
        left, top, pw, ph = self._plot()
        _, y = self.to_xy(self.T_MIN, self.fan_min)
        cr.set_source_rgba(*rgb(VIOLET, 0.08))
        cr.rectangle(left, y, pw, top + ph - y)
        cr.fill()
        draw_text(cr, left + pw - 4, y - 8, tr("mín. del driver {n}%", n=self.fan_min), align="right",
                  color=rgb(VIOLET, 0.8))

    def _draw_current_temp(self, cr):
        _, top, _, ph = self._plot()
        x, _ = self.to_xy(max(self.T_MIN, min(self.T_MAX, self.current_temp)), 0)
        cr.set_source_rgba(*rgb(ORANGE, 0.9))
        cr.set_dash([3, 3])
        cr.move_to(x, top)
        cr.line_to(x, top + ph)
        cr.stroke()
        cr.set_dash([])
        draw_text(cr, x + 4, top + 8, f"{self.current_temp:.0f} °C", color=rgb(ORANGE))

    def _draw_curve(self, cr):
        accent = rgb(ACCENT)
        cr.set_line_width(2.5)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        x0, y0 = self.to_xy(self.T_MIN, self.points[0][1])
        cr.move_to(x0, y0)
        for tp, pp in self.points:
            cr.line_to(*self.to_xy(tp, pp))
        cr.line_to(*self.to_xy(self.T_MAX, self.points[-1][1]))
        cr.set_source_rgba(*accent)
        cr.stroke()

        for i, (tp, pp) in enumerate(self.points):
            x, y = self.to_xy(tp, pp)
            active = i in (self.drag_index, self.hover_index)
            cr.arc(x, y, 7 if active else 5.5, 0, 2 * math.pi)
            cr.set_source_rgba(*BG_DEEP)
            cr.fill_preserve()
            cr.set_source_rgba(*accent)
            cr.set_line_width(2)
            cr.stroke()
            if active:
                draw_text(cr, x, y - 16, f"{tp}° · {pp}%", color=TEXT, align="center", bold=True)
