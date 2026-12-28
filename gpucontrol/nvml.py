"""Bindings mínimos de NVML con ctypes (sin dependencias externas).

NVML (libnvidia-ml.so.1) viene con el driver NVIDIA (paquete nvidia-utils en Arch)
y funciona sin servidor gráfico: nada aquí depende de X11.

Cada función de NVML que la tarjeta o el driver no soporten lanza NVMLError;
las capas superiores usan `safe()` para convertir eso en None.
"""
from __future__ import annotations

import ctypes
from ctypes import (Structure, byref, c_char, c_char_p, c_int, c_uint,
                    c_ulonglong, c_void_p, create_string_buffer, sizeof)

from .i18n import tk

# --- Códigos y constantes -------------------------------------------------
NVML_SUCCESS = 0
NVML_ERROR_NOT_SUPPORTED = 3
NVML_ERROR_FUNCTION_NOT_FOUND = 13
NVML_ERROR_INSUFFICIENT_SIZE = 7

CLOCK_GRAPHICS, CLOCK_MEM, CLOCK_VIDEO = 0, 2, 3
CLOCK_ID_BOOST_MAX = 3
TEMP_GPU = 0
TEMP_THRESHOLD_SHUTDOWN, TEMP_THRESHOLD_SLOWDOWN, TEMP_THRESHOLD_GPU_MAX = 0, 1, 3
PCIE_TX, PCIE_RX = 0, 1
PSTATE_0 = 0

ARCHITECTURES = {
    2: "Kepler", 3: "Maxwell", 4: "Pascal", 5: "Volta", 6: "Turing",
    7: "Ampere", 8: "Ada Lovelace", 9: "Hopper", 10: "Blackwell",
}

# Motivos por los que la GPU baja sus relojes (clocks event / throttle reasons)
EVENT_REASONS = [
    (0x0000000000000001, tk("Inactiva")),
    (0x0000000000000002, tk("Reloj de aplicación")),
    (0x0000000000000004, tk("Potencia")),
    (0x0000000000000008, tk("Freno de hardware")),
    (0x0000000000000010, tk("Sync boost")),
    (0x0000000000000020, tk("Térmico (software)")),
    (0x0000000000000040, tk("Térmico (hardware)")),
    (0x0000000000000080, tk("Freno de potencia (hardware)")),
    (0x0000000000000100, tk("Reloj de pantalla")),
]


class NVMLError(Exception):
    def __init__(self, code: int, message: str = ""):
        self.code = code
        super().__init__(message or f"NVML error {code}")

    @property
    def not_supported(self) -> bool:
        return self.code in (NVML_ERROR_NOT_SUPPORTED, NVML_ERROR_FUNCTION_NOT_FOUND)


# --- Estructuras ---------------------------------------------------------
class PciInfo(Structure):
    _fields_ = [
        ("busIdLegacy", c_char * 16),
        ("domain", c_uint),
        ("bus", c_uint),
        ("device", c_uint),
        ("pciDeviceId", c_uint),
        ("pciSubSystemId", c_uint),
        ("busId", c_char * 32),
    ]


class Memory(Structure):
    _fields_ = [("total", c_ulonglong), ("free", c_ulonglong), ("used", c_ulonglong)]


class Utilization(Structure):
    _fields_ = [("gpu", c_uint), ("memory", c_uint)]


class ProcessInfo(Structure):  # nvmlProcessInfo_v2_t (usado por *_v3)
    _fields_ = [
        ("pid", c_uint),
        ("usedGpuMemory", c_ulonglong),
        ("gpuInstanceId", c_uint),
        ("computeInstanceId", c_uint),
    ]


class ClockOffset(Structure):  # nvmlClockOffset_v1_t (drivers 555+)
    _fields_ = [
        ("version", c_uint),
        ("type", c_uint),
        ("pstate", c_uint),
        ("clockOffsetMHz", c_int),
        ("minClockOffsetMHz", c_int),
        ("maxClockOffsetMHz", c_int),
    ]


CLOCK_OFFSET_V1 = sizeof(ClockOffset) | (1 << 24)


class FanSpeedInfo(Structure):  # nvmlFanSpeedInfo_v1_t (drivers 565+)
    _fields_ = [("version", c_uint), ("fan", c_uint), ("speed", c_uint)]


