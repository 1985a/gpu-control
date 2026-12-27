"""Datos dañados o malintencionados y fallos de la tarjeta: el helper los rechaza, el servicio no se
cae y los ventiladores nunca quedan fijos. Todo con una tarjeta simulada: no hace falta root ni GPU.
"""
import contextlib
import ctypes
import io
import json
import math
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)

from gpucontrol import backend, csvlog, daemon, helper, nvml, profile
from gpucontrol.profile import Profile, validate

LIMITS = ((100.0, 400.0), (-1000, 1000), (-2000, 3000))


class FakeDevice:
    """Tarjeta con dos ventiladores que anota las órdenes; `temps` son sus lecturas (None = fallo)."""

    def __init__(self, index=0, temps=(50,)):
        self.index, self.temps, self.calls = index, list(temps), []

    def uuid(self):
        return f"GPU-{self.index}"

    def limits(self):
        return LIMITS

    def power_default(self):
        return 350.0

    def fan_count(self):
        return 2

    def fan_min_max(self):
        return 30, 100

    def temperature(self):
        t = self.temps.pop(0) if len(self.temps) > 1 else self.temps[0]
        if t is None:
            raise nvml.NVMLError(999)
        return t

    def set_power_limit(self, watts):
        self.calls.append(("power", watts))

    def set_clock_offset(self, ctype, mhz):
        self.calls.append(("offset", ctype, mhz))

    def set_fan_speed(self, fan, percent):
        self.calls.append(("fan", fan, percent))

    def set_fan_auto(self, fan):
        self.calls.append(("auto", fan))
        print("AUTO", fan, flush=True)


def serve(active_file, status_dir, crash):
    """Proceso aparte: el servicio con la tarjeta simulada."""
    dev = FakeDevice()
    if crash:
        dev.temperature = lambda: 1 / 0
    with mock.patch.multiple(nvml, init=lambda: None, shutdown=lambda: None, device_count=lambda: 1,
                             Device=lambda _i: dev), \
         mock.patch.multiple(daemon, ACTIVE_FILE=active_file, STATUS_DIR=status_dir,
                             STATUS_FILE=os.path.join(status_dir, "status.json")):
        daemon.main([])


class TempDirTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gpuc-test-")
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def path(self, name):
        return os.path.join(self.dir, name)

    def write(self, name, content):
        with open(self.path(name), "w") as f:
            f.write(content if isinstance(content, str) else json.dumps(content))
        return self.path(name)

    def patch(self, module, **values):
        p = mock.patch.multiple(module, **values)
        p.start()
        self.addCleanup(p.stop)


class BadProfileTest(unittest.TestCase):
    def test_garbage_is_always_a_value_or_type_error(self):
        for bad in ({"power_limit": 10 ** 400}, {"power_limit": math.nan}, {"fan_curve": [[math.inf, 1], [2, 3]]},
                    {"fan_curve": 7}, {"fan_mode": ["auto"]}, {"fan_fixed": True}, {"hysteresis": True},
                    {"name": "x\nlínea falsa"}, {"name": "\x1b[2J"}, {"core_offset": 1.5}, [1], "x", None):
            with self.subTest(bad=bad), self.assertRaises((ValueError, TypeError)):
                validate(Profile.from_dict(bad), *LIMITS)

    def test_whole_floats_are_integers(self):
        p = validate(Profile.from_dict({"core_offset": 100.0, "hysteresis": 3.0}), *LIMITS)
        self.assertEqual((p.core_offset, p.hysteresis), (100, 3))


class UserProfilesTest(TempDirTest):
    def load(self, content):
        self.patch(profile, USER_PROFILES=self.write("profiles.json", content))
        return [p.name for p in profile.load_user_profiles()]

    def test_damaged_ones_are_skipped_and_kept_in_a_copy(self):
        text = '[{"name": "bueno", "mem_offset": 4000}, {"name": 5}, {"fan_curve": [[Infinity, 1]]}, 3]'
        self.assertEqual(self.load(text), ["bueno"])
        with open(self.path("profiles.json.bak")) as f:
            self.assertEqual(f.read(), text)

    def test_unreadable_file_gives_the_defaults(self):
        for text in ("{", '{"a": 1}', "[" * 60000):
            self.assertEqual(self.load(text), [p.name for p in profile.default_profiles()])

    def test_empty_list_stays_empty(self):
        self.assertEqual(self.load("[]"), [])
        self.assertFalse(os.path.exists(self.path("profiles.json.bak")))


