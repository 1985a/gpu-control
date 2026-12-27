"""Grabación de lecturas en un archivo CSV."""
from __future__ import annotations

import csv
import datetime as dt
import os

from .backend import Sample

COLUMNS = ["fecha", "temp_c", "uso_gpu_pct", "uso_mem_ctrl_pct", "vram_mb", "potencia_w", "limite_w",
           "nucleo_mhz", "memoria_mhz", "video_mhz", "ventilador_pct", "pstate", "limitado_por"]


class CsvLog:
    """Archivo abierto mientras dura la grabación. Todos los métodos pueden lanzar OSError."""

    def __init__(self, folder: str):
        self.path = os.path.join(folder, f"gpu-control-{dt.datetime.now():%Y%m%d-%H%M%S}.csv")
        self.file = open(self.path, "w", newline="")  # noqa: SIM115 - lo cierra close()
        self.writer = csv.writer(self.file)
        self.writer.writerow(COLUMNS)

    def write(self, x: Sample) -> None:
        self.writer.writerow([dt.datetime.now().isoformat(timespec="milliseconds"), x.temp, x.gpu_util,
                              x.mem_ctrl_util, x.vram_used_mb, x.power, x.power_limit, x.clock_core,
                              x.clock_mem, x.clock_video, x.fan_percent[0] if x.fan_percent else "",
                              x.pstate, "|".join(x.reasons)])

    def close(self) -> None:
        self.file.close()
