"""Canales de ventilador: cuántos declara cada tarjeta y qué se muestra de cada uno."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from gpucontrol import backend, nvml
from gpucontrol.common import fan_count_text, fan_lines


class FanTextTest(unittest.TestCase):
    def test_count(self):
        self.assertEqual([fan_count_text(n) for n in range(4)],
                         ["Sin control", "1 canal", "2 canales", "3 canales"])

    def test_one_line_per_channel(self):
        self.assertEqual(fan_lines([(100, 3309), (0, 0), (40, None), (None, None)]),
                         ["Canal 1: 100 % · 3 309 rpm", "Canal 2: 0 % · 0 rpm", "Canal 3: 40 %", "Canal 4: —"])

    def test_no_fans(self):
        self.assertEqual(len(fan_lines([])), 1)


class FanSampleTest(unittest.TestCase):
    def sample(self, count, rpm):
        dev = mock.Mock()
        # Lo que esta prueba no mira se comporta como un dato que el driver no ofrece.
        for name in dir(nvml.Device):
            if not name.startswith("_"):
                getattr(dev, name).side_effect = nvml.NVMLError(nvml.NVML_ERROR_NOT_SUPPORTED)
        dev.fan_speed.side_effect = lambda f: 30 + f
        dev.fan_rpm.side_effect = rpm
        real = backend.NvmlBackend.__new__(backend.NvmlBackend)
        real.devices = [dev]
        with mock.patch.object(real, "static", return_value=mock.Mock(fans=count)):
            return real.sample(0)

    def test_follows_what_the_card_reports(self):
        for count in range(4):
            s = self.sample(count, lambda f: 1000 + f)
            self.assertEqual(s.fan_channels, [(30 + f, 1000 + f) for f in range(count)])

    def test_old_driver_without_rpm(self):
        s = self.sample(2, nvml.NVMLError(nvml.NVML_ERROR_FUNCTION_NOT_FOUND))
        self.assertEqual(s.fan_channels, [(30, None), (31, None)])
        self.assertEqual(s.fan_percent, [30, 31])


if __name__ == "__main__":
    unittest.main()
