"""Idioma de los textos. El código está en español; `i18n/en.json` guarda la traducción.

`tr("Consumo")` devuelve el texto en el idioma elegido; lo que falte sale en español. El helper y el servicio
no eligen idioma: escriben en español y la interfaz traduce lo que le llega con `tr_message`.
"""
from __future__ import annotations

import json
import locale
import os
import re

LANGUAGES = {"auto": "Automático (el del sistema)", "es": "Español", "en": "English"}
_state: dict = {"language": "es", "catalog": {}}


def load_catalog(language: str) -> dict[str, str]:
    if language == "es":
        return {}
    with open(os.path.join(os.path.dirname(__file__), "i18n", f"{language}.json"), encoding="utf-8") as f:
        return json.load(f)


def resolve(setting: str) -> str:
    """Idioma real: GPU_CONTROL_LANG, luego el ajuste, luego el del sistema (inglés si no es español)."""
    setting = os.environ.get("GPU_CONTROL_LANG", setting)
    if setting in ("es", "en"):
        return setting
    try:
        system = locale.setlocale(locale.LC_MESSAGES, "")
    except locale.Error:
        system = ""
    return "es" if system.lower().startswith("es") else "en"


def setup(setting: str) -> None:
    """Elige el idioma de todo el programa."""
    language = resolve(setting)
    _state.update(language=language, catalog=load_catalog(language))


def tk(text: str) -> str:
    """Marca un texto que se traduce más tarde, al mostrarlo."""
    return text


def tr(text: str, **values) -> str:
    """Traduce `text` y rellena sus huecos: tr("Límite {n} W", n=350)."""
    text = _state["catalog"].get(text, text)
    return text.format(**values) if values else text


def tr_message(text: str) -> str:
    """Traduce un aviso ya compuesto, como «Offset núcleo: Not Supported» o «Ventilador 1: …», por partes."""
    whole = tr(text)
    parts = re.fullmatch(r"(.+?)( \d+)?: (.+)", text, re.DOTALL)
    if whole != text or not parts:
        return whole
    return f"{tr(parts[1])}{parts[2] or ''}: {tr_message(parts[3])}"


def decimal(text: str) -> str:
    """Pone la coma decimal si el idioma la usa."""
    return text.replace(".", ",") if _state["language"] == "es" else text
