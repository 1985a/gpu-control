"""Monitores: leer sus modos, cambiarlos y guardarlos para el próximo arranque.

Aquí está lo común a todos los escritorios y sway; los demás, en `desktops.py`.

Con sway habla por su socket (sway-ipc(7)); no necesita root. Lo guardado va en un archivo propio que la
configuración de sway incluye, con cada monitor identificado por marca, modelo y serie: así da
igual en qué conector esté.
"""
from __future__ import annotations

import glob
import json
import os
import re
import socket
import struct
import time
from collections import Counter
from dataclasses import dataclass, field, replace

from .edid import Edid, read_edid
from .i18n import decimal, tr
from .profile import USER_DIR

SAVED_FILE = os.path.join(USER_DIR, "monitores.conf")
HEADER = ("# Monitores guardados por GPU Control. Se reescribe al confirmar un cambio en la página «Monitores».\n"
          "# Tiene que incluirse al final de la configuración de sway para mandar sobre sus líneas «output».\n")
IPC_MAGIC = b"i3-ipc"
RUN_COMMAND, GET_OUTPUTS, GET_VERSION = 0, 3, 7
COMMAND_TIMEOUT = 30   # s: sway no contesta hasta que la tarjeta termina de cambiar el modo
SETTLE = 10.0   # s que se espera al modo pedido: al cambiarlo, el monitor puede desconectarse un instante
# Lo que dice el monitor de sí mismo acaba en la configuración de sway: solo caracteres inofensivos
SAFE_ID = re.compile(r"[\w .()/+&:-]+")
SAVED_LINE = re.compile(r'output "([^"]+)" mode (\d+)x(\d+)@(\d+)\.(\d{3})Hz pos -?\d+ -?\d+')
SAVED_VRR = re.compile(r'''^(?:output "([^"]+)" adaptive_sync off|exec_always sh -c 'sleep \d+; swaymsg -q '''
                       r'''"output \\"([^"\\]+)\\" adaptive_sync on"')$''', re.MULTILINE)
SAVED_HDR = re.compile(r'^output "([^"]+)" hdr (?:on|off)$', re.MULTILINE)
VRR_DELAY = 15   # s desde que empieza la sesión
# output <nombre> … mode|res|resolution [--custom] <ancho>x<alto>[@<Hz>]
CONFIG_MODE = re.compile(r'^\s*output\s+("[^"]+"|\S+)\s[^#\n]*?\b(?:mode|resolution|res)\s+(?:--custom\s+)?'
                         r"(\d+)x(\d+)(?:@([\d.]+)(?:hz)?)?", re.IGNORECASE | re.MULTILINE)


# Conectores con un cable que se puede cambiar de sitio; el resto son pantallas internas o virtuales
PORT = re.compile(r"(DP|HDMI-A|DVI-[ADI])-(\d+)")


class ScreenError(RuntimeError):
    """`kind` dice qué falló: timeout, gone, rejected, ignored o vacío (no se pudo hablar con sway)."""

    def __init__(self, message: str, kind: str = ""):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True, order=True)
class Mode:
    width: int
    height: int
    mhz: int   # milihercios, como los da sway

    @property
    def size(self) -> tuple[int, int]:
        return self.width, self.height

    @property
    def rate(self) -> str:
        return decimal(f"{self.mhz / 1000:.2f}".rstrip("0").rstrip(".")) + " Hz"

    @property
    def command(self) -> str:
        return f"{self.width}x{self.height}@{self.mhz / 1000:.3f}Hz"

    def __str__(self) -> str:
        return f"{self.width}×{self.height} " + tr("a {rate}", rate=self.rate)


