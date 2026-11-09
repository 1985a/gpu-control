"""Servicio de sistema (root): aplica los perfiles de /etc/gpu-control/active.json
y mantiene la curva del ventilador. Lo arranca systemd (gpu-control.service).

Al detenerse devuelve los ventiladores al control automático del driver, para
que nunca queden fijos en una velocidad manual.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time

from . import nvml
from .profile import (ACTIVE_FILE, STATUS_DIR, STATUS_FILE, FanController, Profile,
                      ValidationError, validate)

CURVE_INTERVAL = 1.0    # s: la curva sigue la temperatura de cerca
FIXED_REFRESH = 30.0    # s: la velocidad fija solo se reafirma de vez en cuando
_running = True


def log(msg: str) -> None:
    print(msg, flush=True)  # va al journal


def _stop(*_):
    global _running
    _running = False


def _load() -> dict[str, Profile]:
    try:
        with open(ACTIVE_FILE) as f:
            data = json.load(f)
        return {u: Profile.from_dict(p) for u, p in data.get("gpus", {}).items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, AttributeError) as e:
        log(f"Configuración ilegible ({e}); se usan valores de fábrica")
        return {}


def _write_status(status: dict) -> None:
    try:
        os.makedirs(STATUS_DIR, mode=0o755, exist_ok=True)
        tmp = STATUS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(status, f, ensure_ascii=False)
        os.chmod(tmp, 0o644)
        os.replace(tmp, STATUS_FILE)
    except OSError as e:
        log(f"No se pudo escribir el estado: {e}")


def _try(errors: list, label: str, fn, *args) -> None:
    try:
        fn(*args)
    except nvml.NVMLError as e:
        errors.append(f"{label}: {e}")
        log(f"  ✗ {label}: {e}")


def _fans_auto(dev: nvml.Device, n: int, errors: list) -> None:
    for f in range(n):
        _try(errors, f"Ventilador {f} automático", dev.set_fan_auto, f)


def apply(dev: nvml.Device, prof: Profile | None, fans: int) -> list[str]:
    errors: list[str] = []
    if prof is None:
        log("  Sin perfil: valores de fábrica")
        default = nvml.safe(dev.power_default)
        if default:
            _try(errors, "Límite de potencia", dev.set_power_limit, default)
        _try(errors, "Offset núcleo", dev.set_clock_offset, nvml.CLOCK_GRAPHICS, 0)
        _try(errors, "Offset memoria", dev.set_clock_offset, nvml.CLOCK_MEM, 0)
        _fans_auto(dev, fans, errors)
        return errors

    log(f"  Perfil «{prof.name}»: potencia={prof.power_limit} núcleo={prof.core_offset:+} "
        f"memoria={prof.mem_offset:+} ventilador={prof.fan_mode}")
    power = prof.power_limit if prof.power_limit is not None else nvml.safe(dev.power_default)
    if power:
        _try(errors, "Límite de potencia", dev.set_power_limit, power)
    _try(errors, "Offset núcleo", dev.set_clock_offset, nvml.CLOCK_GRAPHICS, prof.core_offset)
    _try(errors, "Offset memoria", dev.set_clock_offset, nvml.CLOCK_MEM, prof.mem_offset)
    if prof.fan_mode == "auto":
        _fans_auto(dev, fans, errors)
    elif prof.fan_mode == "fixed":
        for f in range(fans):
            _try(errors, f"Ventilador {f}", dev.set_fan_speed, f, prof.fan_fixed)
    return errors


def main() -> None:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    nvml.init()
    profiles = _load()

    gpus = []  # (dev, uuid, profile, fans, controller)
    status = {"started": time.time(), "gpus": {}}
    for i in range(nvml.device_count()):
        dev = nvml.Device(i)
        uuid = nvml.safe(dev.uuid, default=f"index-{i}")
        prof = profiles.get(uuid)
        if prof is not None:
            try:
                power = nvml.safe(dev.power_constraints)
                core = nvml.safe(dev.clock_offset, nvml.CLOCK_GRAPHICS)
                mem = nvml.safe(dev.clock_offset, nvml.CLOCK_MEM)
                validate(prof, power, core[1:] if core else None, mem[1:] if mem else None)
            except ValidationError as e:
                log(f"GPU {i}: perfil inválido ({e}); se ignora")
                prof = None
        fans = nvml.safe(dev.fan_count, default=0) or 0
        log(f"GPU {i} ({uuid}):")
        errors = apply(dev, prof, fans)
        ctrl = None
        if prof and prof.fan_mode == "curve" and fans:
            lo, hi = nvml.safe(dev.fan_min_max, default=(0, 100))
            ctrl = FanController(prof.fan_curve, prof.hysteresis, lo, hi)
        gpus.append((dev, uuid, prof, fans, ctrl))
        status["gpus"][uuid] = {"profile": prof.name if prof else None, "errors": errors}
    _write_status(status)

    needs_loop = any(g[4] or (g[2] and g[2].fan_mode == "fixed") for g in gpus)
    if not needs_loop:
        log("Ajustes aplicados; no hay curva de ventilador que mantener.")
        # Seguimos vivos sin consumir CPU para que el servicio conste como activo.
        while _running:
            signal.pause() if hasattr(signal, "pause") else time.sleep(3600)
        nvml.shutdown()
        return

    # Sin curva no hace falta despertar cada segundo: basta reafirmar la velocidad fija.
    interval = CURVE_INTERVAL if any(g[4] for g in gpus) else FIXED_REFRESH
    last_fixed = 0.0
    while _running:
        now = time.monotonic()
        refresh_fixed = now - last_fixed >= FIXED_REFRESH
        for dev, _uuid, prof, fans, ctrl in gpus:
            if ctrl:
                temp = nvml.safe(dev.temperature)
                if temp is None:
                    continue
                speed = ctrl.update(temp)
                for f in range(fans):
                    nvml.safe(dev.set_fan_speed, f, speed)
            elif prof and prof.fan_mode == "fixed" and refresh_fixed:
                for f in range(fans):
                    nvml.safe(dev.set_fan_speed, f, prof.fan_fixed)
        if refresh_fixed:
            last_fixed = now
        time.sleep(interval)

    log("Deteniendo: ventiladores a modo automático")
    for dev, _uuid, prof, fans, _ctrl in gpus:
        if prof and prof.fan_mode != "auto":
            _fans_auto(dev, fans, [])
    nvml.shutdown()


if __name__ == "__main__":
    try:
        main()
    except nvml.NVMLError as e:
        log(f"NVML: {e}")
        sys.exit(1)
