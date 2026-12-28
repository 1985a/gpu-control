"""Perfiles de ajuste y curva de ventilador. Compartido por la interfaz, el helper y el servicio."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
from dataclasses import asdict, dataclass, field
from itertools import pairwise

from .i18n import LANGUAGES, tk, tr

SYSTEM_DIR = "/etc/gpu-control"
ACTIVE_FILE = f"{SYSTEM_DIR}/active.json"
STATUS_DIR = "/run/gpu-control"
STATUS_FILE = f"{STATUS_DIR}/status.json"
USER_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "gpu-control")
USER_PROFILES = os.path.join(USER_DIR, "profiles.json")
USER_CONFIG = os.path.join(USER_DIR, "config.json")

FAN_MODES = ("auto", "curve", "fixed")
INT_FIELDS = ("core_offset", "mem_offset", "fan_fixed", "hysteresis")
MAX_POWER = 5000            # W: tope de cordura cuando NVML no da el rango
ANY_OFFSET = (-10000, 10000)  # MHz: para perfiles guardados, que aún no se comparan con una tarjeta
DEFAULT_CURVE = [(30, 30), (50, 40), (65, 55), (75, 75), (83, 100)]


@dataclass
class Profile:
    name: str = tk("Predeterminado")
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
        """Lanza ValueError o TypeError si los datos no tienen forma de perfil."""
        if not isinstance(d, dict):
            raise TypeError("el perfil no es un objeto")
        p = cls()
        for k in ("name", "power_limit", "core_offset", "mem_offset", "fan_mode",
                  "fan_fixed", "hysteresis", "apply_on_boot"):
            if k in d:
                setattr(p, k, d[k])
        for k in INT_FIELDS:   # JSON admite 100.0; NVML solo enteros
            v = getattr(p, k)
            if isinstance(v, float) and v.is_integer():
                setattr(p, k, int(v))
        if "fan_curve" in d:
            try:
                p.fan_curve = [(int(t), int(v)) for t, v in d["fan_curve"]]
            except OverflowError:
                raise ValueError("curva con valores infinitos") from None
        return p


class ValidationError(ValueError):
    pass


def validate(p: Profile, power_range=None, core_range=None, mem_range=None) -> Profile:
    """Revisa tipos y rangos. Los rangos (min, max) vienen de NVML cuando se conocen."""
    if not isinstance(p.name, str) or not (1 <= len(p.name) <= 40) or not p.name.isprintable():
        raise ValidationError(tr("Nombre de perfil inválido"))
    if p.power_limit is not None:
        # bool es subclase de int; NaN e infinito no cumplen la comparación
        if (not isinstance(p.power_limit, (int, float)) or isinstance(p.power_limit, bool)
                or not (0 < p.power_limit <= MAX_POWER)):
            raise ValidationError(tr("Límite de potencia inválido"))
        if power_range and not (power_range[0] - 0.5 <= p.power_limit <= power_range[1] + 0.5):
            raise ValidationError(tr("Potencia fuera de rango ({low}–{high} W)",
                                     low=f"{power_range[0]:.0f}", high=f"{power_range[1]:.0f}"))
    for label, val, rng in ((tk("núcleo"), p.core_offset, core_range), (tk("memoria"), p.mem_offset, mem_range)):
        name = tr(label)
        if not isinstance(val, int) or isinstance(val, bool):
            raise ValidationError(tr("Offset de {label} inválido", label=name))
        if rng and not (rng[0] <= val <= rng[1]):
            raise ValidationError(tr("Offset de {label} fuera de rango ({low} a {high} MHz)",
                                     label=name, low=rng[0], high=rng[1]))
        if not rng and abs(val) > 3000:
            raise ValidationError(tr("Offset de {label} demasiado grande", label=name))
    if p.fan_mode not in FAN_MODES:
        raise ValidationError(tr("Modo de ventilador inválido"))
    if not isinstance(p.fan_fixed, int) or isinstance(p.fan_fixed, bool) or not (0 <= p.fan_fixed <= 100):
        raise ValidationError(tr("Velocidad fija inválida"))
    if not isinstance(p.hysteresis, int) or isinstance(p.hysteresis, bool) or not (0 <= p.hysteresis <= 15):
        raise ValidationError(tr("Histéresis inválida (0–15 °C)"))
    if not (2 <= len(p.fan_curve) <= 12):
        raise ValidationError(tr("La curva necesita entre 2 y 12 puntos"))
    last_t = -1
    for t, v in p.fan_curve:
        if not (0 <= t <= 110 and 0 <= v <= 100):
            raise ValidationError(tr("Punto de curva fuera de rango"))
        if t <= last_t:
            raise ValidationError(tr("Las temperaturas de la curva deben ir en aumento"))
        last_t = t
    if not isinstance(p.apply_on_boot, bool):
        raise ValidationError(tr("apply_on_boot inválido"))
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
def current_boot_id() -> str:
    """Identificador de este arranque del sistema: distingue lo aplicado hoy de lo de otra sesión."""
    try:
        with open("/proc/sys/kernel/random/boot_id") as f:
            return f.read().strip()
    except OSError:
        return ""


def default_profiles() -> list[Profile]:
    return [
        Profile(name=tk("Silencioso"), power_limit=None, fan_mode="curve",
                fan_curve=[(35, 30), (55, 35), (70, 50), (80, 75), (86, 100)]),
        Profile(name=tk("Equilibrado"), fan_mode="auto"),
        Profile(name=tk("Rendimiento"), core_offset=100, mem_offset=500, fan_mode="curve",
                fan_curve=[(30, 40), (50, 50), (65, 65), (75, 85), (80, 100)]),
    ]


def load_user_profiles() -> list[Profile]:
    """Los perfiles guardados. Los dañados se omiten y el archivo original se conserva en .bak."""
    profiles: list[Profile] = []
    damaged = False
    try:
        with open(USER_PROFILES) as f:
            items = json.load(f)
        if not isinstance(items, list):
            raise TypeError("se esperaba una lista")
    except OSError:
        return default_profiles()
    except (ValueError, TypeError, RecursionError):
        items, damaged = [], True
    for d in items:
        try:
            profiles.append(validate(Profile.from_dict(d), None, ANY_OFFSET, ANY_OFFSET))
        except (ValueError, TypeError):
            damaged = True
    if damaged:   # al guardar se reescribe el archivo y lo dañado se perdería
        with contextlib.suppress(OSError):
            shutil.copyfile(USER_PROFILES, USER_PROFILES + ".bak")
    return profiles or (default_profiles() if damaged else [])


def save_user_profiles(profiles: list[Profile]) -> None:
    os.makedirs(USER_DIR, exist_ok=True)
    tmp = USER_PROFILES + ".tmp"
    with open(tmp, "w") as f:
        json.dump([p.to_dict() for p in profiles], f, indent=2, ensure_ascii=False)
    os.replace(tmp, USER_PROFILES)


def profile_label(name: str) -> str:
    """Nombre para mostrar: los perfiles de fábrica se guardan en español y se ven en el idioma elegido."""
    own = {p.name for p in default_profiles()} | {tk("Personalizado"), Profile.name}
    return tr(name) if name in own else name


# --- idioma de la interfaz ---
def load_language() -> str:
    try:
        with open(USER_CONFIG, encoding="utf-8") as f:
            language = json.load(f)["language"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return "auto"
    return language if isinstance(language, str) and language in LANGUAGES else "auto"


def save_language(language: str) -> None:
    os.makedirs(USER_DIR, exist_ok=True)
    tmp = USER_CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"language": language}, f)
    os.replace(tmp, USER_CONFIG)


def read_status() -> dict:
    """Lo que publicó el servicio al aplicar; {} si no está en marcha."""
    try:
        with open(STATUS_FILE) as f:
            status = json.load(f)
    except (OSError, ValueError):
        return {}
    return status if isinstance(status, dict) else {}


def gpu_status(uuid: str) -> dict:
    """Estado de una tarjeta: {"profile": nombre o None, "errors": [...]}; {} si no hay servicio."""
    return read_status().get("gpus", {}).get(uuid) or {}
