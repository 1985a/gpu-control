"""Perfiles de ajuste y curva de ventilador. Compartido por la interfaz, el helper y el servicio."""
from __future__ import annotations

import json
import math
import os
from itertools import pairwise
from dataclasses import asdict, dataclass, field

SYSTEM_DIR = "/etc/gpu-control"
ACTIVE_FILE = f"{SYSTEM_DIR}/active.json"
STATUS_DIR = "/run/gpu-control"
STATUS_FILE = f"{STATUS_DIR}/status.json"
USER_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "gpu-control")
USER_PROFILES = os.path.join(USER_DIR, "profiles.json")

FAN_MODES = ("auto", "curve", "fixed")
DEFAULT_CURVE = [(30, 30), (50, 40), (65, 55), (75, 75), (83, 100)]


@dataclass
class Profile:
    name: str = "Predeterminado"
    power_limit: float | None = None        # W; None = no tocar / predeterminado
    core_offset: int = 0                    # MHz
    mem_offset: int = 0                     # MHz (unidades NVML)
    fan_mode: str = "auto"
    fan_fixed: int = 50                     # %
    fan_curve: list[tuple[int, int]] = field(default_factory=lambda: list(DEFAULT_CURVE))
    hysteresis: int = 3                     # °C
    apply_on_boot: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        d["fan_curve"] = [list(p) for p in self.fan_curve]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Profile:
        p = cls()
        for k in ("name", "power_limit", "core_offset", "mem_offset", "fan_mode",
                  "fan_fixed", "hysteresis", "apply_on_boot"):
            if k in d:
                setattr(p, k, d[k])
        if "fan_curve" in d:
            p.fan_curve = [(int(t), int(v)) for t, v in d["fan_curve"]]
        return p


class ValidationError(ValueError):
    pass


def validate(p: Profile, power_range=None, core_range=None, mem_range=None) -> Profile:
    """Revisa tipos y rangos. Los rangos (min, max) vienen de NVML cuando se conocen."""
    if not isinstance(p.name, str) or not (1 <= len(p.name) <= 40):
        raise ValidationError("Nombre de perfil inválido")
    if p.power_limit is not None:
        # bool es subclase de int y NaN/inf pasarían cualquier comparación de rango ausente
        if (not isinstance(p.power_limit, (int, float)) or isinstance(p.power_limit, bool)
                or not math.isfinite(p.power_limit) or p.power_limit <= 0):
            raise ValidationError("Límite de potencia inválido")
        if power_range and not (power_range[0] - 0.5 <= p.power_limit <= power_range[1] + 0.5):
            raise ValidationError(f"Potencia fuera de rango ({power_range[0]:.0f}–{power_range[1]:.0f} W)")
    for label, val, rng in (("núcleo", p.core_offset, core_range), ("memoria", p.mem_offset, mem_range)):
        if not isinstance(val, int) or isinstance(val, bool):
            raise ValidationError(f"Offset de {label} inválido")
        if rng and not (rng[0] <= val <= rng[1]):
            raise ValidationError(f"Offset de {label} fuera de rango ({rng[0]} a {rng[1]} MHz)")
        if not rng and abs(val) > 3000:
            raise ValidationError(f"Offset de {label} demasiado grande")
    if p.fan_mode not in FAN_MODES:
        raise ValidationError("Modo de ventilador inválido")
    if not isinstance(p.fan_fixed, int) or not (0 <= p.fan_fixed <= 100):
        raise ValidationError("Velocidad fija inválida")
    if not isinstance(p.hysteresis, int) or not (0 <= p.hysteresis <= 15):
        raise ValidationError("Histéresis inválida (0–15 °C)")
    if not (2 <= len(p.fan_curve) <= 12):
        raise ValidationError("La curva necesita entre 2 y 12 puntos")
    last_t = -1
    for t, v in p.fan_curve:
        if not (0 <= t <= 110 and 0 <= v <= 100):
            raise ValidationError("Punto de curva fuera de rango")
        if t <= last_t:
            raise ValidationError("Las temperaturas de la curva deben ir en aumento")
        last_t = t
    if not isinstance(p.apply_on_boot, bool):
        raise ValidationError("apply_on_boot inválido")
    return p


def curve_value(curve: list[tuple[int, int]], temp: float) -> float:
    """Interpolación lineal; fuera de los extremos se mantiene el valor del extremo."""
    if temp <= curve[0][0]:
        return float(curve[0][1])
    for (t0, v0), (t1, v1) in pairwise(curve):
        if temp <= t1:
            return v0 + (v1 - v0) * (temp - t0) / (t1 - t0)
    return float(curve[-1][1])


class FanController:
    """Curva con histéresis: sube de inmediato, baja solo cuando la temperatura
    cayó `hysteresis` grados, y como mucho `step_down` % por ciclo."""

    def __init__(self, curve, hysteresis=3, fan_min=0, fan_max=100, step_down=3):
        self.curve, self.hyst = curve, hysteresis
        self.fan_min, self.fan_max, self.step_down = fan_min, fan_max, step_down
        self.last: float | None = None

    def update(self, temp: float) -> int:
        target = curve_value(self.curve, temp)
        if self.last is not None and target < self.last:
            relaxed = curve_value(self.curve, temp + self.hyst)
            target = self.last if relaxed >= self.last else max(relaxed, self.last - self.step_down)
        self.last = target
        return round(min(self.fan_max, max(self.fan_min, target)))


# --- Archivos ------------------------------------------------------------
def load_user_profiles() -> list[Profile]:
    try:
        with open(USER_PROFILES) as f:
            items = json.load(f)
        return [Profile.from_dict(d) for d in items]
    except (OSError, ValueError, TypeError):
        return [
            Profile(name="Silencioso", power_limit=None, fan_mode="curve",
                    fan_curve=[(35, 30), (55, 35), (70, 50), (80, 75), (86, 100)]),
            Profile(name="Equilibrado", fan_mode="auto"),
            Profile(name="Rendimiento", core_offset=100, mem_offset=500, fan_mode="curve",
                    fan_curve=[(30, 40), (50, 50), (65, 65), (75, 85), (80, 100)]),
        ]


def save_user_profiles(profiles: list[Profile]) -> None:
    os.makedirs(USER_DIR, exist_ok=True)
    tmp = USER_PROFILES + ".tmp"
    with open(tmp, "w") as f:
        json.dump([p.to_dict() for p in profiles], f, indent=2, ensure_ascii=False)
    os.replace(tmp, USER_PROFILES)


def read_status() -> dict:
    try:
        with open(STATUS_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}