@dataclass(frozen=True)
class Screen:
    name: str                  # conector: DP-3
    title: str                 # marca y modelo
    ident: str                 # marca, modelo y serie, como los une sway
    active: bool = True
    mode: Mode | None = None
    modes: tuple[Mode, ...] = ()
    x: int = 0
    y: int = 0
    width: int = 0             # tamaño en el escritorio: ya con la escala y el giro
    height: int = 0
    scale: float = 1.0
    rotated: bool = False
    edid: Edid | None = None
    hdr: bool | None = None    # si se admite; None = sway no lo dice
    vrr: bool | None = None
    hdr_on: bool | None = None   # si está activo ahora
    vrr_on: bool | None = None
    vrr_auto: bool = False       # activo solo a pantalla completa (KDE)

    def sizes(self) -> list[tuple[int, int]]:
        return sorted({m.size for m in self.modes}, key=lambda s: (s[0] * s[1], s), reverse=True)

    def rates(self, size: tuple[int, int]) -> list[Mode]:
        return sorted((m for m in self.modes if m.size == size), key=lambda m: m.mhz, reverse=True)

    def best(self) -> Mode | None:
        """El de más Hz en su resolución nativa; si no se conoce, en la mayor (una tele puede admitir
        más píxeles de los que tiene)."""
        native = self.edid.native if self.edid else None
        rates = self.rates(native) if native else []
        return rates[0] if rates else max(self.modes, key=lambda m: (m.width * m.height, m.mhz), default=None)

    def withheld(self) -> Mode | None:
        """El modo más rápido que el monitor declara en su resolución nativa, si ahora no se ofrece: la
        tarjeta esconde los que cree que no caben por el cable."""
        best = self.best()
        if not (self.edid and best):
            return None
        size = self.edid.native or best.size
        top = max((Mode(*m) for m in self.edid.modes if m[:2] == size), key=lambda m: m.mhz, default=None)
        if top is None or any(m.mhz > top.mhz - 1000 for m in self.rates(size)):
            return None
        return top

    def with_mode(self, mode: Mode) -> Screen:
        w, h = mode.size[::-1] if self.rotated else mode.size
        return replace(self, mode=mode, width=int(w / self.scale), height=int(h / self.scale))


@dataclass(frozen=True)
class Context:
    """Lo que debería haber, para compararlo con lo que hay."""
    saved: dict[str, Mode] = field(default_factory=dict)      # identidad o conector → modo guardado
    requested: dict[str, tuple[int, int, float]] = field(default_factory=dict)   # conector → config de sway
    plugged: frozenset[str] = frozenset()                     # conectores con un monitor, según el kernel
    free: dict[str, tuple[str, ...]] = field(default_factory=dict)   # conector → puertos libres de su tarjeta


def config_modes(text: str) -> dict[str, tuple[int, int, float]]:
    """Modo que la configuración de sway pide para cada conector; manda la última línea."""
    return {m[1].strip('"'): (int(m[2]), int(m[3]), float(m[4].strip(".") or 0) if m[4] else 0.0)
            for m in CONFIG_MODE.finditer(text) if (m[4] or "0").count(".") <= 1}


def parse_outputs(raw: list[dict]) -> list[Screen]:
    """Convierte la respuesta de `swaymsg -t get_outputs`."""
    screens = []
    for o in raw:
        make, model, serial = (o.get(k) or "Unknown" for k in ("make", "model", "serial"))
        modes = {Mode(m["width"], m["height"], m["refresh"]) for m in o.get("modes") or ()}
        cur, rect = o.get("current_mode") or {}, o.get("rect") or {}
        active, features = bool(o.get("active")), o.get("features") or {}
        screens.append(Screen(
            name=o["name"], title=" ".join(p for p in (make, model) if p != "Unknown") or o["name"],
            ident=f"{make} {model} {serial}", active=active,
            mode=Mode(cur["width"], cur["height"], cur["refresh"]) if active and cur.get("width") else None,
            modes=tuple(sorted(modes)), x=rect.get("x", 0), y=rect.get("y", 0),
            width=rect.get("width", 0), height=rect.get("height", 0),
            scale=o.get("scale") if (o.get("scale") or 0) > 0 else 1.0,
            rotated="90" in (o.get("transform") or "") or "270" in (o.get("transform") or ""),
            hdr=features.get("hdr"), vrr=features.get("adaptive_sync"),
            hdr_on=o.get("hdr") if active else None,
            vrr_on=o["adaptive_sync_status"] == "enabled" if active and o.get("adaptive_sync_status") else None))
    return by_place(screens)


