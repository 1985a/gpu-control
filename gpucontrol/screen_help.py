"""Qué le pasa a un monitor y qué hacer: detectar el problema, recuperarlo y explicar lo que no se pudo."""
from __future__ import annotations

import time
from collections.abc import Iterable
from dataclasses import dataclass

from .i18n import decimal, tk, tr
from .screens import PORT, Context, Mode, Screen, ScreenError, rearrange

MONITOR = tk("Apaga el monitor, desenchúfalo de la corriente 10 segundos y vuelve a encenderlo.")
CABLE = tk("Desconecta y vuelve a conectar el cable en los dos extremos, hasta que haga clic.")
OTHER_CABLE = tk("Prueba otro cable (DisplayPort 1.4 o HDMI 2.1 para frecuencias altas).")
INPUT = tk("En el menú del propio monitor, comprueba que la entrada elegida es la del cable que usas.")
SESSION = tk("Cierra la sesión y vuelve a entrar.")
COMPUTER = tk("Reinicia el equipo completo.")
RELINK = tk("Apaga el equipo completo y desenchufa el monitor de la corriente 10 segundos. "
            "Enciende primero el monitor.")
LOWER = tk("Prueba la misma resolución con una frecuencia más baja.")
BASIC_WIDTH = 1280   # por debajo solo hay modos de emergencia: el monitor no se identificó bien


@dataclass(frozen=True)
class Problem:
    title: str
    detail: str
    fix: Mode | None = None
    steps: tuple[str, ...] = ()


@dataclass(frozen=True)
class Status:
    text: str
    detail: str
    on: bool = False


def signal_status(screen: Screen) -> list[Status]:
    """Cómo están ahora el VRR y el HDR. Lo que no se sabe no se dice."""
    if not screen.active:
        return []
    found = []
    if screen.vrr_on:
        found.append(Status(tr("VRR automático"), tr("Se usa solo a pantalla completa, como en juegos y vídeos."), True)
                     if screen.vrr_auto else
                     Status(tr("VRR activo"), tr("El monitor puede ajustar su frecuencia a los fotogramas."), True))
    elif screen.vrr is False:
        found.append(Status(tr("VRR no compatible"), tr("Este monitor, con esta conexión, no ofrece frecuencia "
                                                        "variable.")))
    elif screen.vrr_on is False:
        found.append(Status(tr("VRR apagado"), tr("La frecuencia es fija.")))
    if screen.hdr_on:
        found.append(Status(tr("HDR activo"), tr("El escritorio le envía la imagen en HDR."), True))
    elif screen.hdr:
        found.append(Status(tr("HDR apagado"), tr("El monitor lo admite. La imagen es SDR, la normal.")))
    elif screen.edid and screen.edid.hdr:
        found.append(Status(tr("HDR no disponible en esta sesión"),
                            tr("El monitor lo admite, pero el escritorio no lo ofrece ahora. "
                               "Sway necesita el renderizador Vulkan.")))
    elif screen.hdr is False:
        found.append(Status(tr("HDR no compatible"), tr("Este monitor no declara HDR10.")))
    return found


def port_steps(name: str, ctx: Context, screens: Iterable[Screen] = ()) -> tuple[str, ...]:
    """A qué puerto pasar el cable: uno libre de la misma tarjeta y, si no, el de otro monitor."""
    port = PORT.fullmatch(name)
    if not port:
        return ()
    kind, steps = port[1], []
    free = ctx.free.get(name, ())
    same = [p for p in free if p.startswith(f"{kind}-")]
    if free:
        steps.append(tr("Apaga el equipo y pasa el cable de {name} a otro puerto de la tarjeta gráfica. Sin monitor "
                        "ahora: {ports}",
                        name=name, ports=", ".join(same or free))
                     + ("." if same else tr(", si el monitor tiene esa entrada.")))
    swap = next((s for s in screens if s.name != name and s.name.startswith(f"{kind}-")), None)
    if swap:
        steps.append(tr("Con el equipo apagado, intercambia en la tarjeta los cables de {name} y {other} ({title}): "
                        "un puerto puede fallar con un monitor y servir con otro.",
                        name=name, other=swap.name, title=swap.title))
    return (*steps, OTHER_CABLE)


def supports(screen: Screen, wanted: tuple[int, int, float]) -> bool:
    w, h, rate = wanted
    return any(m.size == (w, h) and (not rate or abs(m.mhz / 1000 - rate) < 1.5) for m in screen.modes)


def diagnose(screen: Screen, ctx: Context, screens: Iterable[Screen] = ()) -> Problem | None:
    """Lo primero que haya que arreglar."""
    ports = port_steps(screen.name, ctx, screens)
    problem = _wrong_mode(screen, ctx, ports)
    top = screen.withheld() if screen.active and screen.mode else None
    if problem or top is None:
        return problem
    return Problem(tr("El monitor llega a {top}, pero ahora no se puede elegir", top=top),
                   tr("La tarjeta gráfica no lo ofrece: la conexión con el monitor arrancó a menos velocidad de la "
                      "que admite, o el cable o el puerto no dan para más."), steps=(RELINK, CABLE, *ports))


