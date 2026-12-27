"""Servicio de sistema (root): aplica los perfiles de /etc/gpu-control/active.json
y mantiene la curva del ventilador. Lo arranca systemd (gpu-control.service).

Al detenerse, aunque sea por un error, devuelve los ventiladores al control
automático del driver, para que nunca queden fijos en una velocidad manual.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time

from . import nvml
from .profile import (ACTIVE_FILE, STATUS_DIR, STATUS_FILE, FanController, Profile,
                      ValidationError, current_boot_id, validate)

CURVE_INTERVAL = 1.0    # s: la curva sigue la temperatura de cerca
FIXED_REFRESH = 30.0    # s: la velocidad fija solo se reafirma de vez en cuando
MAX_BLIND_READS = 5     # lecturas de temperatura fallidas seguidas antes de ceder el ventilador al driver
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)


def log(msg: str) -> None:
    print(msg, flush=True)  # va al journal


def _stop_requested(timeout: float | None) -> bool:
    """Espera `timeout` segundos (None = sin límite) y dice si llegó la orden de parar.

    Las señales están bloqueadas y se recogen aquí: con un manejador, time.sleep()
    retoma la espera al volver y la parada tardaba hasta 30 s con velocidad fija.
    """
    if timeout is None:
        signal.sigwait(STOP_SIGNALS)
        return True
    return signal.sigtimedwait(STOP_SIGNALS, timeout) is not None


def _load() -> dict[str, Profile]:
    """Perfiles que tocan ahora. Uno dañado se ignora sin afectar a las demás tarjetas."""
    try:
        with open(ACTIVE_FILE) as f:
            entries = json.load(f)["gpus"].items()
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as e:
        log(f"Configuración ilegible ({type(e).__name__}); se usan valores de fábrica")
        return {}
    boot_id = current_boot_id()
    profiles = {}
    for uuid, entry in entries:
        try:
            prof = Profile.from_dict(entry)
        except (ValueError, TypeError) as e:
            log(f"Perfil de {uuid!r} ilegible ({e}); se ignora")
            continue
        # Aplicado en un arranque anterior y sin «Aplicar al iniciar»: ya no toca
        if prof.apply_on_boot is False and entry.get("boot_id", boot_id) != boot_id:
            continue
        profiles[uuid] = prof
    return profiles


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


class Gpu:
    """Una tarjeta con su perfil: aplica los ajustes y gobierna sus ventiladores."""

    def __init__(self, dev: nvml.Device, uuid: str, prof: Profile | None):
        self.dev, self.uuid, self.prof = dev, uuid, prof
        self.fans = nvml.safe(dev.fan_count, default=0) or 0
        self.errors: list[str] = []
        self.blind_reads = 0
        self.fan_failed = False
        self.curve: FanController | None = None
        if prof and prof.fan_mode == "curve" and self.fans:
            lo, hi = nvml.safe(dev.fan_min_max, default=(0, 100))
            self.curve = FanController(prof.fan_curve, prof.hysteresis, lo, hi)

    @property
    def fixed(self) -> bool:
        return bool(self.prof and self.prof.fan_mode == "fixed" and self.fans)

    def _try(self, what: str, fn, *args) -> None:
        try:
            fn(*args)
        except nvml.NVMLError as e:
            self.errors.append(f"{what}: {e}")
            log(f"  ✗ {what}: {e}")

    def fans_auto(self) -> None:
        for f in range(self.fans):
            self._try(f"Ventilador {f} automático", self.dev.set_fan_auto, f)

    def apply(self) -> None:
        prof = self.prof
        if prof is None:
            log("  Sin perfil: valores de fábrica")
            prof = Profile()
        else:
            log(f"  Perfil «{prof.name}»: potencia={prof.power_limit} núcleo={prof.core_offset:+} "
                f"memoria={prof.mem_offset:+} ventilador={prof.fan_mode}")
        power = prof.power_limit if prof.power_limit is not None else nvml.safe(self.dev.power_default)
        if power:
            self._try("Límite de potencia", self.dev.set_power_limit, power)
        self._try("Offset núcleo", self.dev.set_clock_offset, nvml.CLOCK_GRAPHICS, prof.core_offset)
        self._try("Offset memoria", self.dev.set_clock_offset, nvml.CLOCK_MEM, prof.mem_offset)
        if prof.fan_mode == "auto":
            self.fans_auto()
        elif prof.fan_mode == "fixed":
            for f in range(self.fans):
                self._try(f"Ventilador {f}", self.dev.set_fan_speed, f, prof.fan_fixed)

    def set_fans(self, percent: int) -> None:
        """Se llama cada segundo: un fallo que se repite solo se anota una vez."""
        error = None
        for f in range(self.fans):
            try:
                self.dev.set_fan_speed(f, percent)
            except nvml.NVMLError as e:
                error = e
        if error and not self.fan_failed:
            log(f"{self.uuid}: no se pudo mover el ventilador: {error}")
        self.fan_failed = error is not None

    def follow_curve(self) -> None:
        temp = nvml.safe(self.dev.temperature)
        if temp is not None:
            self.blind_reads = 0
            self.set_fans(self.curve.update(temp))
            return
        # Sin temperatura no se puede seguir la curva; mejor el driver que una velocidad vieja
        self.blind_reads += 1
        if self.blind_reads == MAX_BLIND_READS:
            log(f"{self.uuid}: no se puede leer la temperatura; ventiladores a modo automático")
            self.fans_auto()


def _checked(dev: nvml.Device, index: int, prof: Profile | None) -> Profile | None:
    """El perfil si respeta los límites reales de la tarjeta; si no, None (valores de fábrica)."""
    if prof is None:
        return None
    try:
        return validate(prof, *dev.limits())
    except ValidationError as e:
        log(f"GPU {index}: perfil inválido ({e}); se ignora")
        return None


def _open_gpus() -> list[Gpu]:
    profiles = _load()
    gpus = []
    for i in range(nvml.device_count()):
        try:
            dev = nvml.Device(i)
        except nvml.NVMLError as e:
            log(f"GPU {i}: no responde ({e}); se omite")
            continue
        uuid = nvml.safe(dev.uuid, default=f"index-{i}")
        gpus.append(Gpu(dev, uuid, _checked(dev, i, profiles.get(uuid))))
    return gpus


def _keep_fans(gpus: list[Gpu]) -> None:
    """Mantiene las curvas y velocidades fijas hasta que systemd pida parar."""
    curves = [g for g in gpus if g.curve]
    fixed = [g for g in gpus if g.fixed]
    if not curves and not fixed:
        log("Ajustes aplicados; no hay curva de ventilador que mantener.")
        _stop_requested(None)   # vivo sin consumir CPU, para que el servicio conste como activo
        return
    interval = CURVE_INTERVAL if curves else FIXED_REFRESH
    last_fixed = 0.0
    while True:
        for g in curves:
            g.follow_curve()
        now = time.monotonic()
        if now - last_fixed >= FIXED_REFRESH:
            last_fixed = now
            for g in fixed:
                g.set_fans(g.prof.fan_fixed)
        if _stop_requested(interval):
            return


def run() -> None:
    signal.pthread_sigmask(signal.SIG_BLOCK, STOP_SIGNALS)
    nvml.init()
    gpus = _open_gpus()
    try:
        for g in gpus:
            log(f"{g.uuid}:")
            g.apply()
        _write_status({"started": time.time(),
                       "gpus": {g.uuid: {"profile": g.prof.name if g.prof else None, "errors": g.errors}
                                for g in gpus}})
        _keep_fans(gpus)
    finally:
        manual = [g for g in gpus if g.curve or g.fixed]
        if manual:
            log("Deteniendo: ventiladores a modo automático")
        for g in manual:
            g.fans_auto()
        nvml.shutdown()


def release_fans() -> None:
    """ExecStopPost: si el servicio murió sin poder hacerlo (kill -9, sin memoria), suelta los ventiladores."""
    if os.environ.get("SERVICE_RESULT", "success") == "success":
        return
    nvml.init()
    for i in range(nvml.device_count()):
        dev = nvml.safe(nvml.Device, i)
        if dev:
            Gpu(dev, f"GPU {i}", None).fans_auto()
    nvml.shutdown()


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    try:
        release_fans() if argv == ["--release-fans"] else run()
    except nvml.NVMLError as e:
        log(f"NVML: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