def by_place(screens: list[Screen]) -> list[Screen]:
    return sorted(screens, key=lambda s: (not s.active, s.x, s.y, s.name))


def rearrange(screens: list[Screen], name: str, mode: Mode) -> list[Screen]:
    """Cambia el modo de un monitor y corre los que tiene a la derecha o debajo lo que haya crecido
    o encogido, para que no se solapen ni quede un hueco por el que no pase el ratón."""
    old = next(s for s in screens if s.name == name)
    new = old.with_mode(mode)
    result = []
    for s in screens:
        if s.name == name:
            result.append(new)
        elif not s.active:
            result.append(s)
        elif s.x >= old.x + old.width:
            result.append(replace(s, x=s.x + new.width - old.width))
        elif s.y >= old.y + old.height and s.x + s.width > old.x:
            result.append(replace(s, y=s.y + new.height - old.height))
        else:
            result.append(s)
    return result


@dataclass(frozen=True)
class Change:
    """Lo que hay que cambiar en un monitor; None = se queda igual."""
    name: str
    x: int
    y: int
    mode: Mode | None = None
    moved: bool = False
    vrr: bool | None = None
    hdr: bool | None = None


def changes(before: list[Screen], after: list[Screen]) -> list[Change]:
    old = {s.name: s for s in before}
    found = []
    for s in after:
        if not s.active or s.mode is None:
            continue
        prev = old.get(s.name)
        mode = s.mode if prev is None or prev.mode != s.mode else None
        moved = prev is None or (prev.x, prev.y) != (s.x, s.y)
        vrr = s.vrr_on if prev is None or prev.vrr_on != s.vrr_on else None
        hdr = s.hdr_on if prev is None or prev.hdr_on != s.hdr_on else None
        if mode or moved or vrr is not None or hdr is not None:
            found.append(Change(s.name, s.x, s.y, mode, moved, vrr, hdr))
    return found


def layout_commands(before: list[Screen], after: list[Screen]) -> str:
    """Órdenes de sway para pasar de una disposición a la otra, en una sola tanda."""
    commands = []
    for c in changes(before, after):
        what = f" mode {c.mode.command}" if c.mode else ""
        if c.mode or c.moved:
            what += f" pos {c.x} {c.y}"
        if c.vrr is not None:
            what += f" adaptive_sync {'on' if c.vrr else 'off'}"
        if c.hdr is not None:
            what += f" hdr {'on' if c.hdr else 'off'}"
        commands.append(f"output {c.name}{what}")
    return "; ".join(commands)


def vrr_line(target: str, on: bool) -> str:
    """Se enciende con la sesión ya iniciada: puesto desde el arranque, hay tarjetas que se quedan al máximo
    consumo. Apagarlo no espera, para no llegar a encenderlo."""
    if not on:
        return f'output "{target}" adaptive_sync off'
    return f"exec_always sh -c 'sleep {VRR_DELAY}; swaymsg -q \"output \\\"{target}\\\" adaptive_sync on\"'"


