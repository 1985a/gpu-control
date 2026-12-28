"""Ficha interna del monitor (EDID): resolución nativa, modos, rango de frecuencias, tamaño y color."""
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
    modes: tuple[tuple[int, int, int], ...] = ()   # los que detalla: ancho, alto y milihercios
    hdr: bool = False   # declara HDR10 (PQ)
    name: str = ""


def _timing(clock: int, width: int, h_blank: int, height: int, v_blank: int) -> tuple[int, int, int] | None:
    """`clock` en Hz."""
    if not (clock and width and height):
        return None
    return width, height, round(clock * 1000 / ((width + h_blank) * (height + v_blank)))


def _detailed(d: bytes) -> tuple[int, int, int] | None:
    """Descriptor de 18 bytes del bloque básico y de CTA-861."""
    if len(d) < 18 or not (d[0] or d[1]) or d[17] & 0x80:   # otro tipo de descriptor, o entrelazado
        return None
    return _timing((d[0] | d[1] << 8) * 10_000,
                   d[2] | (d[4] & 0xF0) << 4, d[3] | (d[4] & 0x0F) << 8,
                   d[5] | (d[7] & 0xF0) << 4, d[6] | (d[7] & 0x0F) << 8)


def _displayid(block: bytes) -> list[tuple[int, int, int] | None]:
    """Modos de un bloque DisplayID: ahí van los que no caben en los otros, como 1440p a 180 Hz."""
    modes, pos, end = [], 5, min(5 + block[2], 127)
    while pos + 3 <= end:
        tag, size = block[pos], block[pos + 2]
        if not tag and not size:
            break   # relleno
        unit = {0x03: 10_000, 0x22: 1000}.get(tag)   # tipo I y tipo VII: solo cambia la unidad del reloj
        if unit:
            for i in range(pos + 3, min(pos + 3 + size, end) - 19, 20):
                word = [int.from_bytes(block[j:j + 2], "little") + 1 for j in range(i + 4, i + 16, 2)]
                if not block[i + 3] & 0x10:   # entrelazado
                    modes.append(_timing((int.from_bytes(block[i:i + 3], "little") + 1) * unit,
                                         word[0], word[1], word[4], word[5]))
        pos += 3 + size
    return modes


def _extensions(data: bytes) -> list[bytes]:
    """Sin las dañadas: no se cree nada de ellas."""
    blocks = [data[start:start + 128] for start in range(128, len(data) - 127, 128)]
    return [block for block in blocks if sum(block) % 256 == 0]


def _has_hdr(block: bytes) -> bool:
    """Busca en un bloque CTA-861 el dato «HDR estático» con la curva PQ, la que usa HDR10."""
    if block[0] != 0x02:
        return False
    pos, end = 4, min(block[2], 127)
    while pos < end:
        kind, size = block[pos] >> 5, block[pos] & 0x1F
        if kind == 7 and size >= 2 and pos + size < end and block[pos + 1] == 0x06:
            return bool(block[pos + 2] & 0x04)
        pos += 1 + size
    return False


def _modes(data: bytes) -> tuple[tuple[int, int, int], ...]:
    found = [_detailed(data[i:i + 18]) for i in range(54, 126, 18)]
    for block in _extensions(data):
        if block[0] == 0x02 and block[2] >= 4:
            found += [_detailed(block[i:i + 18]) for i in range(block[2], 110, 18)]
        elif block[0] == 0x70:
            found += _displayid(block)
    return tuple(sorted({m for m in found if m}))


def parse_edid(data: bytes) -> Edid | None:
    """None si falta o está dañada (un cable malo puede entregarla a medias)."""
    base = data[:128]
    if len(base) < 128 or not base.startswith(HEADER) or sum(base) % 256:
        return None
    native = hz_min = hz_max = None
    name = ""
    width_mm, height_mm = base[21] * 10, base[22] * 10
    for i in range(54, 126, 18):   # cuatro descriptores: el primero es el modo preferido
        d = base[i:i + 18]
        if d[0] or d[1]:
            if native is None:
                native = d[2] | (d[4] & 0xF0) << 4, d[5] | (d[7] & 0xF0) << 4
                exact = d[12] | (d[14] & 0xF0) << 4, d[13] | (d[14] & 0x0F) << 8
                if all(exact):
                    width_mm, height_mm = exact
        elif d[3] == 0xFC:
            text = d[5:18].split(b"\n")[0].decode("ascii", "replace")
            name = "".join(c for c in text if c.isprintable()).strip()
        elif d[3] == 0xFD:
            offset = d[4] & 3   # por encima de 255 Hz el valor va con 255 de menos
            hz_min, hz_max = d[5] + (255 if offset == 3 else 0), d[6] + (255 if offset >= 2 else 0)
    inches = round((width_mm ** 2 + height_mm ** 2) ** 0.5 / 25.4, 1) if width_mm and height_mm else None
    return Edid(native if native and all(native) else None, hz_min, hz_max, inches,
                DEPTHS.get(base[20] >> 4 & 7) if base[20] & 0x80 else None,
                1990 + base[17] if base[17] else None, _modes(data), any(map(_has_hdr, _extensions(data))), name)


def read_edid(connector: str, root: str = "/sys/class/drm") -> Edid | None:
    found = []
    for path in glob.glob(os.path.join(root, f"card*-{glob.escape(connector)}", "edid")):
        try:
            with open(path, "rb") as f:
                found.append(f.read())
        except OSError:
            continue
    found = [data for data in found if data]
    # con dos tarjetas puede repetirse el nombre del conector: mejor nada que la ficha de otro
    return parse_edid(found[0]) if len(found) == 1 else None
