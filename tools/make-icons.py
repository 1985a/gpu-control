#!/usr/bin/env python3
"""Genera los iconos simbólicos de GPU Control en data/icons/.

Cada icono es un SVG de 16x16 hecho solo con rellenos (sin trazos): así GTK los
recolorea con el color del texto o de la clase CSS, igual que los de Adwaita.
Ejecutar desde la raíz del proyecto:  python3 tools/make-icons.py
"""
from __future__ import annotations

import itertools
import math
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "icons"


# --- primitivas: cada una devuelve un trozo de «d» para <path> -------------
def n(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def rect(x, y, w, h) -> str:
    return f"M{n(x)} {n(y)} H{n(x + w)} V{n(y + h)} H{n(x)} Z "


def rrect(x, y, w, h, r) -> str:
    return (f"M{n(x + r)} {n(y)} H{n(x + w - r)} A{n(r)} {n(r)} 0 0 1 {n(x + w)} {n(y + r)} "
            f"V{n(y + h - r)} A{n(r)} {n(r)} 0 0 1 {n(x + w - r)} {n(y + h)} H{n(x + r)} "
            f"A{n(r)} {n(r)} 0 0 1 {n(x)} {n(y + h - r)} V{n(y + r)} A{n(r)} {n(r)} 0 0 1 {n(x + r)} {n(y)} Z ")


def circle(cx, cy, r) -> str:
    return f"M{n(cx - r)} {n(cy)} a{n(r)} {n(r)} 0 1 0 {n(2 * r)} 0 a{n(r)} {n(r)} 0 1 0 {n(-2 * r)} 0 Z "


def poly(*pts) -> str:
    head, *rest = pts
    return f"M{n(head[0])} {n(head[1])} " + " ".join(f"L{n(x)} {n(y)}" for x, y in rest) + " Z "


def line(pts, w) -> str:
    """Polilínea gruesa como relleno: un cuadrilátero por tramo y un círculo en cada vértice."""
    d, h = "", w / 2
    for (x1, y1), (x2, y2) in itertools.pairwise(pts):
        length = math.hypot(x2 - x1, y2 - y1) or 1
        ox, oy = -(y2 - y1) / length * h, (x2 - x1) / length * h
        d += poly((x1 + ox, y1 + oy), (x2 + ox, y2 + oy), (x2 - ox, y2 - oy), (x1 - ox, y1 - oy))
    for x, y in pts:
        d += circle(x, y, h)
    return d


def arc_band(cx, cy, r_out, r_in, a0, a1) -> str:
    """Banda de anillo entre los ángulos a0 y a1 (grados, 0 = derecha, sentido horario)."""
    def pt(r, a):
        return cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))
    large = 1 if (a1 - a0) % 360 > 180 else 0
    (x0, y0), (x1, y1) = pt(r_out, a0), pt(r_out, a1)
    (x2, y2), (x3, y3) = pt(r_in, a1), pt(r_in, a0)
    return (f"M{n(x0)} {n(y0)} A{n(r_out)} {n(r_out)} 0 {large} 1 {n(x1)} {n(y1)} L{n(x2)} {n(y2)} "
            f"A{n(r_in)} {n(r_in)} 0 {large} 0 {n(x3)} {n(y3)} Z ")


def svg(*paths: str | tuple[str, str]) -> str:
    """Cada elemento es un «d» (relleno normal) o (d, 'evenodd') para huecos."""
    body = ""
    for p in paths:
        d, rule = (p, "") if isinstance(p, str) else p
        attr = f' fill-rule="{rule}"' if rule else ""
        body += f'<path{attr} d="{d.strip()}"/>'
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">{body}</svg>\n'


# --- iconos -----------------------------------------------------------------
def chip():
    pins = "".join(rect(x, 0.6, 1.3, 2.2) + rect(x, 13.2, 1.3, 2.2) for x in (4.85, 7.35, 9.85))
    pins += "".join(rect(0.6, y, 2.2, 1.3) + rect(13.2, y, 2.2, 1.3) for y in (4.85, 7.35, 9.85))
    return svg((rrect(3.2, 3.2, 9.6, 9.6, 1.6) + rrect(4.9, 4.9, 6.2, 6.2, 0.8), "evenodd"),
               rrect(6.3, 6.3, 3.4, 3.4, 0.5), pins)


def pulse():
    return svg(line([(1.2, 8.6), (4, 8.6), (6, 3), (9.4, 13), (11.4, 7.2), (14.8, 7.2)], 1.7))


def sliders():
    d = "".join(rrect(1, y - 0.65, 14, 1.3, 0.65) for y in (3.5, 8, 12.5))
    return svg(d, circle(5, 3.5, 2.1), circle(11, 8, 2.1), circle(6.5, 12.5, 2.1))


def processes():
    d = "".join(rrect(1, y, 3, 3, 0.7) + rrect(5.5, y + 0.8, 9.5, 1.4, 0.7) for y in (1.5, 6.5, 11.5))
    return svg(d)


