"""Página «Monitores»: resolución, frecuencia, VRR y HDR de cada monitor conectado."""
from __future__ import annotations

import threading
import time
from dataclasses import replace
from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango

from .common import badge, clear, fmt, icon, icon_button, icon_pill, label, page_box, page_header
from .desktops import open_screens
from .i18n import decimal, tr
from .screen_help import (Problem, absent, apply_or_recover, diagnose, explain, missing, no_image, port_steps,
                          signal_status)
from .screens import Context, Screen, ScreenError, changes, include_line, rearrange

if TYPE_CHECKING:
    from .app import MainWindow

CONFIRM_SECONDS = 15


def steps_text(steps) -> str:
    return "\n".join(f"{i}. {tr(step)}" for i, step in enumerate(steps, 1))


def notice(problem: Problem, on_fix=None) -> Gtk.Box:
    """Aviso con la causa, los pasos si los hay y el botón que lo corrige."""
    box = Gtk.Box(spacing=12, css_classes=["limiter", "warn"])
    box.append(icon("gpuc-warn-symbolic", 18, ["warn-text"]))
    col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True, valign=Gtk.Align.CENTER)
    col.append(label(problem.title, ["limiter-title"], wrap=True))
    col.append(label(problem.detail, ["tile-sub"], wrap=True))
    if problem.steps:
        col.append(label(tr("Prueba en este orden:") + "\n" + steps_text(problem.steps), ["tile-title"], wrap=True))
    box.append(col)
    if problem.fix and on_fix:
        button = icon_button(tr("Corregir"), "gpuc-reset-symbolic", ["big-button", "suggested-action"],
                             valign=Gtk.Align.CENTER, tooltip_text=tr("Poner {mode}", mode=problem.fix))
        button.connect("clicked", lambda *_: on_fix(problem.fix))
        box.append(button)
        box.fix_button = button
    return box


def features(screen: Screen) -> list[tuple[str, str]]:
    """Lo que admite el monitor, según él mismo. Solo lo que se sabe."""
    rows, e = [], screen.edid
    if e and e.native:
        rows.append((tr("Resolución nativa"), f"{e.native[0]}×{e.native[1]}"))
    if e and e.hz_min and e.hz_max:
        rows.append((tr("Rango de frecuencia"), f"{e.hz_min}–{e.hz_max} Hz"))
    for name, value in (("VRR", screen.vrr), ("HDR", True if e and e.hdr else screen.hdr)):
        if value is not None:
            rows.append((name, tr("Sí") if value else tr("No")))
    if e and e.bits:
        rows.append((tr("Color"), f"{e.bits} bits"))
    if e and e.inches:
        rows.append((tr("Tamaño"), decimal(f"{e.inches:g}″")))
    if e and e.year:
        rows.append((tr("Fabricado"), str(e.year)))
    return rows


def features_view(screen: Screen) -> Gtk.Expander:
    """Características y todas las resoluciones con sus frecuencias, plegadas."""
    cols = Gtk.Box(spacing=28, margin_top=10)
    for title, rows in ((tr("Características"), features(screen)),
                        (tr("Resoluciones y frecuencias (Hz)"),
                         [(f"{w}×{h}", " · ".join(m.rate.removesuffix(" Hz") for m in screen.rates((w, h))))
                          for w, h in screen.sizes()])):
        if not rows:
            continue
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        col.append(label(title, ["tile-title"]))
        long = max(len(value) for _key, value in rows) > 44   # muchas frecuencias: en varias líneas
        grid = Gtk.Grid(column_spacing=16, row_spacing=4)
        for i, (key, value) in enumerate(rows):
            grid.attach(label(key, ["spec-key"], yalign=0), 0, i, 1, 1)
            grid.attach(label(value, ["mono"], wrap=long, width_chars=36 if long else -1), 1, i, 1, 1)
        col.append(grid)
        cols.append(col)
    return Gtk.Expander(label=tr("Qué admite este monitor"), child=cols)