FAN_SPEED_V1 = sizeof(FanSpeedInfo) | (1 << 24)

_lib: ctypes.CDLL | None = None


def _load() -> ctypes.CDLL:
    global _lib
    if _lib is None:
        for name in ("libnvidia-ml.so.1", "libnvidia-ml.so"):
            try:
                _lib = ctypes.CDLL(name)
                break
            except OSError:
                continue
        if _lib is None:
            raise NVMLError(-1, tk("No se encontró libnvidia-ml.so.1 (instala nvidia-utils)"))
        _lib.nvmlErrorString.restype = c_char_p
    return _lib


def _fn(name: str):
    lib = _load()
    try:
        return getattr(lib, name)
    except AttributeError:
        raise NVMLError(NVML_ERROR_FUNCTION_NOT_FOUND, f"{name}: no existe en este driver") from None


def _call(name: str, *args) -> None:
    ret = _fn(name)(*args)
    if ret != NVML_SUCCESS:
        msg = _load().nvmlErrorString(ret)
        raise NVMLError(ret, f"{name}: {msg.decode() if msg else ret}")


def _string(name: str, *args, size: int = 96) -> str:
    buf = create_string_buffer(size)
    _call(name, *args, buf, c_uint(size))
    return buf.value.decode(errors="replace")


def _uint(name: str, *args) -> int:
    v = c_uint()
    _call(name, *args, byref(v))
    return v.value


def _int(name: str, *args) -> int:
    v = c_int()
    _call(name, *args, byref(v))
    return v.value


def safe(fn, *args, default=None):
    """Llama fn(*args); si NVML dice 'no soportado' (u otro error) devuelve default."""
    try:
        return fn(*args)
    except NVMLError:
        return default


# --- Sistema -------------------------------------------------------------
def init() -> None:
    _call("nvmlInit_v2")


def shutdown() -> None:
    safe(_call, "nvmlShutdown")


def driver_version() -> str:
    return _string("nvmlSystemGetDriverVersion", size=80)


def nvml_version() -> str:
    return _string("nvmlSystemGetNVMLVersion", size=80)


def cuda_version() -> str:
    v = _int("nvmlSystemGetCudaDriverVersion_v2")
    return f"{v // 1000}.{(v % 1000) // 10}"


def device_count() -> int:
    return _uint("nvmlDeviceGetCount_v2")