def thermometer():
    return svg((rrect(5.4, 0.8, 5.2, 10, 2.6) + rrect(6.8, 2.2, 2.4, 9, 1.2), "evenodd"), circle(8, 12, 3.4),
               rrect(7.4, 4.6, 1.2, 6, 0.6), rect(11.8, 2.5, 2.6, 1.2), rect(11.8, 5.4, 2.6, 1.2),
               rect(11.8, 8.3, 1.8, 1.2))


def gauge():
    return svg(arc_band(8, 10.5, 7, 5.2, 180, 360), line([(8, 10.5), (11.3, 5.6)], 1.8), circle(8, 10.5, 1.9),
               rrect(1, 13, 14, 1.5, 0.75))


def memory():
    holes = "".join(rect(x, 5.5, 2.2, 3) for x in (2.8, 6.9, 11))
    pins = "".join(rect(x, 11.3, 1.1, 2.4) for x in (2.4, 4.6, 6.8, 9, 11.2, 13.4))
    return svg((rrect(0.8, 3.5, 14.4, 7.2, 1.2) + holes, "evenodd"), pins)


def bolt():
    return svg(poly((9.6, 0.6), (2.6, 9.2), (7.2, 9.2), (6.2, 15.4), (13.4, 6.6), (8.7, 6.6)))


def fan():
    blade = "M8 6.9 C6.2 4.5 6.4 0.9 9.4 0.9 C12.3 0.9 11.6 4.6 8 6.9 Z"
    paths = [f'<path transform="rotate({a} 8 8)" d="{blade}"/>' for a in (0, 90, 180, 270)]
    hub = f'<path fill-rule="evenodd" d="{circle(8, 8, 2.4) + circle(8, 8, 1.1)}"/>'
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">'
            + "".join(paths) + hub + "</svg>\n")


def clock():
    return svg((circle(8, 8, 7.2) + circle(8, 8, 5.5), "evenodd"), line([(8, 8), (8, 4.2)], 1.6),
               line([(8, 8), (10.8, 9.6)], 1.6))


def link():
    return svg((rrect(0.8, 4.6, 9, 6.8, 3.4) + rrect(2.5, 6.3, 5.6, 3.4, 1.7), "evenodd"),
               (rrect(6.2, 4.6, 9, 6.8, 3.4) + rrect(7.9, 6.3, 5.6, 3.4, 1.7), "evenodd"))


def arrow_down():
    return svg(rrect(7.1, 1, 1.8, 9, 0.9), poly((3, 8.2), (13, 8.2), (8, 14.4)), rrect(2, 14, 12, 1.3, 0.65))


def arrow_up():
    return svg(rrect(7.1, 5.6, 1.8, 9, 0.9), poly((3, 7.4), (13, 7.4), (8, 1.2)), rrect(2, 0.7, 12, 1.3, 0.65))


def film():
    perf = "".join(rect(2, y, 1.4, 1.4) + rect(12.6, y, 1.4, 1.4) for y in (4.4, 7.3, 10.2))
    return svg((rrect(0.8, 2.6, 14.4, 10.8, 1.6) + rect(4.6, 4, 6.8, 8) + perf, "evenodd"))


def layers():
    return svg(poly((8, 0.8), (15.2, 4.4), (8, 8), (0.8, 4.4)),
               line([(1.4, 8), (8, 11.3), (14.6, 8)], 1.5), line([(1.4, 11.5), (8, 14.8), (14.6, 11.5)], 1.5))


def ok():
    return svg((circle(8, 8, 7.2) + poly((4.2, 8.1), (5.4, 6.9), (7.1, 8.6), (10.7, 5), (11.9, 6.2), (7.1, 11)),
                "evenodd"))


def warn():
    return svg(("M8 1 C8.5 1 8.9 1.25 9.15 1.7 L15.2 12.8 C15.7 13.7 15.05 14.8 14.05 14.8 H1.95 "
                "C0.95 14.8 0.3 13.7 0.8 12.8 L6.85 1.7 C7.1 1.25 7.5 1 8 1 Z "
                "M7.1 5 H8.9 L8.6 10 H7.4 Z " + circle(8, 12.2, 1.05), "evenodd"))


def fail():
    x = poly((4.6, 5.8), (5.8, 4.6), (8, 6.8), (10.2, 4.6), (11.4, 5.8), (9.2, 8), (11.4, 10.2), (10.2, 11.4),
             (8, 9.2), (5.8, 11.4), (4.6, 10.2), (6.8, 8))
    return svg((circle(8, 8, 7.2) + x, "evenodd"))


def moon():
    return svg("M9.4 0.8 A7.2 7.2 0 1 0 15.2 10.6 A5.8 5.8 0 0 1 9.4 0.8 Z")


def axes() -> str:
    return rrect(0.8, 0.8, 1.4, 14.4, 0.7) + rrect(0.8, 13.8, 14.4, 1.4, 0.7)


def curve():
    return svg(axes(), line([(4, 11.4), (7, 10.2), (10, 6.6), (14.4, 2.4)], 1.5), circle(7, 10.2, 1.9),
               circle(11.2, 5.4, 1.9))


def fixed():
    return svg(axes(), line([(4, 7), (14.4, 7)], 1.5), circle(9.2, 7, 2.2))