def _wrong_mode(screen: Screen, ctx: Context, ports: tuple[str, ...]) -> Problem | None:
    if not screen.active or screen.mode is None:
        return None
    best = screen.best()
    if best is None or best.width < BASIC_WIDTH:
        return Problem(tr("El monitor no se identifica bien"),
                       tr("No envía su lista de resoluciones completa. Casi siempre es el cable, el puerto o el "
                          "propio monitor."), steps=(CABLE, MONITOR, *ports, SESSION, COMPUTER))
    saved = ctx.saved.get(screen.ident) or ctx.saved.get(screen.name)
    if saved:
        if saved == screen.mode:
            return None
        if saved in screen.modes:
            return Problem(tr("No está en la resolución guardada"), tr("Guardaste {saved}, pero está en {mode}.",
                                                                       saved=saved, mode=screen.mode),
                           fix=saved)
        return Problem(tr("Ya no ofrece la resolución guardada"),
                       tr("Guardaste {saved} y ahora el monitor no la ofrece. Suele ser el cable o el puerto.",
                          saved=saved),
                       fix=best if best != screen.mode else None,
                       steps=(CABLE, MONITOR, *ports, SESSION, COMPUTER))
    if screen.mode == best:
        return None
    wanted = ctx.requested.get(screen.name)
    if wanted and not supports(screen, wanted):
        rate = " " + tr("a {rate}", rate=decimal(f"{wanted[2]:g} Hz")) if wanted[2] else ""
        return Problem(tr("Parece que se cambió el cable de puerto"),
                       tr("Tu configuración de sway pide {size}{rate} en {name}, pero ahí está ahora {title}, que "
                          "no admite ese modo. Al corregirlo se guarda por monitor, no por puerto.",
                          size=f"{wanted[0]}×{wanted[1]}", rate=rate, name=screen.name, title=screen.title), fix=best)
    if screen.mode.size != best.size:
        return Problem(tr("No usa su resolución nativa"), tr("Está en {mode} y la suya es {best}: se verá más "
                                                             "nítido.",
                                                             mode=screen.mode, best=best),
                       fix=best)
    return None


def missing(name: str, ctx: Context, screens: Iterable[Screen] = ()) -> Problem:
    """El kernel ve un monitor en ese conector y sway no."""
    return Problem(tr("Hay un monitor en {name} que no arrancó", name=name),
                   tr("La tarjeta gráfica lo detecta, pero el escritorio no lo está usando."),
                   steps=(MONITOR, CABLE, SESSION, COMPUTER, *port_steps(name, ctx, screens)))


def absent(screens: list[Screen], ctx: Context) -> list[Problem]:
    """Monitores guardados que no aparecen en ningún puerto."""
    names = {s.name for s in screens}
    if ctx.plugged - names:
        return []   # hay uno conectado sin arrancar, que puede ser este: ya se avisa de él
    here = {s.ident for s in screens}
    free = sorted({p for name in names for p in ctx.free.get(name, ())})
    other = tr("Apaga el equipo y pasa el cable a otro puerto de la tarjeta gráfica") + (
        tr(". Sin monitor ahora: {ports}.", ports=", ".join(free)) if free else ".")
    return [Problem(tr("No se detecta {ident}", ident=ident),
                    tr("Está guardado, pero su señal no llega por ningún puerto. Si lo desconectaste tú, no hagas "
                       "caso."),
                    steps=(tr("Comprueba que está encendido."), INPUT, CABLE, MONITOR, other, OTHER_CABLE))
            for ident in ctx.saved if ident not in here and not PORT.fullmatch(ident) and ident not in names]


def no_image(screen: Screen, ctx: Context, screens: Iterable[Screen] = ()) -> Problem:
    """El monitor está en negro o se ve mal aunque para el sistema todo esté bien: solo lo sabe quien lo mira."""
    best = screen.best()
    native = (tr("Ponlo en su resolución nativa, {best}: en otra, las letras se ven borrosas.", best=best),) if (
        best and screen.mode and best.size != screen.mode.size) else ()
    return Problem(tr("Si {title} está en negro o se ve raro", title=screen.title),
                   tr("El sistema le envía {mode} por {name}, pero no puede saber qué muestra el panel.",
                      mode=screen.mode, name=screen.name),
                   steps=(INPUT, *native, MONITOR, CABLE, *port_steps(screen.name, ctx, screens), LOWER))


def explain(error: ScreenError, ports: tuple[str, ...] = ()) -> tuple[str, tuple[str, ...]]:
    """(causa probable, pasos de menos a más molesto) cuando no se consiguió el modo."""
    return {
        "timeout": (tr("La tarjeta gráfica no terminó el cambio: su controlador se quedó esperando."),
                    (tr("Espera un minuto por si se recupera solo."), COMPUTER)),
        "gone": (tr("El monitor se desconectó durante el cambio y no volvió."),
                 (tr("Comprueba que está encendido y en la entrada correcta."), CABLE, MONITOR, *ports, SESSION,
                  COMPUTER)),
        "rejected": (tr("La tarjeta gráfica rechazó ese modo: puede que el cable o el puerto no den para tanto."),
                     (LOWER, CABLE, *ports, SESSION, COMPUTER)),
        "ignored": (tr("El monitor no llegó a ponerse en ese modo."),
                    (MONITOR, CABLE, LOWER, *ports, SESSION, COMPUTER)),
        "vrr": (tr("El monitor o la tarjeta gráfica no aceptaron el cambio de VRR."),
                (tr("En el menú del propio monitor, activa FreeSync, G-Sync o Adaptive-Sync."), CABLE, *ports, SESSION,
                 COMPUTER)),
        "hdr": (tr("El monitor, la tarjeta gráfica o el escritorio no aceptaron el cambio de HDR."),
                (tr("En el menú del propio monitor, activa HDR si tiene esa opción."),
                 tr("En Sway, el HDR necesita el renderizador Vulkan y no admite un perfil de color ICC a la vez."),
                 CABLE, *ports, SESSION, COMPUTER)),
    }.get(error.kind, (tr("No se pudo hablar con el escritorio."), (SESSION, COMPUTER)))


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
