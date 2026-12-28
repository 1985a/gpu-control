"""Capa de datos: junta la información estática y las lecturas en vivo de cada GPU.

Dos implementaciones con la misma interfaz:
  * NvmlBackend — la real, vía NVML.
  * MockBackend — una RTX 3080 Ti simulada (GPU_CONTROL_MOCK=1) para probar sin tarjeta.
"""
from __future__ import annotations

import math
import os
import random
import time
from dataclasses import dataclass, field

from . import chips, nvml
from .i18n import tr
from .nvml import CLOCK_GRAPHICS, CLOCK_MEM, CLOCK_VIDEO, safe

VENDORS = {
    0x1043: "ASUS", 0x1458: "Gigabyte", 0x1462: "MSI", 0x19DA: "Zotac", 0x3842: "EVGA",
    0x10DE: "NVIDIA (Founders Edition)", 0x1569: "Palit", 0x196E: "PNY", 0x1B4C: "KFA2/Galax",
    0x1682: "XFX", 0x7377: "Colorful", 0x174B: "Sapphire", 0x1DA2: "Sapphire", 0x10B0: "Gainward",
}


@dataclass
class StaticInfo:
    index: int
    name: str
    vendor: str = "—"
    bus_id: str = "—"
    device_id: str = "—"
    subsystem: str = "—"
    uuid: str = "—"
    vbios: str = "—"
    driver: str = "—"
    cuda: str = "—"
    nvml: str = "—"
    architecture: str = "—"
    chip: str = "—"
    process: str = "—"
    transistors: str = "—"
    die: str = "—"
    release: str = "—"
    cuda_cores: int | None = None
    rops: int | None = None
    tmus: int | None = None
    tensor: int | None = None
    rt: int | None = None
    mem_type: str = "—"
    mem_total_mb: int | None = None
    bus_width: int | None = None
    bandwidth_gbs: float | None = None
    pcie_max: str = "—"
    clock_base_boost: int | None = None   # boost "de fábrica" (customer boost)
    clock_max_core: int | None = None
    clock_max_mem: int | None = None
    temp_slowdown: int | None = None
    temp_shutdown: int | None = None
    temp_max: int | None = None
    persistence: bool | None = None
    fans: int = 0
    kernel_module: str = "—"


@dataclass
class Limits:
    power_min: float | None = None
    power_max: float | None = None
    power_default: float | None = None
    core_offset: tuple[int, int, int] | None = None  # (actual, min, max)
    mem_offset: tuple[int, int, int] | None = None
    fan_min: int = 0
    fan_max: int = 100


@dataclass
class Sample:
    t: float
    temp: int | None = None
    gpu_util: int | None = None
    mem_ctrl_util: int | None = None
    vram_used_mb: int | None = None
    vram_total_mb: int | None = None
    power: float | None = None
    power_limit: float | None = None
    clock_core: int | None = None
    clock_mem: int | None = None
    clock_video: int | None = None
    fan_percent: list[int] = field(default_factory=list)
    fan_target: list[int] = field(default_factory=list)
    # Un (%, rpm) por canal que declara la tarjeta; None donde el driver no da el dato.
    fan_channels: list[tuple[int | None, int | None]] = field(default_factory=list)
    pstate: int | None = None
    reasons: list[str] = field(default_factory=list)
    pcie_link: str | None = None
    pcie_tx_mbs: float | None = None
    pcie_rx_mbs: float | None = None
    encoder: int | None = None
    decoder: int | None = None


def _kernel_module() -> str:
    try:
        with open("/sys/module/nvidia/version") as f:
            ver = f.read().strip()
    except OSError:
        return "—"
    flavour = "nvidia"
    try:
        with open("/proc/driver/nvidia/version") as f:
            if "Open Kernel Module" in f.read():
                flavour = "nvidia-open"
    except OSError:
        pass
    return f"{flavour} {ver}"


def process_name(pid: int) -> str:
    """El nombre lo elige cada programa: puede traer bytes que no son UTF-8 o caracteres de control."""
    try:
        with open(f"/proc/{pid}/comm", errors="replace") as f:
            name = f.read().rstrip("\n")
    except OSError:
        return "?"
    return "".join(c if c.isprintable() else "\ufffd" for c in name)