def reset():
    return svg(arc_band(8, 8, 7, 5.2, 270, 180), poly((0.2, 8), (5.6, 8), (2.9, 4.6)))


def power():
    return svg(arc_band(8, 8.6, 6.8, 5, -55, 235), rrect(7.1, 0.6, 1.8, 7.6, 0.9))


def live():
    return svg((circle(8, 8, 7) + circle(8, 8, 5.4), "evenodd"), circle(8, 8, 3.2))


def record():
    return svg((circle(8, 8, 7) + circle(8, 8, 5.4), "evenodd"), circle(8, 8, 3.6))


def copy():
    return svg((rrect(5, 1, 10, 10, 1.6) + rrect(6.6, 2.6, 6.8, 6.8, 0.6), "evenodd"),
               "M1 6.6 A1.6 1.6 0 0 1 2.6 5 H3.6 V6.6 H2.6 V13.4 H9.4 V12.4 H11 V13.4 "
               "A1.6 1.6 0 0 1 9.4 15 H2.6 A1.6 1.6 0 0 1 1 13.4 Z")


def export():
    return svg(rrect(7.1, 0.8, 1.8, 8.6, 0.9), poly((4.2, 5.6), (11.8, 5.6), (8, 10.2)),
               "M1 10 H2.8 V13 H13.2 V10 H15 V13.2 A1.8 1.8 0 0 1 13.2 15 H2.8 A1.8 1.8 0 0 1 1 13.2 Z")


def save():
    return svg(("M2.6 1 H11.6 L15 4.4 V13.4 A1.6 1.6 0 0 1 13.4 15 H2.6 A1.6 1.6 0 0 1 1 13.4 V2.6 "
                "A1.6 1.6 0 0 1 2.6 1 Z " + rect(4, 2.6, 6.4, 3.4) + circle(8, 10.4, 2.1), "evenodd"))


def trash():
    return svg(rrect(1.4, 2.6, 13.2, 1.6, 0.8), rrect(5.6, 0.8, 4.8, 2.4, 0.8),
               ("M2.8 5 H13.2 L12.4 13.6 A1.6 1.6 0 0 1 10.8 15 H5.2 A1.6 1.6 0 0 1 3.6 13.6 Z "
                + rect(5.6, 6.6, 1.2, 6.4) + rect(9.2, 6.6, 1.2, 6.4), "evenodd"))


def compute():
    return svg(("M3 1 H13 A2 2 0 0 1 15 3 V13 A2 2 0 0 1 13 15 H3 A2 2 0 0 1 1 13 V3 A2 2 0 0 1 3 1 Z "
                "M4.2 5 L5.4 3.8 L9.6 8 L5.4 12.2 L4.2 11 L7.2 8 Z " + rect(9.2, 10.6, 3.2, 1.4), "evenodd"))


def graphics():
    return svg(poly((8, 0.8), (14.6, 4.6), (8, 8.4), (1.4, 4.6)),
               poly((1, 5.8), (7.3, 9.4), (7.3, 15.4), (1, 11.8)),
               poly((15, 5.8), (8.7, 9.4), (8.7, 15.4), (15, 11.8)))


def monitor():
    return svg((rrect(0.8, 1.8, 14.4, 9.8, 1.6) + rrect(2.4, 3.4, 11.2, 6.6, 0.5), "evenodd"),
               rect(7, 11.4, 2, 2), rrect(4.4, 13, 7.2, 1.5, 0.75))


def globe():
    return svg((circle(8, 8, 7.2) + circle(8, 8, 5.8), "evenodd"), rect(1.6, 7.3, 12.8, 1.4),
               ("M8 1 C11.6 4.6 11.6 11.4 8 15 C4.4 11.4 4.4 4.6 8 1 Z "
                "M8 3.2 C10 6 10 10 8 12.8 C6 10 6 6 8 3.2 Z", "evenodd"))


ICONS = {
    "gpuc-chip": chip, "gpuc-sensors": pulse, "gpuc-control": sliders, "gpuc-processes": processes,
    "gpuc-temp": thermometer, "gpuc-util": gauge, "gpuc-vram": memory, "gpuc-power": bolt, "gpuc-fan": fan,
    "gpuc-clock": clock, "gpuc-link": link, "gpuc-rx": arrow_down, "gpuc-tx": arrow_up, "gpuc-codec": film,
    "gpuc-pstate": layers, "gpuc-ok": ok, "gpuc-warn": warn, "gpuc-fail": fail, "gpuc-idle": moon,
    "gpuc-curve": curve, "gpuc-fixed": fixed, "gpuc-reset": reset, "gpuc-boot": power, "gpuc-live": live,
    "gpuc-record": record, "gpuc-copy": copy, "gpuc-export": export, "gpuc-save": save, "gpuc-trash": trash,
    "gpuc-compute": compute, "gpuc-graphics": graphics, "gpuc-monitor": monitor, "gpuc-globe": globe,
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, make in ICONS.items():
        (OUT / f"{name}-symbolic.svg").write_text(make())
    print(f"{len(ICONS)} iconos en {OUT}")


if __name__ == "__main__":
    main()
