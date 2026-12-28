"""Monitores en KDE, GNOME y wlroots con respuestas grabadas: no toca ningún escritorio."""
import json
import os
import sys
import unittest
from dataclasses import replace
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)

from gpucontrol import desktops, screens
from gpucontrol.desktops import GnomeScreens, KdeScreens, WlrScreens, open_screens, run_tool
from gpucontrol.edid import Edid
from gpucontrol.screens import Mode, ScreenError, SwayScreens, rearrange

SLOW, FAST = Mode(2560, 1440, 59951), Mode(2560, 1440, 119998)


def kde_output(name="DP-1", **kw):
    size = {"width": 2560, "height": 1440}
    return {"name": name, "connected": True, "enabled": True, "currentModeId": "7", "pos": {"x": 0, "y": 0},
            "scale": 1, "rotation": 1, "modes": [{"id": "7", "size": size, "refreshRate": 59.951},
                                                 {"id": "9", "size": size, "refreshRate": 119.998}], **kw}


class ToolTest(unittest.TestCase):
    """Con las respuestas del programa del escritorio y sin leer los monitores de verdad."""

    def setUp(self):
        self.calls, self.reply = [], []
        for target, name, value in ((desktops, "run_tool", self.run_tool), (desktops, "read_edid", lambda _n: None),
                                    (screens, "SETTLE", 0.0)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def run_tool(self, *args, **_kw):
        self.calls.append(args)
        return json.dumps(self.reply)

    def sent(self, desktop, after):
        """Órdenes para llegar a `after`; como la respuesta no cambia, el cambio no se da por hecho."""
        self.calls.clear()
        with self.assertRaises(ScreenError):
            desktop.apply(after)
        return next(c for c in self.calls if c[1:] not in (("-j",), ("--json",)))

    def test_kde(self):
        self.reply = {"outputs": [kde_output(vrrPolicy=0, hdr=True), kde_output("DP-2", pos={"x": 2560, "y": 0}),
                                  kde_output("DP-9", connected=False)]}
        kde = KdeScreens()
        first, second = kde.screens()
        self.assertEqual((first.mode, first.modes, first.vrr, first.vrr_on, first.hdr_on),
                         (SLOW, (SLOW, FAST), True, False, True))
        self.assertEqual((second.vrr, second.vrr_on, second.hdr), (False, None, False))
        self.assertEqual(self.sent(kde, rearrange([first, second], "DP-1", FAST)),
                         ("kscreen-doctor", "output.DP-1.mode.9"))
        self.assertEqual(self.sent(kde, [replace(first, vrr_on=True), second]),
                         ("kscreen-doctor", "output.DP-1.vrrpolicy.automatic"))
        self.reply = {"outputs": [kde_output(vrrPolicy=2, rotation=2, scale=2)]}
        turned, = kde.screens()
        self.assertEqual((turned.vrr_on, turned.vrr_auto, turned.width, turned.height), (True, True, 720, 1280))
        self.assertEqual(self.sent(kde, [replace(turned, vrr_on=False)]),
                         ("kscreen-doctor", "output.DP-1.vrrpolicy.never"))

    def test_kde_hdr(self):
        self.reply = {"outputs": [kde_output(hdr=False, wcg=False)]}
        s, = KdeScreens().screens()
        self.assertEqual(self.sent(KdeScreens(), [replace(s, hdr_on=True)]),
                         ("kscreen-doctor", "output.DP-1.hdr.enable", "output.DP-1.wcg.enable"))
        self.reply = {"outputs": [kde_output(hdr=True)]}
        s, = KdeScreens().screens()
        self.assertEqual(self.sent(KdeScreens(), [replace(s, hdr_on=False)]),
                         ("kscreen-doctor", "output.DP-1.hdr.disable"))

    def test_kde_name_from_the_monitor(self):
        self.reply = {"outputs": [kde_output()]}
        with mock.patch.object(desktops, "read_edid", return_value=Edid(name="Odyssey G5")):
            self.assertEqual(KdeScreens().screens()[0].title, "Odyssey G5")

    def test_wlroots(self):
        size = {"width": 2560, "height": 1440}
        self.reply = [{"name": "DP-1", "make": "Marca", "model": "M1", "serial": None, "enabled": True,
                       "modes": [{**size, "refresh": 59.951, "current": True}, {**size, "refresh": 119.998}],
                       "position": {"x": 0, "y": 0}, "transform": "normal", "scale": 1.0, "adaptive_sync": False},
                      {"name": "DP-2", "make": None, "model": None, "enabled": False, "modes": []}]
        wlr = WlrScreens()
        on, off = wlr.screens()
        self.assertEqual((on.title, on.mode, on.vrr, on.vrr_on), ("Marca M1", SLOW, None, False))
        self.assertEqual((off.title, off.mode, off.vrr_on), ("DP-2", None, None))
        self.assertEqual(self.sent(wlr, [replace(on, vrr_on=True, mode=FAST), off]),
                         ("wlr-randr", "--output", "DP-1", "--mode", "2560x1440@119.998Hz",
                          "--adaptive-sync", "enabled"))

    def test_unreadable(self):
        for desktop in (KdeScreens(), WlrScreens()):
            for self.reply in ({"outputs": [{"connected": True}]}, [{}], None):
                with self.assertRaises(ScreenError):
                    desktop.screens()


class GnomeTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(desktops, "read_edid", lambda _n: None)
        p.start()
        self.addCleanup(p.stop)
        self.gnome, self.sent = GnomeScreens(), []
        self.gnome._call = self.call
        self.current, self.color = "a", 1

    def call(self, method, args=None, _timeout=5):
        if method == "ApplyMonitorsConfig":
            self.sent.append(args.unpack())
            _name, self.current, about = args.unpack()[2][0][5][0]
            self.color = about["color-mode"]
            return None

        def mode(ident, hz, variable):
            about = {"is-current": True} if ident == self.current else {}
            return (ident, 2560, 1440, hz, 1.0, [1.0, 1.25, 2.0],
                    {**about, **({"refresh-rate-mode": "variable"} if variable else {})})
        g5 = ("DP-1", "SAM", "Odyssey G5", "1")
        modes = [mode("a", 59.951, False), mode("b", 119.998, False), mode("b+vrr", 119.998, True)]
        about = {"color-mode": self.color, "supported-color-modes": [0, 1], "rgb-range": 1}
        return (7, [(g5, modes, about)], [(0, 0, 1.25, 0, True, [g5], {})],
                {"layout-mode": 1, "supports-changing-layout-mode": True})

    def test_read(self):
        s, = self.gnome.screens()
        self.assertEqual((s.title, s.mode, s.modes), ("SAM Odyssey G5", SLOW, (SLOW, FAST)))
        self.assertEqual((s.vrr, s.vrr_on, s.hdr, s.hdr_on, s.width), (True, False, True, True, 2048))

    def test_vrr_is_another_mode_and_hdr_survives(self):
        s, = self.gnome.screens()
        self.gnome.apply([replace(s, mode=FAST, vrr_on=True)])
        serial, method, areas, options = self.sent[0]
        self.assertEqual((serial, method, options), (7, GnomeScreens.PERSISTENT, {"layout-mode": 1}))
        self.assertEqual(areas, [(0, 0, 1.25, 0, True, [("DP-1", "b+vrr", {"color-mode": 1, "rgb-range": 1})])])
        now, = self.gnome.screens()
        self.assertEqual((now.mode, now.vrr_on), (FAST, True))
        self.gnome.apply([replace(now, vrr_on=False)])
        self.assertEqual(self.sent[1][2][0][5][0][1], "b")

    def test_hdr_off_and_on(self):
        for on, color in ((False, 0), (True, 1)):
            s, = self.gnome.screens()
            self.gnome.apply([replace(s, hdr_on=on)])
            self.assertEqual(self.sent[-1][2][0][5], [("DP-1", "a", {"color-mode": color, "rgb-range": 1})])
            self.assertEqual(self.gnome.screens()[0].hdr_on, on)

    def test_mode_without_variable_variant(self):
        self.current = "b+vrr"
        s, = self.gnome.screens()
        self.gnome.apply([replace(s, mode=SLOW)])
        self.assertEqual(self.sent[0][2][0][5][0][1], "a")


class DetectTest(unittest.TestCase):
    def detect(self, desktop, tools=(), **env):
        env = {"XDG_CURRENT_DESKTOP": desktop, **env}
        with (mock.patch.dict(os.environ, env), mock.patch("shutil.which", lambda t: t if t in tools else None),
              mock.patch.object(desktops, "run_tool", return_value="[]")):
            if "SWAYSOCK" not in env:
                os.environ.pop("SWAYSOCK", None)
            return open_screens(False)

    def test_each_desktop(self):
        self.assertIsInstance(self.detect("sway", SWAYSOCK="/x")[0], SwayScreens)
        self.assertIsInstance(self.detect("KDE", ("kscreen-doctor",))[0], KdeScreens)
        self.assertIsInstance(self.detect("ubuntu:GNOME")[0], GnomeScreens)
        self.assertIsInstance(self.detect("Hyprland", ("wlr-randr",))[0], WlrScreens)

    def test_says_what_is_missing(self):
        for desktop, tool in (("KDE", "kscreen-doctor"), ("Hyprland", "wlr-randr")):
            backend, hint = self.detect(desktop)
            self.assertIsNone(backend)
            self.assertIn(tool, hint)

    def test_tool_failures(self):
        with self.assertRaises(ScreenError) as e:
            run_tool("sh", "-c", "echo malo >&2; exit 1")
        self.assertEqual((str(e.exception), e.exception.kind), ("malo", "rejected"))
        with self.assertRaises(ScreenError) as e:
            run_tool("sleep", "2", timeout=0.05)
        self.assertEqual(e.exception.kind, "timeout")
        with self.assertRaises(ScreenError):
            run_tool("no-existe-este-programa")


if __name__ == "__main__":
    unittest.main()