class NvmlBackend:
    mock = False

    def __init__(self):
        nvml.init()
        # una tarjeta que no responde no impide ver las demás
        found = (safe(nvml.Device, i) for i in range(nvml.device_count()))
        self.devices = [d for d in found if d]
        self._static: dict[int, StaticInfo] = {}

    def close(self):
        nvml.shutdown()

    def count(self) -> int:
        return len(self.devices)

    def static(self, i: int) -> StaticInfo:
        if i in self._static:
            return self._static[i]
        d = self.devices[i]
        s = StaticInfo(index=i, name=safe(d.name, default=f"GPU {i}"))
        pci = safe(d.pci)
        if pci:
            s.bus_id = pci["bus_id"].lower().removeprefix("00000000:")
            s.device_id = f"{pci['vendor_id']:04X} {pci['device_id']:04X}"
            s.subsystem = f"{pci['subsys_vendor']:04X} {pci['subsys_device']:04X}"
            s.vendor = VENDORS.get(pci["subsys_vendor"], f"PCI {pci['subsys_vendor']:04X}")
        s.uuid = safe(d.uuid, default="—")
        s.vbios = safe(d.vbios, default="—")
        s.driver = safe(nvml.driver_version, default="—")
        s.cuda = safe(nvml.cuda_version, default="—")
        s.nvml = safe(nvml.nvml_version, default="—")
        s.architecture = safe(d.architecture, default="—")
        extra = chips.lookup(pci["device_id"] if pci else -1, s.architecture)
        for k, v in extra.items():
            setattr(s, k, v)
        s.cuda_cores = safe(d.cuda_cores)
        s.bus_width = safe(d.bus_width)
        mem = safe(d.memory)
        if mem:
            s.mem_total_mb = round(mem[1] / 1024 / 1024)
        s.clock_max_core = safe(d.max_clock, CLOCK_GRAPHICS)
        s.clock_max_mem = safe(d.max_clock, CLOCK_MEM)
        s.clock_base_boost = safe(d.clock, CLOCK_GRAPHICS, nvml.CLOCK_ID_BOOST_MAX)
        if s.clock_max_mem and s.bus_width:
            # NVML reporta la mitad de la tasa efectiva (DDR): ancho de banda = reloj × 2 × bus / 8
            s.bandwidth_gbs = s.clock_max_mem * 2 * s.bus_width / 8 / 1000
        pm = safe(d.pcie_max)
        gmax = safe(d.pcie_gpu_max_gen)
        if pm:
            s.pcie_max = f"x{pm[1]} {pm[0]}.0" + (f" (GPU {gmax}.0)" if gmax and gmax != pm[0] else "")
        s.temp_slowdown = safe(d.temp_threshold, nvml.TEMP_THRESHOLD_SLOWDOWN)
        s.temp_shutdown = safe(d.temp_threshold, nvml.TEMP_THRESHOLD_SHUTDOWN)
        s.temp_max = safe(d.temp_threshold, nvml.TEMP_THRESHOLD_GPU_MAX)
        s.persistence = safe(d.persistence)
        s.fans = safe(d.fan_count, default=0) or 0
        s.kernel_module = _kernel_module()
        self._static[i] = s
        return s

    def limits(self, i: int) -> Limits:
        d = self.devices[i]
        lim = Limits()
        pc = safe(d.power_constraints)
        if pc:
            lim.power_min, lim.power_max = pc
        lim.power_default = safe(d.power_default)
        lim.core_offset = safe(d.clock_offset, CLOCK_GRAPHICS)
        lim.mem_offset = safe(d.clock_offset, CLOCK_MEM)
        mm = safe(d.fan_min_max)
        if mm:
            lim.fan_min, lim.fan_max = mm
        return lim

    def sample(self, i: int) -> Sample:
        d = self.devices[i]
        s = Sample(t=time.monotonic())
        s.temp = safe(d.temperature)
        u = safe(d.utilization)
        if u:
            s.gpu_util, s.mem_ctrl_util = u
        m = safe(d.memory)
        if m:
            s.vram_used_mb, s.vram_total_mb = round(m[0] / 1048576), round(m[1] / 1048576)
        s.power = safe(d.power)
        s.power_limit = safe(d.power_limit)
        s.clock_core = safe(d.clock_now, CLOCK_GRAPHICS)
        s.clock_mem = safe(d.clock_now, CLOCK_MEM)
        s.clock_video = safe(d.clock_now, CLOCK_VIDEO)
        n = self.static(i).fans
        s.fan_channels = [(safe(d.fan_speed, f), safe(d.fan_rpm, f)) for f in range(n)]
        s.fan_percent = [percent for percent, _ in s.fan_channels if percent is not None]
        s.fan_target = [v for v in (safe(d.fan_target, f) for f in range(n)) if v is not None]
        s.pstate = safe(d.pstate)
        r = safe(d.event_reasons)
        if r is not None:
            s.reasons = [label for bit, label in nvml.EVENT_REASONS if r & bit]
        link = safe(d.pcie_link)
        if link:
            s.pcie_link = f"x{link[1]} {link[0]}.0"
        tx = safe(d.pcie_throughput, nvml.PCIE_TX)
        rx = safe(d.pcie_throughput, nvml.PCIE_RX)
        s.pcie_tx_mbs = tx / 1024 if tx is not None else None
        s.pcie_rx_mbs = rx / 1024 if rx is not None else None
        s.encoder = safe(d.encoder)
        s.decoder = safe(d.decoder)
        return s

    def processes(self, i: int) -> list[tuple[int, int, str]]:
        return safe(self.devices[i].processes, default=[]) or []