class Device:
    """Una GPU. Todos los métodos lanzan NVMLError si no hay soporte."""

    def __init__(self, index: int):
        self.index = index
        self.handle = c_void_p()
        _call("nvmlDeviceGetHandleByIndex_v2", c_uint(index), byref(self.handle))

    # ---- Información estática ----
    def name(self) -> str:
        return _string("nvmlDeviceGetName", self.handle)

    def uuid(self) -> str:
        return _string("nvmlDeviceGetUUID", self.handle)

    def vbios(self) -> str:
        return _string("nvmlDeviceGetVbiosVersion", self.handle)

    def pci(self) -> dict:
        p = PciInfo()
        _call("nvmlDeviceGetPciInfo_v3", self.handle, byref(p))
        return {
            "bus_id": p.busId.decode(errors="replace"),
            "vendor_id": p.pciDeviceId & 0xFFFF,
            "device_id": p.pciDeviceId >> 16,
            "subsys_vendor": p.pciSubSystemId & 0xFFFF,
            "subsys_device": p.pciSubSystemId >> 16,
        }

    def architecture(self) -> str:
        a = _uint("nvmlDeviceGetArchitecture", self.handle)
        return ARCHITECTURES.get(a, f"? ({a})")

    def cuda_cores(self) -> int:
        return _uint("nvmlDeviceGetNumGpuCores", self.handle)

    def bus_width(self) -> int:
        return _uint("nvmlDeviceGetMemoryBusWidth", self.handle)

    def persistence(self) -> bool:
        return bool(_uint("nvmlDeviceGetPersistenceMode", self.handle))

    def pcie_max(self) -> tuple[int, int]:
        return (_uint("nvmlDeviceGetMaxPcieLinkGeneration", self.handle),
                _uint("nvmlDeviceGetMaxPcieLinkWidth", self.handle))

    def pcie_gpu_max_gen(self) -> int:
        return _uint("nvmlDeviceGetGpuMaxPcieLinkGeneration", self.handle)

    def max_clock(self, ctype: int) -> int:
        return _uint("nvmlDeviceGetMaxClockInfo", self.handle, c_uint(ctype))

    def clock(self, ctype: int, clock_id: int) -> int:
        return _uint("nvmlDeviceGetClock", self.handle, c_uint(ctype), c_uint(clock_id))

    def temp_threshold(self, kind: int) -> int:
        return _uint("nvmlDeviceGetTemperatureThreshold", self.handle, c_uint(kind))

    # ---- Sensores ----
    def memory(self) -> tuple[int, int]:
        m = Memory()
        _call("nvmlDeviceGetMemoryInfo", self.handle, byref(m))
        return m.used, m.total

    def utilization(self) -> tuple[int, int]:
        u = Utilization()
        _call("nvmlDeviceGetUtilizationRates", self.handle, byref(u))
        return u.gpu, u.memory

    def temperature(self) -> int:
        return _uint("nvmlDeviceGetTemperature", self.handle, c_uint(TEMP_GPU))

    def clock_now(self, ctype: int) -> int:
        return _uint("nvmlDeviceGetClockInfo", self.handle, c_uint(ctype))

    def power(self) -> float:
        return _uint("nvmlDeviceGetPowerUsage", self.handle) / 1000.0

    def power_limit(self) -> float:
        return _uint("nvmlDeviceGetEnforcedPowerLimit", self.handle) / 1000.0

    def power_constraints(self) -> tuple[float, float]:
        lo, hi = c_uint(), c_uint()
        _call("nvmlDeviceGetPowerManagementLimitConstraints", self.handle, byref(lo), byref(hi))
        return lo.value / 1000.0, hi.value / 1000.0

    def power_default(self) -> float:
        return _uint("nvmlDeviceGetPowerManagementDefaultLimit", self.handle) / 1000.0

    def pstate(self) -> int:
        return _int("nvmlDeviceGetPerformanceState", self.handle)

    def event_reasons(self) -> int:
        v = c_ulonglong()
        try:
            _call("nvmlDeviceGetCurrentClocksEventReasons", self.handle, byref(v))
        except NVMLError as e:
            if not e.not_supported:
                raise
            _call("nvmlDeviceGetCurrentClocksThrottleReasons", self.handle, byref(v))
        return v.value

    def pcie_link(self) -> tuple[int, int]:
        return (_uint("nvmlDeviceGetCurrPcieLinkGeneration", self.handle),
                _uint("nvmlDeviceGetCurrPcieLinkWidth", self.handle))

    def pcie_throughput(self, counter: int) -> int:
        """KB/s en la ventana de 20 ms más reciente."""
        return _uint("nvmlDeviceGetPcieThroughput", self.handle, c_uint(counter))

    def encoder(self) -> int:
        u, p = c_uint(), c_uint()
        _call("nvmlDeviceGetEncoderUtilization", self.handle, byref(u), byref(p))
        return u.value

    def decoder(self) -> int:
        u, p = c_uint(), c_uint()
        _call("nvmlDeviceGetDecoderUtilization", self.handle, byref(u), byref(p))
        return u.value

    # ---- Ventiladores ----
    def fan_count(self) -> int:
        return _uint("nvmlDeviceGetNumFans", self.handle)

    def fan_speed(self, fan: int) -> int:
        return _uint("nvmlDeviceGetFanSpeed_v2", self.handle, c_uint(fan))

    def fan_target(self, fan: int) -> int:
        return _uint("nvmlDeviceGetTargetFanSpeed", self.handle, c_uint(fan))

    def fan_rpm(self, fan: int) -> int:
        info = FanSpeedInfo(version=FAN_SPEED_V1, fan=fan)
        _call("nvmlDeviceGetFanSpeedRPM", self.handle, byref(info))
        return info.speed

    def fan_min_max(self) -> tuple[int, int]:
        lo, hi = c_uint(), c_uint()
        _call("nvmlDeviceGetMinMaxFanSpeed", self.handle, byref(lo), byref(hi))
        return lo.value, hi.value

    def set_fan_speed(self, fan: int, percent: int) -> None:
        _call("nvmlDeviceSetFanSpeed_v2", self.handle, c_uint(fan), c_uint(int(percent)))

    def set_fan_auto(self, fan: int) -> None:
        _call("nvmlDeviceSetDefaultFanSpeed_v2", self.handle, c_uint(fan))

    # ---- Procesos ----
    def _process_list(self, fname: str, size: int = 64):
        """Lista de NVML; si no cabe, NVML dice cuántos hay y se repite con ese tamaño."""
        for _ in range(3):
            count = c_uint(size)
            arr = (ProcessInfo * size)()
            try:
                _call(fname, self.handle, byref(count), arr)
                return arr, count.value
            except NVMLError as e:
                if e.not_supported:
                    return None, 0
                if e.code != NVML_ERROR_INSUFFICIENT_SIZE:
                    raise
                size = count.value + 16   # pueden aparecer procesos entre llamadas
        return None, 0

    def processes(self) -> list[tuple[int, int, str]]:
        """[(pid, bytes_vram, 'C'|'G')]"""
        out: dict[int, tuple[int, int, str]] = {}
        for fname, kind in (("nvmlDeviceGetComputeRunningProcesses_v3", "C"),
                            ("nvmlDeviceGetGraphicsRunningProcesses_v3", "G")):
            arr, count = self._process_list(fname)
            if arr is None:
                continue
            for i in range(count):
                p = arr[i]
                mem = p.usedGpuMemory if p.usedGpuMemory < (1 << 63) else 0
                prev = out.get(p.pid)
                kinds = kind if prev is None else "".join(sorted(set(prev[2] + kind)))
                out[p.pid] = (p.pid, max(mem, prev[1] if prev else 0), kinds)
        return sorted(out.values(), key=lambda t: -t[1])

    # ---- Offsets de reloj (overclock) ----
    def _offset_new(self, ctype: int) -> ClockOffset:
        o = ClockOffset(version=CLOCK_OFFSET_V1, type=ctype, pstate=PSTATE_0)
        _call("nvmlDeviceGetClockOffsets", self.handle, byref(o))
        return o

    def clock_offset(self, ctype: int) -> tuple[int, int, int]:
        """(actual, mínimo, máximo) en MHz para CLOCK_GRAPHICS o CLOCK_MEM."""
        try:
            o = self._offset_new(ctype)
            return o.clockOffsetMHz, o.minClockOffsetMHz, o.maxClockOffsetMHz
        except NVMLError as e:
            if not e.not_supported:
                raise
        if ctype == CLOCK_GRAPHICS:
            cur = _int("nvmlDeviceGetGpcClkVfOffset", self.handle)
            lo, hi = c_int(), c_int()
            _call("nvmlDeviceGetGpcClkMinMaxVfOffset", self.handle, byref(lo), byref(hi))
        else:
            cur = _int("nvmlDeviceGetMemClkVfOffset", self.handle)
            lo, hi = c_int(), c_int()
            _call("nvmlDeviceGetMemClkMinMaxVfOffset", self.handle, byref(lo), byref(hi))
        return cur, lo.value, hi.value

    def set_clock_offset(self, ctype: int, mhz: int) -> None:
        try:
            o = ClockOffset(version=CLOCK_OFFSET_V1, type=ctype, pstate=PSTATE_0,
                            clockOffsetMHz=int(mhz))
            _call("nvmlDeviceSetClockOffsets", self.handle, byref(o))
            return
        except NVMLError as e:
            if not e.not_supported:
                raise
        name = "nvmlDeviceSetGpcClkVfOffset" if ctype == CLOCK_GRAPHICS else "nvmlDeviceSetMemClkVfOffset"
        _call(name, self.handle, c_int(int(mhz)))

    def limits(self) -> tuple:
        """Rangos (mín, máx) de potencia, offset de núcleo y offset de memoria; None si no se conocen."""
        core = safe(self.clock_offset, CLOCK_GRAPHICS)
        mem = safe(self.clock_offset, CLOCK_MEM)
        return safe(self.power_constraints), core[1:] if core else None, mem[1:] if mem else None

    def set_power_limit(self, watts: float) -> None:
        _call("nvmlDeviceSetPowerManagementLimit", self.handle, c_uint(round(watts * 1000)))
