"""Piezas de presentación comunes a todas las páginas. No guardan estado de la GPU."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

from .i18n import tk, tr


def fmt(v, suffix="", none="—", digits=0):
    if v is None:
        return none
    if isinstance(v, float):
        v = round(v, digits) if digits else round(v)
    s = f"{v:,}".replace(",", " ") if isinstance(v, int) and abs(v) >= 1000 else str(v)
    return f"{s}{suffix}"


FAN_CHANNELS_HELP = (tk("Canales de control que declara la tarjeta. Un canal puede mover varios ventiladores: "
                        "si ves más ventiladores que canales, algunos comparten canal."))


def fan_count_text(n: int) -> str:
    if not n:
        return tr("Sin control")
    return tr("1 canal") if n == 1 else tr("{n} canales", n=n)


def fan_lines(channels: list[tuple[int | None, int | None]]) -> list[str]:
    """Una línea por canal; las rpm solo salen si el driver las da."""
    if not channels:
        return [tr("La tarjeta no declara ventiladores controlables")]
    return [tr("Canal {n}: {value}",
               n=i, value=fmt(percent, " %")) + (f" · {fmt(rpm, ' rpm')}" if rpm is not None else "")
            for i, (percent, rpm) in enumerate(channels, 1)]


def fan_tooltip(channels: list[tuple[int | None, int | None]]) -> str:
    return "\n".join(fan_lines(channels) + ([tr(FAN_CHANNELS_HELP)] if channels else []))


def label(text="", css=(), xalign=0.0, **kw) -> Gtk.Label:
    return Gtk.Label(label=text, xalign=xalign, css_classes=list(css), **kw)


def page_box(spacing=16) -> Gtk.Box:
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing, css_classes=["page"])


def stack_when_narrow(box: Gtk.Box, layout: str) -> None:
    """Pone en una sola columna lo que va lado a lado cuando la ventana es estrecha."""
    box.set_orientation(Gtk.Orientation.VERTICAL if layout == "narrow" else Gtk.Orientation.HORIZONTAL)


def panel(title: str | None = None, spacing=12, icon_name: str | None = None) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing, css_classes=["panel"])
    if title:
        box.append(section_title(title, icon_name))
    return box


def clear(box: Gtk.Widget) -> None:
    while child := box.get_first_child():
        box.remove(child)


def icon(name: str, size=16, css=()) -> Gtk.Image:
    im = Gtk.Image.new_from_icon_name(name)
    im.set_pixel_size(size)
    for c in css:
        im.add_css_class(c)
    return im


def section_title(title: str, icon_name: str | None = None) -> Gtk.Widget:
    if not icon_name:
        return label(title, ["section-title"])
    row = Gtk.Box(spacing=8)
    row.append(icon(icon_name, 16, ["section-icon"]))
    row.append(label(title, ["section-title"]))
    return row


def badge(icon_name: str, kind="", size=18, extra=()) -> Gtk.Box:
    """Icono centrado en un cuadro redondeado con el color de su tipo o estado."""
    b = Gtk.Box(css_classes=["badge"] + ([kind] if kind else []) + list(extra),
                valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
    side = 64 if "big" in extra else (26 if "small-badge" in extra else 36)
    b.img = icon(icon_name, size)
    b.img.set_size_request(side, side)
    b.append(b.img)
    return b


BADGE_KINDS = ("accent", "orange", "blue", "pink", "violet", "ok", "warn", "fail", "idle")


def set_badge(b: Gtk.Box, icon_name: str | None = None, kind: str | None = None) -> None:
    if icon_name:
        b.img.set_from_icon_name(icon_name)
    if kind is not None:
        for k in BADGE_KINDS:
            b.remove_css_class(k)
        if kind:
            b.add_css_class(kind)


def page_header(title: str, subtitle: str, icon_name: str) -> Gtk.Box:
    row = Gtk.Box(spacing=14, hexpand=True)
    row.append(badge(icon_name, "accent", 20))
    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
    col.append(label(title, ["page-title"]))
    col.append(label(subtitle, ["page-sub"], wrap=True))
    row.append(col)
    return row


def icon_pill(icon_name: str, text: str, kind="") -> Gtk.Box:
    b = Gtk.Box(spacing=5, css_classes=["pill"] + ([kind] if kind else []), valign=Gtk.Align.CENTER)
    b.append(icon(icon_name, 12))
    b.append(label(text))
    return b


def icon_button(text: str, icon_name: str, css=(), **kw) -> Gtk.Button:
    b = Gtk.Button(css_classes=list(css), **kw)
    b.set_child(Adw.ButtonContent(icon_name=icon_name, label=text))
    return b


def hb_chip(icon_name: str, text: str, kind="") -> Gtk.Box:
    """Insignia de la barra de título: icono en un punto de color + texto."""
    b = Gtk.Box(spacing=7, css_classes=["hb-chip"] + ([kind] if kind else []), valign=Gtk.Align.CENTER)
    dot = Gtk.Box(css_classes=["hb-dot"], valign=Gtk.Align.CENTER)
    b.img = icon(icon_name, 11)
    b.img.set_size_request(20, 20)
    dot.append(b.img)
    b.append(dot)
    b.txt = label(text, ["mono"])
    b.append(b.txt)
    return b


def set_hb_chip(b: Gtk.Box, icon_name: str | None = None, text: str | None = None, kind: str | None = None):
    if icon_name:
        b.img.set_from_icon_name(icon_name)
    if text is not None and b.txt.get_label() != text:
        b.txt.set_label(text)
    if kind is not None:
        classes = ["hb-chip"] + ([kind] if kind else [])
        if b.get_css_classes() != classes:  # se llama cada muestra: no re-estilizar sin cambios
            b.set_css_classes(classes)


def temp_level(temp, slowdown) -> str:
    """'' normal, 'warn' a 10 °C o menos de la reducción térmica, 'fail' al alcanzarla."""
    if temp is None or not slowdown:
        return ""
    if temp >= slowdown:
        return "fail"
    return "warn" if temp >= slowdown - 10 else ""