def config_text(screens: list[Screen], previous: str = "", vrr: frozenset[str] = frozenset(),
                hdr: frozenset[str] = frozenset()) -> str:
    """Contenido del archivo guardado. Conserva los monitores que ahora no están conectados. El VRR y el HDR solo
    se escriben en los de `vrr` y `hdr` (conectores): en los demás manda la configuración de sway."""
    repeated = Counter(s.ident for s in screens)
    lines = {m[1]: m[0] for m in SAVED_LINE.finditer(previous)}
    vrr_lines = {m[1] or m[2]: m[0] for m in SAVED_VRR.finditer(previous)}
    hdr_lines = {m[1]: m[0] for m in SAVED_HDR.finditer(previous)}
    for s in screens:
        # sin una identidad única y segura solo queda el conector
        target = s.ident if repeated[s.ident] == 1 and SAFE_ID.fullmatch(s.ident) else s.name
        for stale in (s.ident, s.name):
            lines.pop(stale, None)
            if s.name in vrr:
                vrr_lines.pop(stale, None)
            if s.name in hdr:
                hdr_lines.pop(stale, None)
        if s.active and s.mode:
            lines[target] = f'output "{target}" mode {s.mode.command} pos {s.x} {s.y}'
            if s.name in vrr and s.vrr_on is not None:
                vrr_lines[target] = vrr_line(target, s.vrr_on)
            if s.name in hdr and s.hdr_on is not None:
                hdr_lines[target] = f'output "{target}" hdr {"on" if s.hdr_on else "off"}'
    return HEADER + "".join(f"{line}\n" for line in (*lines.values(), *hdr_lines.values(),
                                                  *vrr_lines.values()))


def include_line() -> str:
    home = os.path.expanduser("~") + os.sep
    path = SAVED_FILE
    return "include " + (f"~/{path[len(home):]}" if path.startswith(home) else path)


def _connectors(root: str) -> list[tuple[str, str, str]]:
    """(tarjeta, conector, estado) según el kernel: card0-DP-3 → card0, DP-3, connected."""
    found = []
    for path in glob.glob(os.path.join(root, "card*-*", "status")):
        try:
            with open(path, encoding="ascii") as f:
                card, name = os.path.basename(os.path.dirname(path)).split("-", 1)
                found.append((card, name, f.read().strip()))
        except (OSError, ValueError):
            continue
    return found


def plugged_connectors(root: str = "/sys/class/drm") -> frozenset[str]:
    """Conectores en los que el kernel detecta un monitor."""
    return frozenset(name for _card, name, status in _connectors(root) if status == "connected")


def free_ports(root: str = "/sys/class/drm") -> dict[str, tuple[str, ...]]:
    """Para cada conector, los puertos sin monitor de su misma tarjeta."""
    found = [(card, name, status, PORT.fullmatch(name)) for card, name, status in _connectors(root)]
    free = sorted(((card, m[1], int(m[2]), name) for card, name, status, m in found if m and status == "disconnected"))
    repeated = Counter(name for _card, name, _status, _m in found)   # con dos tarjetas no se sabe cuál es
    return {name: tuple(port for c, _kind, _n, port in free if c == card and port != name)
            for card, name, _status, m in found if m and repeated[name] == 1}


class Desktop:
    """Lo que la página necesita de un escritorio."""
    label = ""
    note = ""             # qué pasa con lo cambiado en la próxima sesión
    mock = False
    has_file = False      # lo guarda este programa en un archivo, y no el escritorio
    asks = False          # el propio escritorio pregunta si se ve bien y deshace el cambio

    def screens(self) -> list[Screen]:
        raise NotImplementedError

    def context(self) -> Context:
        raise NotImplementedError

    def _change(self, before: list[Screen], after: list[Screen]) -> None:
        raise NotImplementedError

    def apply(self, after: list[Screen]) -> None:
        """Aplica la disposición y comprueba que cada monitor adoptó su modo, su VRR y su HDR."""
        before = self.screens()
        pending = changes(before, after)
        if not pending:
            return
        self._change(before, after)
        modes = {s.name: s.mode for s in after if s.active and s.mode}
        vrr = {c.name: c.vrr for c in pending if c.vrr is not None}
        hdr = {c.name: c.hdr for c in pending if c.hdr is not None}
        deadline = time.monotonic() + SETTLE
        while True:   # el escritorio puede responder antes de terminar el cambio
            now = {s.name: s for s in self.screens()}
            wrong = [name for name, mode in modes.items() if name not in now or now[name].mode != mode]
            stuck = [name for name, on in vrr.items() if name in now and now[name].vrr_on != on]
            sdr = [name for name, on in hdr.items() if name in now and now[name].hdr_on != on]
            if not wrong and not stuck and not sdr:
                return
            if time.monotonic() > deadline:
                if not wrong and stuck:
                    raise ScreenError(tr("{names} no aceptó el cambio de VRR", names=", ".join(stuck)), "vrr")
                if not wrong:
                    raise ScreenError(tr("{names} no aceptó el cambio de HDR", names=", ".join(sdr)), "hdr")
                kind = "ignored" if all(name in now for name in wrong) else "gone"
                raise ScreenError(tr("{names} no adoptó el modo pedido", names=", ".join(wrong)), kind)
            time.sleep(0.1)

    def power_cycle(self, name: str, pause: float) -> None:
        raise ScreenError(tr("no se puede cortar la señal de {name} en {desktop}", name=name, desktop=self.label))

    def saved(self) -> bool:
        return False

    def save(self, screens: list[Screen], vrr: frozenset[str] = frozenset(),
             hdr: frozenset[str] = frozenset()) -> None:
        """`vrr` y `hdr`: conectores en los que se cambió cada uno."""

    def forget(self) -> None:
        pass

    def is_included(self) -> bool:
        return True