class ServiceConfigTest(TempDirTest):
    def load(self, content):
        self.patch(daemon, ACTIVE_FILE=self.write("active.json", content))
        with contextlib.redirect_stdout(io.StringIO()):
            return sorted(daemon._load())

    def test_one_bad_profile_does_not_drop_the_others(self):
        self.assertEqual(self.load('{"gpus": {"A": {"name": "ok"}, "B": {"fan_curve": [[Infinity, 1]]}, "C": 1}}'), ["A"])

    def test_unreadable_config(self):
        for text in ("", "[]", "{", '{"gpus": 3}', "[" * 60000):
            self.assertEqual(self.load(text), [])

    def test_profile_from_another_boot_needs_apply_on_boot(self):
        gpus = {"hoy": {"boot_id": profile.current_boot_id()}, "ayer": {"boot_id": "otro"}, "antiguo": {},
                "siempre": {"boot_id": "otro", "apply_on_boot": True}}
        self.assertEqual(self.load({"gpus": gpus}), ["antiguo", "hoy", "siempre"])


class FanSafetyTest(TempDirTest):
    def run_service(self, prof, crash=False):
        """Arranca el servicio, espera su estado y le pide parar: (salida, código, segundos en parar)."""
        active = self.write("active.json", {"gpus": {"GPU-0": prof}})
        code = "import sys; sys.path.insert(0, sys.argv[1]); import test_robustness as t; t.serve(*sys.argv[2:4], sys.argv[4] == '1')"
        proc = subprocess.Popen([sys.executable, "-c", code, os.path.join(ROOT, "tests"), active, self.dir,
                                 str(int(crash))], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(proc.kill)
        limit = time.monotonic() + 10
        while not os.path.exists(self.path("status.json")) and time.monotonic() < limit:
            time.sleep(0.02)
        time.sleep(0.2)
        start = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=40)
        return out, proc.returncode, time.monotonic() - start

    def test_stops_at_once_and_releases_the_fans(self):
        for mode, released in (("fixed", True), ("curve", True), ("auto", False)):
            with self.subTest(mode=mode):
                out, code, seconds = self.run_service({"name": "p", "fan_mode": mode})
                self.assertEqual(code, 0)
                self.assertLess(seconds, 3)
                self.assertEqual("AUTO 1" in out.partition("Deteniendo")[2], released)
                os.remove(self.path("status.json"))

    def test_unexpected_error_releases_the_fans(self):
        out, code, _ = self.run_service({"name": "p", "fan_mode": "curve"}, crash=True)
        self.assertNotEqual(code, 0)
        self.assertIn("AUTO 1", out)

    def test_driver_takes_over_when_temperature_is_lost(self):
        dev = FakeDevice(temps=[80, *[None] * daemon.MAX_BLIND_READS, 80, 80])
        gpu = daemon.Gpu(dev, "GPU-0", Profile(fan_mode="curve"))
        with contextlib.redirect_stdout(io.StringIO()):
            for _ in range(daemon.MAX_BLIND_READS):
                gpu.follow_curve()
            self.assertNotIn(("auto", 0), dev.calls)
            gpu.follow_curve()
            self.assertEqual(dev.calls[-2:], [("auto", 0), ("auto", 1)])
            gpu.follow_curve()
        self.assertEqual(dev.calls[-1][0], "fan")

    def test_release_fans_only_after_a_failure(self):
        dev = FakeDevice()
        self.patch(nvml, init=lambda: None, shutdown=lambda: None, device_count=lambda: 1, Device=lambda _i: dev)
        for result, calls in (("success", []), ("signal", [("auto", 0), ("auto", 1)])):
            with mock.patch.dict(os.environ, SERVICE_RESULT=result), contextlib.redirect_stdout(io.StringIO()):
                daemon.main(["--release-fans"])
            self.assertEqual(dev.calls, calls)


