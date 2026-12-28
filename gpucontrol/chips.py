"""Datos que NVML no expone (proceso, ROPs, TMUs, die…), como hace GPU-Z con su base de datos.

Clave: Device ID PCI (vendor 10DE). Si tu tarjeta no está, esos campos salen como "—".
"""
from .i18n import tk

CHIPS = {
    # GeForce RTX 3080 Ti (GA102-225) — también la revisión LHR comparte ID
    0x2208: {
        "chip": "GA102",
        "process": "8 nm (Samsung 8N)",
        "transistors": tk("28 300 millones"),
        "die": "628 mm²",
        "rops": 112,
        "tmus": 320,
        "tensor": 320,
        "rt": 80,
        "mem_type": "GDDR6X",
        "release": tk("3 jun 2021"),
    },
}

# Proceso típico por arquitectura (cuando el ID no está en la tabla)
ARCH_PROCESS = {
    "Turing": "12 nm (TSMC 12FFN)",
    "Ampere": "8 nm (Samsung 8N)",
    "Ada Lovelace": "5 nm (TSMC 4N)",
    "Blackwell": "5 nm (TSMC 4NP)",
}


def lookup(device_id: int, architecture: str | None) -> dict:
    data = dict(CHIPS.get(device_id, {}))
    if "process" not in data and architecture in ARCH_PROCESS:
        data["process"] = ARCH_PROCESS[architecture]
    return data
