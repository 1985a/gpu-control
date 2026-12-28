"""Monitores fuera de sway: KDE Plasma, GNOME y los escritorios que entienden `wlr-randr`.

Cada clase lee los monitores y aplica una disposición con la herramienta de su escritorio, sin root.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import replace

from .edid import read_edid
from .i18n import tk, tr
from .screens import (COMMAND_TIMEOUT, Context, Desktop, MockScreens, Mode, Screen, ScreenError, SwayScreens, by_place,
                      changes, free_ports, plugged_connectors)


def run_tool(*args: str, timeout: float = 5) -> str:
    try:
        done = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout, check=False)
    except subprocess.TimeoutExpired as e:
        raise ScreenError(tr("{tool} no responde", tool=args[0]), "timeout") from e
    except OSError as e:
        raise ScreenError(tr("no se pudo ejecutar {tool} ({error})", tool=args[0], error=e.strerror)) from e
    if done.returncode:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise ScreenError(lines[-1] if lines else tr("{tool} falló", tool=args[0]), "rejected")
    return done.stdout


def run_json(*args: str):
    try:
        return json.loads(run_tool(*args))
    except ValueError as e:
        raise ScreenError(tr("respuesta de {tool} ilegible", tool=args[0])) from e


class OtherDesktop(Desktop):
    def screens(self) -> list[Screen]:
        try:
            found = self._read()
        except (KeyError, TypeError, AttributeError, ValueError, IndexError) as e:
            raise ScreenError(tr("respuesta de {desktop} ilegible", desktop=self.label)) from e
        return by_place([self._with_edid(s) for s in found])

    def _read(self) -> list[Screen]:
        raise NotImplementedError

    @staticmethod
    def _with_edid(screen: Screen) -> Screen:
        """La ficha del monitor da el nombre cuando el escritorio solo dice el conector."""
        edid = read_edid(screen.name)
        name = edid.name if edid else ""
        if screen.title == screen.name and name:
            return replace(screen, edid=edid, title=name, ident=name)
        return replace(screen, edid=edid)

    def context(self) -> Context:
        return Context(plugged=plugged_connectors(), free=free_ports())


class KdeScreens(OtherDesktop):
    label = "KDE Plasma"
    note = tk("KDE Plasma recuerda estos cambios para las próximas sesiones.")
    ROTATED = 2 | 8 | 32 | 128   # izquierda y derecha, también reflejadas
    NEVER, AUTOMATIC = 0, 2

    @staticmethod
    def _mode(raw: dict) -> Mode:
        return Mode(raw["size"]["width"], raw["size"]["height"], round(raw["refreshRate"] * 1000))

    def _read(self) -> list[Screen]:
        screens = []
        for o in run_json("kscreen-doctor", "-j")["outputs"]:
            if not o.get("connected"):
                continue
            modes = {m["id"]: self._mode(m) for m in o["modes"]}
            active = bool(o.get("enabled"))
            policy = o.get("vrrPolicy")   # solo está si se admite; lo mismo con «hdr»
            screen = Screen(o["name"], o["name"], o["name"], active=active,
                            modes=tuple(sorted(set(modes.values()))), x=o["pos"]["x"], y=o["pos"]["y"],
                            scale=o.get("scale") or 1.0, rotated=bool(o.get("rotation", 1) & self.ROTATED),
                            vrr=policy is not None, hdr="hdr" in o,
                            vrr_on=policy != self.NEVER if active and policy is not None else None,
                            vrr_auto=policy == self.AUTOMATIC, hdr_on=o.get("hdr") if active else None)
            mode = modes.get(o.get("currentModeId")) if active else None
            screens.append(screen.with_mode(mode) if mode else screen)
        return screens

    def _change(self, before: list[Screen], after: list[Screen]) -> None:
        outputs = run_json("kscreen-doctor", "-j")["outputs"]
        ids = {(o["name"], self._mode(m)): m["id"] for o in outputs for m in o["modes"]}
        wide = {o["name"] for o in outputs if "wcg" in o}
        args = []
        for c in changes(before, after):
            if c.mode:
                if (c.name, c.mode) not in ids:
                    raise ScreenError(tr("{name} ya no ofrece {mode}", name=c.name, mode=c.mode), "rejected")
                args.append(f"output.{c.name}.mode.{ids[c.name, c.mode]}")
            if c.moved:
                args.append(f"output.{c.name}.position.{c.x},{c.y}")
            if c.vrr is not None:
                args.append(f"output.{c.name}.vrrpolicy.{'automatic' if c.vrr else 'never'}")
            if c.hdr is not None:   # como el interruptor de Plasma: HDR y gama de color amplia a la vez
                args += [f"output.{c.name}.{what}.{'enable' if c.hdr else 'disable'}"
                         for what in ("hdr", "wcg") if what == "hdr" or c.name in wide]
        run_tool("kscreen-doctor", *args, timeout=COMMAND_TIMEOUT)


class GnomeScreens(OtherDesktop):
    """Habla con Mutter por D-Bus. El VRR de GNOME no es un interruptor: cada modo tiene su variante variable."""
    label = "GNOME"
    note = tk("GNOME recuerda estos cambios para las próximas sesiones cuando los conservas en su aviso.")
    asks = True
    BUS = "org.gnome.Mutter.DisplayConfig"
    PERSISTENT, PHYSICAL = 2, 2
    SDR, BT2100 = 0, 1   # modos de color

    def _call(self, method: str, args=None, timeout: float = 5):
        from gi.repository import Gio, GLib
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION)
            return bus.call_sync(self.BUS, "/org/gnome/Mutter/DisplayConfig", self.BUS, method, args, None,
                                 Gio.DBusCallFlags.NONE, int(timeout * 1000), None).unpack()
        except GLib.Error as e:
            late = e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT)
            Gio.DBusError.strip_remote_error(e)
            raise ScreenError(e.message, "timeout" if late else "rejected" if args else "") from e

    @staticmethod
    def _modes(raw: list) -> dict[tuple[Mode, bool], tuple]:
        """(modo, si es variable) → el modo tal como lo da GNOME."""
        return {(Mode(m[1], m[2], round(m[3] * 1000)), m[6].get("refresh-rate-mode") == "variable"): m for m in raw}

    @staticmethod
    def _current(modes: dict) -> tuple[Mode, bool] | None:
        return next((key for key, m in modes.items() if m[6].get("is-current")), None)

    def _read(self) -> list[Screen]:
        _serial, monitors, logical, properties = self._call("GetCurrentState")
        physical = properties.get("layout-mode") == self.PHYSICAL   # posiciones sin la escala
        places = {spec[0]: area for area in logical for spec in area[5]}
        screens = []
        for (name, vendor, product, serial), raw, about in monitors:
            modes, area = self._modes(raw), places.get(name)
            current = self._current(modes) if area else None
            title = " ".join(p for p in (vendor, product) if p and p != "unknown") or name
            screen = Screen(name, title, f"{vendor} {product} {serial}", active=bool(area),
                            modes=tuple(sorted({mode for mode, _variable in modes})),
                            vrr=any(variable for _mode, variable in modes),
                            vrr_on=current[1] if current else None,
                            hdr=self.BT2100 in about.get("supported-color-modes", ()),
                            hdr_on=about.get("color-mode") == self.BT2100 if area else None)
            if area:
                screen = replace(screen, x=area[0], y=area[1], scale=1.0 if physical else area[2],
                                 rotated=bool(area[3] % 2))
            screens.append(screen.with_mode(current[0]) if current else screen)
        return screens

    def _change(self, before: list[Screen], after: list[Screen]) -> None:
        from gi.repository import GLib
        serial, monitors, logical, properties = self._call("GetCurrentState")
        known = {spec[0]: (self._modes(raw), about) for spec, raw, about in monitors}
        wanted = {s.name: s for s in after}
        areas = []
        for area in logical:
            x, y, scale, transform, primary = area[:5]
            outputs = []
            for spec in area[5]:
                name = spec[0]
                modes, about = known[name]
                mode, variable = self._current(modes)
                if name in wanted:
                    s = wanted[name]
                    mode, x, y = s.mode, s.x, s.y
                    variable = variable if s.vrr_on is None else s.vrr_on
                # al cambiar de modo puede no existir la variante variable: mejor fija que nada
                raw = modes.get((mode, variable)) or modes.get((mode, False))
                if raw is None:
                    raise ScreenError(tr("{name} ya no ofrece {mode}", name=name, mode=mode), "rejected")
                scale = min(raw[5], key=lambda allowed: abs(allowed - scale)) if raw[5] else scale
                # lo que no se repite vuelve a su valor de fábrica: sin esto se apagaría el HDR
                keep = {key: GLib.Variant("u", about[key]) for key in ("color-mode", "rgb-range") if key in about}
                if "is-underscanning" in about:
                    keep["enable_underscanning"] = GLib.Variant("b", about["is-underscanning"])
                hdr = wanted[name].hdr_on if name in wanted else None
                if hdr is not None and hdr != (about.get("color-mode") == self.BT2100):
                    keep["color-mode"] = GLib.Variant("u", self.BT2100 if hdr else self.SDR)
                outputs.append((name, raw[0], keep))
            areas.append((x, y, scale, transform, primary, outputs))
        options = {}
        if properties.get("supports-changing-layout-mode"):
            options["layout-mode"] = GLib.Variant("u", properties["layout-mode"])
        self._call("ApplyMonitorsConfig", GLib.Variant("(uua(iiduba(ssa{sv}))a{sv})", (
            serial, self.PERSISTENT, areas, options)), COMMAND_TIMEOUT)


class WlrScreens(OtherDesktop):
    """Hyprland, labwc, Wayfire, river, niri…: los que admiten el protocolo de `wlr-randr`."""
    label = "wlr-randr"
    note = tk("El cambio dura esta sesión. Para fijarlo, escríbelo en la configuración de tu escritorio.")

    def _read(self) -> list[Screen]:
        screens = []
        for o in run_json("wlr-randr", "--json"):
            make, model = o.get("make") or "", o.get("model") or ""
            title = " ".join(p for p in (make, model) if p and p != "Unknown") or o["name"]
            active, place = bool(o.get("enabled")), o.get("position") or {}
            modes = {Mode(m["width"], m["height"], round(m["refresh"] * 1000)): m for m in o.get("modes") or ()}
            screen = Screen(o["name"], title, f"{make} {model} {o.get('serial') or ''}".strip() or o["name"],
                            active=active, modes=tuple(sorted(modes)), x=place.get("x", 0), y=place.get("y", 0),
                            scale=o.get("scale") or 1.0,
                            rotated=str(o.get("transform") or "").endswith(("90", "270")),
                            vrr_on=o.get("adaptive_sync") if active else None)   # no dice si se admite
            mode = next((mode for mode, m in modes.items() if m.get("current")), None) if active else None
            screens.append(screen.with_mode(mode) if mode else screen)
        return screens

    def _change(self, before: list[Screen], after: list[Screen]) -> None:
        args = []
        for c in changes(before, after):
            args += ["--output", c.name]
            if c.mode:
                args += ["--mode", c.mode.command]
            if c.moved:
                args += ["--pos", f"{c.x},{c.y}"]
            if c.vrr is not None:
                args += ["--adaptive-sync", "enabled" if c.vrr else "disabled"]
        run_tool("wlr-randr", *args, timeout=COMMAND_TIMEOUT)


def open_screens(mock: bool) -> tuple[Desktop | None, str]:
    """(escritorio, "") o (None, qué hacer para poder cambiar los monitores aquí)."""
    if mock:
        return MockScreens(), ""
    if os.environ.get("SWAYSOCK"):
        return SwayScreens(), ""
    names = os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
    if "KDE" in names:
        if shutil.which("kscreen-doctor"):
            return KdeScreens(), ""
        return None, tr("En KDE Plasma hace falta «kscreen-doctor», del paquete libkscreen.")
    if "GNOME" in names:
        return GnomeScreens(), ""
    if not shutil.which("wlr-randr"):
        return None, (tr("Instala «wlr-randr» y vuelve a abrir el programa: funciona en Hyprland, labwc, Wayfire y "
                         "otros. Si tu escritorio no lo admite, usa sus propios ajustes de pantalla."))
    try:
        run_tool("wlr-randr", "--json", timeout=3)
    except ScreenError:
        return None, tr("Tu escritorio no deja que otros programas cambien los monitores: usa sus propios ajustes.")
    return WlrScreens(), ""
