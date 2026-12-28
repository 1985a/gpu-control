"""Monitores: recolocar, guardar y no colar nada raro en la configuración de sway. No toca los de verdad."""
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)

from gpucontrol import desktops, screens
from gpucontrol.edid import Edid, parse_edid, read_edid
from gpucontrol.screen_help import (absent, apply_or_recover, diagnose, explain, missing, no_image, port_steps,
                                    signal_status)
from gpucontrol.screens import (Context, Mode, Screen, ScreenError, SwayScreens, config_modes, config_text,
                                free_ports, layout_commands, plugged_connectors, rearrange)

FHD, QHD = Mode(1920, 1080, 60000), Mode(2560, 1440, 164983)
MODES = (FHD, QHD)


def output(name, x, serial="1", **kw):
    return {"name": name, "make": "Marca", "model": "M1", "serial": serial, "active": True, "scale": 1.0,
            "transform": "normal", "rect": {"x": x, "y": 0, "width": 1920, "height": 1080},
            "current_mode": {"width": 1920, "height": 1080, "refresh": 60000},
            "modes": [{"width": m.width, "height": m.height, "refresh": m.mhz} for m in (QHD, FHD, FHD)], **kw}


def pair():
    return screens.parse_outputs([output("DP-2", 1920, "2"), output("DP-3", 0)])


class LayoutTest(unittest.TestCase):
    def test_parse(self):
        a, b = pair()
        self.assertEqual([a.name, b.name], ["DP-3", "DP-2"])   # de izquierda a derecha
        self.assertEqual((a.mode, a.modes, a.best()), (FHD, MODES, QHD))   # sin repetidos
        self.assertEqual(a.ident, "Marca M1 1")

    def test_parse_off_or_incomplete(self):
        off, = screens.parse_outputs([{"name": "HDMI-A-1", "make": None, "active": False, "scale": -1.0,
                                       "transform": None, "modes": []}])
        self.assertEqual((off.mode, off.title, off.scale, off.best()), (None, "HDMI-A-1", 1.0, None))

    def test_neighbour_moves_and_comes_back(self):
        before = pair()
        after = rearrange(before, "DP-3", QHD)
        self.assertEqual([(s.x, s.width) for s in after], [(0, 2560), (2560, 1920)])
        self.assertEqual(layout_commands(before, after),
                         "output DP-3 mode 2560x1440@164.983Hz pos 0 0; output DP-2 pos 2560 0")
        self.assertEqual(rearrange(after, "DP-3", FHD), before)

    def test_left_neighbour_stays(self):
        after = rearrange(pair(), "DP-2", QHD)
        self.assertEqual([s.x for s in after], [0, 1920])

    def test_below_scale_and_rotation(self):
        top = Screen("A", "A", "A", mode=FHD, modes=MODES, width=1920, height=1080)
        below = Screen("B", "B", "B", mode=FHD, modes=MODES, y=1080, width=1920, height=1080)
        self.assertEqual(rearrange([top, below], "A", QHD)[1].y, 1440)
        half = Screen("C", "C", "C", mode=FHD, modes=MODES, width=540, height=960, scale=2.0, rotated=True)
        new = half.with_mode(QHD)
        self.assertEqual((new.width, new.height), (720, 1280))

    def test_rates(self):
        self.assertEqual([Mode(1, 1, v).rate for v in (60000, 59940, 164983)], ["60 Hz", "59,94 Hz", "164,98 Hz"])


class SavedFileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.conf = os.path.join(self.dir, "config")
        for name, value in (("USER_DIR", self.dir), ("SAVED_FILE", os.path.join(self.dir, "monitores.conf"))):
            p = mock.patch.object(screens, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.sway = SwayScreens()
        self.sway.config_path = lambda: self.conf

    def test_by_identity_and_keeps_absent(self):
        text = config_text(pair())
        self.assertIn('output "Marca M1 1" mode 1920x1080@60.000Hz pos 0 0\n', text)
        only_one = config_text(rearrange(pair()[:1], "DP-3", QHD), text)
        self.assertIn('"Marca M1 2"', only_one)
        self.assertEqual(only_one.count('"Marca M1 1"'), 1)
        self.assertIn("2560x1440", only_one)

    def test_hostile_or_repeated_identity_uses_connector(self):
        for bad in ('x" exec malo', "x\nexec malo", "x; exec malo", "$mod", "a\\"):
            text = config_text(screens.parse_outputs([output("DP-1", 0, bad)]))
            self.assertIn('output "DP-1" mode', text)
            self.assertNotIn("malo", text)
        twins = config_text(screens.parse_outputs([output("DP-1", 0), output("DP-2", 1920)]))
        self.assertIn('"DP-1"', twins)
        self.assertIn('"DP-2"', twins)

    def test_save_and_forget(self):
        self.assertFalse(self.sway.saved())
        self.sway.save(pair())
        self.assertTrue(self.sway.saved())
        self.sway.forget()
        self.assertFalse(self.sway.saved())

    def test_include_once_through_symlink(self):
        real = os.path.join(self.dir, "real")
        with open(real, "w") as f:
            f.write("# include comentado\nset $mod Mod4")   # sin salto final
        os.symlink(real, self.conf)
        self.assertFalse(self.sway.is_included())
        self.sway.add_include()
        self.assertTrue(self.sway.is_included())
        self.assertTrue(os.path.islink(self.conf))
        with open(real) as f:
            self.assertTrue(f.read().startswith("# include comentado\nset $mod Mod4\n"))

    def test_include_unwritable(self):
        self.conf = os.path.join(self.dir, "no", "config")
        with self.assertRaises(ScreenError):
            self.sway.add_include()


class ApplyTest(unittest.TestCase):
    def test_reports_mode_not_adopted(self):
        sway, before = SwayScreens(), pair()
        after = rearrange(before, "DP-3", QHD)
        with mock.patch.object(screens, "SETTLE", 0.3), mock.patch.object(sway, "_command") as send:
            with mock.patch.object(sway, "screens", return_value=before), self.assertRaises(ScreenError) as e:
                sway.apply(after)
            self.assertEqual(e.exception.kind, "ignored")
            with mock.patch.object(sway, "screens", return_value=before[1:]), self.assertRaises(ScreenError) as e:
                sway.apply(after)
            self.assertEqual(e.exception.kind, "gone")
            with mock.patch.object(sway, "screens", side_effect=[before, before[1:], after]):
                sway.apply(after)   # se desconecta un instante y vuelve
            send.reset_mock()
            with mock.patch.object(sway, "screens", return_value=after):
                sway.apply(after)   # nada que cambiar
        send.assert_not_called()

    def fake_sway(self, reply, delay=0.0):
        """Un socket que contesta como sway, tarde si hace falta. Devuelve lo que recibió."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path, got = os.path.join(tmp.name, "s"), []
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(path)
        server.listen()

        def serve():
            conn, _ = server.accept()
            with conn:
                got.append(conn.recv(4096))
                time.sleep(delay)
                conn.sendall(b"i3-ipc" + struct.pack("=II", len(reply), 0) + reply)

        thread = threading.Thread(target=serve)
        thread.start()
        self.addCleanup(thread.join)
        env = mock.patch.dict(os.environ, {"SWAYSOCK": path})
        env.start()
        self.addCleanup(env.stop)
        return got

    def test_waits_for_a_slow_mode_change(self):
        """swaymsg se rinde a los 3 s; una RTX 3080 Ti tardó más y el monitor se quedó sin deshacer."""
        got = self.fake_sway(b'[{"success": true}]', delay=3.3)
        SwayScreens()._command("output DP-3 mode 1x1")
        self.assertTrue(got[0].endswith(b"output DP-3 mode 1x1"))

    def test_rejected_or_unreadable(self):
        self.fake_sway(b'[{"success": true}, {"success": false, "error": "modo malo"}]')
        with self.assertRaisesRegex(ScreenError, "modo malo"):
            SwayScreens()._command("x")
        self.fake_sway(b"no es json")
        with self.assertRaisesRegex(ScreenError, "ilegible"):
            SwayScreens().screens()

    def test_without_sway(self):
        with mock.patch.dict(os.environ, {"SWAYSOCK": "/nada"}), self.assertRaises(ScreenError):
            SwayScreens().screens()
        with mock.patch.dict(os.environ):
            os.environ.pop("SWAYSOCK", None)
            os.environ["XDG_CURRENT_DESKTOP"] = "Otro"
            with mock.patch("shutil.which", return_value=None):
                backend, hint = desktops.open_screens(False)
            self.assertIsNone(backend)
            self.assertIn("wlr-randr", hint)


class FakeBackend:
    """Falla con cada `kind` de la lista, por orden; None = lo consigue."""

    def __init__(self, *kinds):
        self.kinds, self.calls = list(kinds), []

    def apply(self, after):
        self.calls.append(str(after[0].mode))
        if kind := self.kinds.pop(0):
            raise ScreenError(kind, kind)

    def power_cycle(self, name, _pause):
        self.calls.append(f"ciclo {name}")


class HelpTest(unittest.TestCase):
    LOW = Mode(2560, 1440, 59951)

    def layout(self):
        first, second = pair()
        first = Screen(**{**vars(first), "modes": (*first.modes, self.LOW)})
        return rearrange([first, second], "DP-3", QHD)

    def test_recovers_step_by_step(self):
        b = FakeBackend("ignored", None)
        self.assertEqual(apply_or_recover(b, self.layout(), "DP-3", 0)[0].mode, QHD)
        self.assertEqual(b.calls, [str(QHD), "ciclo DP-3", str(QHD)])
        b = FakeBackend("rejected", "rejected", None)
        self.assertEqual(apply_or_recover(b, self.layout(), "DP-3", 0)[0].mode, self.LOW)

    def test_gives_up_with_the_first_error(self):
        with self.assertRaises(ScreenError) as e:
            apply_or_recover(FakeBackend("gone", "ignored", "ignored"), self.layout(), "DP-3", 0)
        self.assertEqual(e.exception.kind, "gone")

    def test_does_not_insist_if_the_driver_hangs(self):
        b = FakeBackend("timeout")
        with self.assertRaises(ScreenError):
            apply_or_recover(b, self.layout(), "DP-3", 0)
        self.assertEqual(len(b.calls), 1)

    def test_steps_end_restarting_the_computer(self):
        for kind in ("timeout", "gone", "rejected", "ignored", ""):
            cause, steps = explain(ScreenError("x", kind))
            self.assertTrue(cause)
            self.assertIn("equipo", steps[-1])

    def test_diagnose(self):
        first = pair()[0]
        self.assertIn("puerto", diagnose(first, Context(requested={"DP-3": (3840, 2160, 60.0)})).title)
        self.assertEqual(diagnose(first, Context(requested={"DP-3": (1920, 1080, 60.0)})).title,
                         "No usa su resolución nativa")
        self.assertIsNone(diagnose(first, Context(saved={first.ident: FHD})))   # lo eligió: no se insiste
        self.assertEqual(diagnose(first, Context(saved={first.ident: QHD})).fix, QHD)
        gone = diagnose(first, Context(saved={first.ident: Mode(3840, 2160, 60000)}))
        self.assertTrue(gone.steps)
        basic = Screen("A", "A", "A", mode=Mode(1024, 768, 60000), modes=(Mode(1024, 768, 60000),))
        self.assertIn("identifica", diagnose(basic, Context()).title)
        self.assertIsNone(diagnose(Screen("A", "A", "A", active=False), Context()))

    def test_config_modes(self):
        text = ("#output DP-1 mode 1x1\noutput DP-2 mode 2560x1440@120Hz\noutput DP-3 pos 0 0 res 1920x1080\n"
                'output "Marca M1 1" mode --custom 800x600@59.94hz\noutput DP-2 pos 1920 0\n')
        self.assertEqual(config_modes(text), {"DP-2": (2560, 1440, 120.0), "DP-3": (1920, 1080, 0.0),
                                              "Marca M1 1": (800, 600, 59.94)})

    def test_plugged_connectors(self):
        with tempfile.TemporaryDirectory() as root:
            for name, status in (("card0-DP-1", "disconnected"), ("card0-HDMI-A-1", "connected")):
                os.mkdir(os.path.join(root, name))
                with open(os.path.join(root, name, "status"), "w") as f:
                    f.write(status + "\n")
            self.assertEqual(plugged_connectors(root), {"HDMI-A-1"})


class PortTest(unittest.TestCase):
    """Un puerto puede fallar con un monitor y servir con otro: hay que decir a cuál pasar el cable."""

    def test_free_ports_of_the_same_card(self):
        with tempfile.TemporaryDirectory() as root:
            for name, status in (("card0-DP-1", "disconnected"), ("card0-DP-2", "connected"),
                                 ("card0-DP-10", "disconnected"), ("card0-HDMI-A-1", "disconnected"),
                                 ("card0-DP-4", "unknown"), ("card0-Writeback-1", "disconnected"),
                                 ("card1-DP-5", "disconnected"), ("card1-HDMI-A-2", "connected"),
                                 ("card1-eDP-1", "connected")):
                os.mkdir(os.path.join(root, name))
                with open(os.path.join(root, name, "status"), "w") as f:
                    f.write(status + "\n")
            ports = free_ports(root)
            self.assertEqual(ports["DP-2"], ("DP-1", "DP-10", "HDMI-A-1"))
            self.assertEqual(ports["HDMI-A-2"], ("DP-5",))
            os.mkdir(os.path.join(root, "card1-DP-2"))   # el mismo nombre en dos tarjetas: no se adivina
            with open(os.path.join(root, "card1-DP-2", "status"), "w") as f:
                f.write("connected\n")
            self.assertNotIn("DP-2", free_ports(root))

    def test_names_the_free_port_then_the_swap(self):
        layout = pair()
        steps = port_steps("DP-3", Context(free={"DP-3": ("DP-1", "HDMI-A-1")}), layout)
        self.assertIn("DP-1", steps[0])
        self.assertNotIn("HDMI", steps[0])
        self.assertIn("DP-2", steps[1])
        self.assertIn("HDMI-A-1", port_steps("DP-3", Context(free={"DP-3": ("HDMI-A-1",)}))[0])
        self.assertEqual(len(port_steps("DP-3", Context())), 1)   # nada libre ni con quién cambiar: solo el cable
        self.assertEqual(port_steps("eDP-1", Context(), layout), ())   # la pantalla de un portátil no tiene cable

    def test_every_connection_problem_names_the_port(self):
        ctx = Context(free={"DP-3": ("DP-1",)})
        slow = Mode(2560, 1440, 119998)
        g5 = Screen("DP-3", "A", "A", mode=slow, modes=(slow,),
                    edid=Edid(native=(2560, 1440), modes=((2560, 1440, 179952),)))
        basic = Screen("DP-3", "A", "A", mode=Mode(1024, 768, 60000), modes=(Mode(1024, 768, 60000),))
        ports = port_steps("DP-3", ctx)
        for steps in (diagnose(g5, ctx).steps, diagnose(basic, ctx).steps, missing("DP-3", ctx).steps,
                      no_image(g5, ctx).steps, *(explain(ScreenError("x", k), ports)[1] for k in ("gone", "rejected",
                                                                                                "ignored"))):
            self.assertIn("DP-1", " ".join(steps))

    def test_no_image_asks_for_the_native_resolution_only_if_needed(self):
        first = pair()[0]
        self.assertIn(str(QHD), " ".join(no_image(first, Context()).steps))
        self.assertNotIn(str(QHD), " ".join(no_image(first.with_mode(QHD), Context()).steps))

    def test_saved_monitor_that_is_not_detected(self):
        layout = pair()
        ctx = Context(saved={"Marca M1 1": FHD, "Otra X 9": FHD, "DP-7": FHD}, free={"DP-3": ("DP-1",)})
        self.assertEqual([p.title for p in absent(layout, ctx)], ["No se detecta Otra X 9"])
        # si hay uno conectado que no arrancó, puede ser ese: ya tiene su propio aviso
        self.assertEqual(absent(layout, replace(ctx, plugged=frozenset({"DP-1"}))), [])


# Primer bloque real de un ViewSonic VX2757 y de un Samsung Odyssey G5, sin el número de serie
VX2757 = ("00ffffffffffff005a6331f901010101131b0104a53c22782fba25a35650a0280e5054bfef80b300a940950090408180814081000101"
          "023a801871382d40582c450056502100001e80418050703827400820980456502100001e000000fd00304c535311010a2020202020"
          "20000000fc005658323735370a2020202020200102")
G5 = ("00ffffffffffff004c2d0c753436543018230104b54628783be905a8554aa7270b5054bfef80714f810081c081809500a9c0b3000101"
      "eefc005aa0a029500d203500bb892100001a000000fd0c30b40c0c47010a202020202020000000fc004f6479737365792047350a2020"
      "000000ff0000000000000000000000000000")


# Su extensión DisplayID: 1440p a 179,95 Hz y 1080p a 179,91 Hz solo aparecen aquí
G5_DISPLAYID = "7012790300030128e0130184ff0959000c801f009f05280002000400ee9c00047f0759000c801f0037041e000200090"


def block(text):
    data = bytes.fromhex(text)[:126] + b"\0"
    return data + bytes([-sum(data) % 256])


class VrrTest(unittest.TestCase):
    """Cambiar el VRR en sway y guardarlo."""

    def screens(self, on):
        return screens.parse_outputs([output("DP-3", 0, features={"adaptive_sync": True},
                                             adaptive_sync_status="enabled" if on else "disabled"),
                                      output("DP-2", 1920, "2")])

    def test_command_only_touches_vrr(self):
        self.assertEqual(layout_commands(self.screens(False), self.screens(True)), "output DP-3 adaptive_sync on")
        self.assertEqual(layout_commands(self.screens(True), self.screens(False)), "output DP-3 adaptive_sync off")
        self.assertEqual(layout_commands(self.screens(True), self.screens(True)), "")

    def test_says_when_the_monitor_does_not_take_it(self):
        sway = SwayScreens()
        with (mock.patch.object(screens, "SETTLE", 0.2), mock.patch.object(sway, "_command"),
              mock.patch.object(sway, "screens", return_value=self.screens(False)),
              self.assertRaises(ScreenError) as e):
            sway.apply(self.screens(True))
        self.assertEqual(e.exception.kind, "vrr")
        self.assertIn("VRR", explain(e.exception)[0])

    def test_saved_only_where_it_was_changed(self):
        self.assertNotIn("adaptive_sync", config_text(self.screens(True)))   # manda la configuración de sway
        on = config_text(self.screens(True), vrr=frozenset({"DP-3"}))
        self.assertEqual(on.count("adaptive_sync on"), 1)
        self.assertIn("exec_always sh -c 'sleep ", on)
        kept = config_text(self.screens(True), on)   # un cambio de modo posterior no lo olvida
        self.assertEqual(kept, on)
        off = config_text(self.screens(False), on, frozenset({"DP-3"}))
        self.assertIn('output "Marca M1 1" adaptive_sync off\n', off)
        self.assertNotIn("exec", off)

    def test_hostile_identity_never_reaches_the_shell(self):
        for bad in ("x' ; malo '", '"; malo', "$(malo)", "`malo`", "x\nexec malo", "a\\"):
            raw = output("DP-1", 0, bad, features={"adaptive_sync": True}, adaptive_sync_status="enabled")
            text = config_text(screens.parse_outputs([raw]), vrr=frozenset({"DP-1"}))
            self.assertNotIn("malo", text)
            self.assertIn('\\"DP-1\\" adaptive_sync on', text)


class HdrTest(unittest.TestCase):
    """Cambiar el HDR en sway y guardarlo."""

    def screens(self, on):
        return screens.parse_outputs([output("DP-3", 0, features={"hdr": True}, hdr=on), output("DP-2", 1920, "2")])

    def test_command_only_touches_hdr(self):
        self.assertEqual(layout_commands(self.screens(False), self.screens(True)), "output DP-3 hdr on")
        self.assertEqual(layout_commands(self.screens(True), self.screens(False)), "output DP-3 hdr off")

    def test_says_when_it_is_not_taken(self):
        sway = SwayScreens()
        with (mock.patch.object(screens, "SETTLE", 0.2), mock.patch.object(sway, "_command"),
              mock.patch.object(sway, "screens", return_value=self.screens(False)),
              self.assertRaises(ScreenError) as e):
            sway.apply(self.screens(True))
        self.assertEqual(e.exception.kind, "hdr")
        self.assertIn("HDR", explain(e.exception)[0])

    def test_saved_only_where_it_was_changed(self):
        self.assertNotIn("hdr", config_text(self.screens(True)))   # manda la configuración de sway
        on = config_text(self.screens(True), hdr=frozenset({"DP-3"}))
        self.assertIn('output "Marca M1 1" hdr on\n', on)
        self.assertEqual(config_text(self.screens(True), on), on)   # un cambio de modo posterior no lo olvida
        off = config_text(self.screens(False), on, hdr=frozenset({"DP-3"}))
        self.assertIn('output "Marca M1 1" hdr off\n', off)
        self.assertNotIn("hdr on", off)

    def test_vrr_and_hdr_are_saved_apart(self):
        both = config_text(self.screens(True), 'output "Marca M1 1" adaptive_sync off\n', hdr=frozenset({"DP-3"}))
        self.assertIn("adaptive_sync off", both)
        self.assertIn("hdr on", both)


class SignalTest(unittest.TestCase):
    """Si el VRR y el HDR están activos, no solo si el monitor los admite."""

    @staticmethod
    def texts(edid=None, **kw):
        s, = screens.parse_outputs([output("DP-1", 0, **kw)])
        return [status.text for status in signal_status(replace(s, edid=edid))]

    def test_on_off_and_unsupported(self):
        both, none = {"adaptive_sync": True, "hdr": True}, {"adaptive_sync": False, "hdr": False}
        self.assertEqual(self.texts(features=both, adaptive_sync_status="enabled", hdr=True),
                         ["VRR activo", "HDR activo"])
        self.assertEqual(self.texts(features=both, adaptive_sync_status="disabled", hdr=False),
                         ["VRR apagado", "HDR apagado"])
        self.assertEqual(self.texts(features=none, adaptive_sync_status="disabled", hdr=False),
                         ["VRR no compatible", "HDR no compatible"])

    def test_hdr_monitor_in_a_session_without_hdr(self):
        self.assertEqual(self.texts(Edid(hdr=True), features={"hdr": False}, hdr=False),
                         ["HDR no disponible en esta sesión"])

    def test_unknown_is_not_shown(self):
        self.assertEqual(self.texts(), [])
        self.assertEqual(self.texts(adaptive_sync_status="disabled"), ["VRR apagado"])   # sway antiguo

    def test_monitor_off(self):
        self.assertEqual(self.texts(active=False, features={"adaptive_sync": True, "hdr": True}, hdr=True,
                                    adaptive_sync_status="enabled"), [])


class EdidTest(unittest.TestCase):
    def test_hdr(self):
        def with_blocks(blocks, end=None):
            ext = (bytes([2, 3, 4 + len(blocks) if end is None else end, 0]) + blocks).ljust(127, b"\0")
            return parse_edid(block(G5) + ext + bytes([-sum(ext) % 256])).hdr
        vsdb = bytes.fromhex("090707")
        self.assertTrue(with_blocks(b"\x23" + vsdb + bytes.fromhex("e6060501605a00")))   # el del Odyssey G5
        self.assertFalse(with_blocks(bytes.fromhex("e3060301")))   # solo SDR y gamma HDR, sin PQ
        self.assertFalse(with_blocks(b"\x23" + vsdb))
        self.assertFalse(with_blocks(b"\xe6\x06", end=6))   # cortado
        self.assertFalse(with_blocks(b"", end=255))
        self.assertFalse(parse_edid(block(G5)).hdr)

    def test_real_monitors(self):
        self.assertEqual(parse_edid(bytes.fromhex(VX2757)), Edid((1920, 1080), 48, 76, 27.0, 8, 2017,
                                                               ((1920, 1080, 60000), (1920, 1080, 74924)), name="VX2757"))
        self.assertEqual(parse_edid(block(G5)), Edid((2560, 1440), 48, 180, 31.6, 10, 2025, ((2560, 1440, 164983),),
                                                       name="Odyssey G5"))

    def test_modes_in_extensions(self):
        extension = bytes.fromhex(G5_DISPLAYID + "0").ljust(127, b"\0")
        extension += bytes([-sum(extension) % 256])
        modes = parse_edid(block(G5) + extension).modes
        self.assertEqual(modes, ((1920, 1080, 179906), (2560, 1440, 164983), (2560, 1440, 179952)))
        damaged = extension[:20] + b"\x55" + extension[21:]
        self.assertEqual(parse_edid(block(G5) + damaged).modes, ((2560, 1440, 164983),))
        for size in (1, 40, 127):   # a medias
            self.assertEqual(parse_edid(block(G5) + extension[:size]).modes, ((2560, 1440, 164983),))

    def test_says_when_the_fastest_mode_is_withheld(self):
        slow, fast = Mode(2560, 1440, 119998), Mode(2560, 1440, 179952)
        edid = Edid(native=(2560, 1440), modes=((2560, 1440, 179952),))
        g5 = Screen("A", "A", "A", mode=slow, modes=(FHD, slow), edid=edid)
        self.assertEqual(g5.withheld(), fast)
        for ctx in (Context(), Context(saved={"A": slow})):   # también si lo guardado se cumple
            problem = diagnose(g5, ctx)
            self.assertIn("179,95 Hz", problem.title)
            self.assertIsNone(problem.fix)
            self.assertTrue(problem.steps)
        offered = replace(g5, modes=(FHD, slow, Mode(2560, 1440, 179951)))
        self.assertIsNone(offered.withheld())
        self.assertIsNone(replace(g5, edid=None).withheld())

    def test_above_255_hz(self):
        data = bytearray(bytes.fromhex(VX2757))
        i = data.index(b"\0\0\0\xfd")
        data[i + 4], data[i + 6] = 2, 360 - 255
        self.assertEqual(parse_edid(block(data.hex())).hz_max, 360)

    def test_damaged_or_missing(self):
        good = bytes.fromhex(VX2757)
        for bad in (b"", good[:60], b"\0" * 128, good[:40] + b"\x99" + good[41:]):
            self.assertIsNone(parse_edid(bad))
        with tempfile.TemporaryDirectory() as root:
            self.assertIsNone(read_edid("DP-1", root))
            for card in ("card0", "card1"):   # el mismo conector en dos tarjetas: no se adivina
                os.mkdir(os.path.join(root, f"{card}-DP-1"))
                with open(os.path.join(root, f"{card}-DP-1", "edid"), "wb") as f:
                    f.write(good)
            self.assertIsNone(read_edid("DP-1", root))

    def test_native_wins_over_bigger_modes(self):
        tv = Screen("A", "A", "A", modes=(FHD, QHD), edid=Edid(native=(1920, 1080)))
        self.assertEqual(tv.best(), FHD)


if __name__ == "__main__":
    unittest.main()