class HelperTest(TempDirTest):
    """El helper con systemctl simulado: `service` hace de servicio al reiniciar."""

    def setUp(self):
        super().setUp()
        self.active = self.path("etc/active.json")
        self.status = {"started": time.time() + 60, "gpus": {"GPU-0": {"profile": "x", "errors": []}}}
        self.restart_ok = True
        self.patch(helper, SYSTEM_DIR=self.path("etc"), ACTIVE_FILE=self.active, START_TIMEOUT=0.3,
                   _systemctl=lambda *a: self.restart_ok or a[0] != "restart", read_status=lambda: self.status)
        self.patch(nvml, init=lambda: None, shutdown=lambda: None, device_count=lambda: 1, Device=FakeDevice)
        self.patch(os, geteuid=lambda: 0)

    def run_helper(self, *argv, stdin=""):
        out = io.StringIO()
        with mock.patch.object(sys, "stdin", mock.Mock(buffer=io.BytesIO(stdin.encode()))), \
             contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
            helper.main(list(argv))
        return json.loads(out.getvalue())

    def apply(self, **prof):
        return self.run_helper("apply", stdin=json.dumps({"gpu": "GPU-0", "profile": prof}))

    def test_rejects_bad_input_with_an_answer(self):
        for text in ("", "[]", "{", "[" * 60000, '{"gpu": "GPU-0", "profile": 1}', " " * 70000,
                     '{"gpu": "GPU-0", "profile": {"fan_curve": [[Infinity, 1]]}}', '{"gpu": "../x", "profile": {}}',
                     '{"gpu": "GPU-9", "profile": {}}', '{"gpu": "GPU-0", "profile": {"power_limit": 900}}'):
            with self.subTest(text=text[:50]):
                self.assertFalse(self.run_helper("apply", stdin=text)["ok"])
        self.assertFalse(os.path.exists(self.active))

    def test_reports_what_the_card_rejected(self):
        self.status["gpus"]["GPU-0"]["errors"] = ["Offset núcleo: no"]
        self.assertEqual(self.apply(name="x"), {"ok": True, "errors": ["Offset núcleo: no"]})

    def test_a_service_that_does_not_start_is_an_error(self):
        self.restart_ok = False
        self.assertFalse(self.apply(name="x")["ok"])
        self.restart_ok, self.status = True, {}
        self.assertFalse(self.apply(name="x")["ok"])
        self.assertFalse(self.run_helper("reset")["ok"])

    def test_config_is_readable_whatever_the_umask(self):
        old = os.umask(0o077)
        self.addCleanup(os.umask, old)
        self.assertTrue(self.apply(name="x")["ok"])
        self.assertEqual(os.stat(self.active).st_mode & 0o777, 0o644)
        self.assertEqual(os.stat(self.path("etc")).st_mode & 0o777, 0o755)

    def test_disk_or_driver_failure_is_an_answer(self):
        with mock.patch.object(helper, "_save_active", side_effect=OSError(28, "No space left on device")):
            self.assertIn("No space", self.apply(name="x")["error"])
        with mock.patch.object(nvml, "init", side_effect=nvml.NVMLError(9, "driver no cargado")):
            self.assertIn("driver no cargado", self.apply(name="x")["error"])


class MonitorTest(TempDirTest):
    def test_process_name_with_strange_bytes(self):
        libc = ctypes.CDLL(None)
        with open("/proc/self/comm", "rb") as f:
            before = f.read().strip()
        libc.prctl(15, b"juego\xff\n\x1b[1m", 0, 0, 0)   # PR_SET_NAME
        try:
            self.assertEqual(backend.process_name(os.getpid()), "juego\ufffd\ufffd\ufffd[1m")
        finally:
            libc.prctl(15, before, 0, 0, 0)

    def test_full_disk_is_an_oserror(self):
        """La ventana espera OSError para dejar de grabar y seguir."""
        log = csvlog.CsvLog(self.dir)
        log.file.close()
        log.file = open("/dev/full", "w", newline="")
        log.writer = csvlog.csv.writer(log.file)
        with self.assertRaises(OSError):
            for _ in range(5000):
                log.write(backend.MockBackend().sample(0))
        with self.assertRaises(OSError):
            log.close()

    def test_a_card_that_does_not_answer_is_skipped(self):
        def device(i):
            if i == 0:
                raise nvml.NVMLError(15)
            return FakeDevice(i)
        self.patch(nvml, init=lambda: None, device_count=lambda: 2, Device=device)
        self.assertEqual([d.index for d in backend.NvmlBackend().devices], [1])


class HelperResultTest(unittest.TestCase):
    def test_messages(self):
        try:
            from gpucontrol.app import helper_result
        except (ImportError, ValueError) as e:  # sin GTK 4 / libadwaita instalados
            self.skipTest(f"GTK no disponible: {e}")
        self.assertIn("cancelada", helper_result(126, "", "")[0])
        self.assertIn("agente de polkit", helper_result(127, "", "Error: No authentication agent found.")[0])
        self.assertIn("Sin autorización", helper_result(127, "", "Not authorized")[0])
        self.assertIn("roto", helper_result(1, '{"ok": false, "error": "roto"}\n', "")[0])
        self.assertIn("sin respuesta", helper_result(0, "", "")[0])
        self.assertEqual(helper_result(0, '{"ok": true, "errors": ["a"]}', ""), (None, ["a"]))


if __name__ == "__main__":
    unittest.main()