class MockBackend:
    """RTX 3080 Ti simulada con carga que sube y baja."""
    mock = True

    def __init__(self):
        self.t0 = time.monotonic()
        self.temp = 45.0

    def close(self):
        pass

    def count(self) -> int:
        return 1

    def static(self, i: int) -> StaticInfo:
        s = StaticInfo(index=0, name=f"NVIDIA GeForce RTX 3080 Ti ({tr('simulada')})",
                       vendor=tr("[FABRICANTE]"),
                       bus_id="01:00.0", device_id="10DE 2208", subsystem="0000 0000",
                       uuid="GPU-00000000-0000-0000-0000-000000000000", vbios="94.02.xx.xx.xx",
                       driver="580.xx", cuda="13.0", nvml="13.580.xx", architecture="Ampere",
                       cuda_cores=10240, mem_total_mb=12288, bus_width=384,
                       clock_max_core=2100, clock_max_mem=9501, clock_base_boost=1665,
                       pcie_max="x16 4.0", temp_slowdown=90, temp_shutdown=98, temp_max=93,
                       persistence=True, fans=2, kernel_module="nvidia-open 580.xx")
        for k, v in chips.lookup(0x2208, "Ampere").items():
            setattr(s, k, v)
        s.bandwidth_gbs = s.clock_max_mem * 2 * s.bus_width / 8 / 1000
        return s

    def limits(self, i: int) -> Limits:
        return Limits(power_min=100.0, power_max=400.0, power_default=350.0,
                      core_offset=(0, -1000, 1000), mem_offset=(0, -2000, 6000),
                      fan_min=30, fan_max=100)

    def sample(self, i: int) -> Sample:
        t = time.monotonic() - self.t0
        load = max(0.0, min(1.0, 0.55 + 0.45 * math.sin(t / 9) + random.uniform(-0.05, 0.05)))
        self.temp += ((38 + 40 * load) - self.temp) * 0.08
        fan = int(max(30, min(100, (self.temp - 40) * 2.2 + 30)))
        s = Sample(t=time.monotonic(), temp=round(self.temp), gpu_util=round(load * 100),
                   mem_ctrl_util=round(load * 62), vram_used_mb=int(2100 + load * 7400),
                   vram_total_mb=12288, power=round(32 + load * 318 + random.uniform(-6, 6), 1),
                   power_limit=350.0, clock_core=int(210 + load * 1700 + random.uniform(-15, 15)),
                   clock_mem=405 if load < 0.1 else 9501, clock_video=int(555 + load * 1100),
                   fan_percent=[fan, fan], fan_target=[fan, fan],
                   fan_channels=[(fan, fan * 33), (fan, fan * 33 - 9)], pstate=8 if load < 0.1 else 0,
                   pcie_link="x16 4.0" if load > 0.1 else "x16 1.1",
                   pcie_tx_mbs=random.uniform(5, 120) * load, pcie_rx_mbs=random.uniform(20, 300) * load,
                   encoder=0, decoder=0)
        s.reasons = ["Inactiva"] if load < 0.1 else (["Potencia"] if load > 0.9 else [])
        return s

    def processes(self, i: int):
        return [(os.getpid(), 1_900 * 1048576, "G"), (1234, 6_400 * 1048576, "C")]


def open_backend():
    if os.environ.get("GPU_CONTROL_MOCK") == "1":
        return MockBackend()
    return NvmlBackend()