class ScreenPanel(Gtk.Box):
    """Un monitor: qué usa ahora y qué puede usar."""

    def __init__(self, screen: Screen, problem: Problem | None, on_apply, on_vrr, on_hdr, on_help,
                 opened: set[str]):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14, css_classes=["panel"])
        self.screen = screen
        head = Gtk.Box(spacing=14)
        head.append(badge("gpuc-monitor-symbolic", "accent" if screen.active else "", 18))
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
        col.append(label(screen.title, ["section-title"], ellipsize=Pango.EllipsizeMode.END))
        now = tr("Ahora: {mode}", mode=screen.mode) if screen.mode else tr("Apagado")
        col.append(label(f"{screen.name} · {now}", ["tile-title"]))
        head.append(col)
        best = screen.best()
        if screen.mode and best:
            top = screen.withheld() or best
            at_best = screen.mode == top
            head.append(icon_pill("gpuc-ok-symbolic" if at_best else "gpuc-util-symbolic",
                                  tr("Al máximo") if at_best else tr("Llega a {top}",
                                                                     top=top), "ok" if at_best else "blue"))
        self.append(head)
        self.signal = signal_status(screen)
        if self.signal:
            row = Gtk.Box(spacing=8)
            for status in self.signal:
                pill = icon_pill("gpuc-ok-symbolic" if status.on else "gpuc-monitor-symbolic", status.text,
                                 "ok" if status.on else "off")
                pill.set_tooltip_text(status.detail)
                row.append(pill)
            row.append(Gtk.Box(hexpand=True))
            if screen.vrr_on is not None and screen.vrr is not False:
                on = not screen.vrr_on
                self.vrr_button = icon_button(tr("Activar VRR") if on else tr("Desactivar VRR"), "gpuc-util-symbolic",
                                              tooltip_text=tr("Frecuencia variable: el monitor sigue el ritmo del "
                                                              "juego"))
                self.vrr_button.connect("clicked", lambda *_: on_vrr(screen, on))
                row.append(self.vrr_button)
            if screen.hdr_on is not None and screen.hdr:
                hdr = not screen.hdr_on
                self.hdr_button = icon_button(tr("Activar HDR") if hdr else tr("Desactivar HDR"),
                                              "gpuc-monitor-symbolic",
                                              tooltip_text=tr("Más brillo y color en juegos y vídeos HDR. Lo demás "
                                                              "puede verse algo apagado"))
                self.hdr_button.connect("clicked", lambda *_: on_hdr(screen, hdr))
                row.append(self.hdr_button)
            self.append(row)
        self.notice = notice(problem, lambda mode: on_apply(screen, mode)) if problem else None
        if self.notice:
            self.append(self.notice)
        if not screen.mode or not screen.modes:
            return

        self.sizes = screen.sizes()
        row = Gtk.Box(spacing=12)
        self.size_dd = self._dropdown(row, tr("Resolución"), [f"{w}×{h}" for w, h in self.sizes])
        self.rate_dd = self._dropdown(row, tr("Frecuencia"), [])
        row.append(Gtk.Box(hexpand=True))
        self.help_button = icon_button(tr("¿No se ve bien?"), "gpuc-warn-symbolic", valign=Gtk.Align.END,
                                       tooltip_text=tr("Qué hacer si está en negro o se ve raro"))
        self.help_button.connect("clicked", lambda *_: on_help(screen))
        row.append(self.help_button)
        self.button = icon_button(tr("Aplicar"), "gpuc-ok-symbolic", ["big-button", "suggested-action"],
                                  valign=Gtk.Align.END)
        self.button.connect("clicked", lambda *_: on_apply(screen, self.selected()))
        row.append(self.button)
        self.append(row)
        self.details = features_view(screen)
        self.details.set_expanded(screen.ident in opened)
        self.details.connect("notify::expanded", lambda e, _p: (opened.add if e.get_expanded() else opened.discard)(
            screen.ident))
        self.append(self.details)

        if screen.mode.size in self.sizes:
            self.size_dd.set_selected(self.sizes.index(screen.mode.size))
        self._fill_rates()
        self.size_dd.connect("notify::selected", lambda *_: self._fill_rates())
        self.rate_dd.connect("notify::selected", lambda *_: self._update_button())

    @staticmethod
    def _dropdown(row: Gtk.Box, name: str, items: list[str]) -> Gtk.DropDown:
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        col.append(label(name, ["tile-title"]))
        dd = Gtk.DropDown(model=Gtk.StringList.new(items))
        dd.set_size_request(170, -1)
        dd.update_property([Gtk.AccessibleProperty.LABEL], [name])
        col.append(dd)
        row.append(col)
        return dd

    def _fill_rates(self) -> None:
        """Frecuencias de la resolución elegida; se marca la actual o, si cambia el tamaño, la más alta."""
        self.rates = self.screen.rates(self.sizes[self.size_dd.get_selected()])
        self.rate_dd.set_model(Gtk.StringList.new([m.rate for m in self.rates]))
        self.rate_dd.set_selected(self.rates.index(self.screen.mode) if self.screen.mode in self.rates else 0)
        self._update_button()

    def selected(self):
        i = self.rate_dd.get_selected()
        return self.rates[i] if i < len(self.rates) else None

    def _update_button(self) -> None:
        self.button.set_sensitive(self.selected() not in (None, self.screen.mode))


