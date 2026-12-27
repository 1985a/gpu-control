"""Qué le pasa a un monitor y qué hacer: detectar el problema, recuperarlo y explicar lo que no se pudo."""
from __future__ import annotations

import time
from dataclasses import dataclass

from .screens import Context, Mode, Screen, ScreenError, rearrange

MONITOR = "Apaga el monitor, desenchúfalo de la corriente 10 segundos y vuelve a encenderlo."
CABLE = "Desconecta y vuelve a conectar el cable en los dos extremos, hasta que haga clic."
PORT = "Prueba otro puerto de la tarjeta gráfica u otro cable (DisplayPort 1.4 o HDMI 2.1 para frecuencias altas)."
SESSION = "Cierra la sesión y vuelve a entrar."
COMPUTER = "Reinicia el equipo completo."
RELINK = ("Apaga el equipo completo y desenchufa el monitor de la corriente 10 segundos. Enciende primero el monitor.",
          CABLE, PORT)
LOWER = "Prueba la misma resolución con una frecuencia más baja."
BASIC_WIDTH = 1280   # por debajo solo hay modos de emergencia: el monitor no se identificó bien


@dataclass(frozen=True)
class Problem:
    title: str
    detail: str
    fix: Mode | None = None
    steps: tuple[str, ...] = ()


def supports(screen: Screen, wanted: tuple[int, int, float]) -> bool:
    w, h, rate = wanted
    return any(m.size == (w, h) and (not rate or abs(m.mhz / 1000 - rate) < 1.5) for m in screen.modes)


def diagnose(screen: Screen, ctx: Context) -> Problem | None:
    """Lo primero que haya que arreglar."""
    problem = _wrong_mode(screen, ctx)
    top = screen.withheld() if screen.active and screen.mode else None
    if problem or top is None:
        return problem
    return Problem(f"El monitor llega a {top}, pero ahora no se puede elegir",
                   "La tarjeta gráfica no lo ofrece: la conexión con el monitor arrancó a menos velocidad de la "
                   "que admite, o el cable o el puerto no dan para más.", steps=RELINK)


def _wrong_mode(screen: Screen, ctx: Context) -> Problem | None:
    if not screen.active or screen.mode is None:
        return None
    best = screen.best()
    if best is None or best.width < BASIC_WIDTH:
        return Problem("El monitor no se identifica bien",
                       "No envía su lista de resoluciones completa. Casi siempre es el cable, el puerto o el "
                       "propio monitor.", steps=(CABLE, MONITOR, PORT, SESSION, COMPUTER))
    saved = ctx.saved.get(screen.ident) or ctx.saved.get(screen.name)
    if saved:
        if saved == screen.mode:
            return None
        if saved in screen.modes:
            return Problem("No está en la resolución guardada", f"Guardaste {saved}, pero está en {screen.mode}.",
                           fix=saved)
        return Problem("Ya no ofrece la resolución guardada",
                       f"Guardaste {saved} y ahora el monitor no la ofrece. Suele ser el cable o el puerto.",
                       fix=best if best != screen.mode else None, steps=(CABLE, MONITOR, PORT, SESSION, COMPUTER))
    if screen.mode == best:
        return None
    wanted = ctx.requested.get(screen.name)
    if wanted and not supports(screen, wanted):
        rate = f" a {wanted[2]:g} Hz".replace(".", ",") if wanted[2] else ""
        return Problem("Parece que se cambió el cable de puerto",
                       f"Tu configuración de sway pide {wanted[0]}×{wanted[1]}{rate} en {screen.name}, pero ahí está "
                       f"ahora {screen.title}, que no admite ese modo. Al corregirlo se guarda por monitor, "
                       "no por puerto.", fix=best)
    if screen.mode.size != best.size:
        return Problem("No usa su resolución nativa", f"Está en {screen.mode} y la suya es {best}: se verá más nítido.",
                       fix=best)
    return None


def missing(name: str) -> Problem:
    """El kernel ve un monitor en ese conector y sway no."""
    return Problem(f"Hay un monitor en {name} que no arrancó",
                   "La tarjeta gráfica lo detecta, pero el escritorio no lo está usando.",
                   steps=(MONITOR, CABLE, SESSION, COMPUTER))


def explain(error: ScreenError) -> tuple[str, tuple[str, ...]]:
    """(causa probable, pasos de menos a más molesto) cuando no se consiguió el modo."""
    return {
        "timeout": ("La tarjeta gráfica no terminó el cambio: su controlador se quedó esperando.",
                    ("Espera un minuto por si se recupera solo.", COMPUTER)),
        "gone": ("El monitor se desconectó durante el cambio y no volvió.",
                 ("Comprueba que está encendido y en la entrada correcta.", CABLE, MONITOR, PORT, SESSION, COMPUTER)),
        "rejected": ("La tarjeta gráfica rechazó ese modo: puede que el cable o el puerto no den para tanto.",
                     (LOWER, CABLE, PORT, SESSION, COMPUTER)),
        "ignored": ("El monitor no llegó a ponerse en ese modo.",
                    (MONITOR, CABLE, LOWER, SESSION, COMPUTER)),
    }.get(error.kind, ("No se pudo hablar con el escritorio (sway).", (SESSION, COMPUTER)))


def apply_or_recover(backend, after: list[Screen], name: str, pause: float = 2) -> list[Screen]:
    """Aplica la disposición. Si el monitor no la toma, lo apaga y enciende, y por último baja la frecuencia.

    Devuelve la disposición conseguida; si no hay manera, lanza el primer error, que es el que la explica."""
    try:
        backend.apply(after)
        return after
    except ScreenError as e:
        if e.kind not in ("rejected", "ignored", "gone"):
            raise   # sway o el controlador no responden: insistir solo lo empeora
        first = e
    target = next(s for s in after if s.name == name)
    lower = [m for m in target.rates(target.mode.size) if m.mhz < target.mode.mhz][:2]
    try:
        backend.power_cycle(name, pause)
    except ScreenError:
        raise first from None
    for mode in (target.mode, *lower):
        layout = rearrange(after, name, mode)
        try:
            backend.apply(layout)
            return layout
        except ScreenError as e:
            if e.kind == "timeout":
                raise
        time.sleep(pause / 4)
    raise first
