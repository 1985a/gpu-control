"""Grabación de lecturas en un archivo CSV."""
from __future__ import annotations

import csv
import datetime as dt
import os

from .backend import Sample
from .i18n import tk, tr

COLUMNS = [tk("fecha"), tk("temp_c"), tk("uso_gpu_pct"), tk("uso_mem_ctrl_pct"), tk("vram_mb"),
           tk("potencia_w"), tk("limite_w"), tk("nucleo_mhz"), tk("memoria_mhz"),
           tk("video_mhz"), tk("ventilador_pct"), tk("pstate"), tk("limitado_por")]


class CsvLog:
    """Archivo abierto mientras dura la grabación. Todos los métodos pueden lanzar OSError."""

    def __init__(self, folder: str):
        self.path = os.path.join(folder, f"gpu-control-{dt.datetime.now():%Y%m%d-%H%M%S}.csv")
        self.file = open(self.path, "w", newline="")  # noqa: SIM115 - lo cierra close()
        self.writer = csv.writer(self.file)
        self.writer.writerow([tr(column) for column in COLUMNS])

    def write(self, x: Sample) -> None:
        self.writer.writerow([dt.datetime.now().isoformat(timespec="milliseconds"), x.temp, x.gpu_util,
                              x.mem_ctrl_util, x.vram_used_mb, x.power, x.power_limit, x.clock_core,
                              x.clock_mem, x.clock_video, x.fan_percent[0] if x.fan_percent else "",
                              x.pstate, "|".join(map(tr, x.reasons))])

    def close(self) -> None:
        self.file.close()
