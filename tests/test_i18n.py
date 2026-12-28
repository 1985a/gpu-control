"""Idiomas: todo texto visible tiene traducción, y el ajuste se guarda y se lee sin romper nada."""
import ast
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gpucontrol import i18n, profile
from gpucontrol.screens import Mode

CATALOG = i18n.load_catalog("en")


class LanguageTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(i18n.setup, "es")
        env = {k: v for k, v in os.environ.items() if k != "GPU_CONTROL_LANG"}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)


class CatalogTest(unittest.TestCase):
    def texts(self):
        """Lo marcado con tr() y tk(), más los avisos del helper y del servicio."""
        found = set(i18n.LANGUAGES.values())
        for path in (ROOT / "gpucontrol").glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if not isinstance(node, ast.Call) or not node.args or not isinstance(node.args[0], ast.Constant):
                    continue
                if getattr(node.func, "id", "") in ("tr", "tk", "_die") or getattr(node.func, "attr", "") == "_try":
                    found.add(node.args[0].value)
        return found

    def test_every_text_is_translated(self):
        texts = self.texts()
        self.assertGreater(len(texts), 250)
        self.assertEqual(sorted(texts - set(CATALOG)), [])

    def test_placeholders_match(self):
        def holes(text):
            return sorted(re.findall(r"{(\w+)}", text))
        self.assertEqual([k for k, v in CATALOG.items() if holes(k) != holes(v)], [])


class ChoiceTest(LanguageTest):
    def test_setting_wins_over_the_system(self):
        with mock.patch.object(i18n.locale, "setlocale", return_value="es_DO.UTF-8"):
            self.assertEqual([i18n.resolve(s) for s in ("auto", "es", "en")], ["es", "es", "en"])
        with mock.patch.object(i18n.locale, "setlocale", return_value="de_DE.UTF-8"):
            self.assertEqual(i18n.resolve("auto"), "en")
        with mock.patch.object(i18n.locale, "setlocale", side_effect=i18n.locale.Error):
            self.assertEqual(i18n.resolve("auto"), "en")

    def test_decimal_mark(self):
        self.assertEqual(str(Mode(1920, 1080, 59940)), "1920×1080 a 59,94 Hz")
        i18n.setup("en")
        self.assertEqual(str(Mode(1920, 1080, 59940)), "1920×1080 at 59.94 Hz")

    def test_messages_from_the_service(self):
        i18n.setup("en")
        for text, expected in (("Offset núcleo: Not Supported", "Core offset: Not Supported"),
                               ("Ventilador 1: nvmlX: no existe en este driver", "Fan 1: nvmlX: not available in this driver"),
                               ("Ventilador automático 0: Unknown Error", "Automatic fan 0: Unknown Error"),
                               ("El servicio no arrancó; mira: journalctl -u gpu-control",
                                "The service did not start; see: journalctl -u gpu-control"),
                               ("No se pudo guardar la configuración: No space left on device",
                                "Could not save the configuration: No space left on device"),
                               ("texto {raro}", "texto {raro}")):
            self.assertEqual(i18n.tr_message(text), expected)

    def test_only_factory_profiles_are_translated(self):
        i18n.setup("en")
        self.assertEqual([profile.profile_label(n) for n in ("Silencioso", "Personalizado", "Resumen")],
                         ["Quiet", "Custom", "Resumen"])
        self.assertEqual(profile.default_profiles()[0].name, "Silencioso")   # guardado siempre igual


class SavedLanguageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "nuevo", "config.json")
        for name, value in (("USER_DIR", os.path.dirname(self.path)), ("USER_CONFIG", self.path)):
            patcher = mock.patch.object(profile, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_round_trip(self):
        self.assertEqual(profile.load_language(), "auto")
        profile.save_language("en")
        self.assertEqual(profile.load_language(), "en")

    def test_damaged_file(self):
        os.makedirs(os.path.dirname(self.path))
        for text in ("", "[]", "{", "null", json.dumps({"language": "../x"}), json.dumps({"language": ["en"]})):
            with open(self.path, "w") as f:
                f.write(text)
            self.assertEqual(profile.load_language(), "auto")


if __name__ == "__main__":
    unittest.main()
