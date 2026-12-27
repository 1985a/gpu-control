"""Ficha interna del monitor (EDID): resolución nativa, rango de frecuencias, tamaño y color."""
from __future__ import annotations

import glob
import os
from dataclasses import dataclass

HEADER = b"\x00\xff\xff\xff\xff\xff\xff\x00"
DEPTHS = {1: 6, 2: 8, 3: 10, 4: 12, 5: 14, 6: 16}   # bits por color


@dataclass(frozen=True)
class Edid:
    native: tuple[int, int] | None = None
    hz_min: int | None = None
    hz_max: int | None = None
    inches: float | None = None
    bits: int | None = None
    year: int | None = None


def parse_edid(data: bytes) -> Edid | None:
    """None si falta o está dañada (un cable malo puede entregarla a medias)."""
    base = data[:128]
    if len(base) < 128 or not base.startswith(HEADER) or sum(base) % 256:
        return None
    native = hz_min = hz_max = None
    width_mm, height_mm = base[21] * 10, base[22] * 10
    for i in range(54, 126, 18):   # cuatro descriptores: el primero es el modo preferido
        d = base[i:i + 18]
        if d[0] or d[1]:
            if native is None:
                native = d[2] | (d[4] & 0xF0) << 4, d[5] | (d[7] & 0xF0) << 4
                exact = d[12] | (d[14] & 0xF0) << 4, d[13] | (d[14] & 0x0F) << 8
                if all(exact):
                    width_mm, height_mm = exact
        elif d[3] == 0xFD:
            offset = d[4] & 3   # por encima de 255 Hz el valor va con 255 de menos
            hz_min, hz_max = d[5] + (255 if offset == 3 else 0), d[6] + (255 if offset >= 2 else 0)
    inches = round((width_mm ** 2 + height_mm ** 2) ** 0.5 / 25.4, 1) if width_mm and height_mm else None
    return Edid(native if native and all(native) else None, hz_min, hz_max, inches,
                DEPTHS.get(base[20] >> 4 & 7) if base[20] & 0x80 else None,
                1990 + base[17] if base[17] else None)


def read_edid(connector: str, root: str = "/sys/class/drm") -> Edid | None:
    found = []
    for path in glob.glob(os.path.join(root, f"card*-{glob.escape(connector)}", "edid")):
        try:
            with open(path, "rb") as f:
                found.append(f.read(128))
        except OSError:
            continue
    found = [data for data in found if data]
    # con dos tarjetas puede repetirse el nombre del conector: mejor nada que la ficha de otro
    return parse_edid(found[0]) if len(found) == 1 else None
