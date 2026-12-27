"""Helper privilegiado. La interfaz lo ejecuta con `pkexec` (polkit pide la contraseña).

Uso:
  gpu-control-helper apply   < perfil.json   {"gpu": "<uuid>", "profile": {...}}
  gpu-control-helper reset   [uuid]          restaura valores de fábrica

Valida todo contra los límites reales de NVML, guarda la configuración en
/etc/gpu-control/active.json y reinicia el servicio gpu-control.service,
que es quien aplica los ajustes y mantiene la curva del ventilador. Responde con una línea JSON:
{"ok": true, "errors": [lo que la tarjeta rechazó]} o {"ok": false, "error": "motivo"}.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import NoReturn

from . import nvml
from .profile import (ACTIVE_FILE, SYSTEM_DIR, Profile, ValidationError, current_boot_id,
                      read_status, validate)

SERVICE = "gpu-control.service"
MAX_INPUT = 64 * 1024
START_TIMEOUT = 10  # s


def _die(msg: str, code: int = 1) -> NoReturn:
    print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    sys.exit(code)


def _find_device(uuid: str) -> nvml.Device:
    for i in range(nvml.device_count()):
        d = nvml.safe(nvml.Device, i)
        if d and nvml.safe(d.uuid) == uuid:
            return d
    _die("No se encontró esa GPU")


def _load_active() -> dict:
    try:
        with open(ACTIVE_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) and isinstance(data.get("gpus"), dict) else {"gpus": {}}
    except (OSError, ValueError, RecursionError):
        return {"gpus": {}}


def _save_active(data: dict) -> None:
    os.makedirs(SYSTEM_DIR, mode=0o755, exist_ok=True)
    tmp = ACTIVE_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, ACTIVE_FILE)


def _systemctl(*args) -> bool:
    return subprocess.run(["/usr/bin/systemctl", *args], check=False,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def _restart_service() -> dict:
    """Reinicia el servicio y espera a que publique el resultado de aplicar los perfiles."""
    before = time.time()
    _systemctl("reset-failed", SERVICE)   # aplicar varias veces seguidas no debe topar con el límite de arranques
    if _systemctl("restart", SERVICE):
        while time.time() - before < START_TIMEOUT:
            status = read_status()
            if status.get("started", 0) >= before:
                return status
            time.sleep(0.1)
    _die("El servicio no arrancó; mira: journalctl -u gpu-control")


def _update(data: dict, uuid: str | None) -> None:
    """Guarda la configuración, la aplica y responde a la interfaz con lo que la tarjeta rechazó."""
    _save_active(data)
    boot = any(g.get("apply_on_boot") is True for g in data["gpus"].values() if isinstance(g, dict))
    _systemctl("enable" if boot else "disable", SERVICE)
    gpus = _restart_service().get("gpus", {})
    errors = [e for u, g in gpus.items() if uuid in (None, u) for e in g.get("errors", [])]
    print(json.dumps({"ok": True, "errors": errors}, ensure_ascii=False))


def cmd_apply() -> None:
    raw = sys.stdin.buffer.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        _die("Entrada demasiado grande")
    try:
        req = json.loads(raw)
        uuid = req["gpu"]
        prof = Profile.from_dict(req["profile"])
    except (ValueError, KeyError, TypeError, RecursionError):
        _die("JSON inválido")
    if not isinstance(uuid, str) or not uuid.startswith("GPU-") or len(uuid) > 64:
        _die("UUID inválido")

    nvml.init()
    try:
        validate(prof, *_find_device(uuid).limits())
    except ValidationError as e:
        _die(str(e))
    finally:
        nvml.shutdown()

    data = _load_active()
    data["gpus"][uuid] = prof.to_dict() | {"boot_id": current_boot_id()}
    _update(data, uuid)


def cmd_reset(uuid: str | None) -> None:
    data = _load_active()
    if uuid:
        data["gpus"].pop(uuid, None)
    else:
        data["gpus"] = {}
    _update(data, uuid)   # sin perfil, el servicio pone los valores de fábrica al arrancar


def _run(argv: list[str]) -> None:
    if not argv:
        _die("Falta el comando (apply | reset)")
    if argv[0] == "apply":
        cmd_apply()
    elif argv[0] == "reset":
        u = argv[1] if len(argv) > 1 else None
        if u is not None and (not u.startswith("GPU-") or len(u) > 64):
            _die("UUID inválido")
        cmd_reset(u)
    else:
        _die("Comando desconocido")


def main(argv=None) -> None:
    if os.geteuid() != 0:
        _die("Debe ejecutarse como root (vía pkexec)")
    os.umask(0o022)   # pkexec hereda la del usuario y la interfaz debe poder leer los archivos
    try:
        _run(sys.argv[1:] if argv is None else argv)
    except nvml.NVMLError as e:
        _die(f"NVML: {e}")
    except OSError as e:
        _die(f"No se pudo guardar la configuración: {e.strerror}")


if __name__ == "__main__":
    main()
