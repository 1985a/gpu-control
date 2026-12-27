"""Pruebas de la lógica pura: validación de perfiles, curva y backend simulado.

Ejecutar desde la raíz del proyecto:  python3 -m unittest discover -s tests
"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gpucontrol.profile import FanController, Profile, ValidationError, curve_value, validate

POWER = (100.0, 400.0)
CORE = (-1000, 1000)
MEM = (-2000, 3000)


def ok(**kw):
    return validate(Profile(**kw), POWER, CORE, MEM)


class ValidateTest(unittest.TestCase):
    def test_default_profile_is_valid(self):
        self.assertIsInstance(ok(), Profile)

    def test_power_limit_inside_range(self):
        ok(power_limit=350)

    def test_power_limit_out_of_range(self):
        with self.assertRaises(ValidationError):
            ok(power_limit=500)

    def test_power_limit_rejects_nan_inf_bool_and_negative(self):
        # sin rango de NVML, NaN/inf pasarían cualquier comparación: deben rechazarse igual
        for bad in (math.nan, math.inf, True, -50, 0, "300"):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                validate(Profile(power_limit=bad))

    def test_offsets_must_be_int_and_in_range(self):
        for kw in ({"core_offset": 1.5}, {"core_offset": True}, {"mem_offset": 5000}, {"core_offset": -1500}):
            with self.subTest(kw=kw), self.assertRaises(ValidationError):
                ok(**kw)

    def test_offsets_without_nvml_range_have_a_hard_cap(self):
        with self.assertRaises(ValidationError):
            validate(Profile(core_offset=4000))

    def test_curve_must_increase_and_stay_in_range(self):
        for curve in ([(50, 40)], [(50, 40), (40, 60)], [(30, 30), (120, 100)], [(30, 30), (60, 150)]):
            with self.subTest(curve=curve), self.assertRaises(ValidationError):
                ok(fan_curve=curve)

    def test_fan_mode_and_fixed_speed(self):
        with self.assertRaises(ValidationError):
            ok(fan_mode="turbo")
        with self.assertRaises(ValidationError):
            ok(fan_fixed=120)

    def test_name_length(self):
        with self.assertRaises(ValidationError):
            ok(name="")
        with self.assertRaises(ValidationError):
            ok(name="x" * 41)

    def test_from_dict_rejects_garbage_curve(self):
        with self.assertRaises((ValueError, TypeError)):
            Profile.from_dict({"fan_curve": [["a", 1]]})


class CurveTest(unittest.TestCase):
    CURVE = ((30, 30), (50, 40), (80, 100))

    def test_interpolates_between_points(self):
        self.assertAlmostEqual(curve_value(self.CURVE, 40), 35.0)
        self.assertAlmostEqual(curve_value(self.CURVE, 65), 70.0)

    def test_holds_value_outside_the_ends(self):
        self.assertEqual(curve_value(self.CURVE, 10), 30.0)
        self.assertEqual(curve_value(self.CURVE, 95), 100.0)

    def test_hysteresis_rises_at_once_and_falls_slowly(self):
        fan = FanController(self.CURVE, hysteresis=3, step_down=3)
        self.assertEqual(fan.update(80), 100)
        # bajar 1 °C no basta para reducir (histéresis de 3 °C)
        self.assertEqual(fan.update(79), 100)
        # una caída grande baja como mucho step_down % por ciclo
        self.assertEqual(fan.update(40), 97)

    def test_respects_driver_min_and_max(self):
        fan = FanController(self.CURVE, fan_min=35, fan_max=90)
        self.assertEqual(fan.update(20), 35)
        fan = FanController(self.CURVE, fan_min=35, fan_max=90)
        self.assertEqual(fan.update(100), 90)


class MockBackendTest(unittest.TestCase):
    def test_mock_backend_gives_samples_without_hardware(self):
        os.environ["GPU_CONTROL_MOCK"] = "1"
        from gpucontrol.backend import open_backend

        backend = open_backend()
        self.assertTrue(backend.mock)
        static = backend.static(0)
        sample = backend.sample(0)
        self.assertTrue(static.name)
        self.assertIsNotNone(sample.temp)


class TempLevelTest(unittest.TestCase):
    """Color del medidor e insignia de temperatura (solo presentación)."""

    def setUp(self):
        try:
            from gpucontrol.common import temp_level
        except (ImportError, ValueError) as e:  # sin GTK 4 / libadwaita instalados
            self.skipTest(f"GTK no disponible: {e}")
        self.level = temp_level

    def test_niveles(self):
        self.assertEqual(self.level(None, 90), "")
        self.assertEqual(self.level(70, None), "")
        self.assertEqual(self.level(79, 90), "")
        self.assertEqual(self.level(80, 90), "warn")
        self.assertEqual(self.level(89, 90), "warn")
        self.assertEqual(self.level(90, 90), "fail")


if __name__ == "__main__":
    unittest.main()