class ScreensPage(Gtk.ScrolledWindow):
    def __init__(self, win: MainWindow):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.win = win
        self.backend, hint = open_screens(win.backend.mock)
        self._shown = None   # (monitores, contexto, sin arrancar) de lo que está dibujado
        self._missing = frozenset()
        self._opened: set[str] = set()   # monitores con las características desplegadas
        self._last = 0.0
        self._reading = self._again = False
        self._busy = False
        self._undo: list[Screen] | None = None   # disposición a la que volver mientras no se confirme
        self._applied: list[Screen] = []         # la conseguida, que se guarda al confirmar
        self._countdown = 0
        root = page_box()
        self.set_child(root)
        root.append(page_header(tr("Monitores"), tr("Resolución, frecuencia, VRR y HDR de cada monitor conectado"),
                                "gpuc-monitor-symbolic"))
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        root.append(self.list)
        foot = Gtk.Box(spacing=12)
        self.note = label("", ["small-dim"], wrap=True, hexpand=True, valign=Gtk.Align.CENTER)
        foot.append(self.note)
        self.forget_btn = icon_button(tr("Olvidar lo guardado"), "gpuc-trash-symbolic", valign=Gtk.Align.CENTER,
                                      visible=False)
        self.forget_btn.connect("clicked", lambda *_: self._forget())
        foot.append(self.forget_btn)
        root.append(foot)
        if self.backend is None:
            self._show_empty(tr("Aquí no se pueden cambiar los monitores."), hint)

    @property
    def changing(self) -> bool:
        """Hay un cambio a medias, o sin confirmar todavía."""
        return self._busy or self._undo is not None

    def _show_empty(self, title: str, detail: str) -> None:
        clear(self.list)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, css_classes=["panel"])
        box.append(icon("gpuc-monitor-symbolic", 40, ["empty-icon"]))
        box.append(label(title, ["tile-sub"], xalign=0.5, wrap=True))
        box.append(label(detail, ["small-dim"], xalign=0.5, wrap=True))
        self.list.append(box)

    def update(self, force=False) -> None:
        """Relee los monitores aparte, porque algunos escritorios tardan en contestar."""
        now = time.monotonic()
        if self.backend is None or self._busy or self._undo or (now - self._last < 2 and not force):
            return
        if self._reading:
            self._again = self._again or force   # lo que se está leyendo puede ser de antes del cambio
            return
        self._last, self._reading = now, True

        def read():
            try:
                found = self.backend.screens(), self.backend.context()
            except ScreenError as e:
                found = e
            except Exception as e:   # si no, no se volvería a leer nunca
                found = ScreenError(f"{e.__class__.__name__}: {e}")
            GLib.idle_add(self._read_done, found, force)

        threading.Thread(target=read, daemon=True).start()

    def _read_done(self, found, force: bool) -> bool:
        self._reading = False
        again, self._again = self._again, False
        if again:
            self.update(force=True)
        elif not self._busy and not self._undo:
            self._show(found, force)
        return False

    def _show(self, found, force: bool) -> None:
        """Solo redibuja si algo cambió, para no perder lo que se está eligiendo."""
        if isinstance(found, ScreenError):
            if self._shown is not None or force or not self.list.get_first_child():
                self._shown = None
                self._show_empty(tr("No se pudieron leer los monitores."), str(found))
            return
        screens, context = found
        unused = context.plugged - {s.name for s in screens}
        # al cambiar de modo un monitor se desconecta un instante: solo cuenta si falta dos veces seguidas
        gone, self._missing = unused & self._missing, unused
        state = (screens, context, gone)
        if state == self._shown and not force:
            return
        self._shown = state
        clear(self.list)
        for s in screens:
            self.list.append(ScreenPanel(s, diagnose(s, context, screens), self._apply, self._vrr, self._hdr,
                                         self._help, self._opened))
        for name in sorted(gone):
            self.list.append(notice(missing(name, context, screens)))
        for problem in absent(screens, context):
            self.list.append(notice(problem))
        self._update_note()

    def _update_note(self) -> None:
        if not self.backend.has_file:
            self.note.set_label(tr(self.backend.note))
            return
        saved = self.backend.saved()
        self.forget_btn.set_visible(saved)
        try:
            included = self.backend.is_included()
        except ScreenError:
            included = False
        if not saved:
            text = tr("Al confirmar un cambio se guarda para la próxima sesión. No hace falta contraseña.")
        elif included:
            text = tr("Hay una disposición guardada: se aplica al iniciar sesión, aunque cambies los cables de "
                      "sitio.")
        else:
            text = (tr("La disposición guardada no se aplicará al iniciar sesión hasta que añadas esta línea al "
                       "final de tu configuración de sway: {line}",
                       line=include_line()))
        self.note.set_label(text)

    # --- cambiar, confirmar o deshacer ---
    def _run(self, work, done) -> None:
        """Ejecuta `work` sin congelar la ventana y llama a done(error o None)."""
        self._busy = True
        self.list.set_sensitive(False)

        def finish(error):
            self._busy = False
            self.list.set_sensitive(True)
            done(error)
            return False

        def thread():
            error = None
            try:
                work()
            except ScreenError as e:
                error = e
            except Exception as e:   # si no, la página se quedaría esperando para siempre
                error = ScreenError(f"{e.__class__.__name__}: {e}")
            GLib.idle_add(finish, error)

        threading.Thread(target=thread, daemon=True).start()

    def _apply(self, screen: Screen, mode) -> None:
        if self._busy or self._undo or mode is None:
            return
        try:
            before = self.backend.screens()   # recién leído: puede haber cambiado algo desde que se dibujó
        except ScreenError as e:
            self.win.toast(tr("No se cambió: {error}", error=e))
            return
        if not any(s.name == screen.name and s.mode and mode in s.modes for s in before):
            self.update(force=True)
            self.win.toast(tr("Ese monitor ya no está disponible"))
            return
        after = rearrange(before, screen.name, mode)

        def result() -> str:
            got = next(s.mode for s in self._applied if s.name == screen.name)
            return f"{screen.title}: {got}" + ("" if got == mode else "\n\n" + tr("No aceptó {mode}, así que se "
                                                                                  "bajó la frecuencia. Puede ser el "
                                                                                  "cable o el puerto.",
                                                                                  mode=mode))

        self._change(screen, before, lambda: apply_or_recover(self.backend, after, screen.name), str(mode), result,
                     lambda: self._apply(screen, mode))

    def _vrr(self, screen: Screen, on: bool) -> None:
        power = self._power()

        def result() -> str:
            now = self._power()
            use = "" if None in (power, now) else (
                "\n\n" + tr("Consumo de la tarjeta: {before} antes, {now} ahora. Con el VRR activo, algunas "
                            "tarjetas gastan mucho más en reposo.",
                            before=fmt(power, " W"), now=fmt(now, " W")))
            return f"{screen.title}: {tr('VRR activado') if on else tr('VRR desactivado')}{use}"

        self._switch(screen, {"vrr_on": on}, tr("activar el VRR") if on else tr("desactivar el VRR"), result,
                     lambda: self._vrr(screen, on))

    def _hdr(self, screen: Screen, on: bool) -> None:
        self._switch(screen, {"hdr_on": on}, tr("activar el HDR") if on else tr("desactivar el HDR"),
                     lambda: f"{screen.title}: {tr('HDR activado') if on else tr('HDR desactivado')}",
                     lambda: self._hdr(screen, on))

    def _switch(self, screen: Screen, wanted: dict[str, bool], goal: str, result, retry) -> None:
        """Enciende o apaga el VRR o el HDR de un monitor."""
        if self._busy or self._undo:
            return
        try:
            before = self.backend.screens()
        except ScreenError as e:
            self.win.toast(tr("No se cambió: {error}", error=e))
            return
        after = [replace(s, **wanted) if s.name == screen.name and s.active else s for s in before]
        if after == before:
            self.update(force=True)
            return

        def work():
            self.backend.apply(after)
            return after

        self._change(screen, before, work, goal, result, retry)

    def _power(self) -> float | None:
        sample = getattr(self.win, "last_sample", None)
        return sample.power if sample else None

    def _change(self, screen: Screen, before: list[Screen], work, goal: str, result, retry) -> None:
        """Hace el cambio aparte y pide confirmarlo. `work` devuelve la disposición conseguida."""
        self._undo = before
        self.note.set_label(tr("Cambiando {title}: {goal}… Las pantallas pueden quedarse en negro unos segundos.",
                               title=screen.title, goal=goal))

        def run():
            self._applied = work()

        def done(error):
            if error:
                self._revert(None, lambda: self._explain(screen, goal, error, retry))
            elif self._undo and self.backend.asks:
                self._undo = None
                self.update(force=True)
                self.win.toast(tr("Confírmalo en el aviso de {desktop}", desktop=self.backend.label))
            elif self._undo:
                self._ask(result)

        self._run(run, done)

    @staticmethod
    def _steps_dialog(heading: str, body: str, steps, detail: str = "") -> Adw.AlertDialog:
        dialog = Adw.AlertDialog(heading=heading, body=body, prefer_wide_layout=True)
        help_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        help_box.append(label(tr("Prueba en este orden:"), ["limiter-title"]))
        help_box.append(label(steps_text(steps), wrap=True))
        if detail:
            help_box.append(label(detail, ["small-dim"], wrap=True))
        dialog.set_extra_child(help_box)
        return dialog

    def _help(self, screen: Screen) -> None:
        """Solo explica: no cambia nada en los monitores."""
        screens, context, _gone = self._shown
        problem = no_image(screen, context, screens)
        dialog = self._steps_dialog(problem.title, problem.detail, problem.steps)
        dialog.add_response("close", tr("Cerrar"))
        dialog.present(self.win)

    def _explain(self, screen: Screen, goal: str, error: ScreenError, retry) -> None:
        screens, context, _gone = self._shown or ([], Context(), None)
        cause, steps = explain(error, port_steps(screen.name, context, screens))
        dialog = self._steps_dialog(tr("No se consiguió {goal}",
                                       goal=goal), f"{screen.title} ({screen.name}). {cause}", steps,
                                    tr("Detalle: {error}", error=error))
        dialog.add_response("close", tr("Cerrar"))
        dialog.add_response("retry", tr("Volver a intentarlo"))
        dialog.set_response_appearance("retry", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("close")
        dialog.connect("response", lambda _d, response: response == "retry" and retry())
        dialog.present(self.win)

    def _ask(self, what) -> None:
        """`what()` se repite cada segundo: puede incluir medidas."""
        dialog = Adw.AlertDialog(heading=tr("¿Se ve bien?"))
        dialog.add_response("revert", tr("Volver a como estaba"))
        dialog.add_response("keep", tr("Conservar"))
        dialog.set_response_appearance("keep", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("revert")
        dialog.set_close_response("revert")   # Escape, o cerrar el diálogo, también deshace
        left = CONFIRM_SECONDS

        def show():
            dialog.set_body(f"{what()}\n\n" + tr("Si no respondes, se deshace en {left}\u00a0s.", left=left))

        def tick():
            nonlocal left
            left -= 1
            if left > 0:
                show()
                return True
            self._countdown = 0
            dialog.close()
            return False

        def answered(_dialog, response):
            if self._countdown:
                GLib.source_remove(self._countdown)
                self._countdown = 0
            if response == "keep":
                self._keep()
            else:
                self._revert(tr("Se volvió al modo anterior"))

        show()
        self._countdown = GLib.timeout_add_seconds(1, tick)
        dialog.connect("response", answered)
        dialog.present(self.win)

    def _revert(self, message: str | None, then=None) -> None:
        if not self._undo:
            return
        before, self._undo = self._undo, None

        def done(error):
            self.update(force=True)
            if error:
                self.win.toast(tr("No se pudo deshacer: {error}", error=error))
            elif message:
                self.win.toast(message)
            if then:
                then()

        self._run(lambda: self.backend.apply(before), done)

    def revert_now(self) -> None:
        """Al cerrar la ventana sin haber confirmado."""
        if self._undo:
            before, self._undo = self._undo, None
            try:
                self.backend.apply(before)
            except ScreenError as e:
                print(tr("No se pudo deshacer el cambio de monitor: {error}", error=e))

    def _keep(self) -> None:
        if not self._undo:
            return
        before, self._undo = self._undo, None
        try:
            made = changes(before, self._applied)
            self.backend.save(self._applied, frozenset(c.name for c in made if c.vrr is not None),
                              frozenset(c.name for c in made if c.hdr is not None))
            included = self.backend.is_included()
        except (OSError, ScreenError) as e:
            self.win.toast(tr("Cambiado, pero no se pudo guardar: {error}", error=e))
            self.update(force=True)
            return
        self.update(force=True)
        if not self.backend.has_file:
            self.win.toast(tr("Cambiado"))
        elif included:
            self.win.toast(tr("Cambiado y guardado"))
        else:
            self._offer_include()

    def _offer_include(self) -> None:
        dialog = Adw.AlertDialog(
            heading=tr("¿Mantenerlo en las próximas sesiones?"),
            body=tr("Para eso hay que añadir esta línea, una sola vez, al final de tu configuración de "
                    "sway:\n\n{line}",
                    line=include_line()))
        dialog.add_response("no", tr("Solo esta sesión"))
        dialog.add_response("add", tr("Añadir la línea"))
        dialog.set_response_appearance("add", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("add")
        dialog.set_close_response("no")

        def answered(_dialog, response):
            if response != "add":
                return
            try:
                self.win.toast(tr("Línea añadida en {path}", path=self.backend.add_include()))
            except ScreenError as e:
                self.win.toast(str(e))
            self._update_note()

        dialog.connect("response", answered)
        dialog.present(self.win)

    def _forget(self) -> None:
        try:
            self.backend.forget()
        except OSError as e:
            self.win.toast(tr("No se pudo borrar lo guardado: {error}", error=e.strerror))
            return
        self.update(force=True)
        self.win.toast(tr("Olvidado: la próxima sesión usará tu configuración de sway"))