class SwayScreens(Desktop):
    label = "Sway"
    has_file = True

    @staticmethod
    def _request(kind: int, payload: str = "", timeout: float = 3):
        """Una petición al socket de sway. No se usa `swaymsg` porque abandona a los 3 s, y un cambio de
        modo puede tardar más: la orden de deshacerlo se perdería."""
        def read(sock, size):
            data = b""
            while len(data) < size:
                chunk = sock.recv(size - len(data))
                if not chunk:
                    raise ScreenError(tr("sway cerró la conexión"))
                data += chunk
            return data

        body = payload.encode()
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout)
                sock.connect(os.environ.get("SWAYSOCK", ""))
                sock.sendall(IPC_MAGIC + struct.pack("=II", len(body), kind) + body)
                size, _kind = struct.unpack("=II", read(sock, len(IPC_MAGIC) + 8)[len(IPC_MAGIC):])
                return json.loads(read(sock, size))
        except TimeoutError as e:
            raise ScreenError(tr("sway no responde"), "timeout") from e
        except OSError as e:
            raise ScreenError(tr("no se pudo hablar con sway ({error})", error=e.strerror)) from e
        except ValueError as e:
            raise ScreenError(tr("respuesta de sway ilegible")) from e

    def _command(self, commands: str) -> None:
        results = self._request(RUN_COMMAND, commands, timeout=COMMAND_TIMEOUT)
        errors = [r.get("error") or tr("sway rechazó la orden") for r in results if not r.get("success")]
        if errors:
            raise ScreenError(errors[0], "rejected")

    def screens(self) -> list[Screen]:
        try:
            return [replace(s, edid=read_edid(s.name)) for s in parse_outputs(self._request(GET_OUTPUTS))]
        except (KeyError, TypeError, AttributeError) as e:
            raise ScreenError(tr("respuesta de sway ilegible")) from e

    def _change(self, before: list[Screen], after: list[Screen]) -> None:
        self._command(layout_commands(before, after))

    def power_cycle(self, name: str, pause: float) -> None:
        """Corta la señal del monitor un momento: al volver, negocia la conexión desde cero."""
        try:
            self._command(f"output {name} power off")
            time.sleep(pause)
        finally:
            self._command(f"output {name} power on")
        time.sleep(pause)

    def context(self) -> Context:
        saved = {m[1]: Mode(int(m[2]), int(m[3]), int(m[4]) * 1000 + int(m[5]))
                 for m in SAVED_LINE.finditer(self._read_saved())}
        try:
            requested = config_modes(self._read_config())
        except ScreenError:
            requested = {}
        return Context(saved, requested, plugged_connectors(), free_ports())

    # --- guardar para el próximo arranque ---
    def saved(self) -> bool:
        return bool(SAVED_LINE.search(self._read_saved()))

    @staticmethod
    def _read_saved() -> str:
        try:
            with open(SAVED_FILE, encoding="utf-8") as f:
                return f.read()
        except (OSError, ValueError):
            return ""

    @staticmethod
    def _write(text: str) -> None:
        os.makedirs(USER_DIR, exist_ok=True)
        tmp = f"{SAVED_FILE}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, SAVED_FILE)

    def save(self, screens: list[Screen], vrr: frozenset[str] = frozenset(),
             hdr: frozenset[str] = frozenset()) -> None:
        self._write(config_text(screens, self._read_saved(), vrr, hdr))

    def forget(self) -> None:
        self._write(HEADER)   # vacío y no borrado: la línea include sigue siendo válida

    def config_path(self) -> str:
        path = self._request(GET_VERSION).get("loaded_config_file_name")
        if not path:
            raise ScreenError(tr("sway no dice qué configuración usa"))
        return path

    def _read_config(self) -> str:
        try:
            with open(self.config_path(), encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError as e:
            raise ScreenError(tr("no se pudo leer la configuración de sway: {error}", error=e.strerror)) from e

    def is_included(self) -> bool:
        return any(line.strip() == include_line() for line in self._read_config().splitlines())

    def add_include(self) -> str:
        """Añade la línea al final de la configuración de sway y devuelve su ruta."""
        path = self.config_path()
        try:
            with open(path, "rb") as f:
                ends_well = f.read()[-1:] in (b"\n", b"")
            with open(path, "a", encoding="utf-8") as f:
                f.write(("" if ends_well else "\n") + "\n# Resolución y posición de los monitores (GPU Control)\n"
                        + include_line() + "\n")
        except OSError as e:
            raise ScreenError(tr("no se pudo escribir en {path}: {error}", path=path, error=e.strerror)) from e
        return path


class MockScreens(Desktop):
    """Dos monitores simulados (GPU_CONTROL_MOCK=1): no toca los de verdad ni guarda nada."""
    label = "simulado"
    mock = True
    has_file = True

    def __init__(self):
        def modes(*items):
            return tuple(Mode(w, h, mhz) for w, h, rates in items for mhz in rates)
        self._screens = [
            Screen("DP-1", "Samsung Odyssey G5", "Samsung Odyssey G5 A1", mode=Mode(1920, 1080, 60000),
                   modes=modes((2560, 1440, (59951, 119998, 164983, 179952)),
                               (1920, 1080, (50000, 59939, 60000, 119879, 164917, 179906)),
                               (1280, 720, (60000,))), width=1920, height=1080,
                   edid=Edid((2560, 1440), 48, 180, 31.6, 10, 2025, hdr=True), hdr=True, vrr=True,
                   hdr_on=True, vrr_on=True),
            Screen("DP-2", "ViewSonic VX2757", "ViewSonic VX2757 B2", mode=Mode(1920, 1080, 74924),
                   modes=modes((1920, 1080, (60000, 74924)), (1280, 720, (60000,))),
                   x=1920, width=1920, height=1080,
                   edid=Edid((1920, 1080), 48, 76, 27.0, 8, 2017), hdr=False, vrr=True,
                   hdr_on=False, vrr_on=False)]
        self._saved = {}

    def screens(self) -> list[Screen]:
        return list(self._screens)

    def apply(self, after) -> None:
        self._screens = list(after)

    def power_cycle(self, _name, _pause) -> None:
        pass

    def context(self) -> Context:
        return Context(self._saved, {"DP-1": (1920, 1080, 75.0)},   # como si se hubieran cruzado los cables
                       free={"DP-1": ("DP-3", "HDMI-A-1"), "DP-2": ("DP-3", "HDMI-A-1")})

    def saved(self) -> bool:
        return bool(self._saved)

    def save(self, screens, vrr=frozenset(), hdr=frozenset()) -> None:
        self._saved = {s.ident: s.mode for s in screens}

    def forget(self) -> None:
        self._saved = {}
