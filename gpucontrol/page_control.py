"""Página «Control y OC»: potencia, relojes, ventilador y perfiles."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

from .backend import Limits, Sample
from .common import (FAN_CHANNELS_HELP, badge, fan_lines, fmt, icon, icon_button, label, page_box, section_title,
                     stack_when_narrow)
from .i18n import tr, tr_message
from .profile import (ACTIVE_FILE, ANY_OFFSET, DEFAULT_CURVE, Profile, ValidationError, gpu_status,
                      load_user_profiles, profile_label, save_user_profiles, validate)
from .widgets import FanCurveEditor

if TYPE_CHECKING:
    from .app import MainWindow


class ControlPage(Gtk.ScrolledWindow):
    def __init__(self, win: MainWindow):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.win = win
        self.profiles = load_user_profiles()
        self.lim = Limits()
        self._loading = False
        root = page_box()
        self.set_child(root)
        root.append(self._build_profile_bar())
        cols = self.cols = Gtk.Box(spacing=16)
        cols.append(self._build_power_panel())
        cols.append(self._build_fan_panel())
        root.append(cols)
        self.mode_btns["auto"].set_active(True)
        self._refresh_profile_model()

    def set_layout(self, layout: str) -> None:
        stack_when_narrow(self.cols, layout)

    def _build_profile_bar(self) -> Gtk.Box:
        prow = Gtk.Box(spacing=10, css_classes=["panel"])
        prow.append(badge("gpuc-control-symbolic", "accent", 18))
        prow.append(label(tr("Perfil"), ["section-title"], valign=Gtk.Align.CENTER))
        self.profile_model = Gtk.StringList()
        self.profile_dd = Gtk.DropDown(model=self.profile_model, hexpand=False, valign=Gtk.Align.CENTER)
        self.profile_dd.set_size_request(220, -1)
        self.profile_dd.connect("notify::selected", self._profile_selected)
        prow.append(self.profile_dd)
        save = icon_button(tr("Guardar como…"), "gpuc-save-symbolic", valign=Gtk.Align.CENTER)
        save.connect("clicked", self._save_as)
        prow.append(save)
        delete = Gtk.Button(icon_name="gpuc-trash-symbolic", tooltip_text=tr("Eliminar perfil"),
                            valign=Gtk.Align.CENTER)
        delete.update_property([Gtk.AccessibleProperty.LABEL], [tr("Eliminar perfil")])
        delete.connect("clicked", self._delete_profile)
        prow.append(delete)
        prow.append(Gtk.Box(hexpand=True))
        self.status = label("", ["small-dim"], wrap=True, xalign=1, valign=Gtk.Align.CENTER)
        prow.append(self.status)
        return prow

    def _build_power_panel(self) -> Gtk.Box:
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, css_classes=["panel"])
        left.set_size_request(420, -1)
        left.append(section_title(tr("Potencia y relojes"), "gpuc-power-symbolic"))
        self.power_scale, self.power_box = self._slider(left, tr("Límite de potencia"), "W",
                                                        "gpuc-power-symbolic")
        self.core_scale, self.core_box = self._slider(left, tr("Offset del núcleo"), "MHz",
                                                      "gpuc-chip-symbolic")
        self.mem_scale, self.mem_box = self._slider(left, tr("Offset de memoria"), "MHz",
                                                    "gpuc-vram-symbolic")
        left.append(label(tr("El offset de memoria usa las unidades de NVML: equivale a la mitad del "
                             "«transfer rate offset» de nvidia-settings. Sube en pasos pequeños y "
                             "prueba la estabilidad."), ["small-dim"], wrap=True))
        boot = Gtk.Box(spacing=12)
        boot.append(badge("gpuc-boot-symbolic", "accent", 14, ["small-badge"]))
        boot_lbl = label(tr("Aplicar al iniciar el sistema"), hexpand=True, valign=Gtk.Align.CENTER)
        boot.append(boot_lbl)
        self.boot_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.boot_switch.update_property([Gtk.AccessibleProperty.LABEL], [tr("Aplicar al iniciar el sistema")])
        boot.append(self.boot_switch)
        left.append(boot)
        left.append(Gtk.Box(vexpand=True))
        btns = Gtk.Box(spacing=8, homogeneous=False)
        reset = icon_button(tr("Restablecer de fábrica"), "gpuc-reset-symbolic", ["big-button"], hexpand=True)
        reset.connect("clicked", lambda *_: self._reset())
        apply = icon_button(tr("Aplicar cambios"), "gpuc-ok-symbolic", ["big-button", "suggested-action"], hexpand=True)
        apply.connect("clicked", lambda *_: self._apply())
        btns.append(reset)
        btns.append(apply)
        left.append(btns)
        return left

    def _build_fan_panel(self) -> Gtk.Box:
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, css_classes=["panel"], hexpand=True)
        right.append(self._build_fan_modes())
        self.fan_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        self.fan_stack.add_named(self._build_auto_fan(), "auto")
        self.fan_stack.add_named(self._build_curve_fan(), "curve")
        self.fan_stack.add_named(self._build_fixed_fan(), "fixed")
        right.append(self.fan_stack)
        self.fan_live = label("", ["small-dim", "mono"])
        right.append(self.fan_live)
        return right

    def _build_fan_modes(self) -> Gtk.Box:
        head = Gtk.Box(spacing=10)
        title = section_title(tr("Ventilador"), "gpuc-fan-symbolic")
        title.set_hexpand(True)
        head.append(title)
        modes = Gtk.Box(css_classes=["linked"])
        self.mode_btns = {}
        first = None
        for key, text, icon_name in (("auto", tr("Automático"), "gpuc-fan-symbolic"),
                                     ("curve", tr("Curva"), "gpuc-curve-symbolic"),
                                     ("fixed", tr("Fijo"), "gpuc-fixed-symbolic")):
            b = Gtk.ToggleButton(group=first, css_classes=["mode-btn"])
            b.set_child(Adw.ButtonContent(icon_name=icon_name, label=text))
            b.connect("toggled", self._mode_changed)
            first = first or b
            self.mode_btns[key] = b
            modes.append(b)
        head.append(modes)
        return head

    def _build_auto_fan(self) -> Gtk.Box:
        auto = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, valign=Gtk.Align.CENTER)
        auto.append(badge("gpuc-fan-symbolic", "violet", 30, ["big"]))
        self.auto_big = label("—", ["gpu-title", "mono"], xalign=0.5)
        auto.append(self.auto_big)
        auto.append(label(tr("El driver controla los ventiladores según su curva de fábrica."),
                          ["tile-sub"], xalign=0.5, wrap=True))
        return auto

    def _build_curve_fan(self) -> Gtk.Box:
        curve = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.curve = FanCurveEditor()
        curve.append(self.curve)
        hrow = Gtk.Box(spacing=10)
        hrow.append(label(tr("Histéresis al bajar"), ["spec-key"], hexpand=True))
        self.hyst = Gtk.SpinButton.new_with_range(0, 15, 1)
        self.hyst.update_property([Gtk.AccessibleProperty.LABEL], [tr("Histéresis en grados")])
        hrow.append(self.hyst)
        hrow.append(label("°C", ["spec-key"]))
        curve.append(hrow)
        curve.append(label(tr("Arrastra los puntos · doble clic agrega uno · clic derecho lo quita"),
                           ["small-dim"]))
        return curve

    def _build_fixed_fan(self) -> Gtk.Box:
        fixed = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, valign=Gtk.Align.CENTER)
        self.fixed_scale, _ = self._slider(fixed, tr("Velocidad fija"), "%", "gpuc-fixed-symbolic")
        return fixed

    def _slider(self, parent, title, unit, icon_name):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        top = Gtk.Box(spacing=8)
        top.append(icon(icon_name, 14, ["clock-icon"]))
        top.append(label(title, ["spec-key"], hexpand=True))
        adj = Gtk.Adjustment(lower=0, upper=100, step_increment=1, page_increment=10)
        spin = Gtk.SpinButton(adjustment=adj, digits=0, numeric=True, width_chars=6)
        spin.update_property([Gtk.AccessibleProperty.LABEL], [title])
        top.append(spin)
        top.append(label(unit, ["spec-key"]))
        box.append(top)
        scale = Gtk.Scale(adjustment=adj, draw_value=False, hexpand=True)
        scale.update_property([Gtk.AccessibleProperty.LABEL], [title])
        box.append(scale)
        parent.append(box)
        return scale, box

    # --- límites y valores ---
    def set_limits(self, lim, sample: Sample | None):
        self.lim = lim
        self.power_box.set_sensitive(lim.power_min is not None)
        if lim.power_min is not None:
            self.power_scale.set_range(lim.power_min, lim.power_max)
            self.power_scale.clear_marks()
            if lim.power_default:
                self.power_scale.add_mark(lim.power_default, Gtk.PositionType.BOTTOM,
                                          tr("Fábrica {watts}", watts=f"{lim.power_default:.0f}"))
            self.power_scale.set_value(sample.power_limit if sample and sample.power_limit
                                       else lim.power_default or lim.power_max)
        for scale, rng, box in ((self.core_scale, lim.core_offset, self.core_box),
                                (self.mem_scale, lim.mem_offset, self.mem_box)):
            box.set_sensitive(rng is not None)
            box.set_tooltip_text(None if rng else tr("No soportado por este driver o tarjeta"))
            if rng:
                cur, lo, hi = rng
                scale.set_range(lo, hi)
                scale.clear_marks()
                scale.add_mark(0, Gtk.PositionType.BOTTOM, "0")
                scale.set_value(cur)
        self.curve.fan_min = lim.fan_min
        self.fixed_scale.set_range(lim.fan_min, lim.fan_max)
        self._load_active()

    def _load_active(self):
        """Muestra el último perfil de esta tarjeta y si de verdad está puesto."""
        try:
            with open(ACTIVE_FILE) as f:
                entry = json.load(f)["gpus"][self.win.static.uuid]
            prof = validate(Profile.from_dict(entry), None, ANY_OFFSET, ANY_OFFSET)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            curve = self.profiles[0].fan_curve if self.profiles else DEFAULT_CURVE
            self.load_fan(Profile(fan_curve=curve))
            self.status.set_label("")
            return
        self.load_profile(prof)
        if gpu_status(self.win.static.uuid).get("profile"):
            self.status.set_label(tr("Perfil aplicado: {name}", name=profile_label(prof.name)))
        else:   # p. ej. tras reiniciar el equipo sin «Aplicar al iniciar»
            self.status.set_label(tr("Último perfil: {name} (ahora sin aplicar)", name=profile_label(prof.name)))

    def load_profile(self, p: Profile):
        self._loading = True
        if p.power_limit is not None:
            self.power_scale.set_value(p.power_limit)
        elif self.lim.power_default:
            self.power_scale.set_value(self.lim.power_default)
        self.core_scale.set_value(p.core_offset)
        self.mem_scale.set_value(p.mem_offset)
        self.load_fan(p)
        self._loading = False

    def load_fan(self, p: Profile):
        self.mode_btns[p.fan_mode].set_active(True)
        self.fixed_scale.set_value(p.fan_fixed)
        self.curve.set_points(p.fan_curve)
        self.hyst.set_value(p.hysteresis)
        self.boot_switch.set_active(p.apply_on_boot)

    def current_profile(self, name: str | None = None) -> Profile:
        mode = next(k for k, b in self.mode_btns.items() if b.get_active())
        power = round(self.power_scale.get_value()) if self.lim.power_min is not None else None
        sel = self.profile_dd.get_selected() - 1
        default_name = self.profiles[sel].name if 0 <= sel < len(self.profiles) else "Personalizado"
        return Profile(name=name or default_name, power_limit=power,
                       core_offset=int(self.core_scale.get_value()),
                       mem_offset=int(self.mem_scale.get_value()),
                       fan_mode=mode, fan_fixed=int(self.fixed_scale.get_value()),
                       fan_curve=self.curve.get_points(), hysteresis=int(self.hyst.get_value()),
                       apply_on_boot=self.boot_switch.get_active())

    def copy_from(self, other: ControlPage) -> None:
        """Conserva lo que se estaba ajustando al volver a crear la ventana."""
        self._refresh_profile_model(other.profile_dd.get_selected() - 1 if other.profile_dd.get_selected() else None)
        self.load_profile(other.current_profile())

    # --- perfiles de usuario ---
    def _refresh_profile_model(self, select: int | None = None):
        self._loading = True
        self.profile_model.splice(0, self.profile_model.get_n_items(),
                                  [tr("Ajustes actuales")] + [profile_label(p.name) for p in self.profiles])
        self.profile_dd.set_selected(select + 1 if select is not None else 0)
        self._loading = False

    def _profile_selected(self, dd, _pspec):
        if self._loading:
            return
        i = dd.get_selected() - 1
        if 0 <= i < len(self.profiles):
            self.load_profile(self.profiles[i])

    def _save_as(self, *_):
        dialog = Adw.AlertDialog(heading=tr("Guardar perfil"), body=tr("Nombre del perfil:"))
        entry = Gtk.Entry(text=profile_label(self.current_profile().name), activates_default=True)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", tr("Cancelar"))
        dialog.add_response("save", tr("Guardar"))
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")

        def done(d, response):
            name = "".join(c for c in entry.get_text() if c.isprintable()).strip()[:40]
            if response != "save" or not name:
                return
            idx = next((i for i, p in enumerate(self.profiles) if name in (p.name, profile_label(p.name))), None)
            prof = self.current_profile(name if idx is None else self.profiles[idx].name)
            if idx is None:
                self.profiles.append(prof)
                idx = len(self.profiles) - 1
            else:
                self.profiles[idx] = prof
            self._refresh_profile_model(idx)
            self._store_profiles(tr("Perfil «{name}» guardado", name=name))

        dialog.connect("response", done)
        dialog.present(self.win)

    def _delete_profile(self, *_):
        i = self.profile_dd.get_selected() - 1
        if not (0 <= i < len(self.profiles)):
            self.win.toast(tr("Elige un perfil guardado para eliminarlo"))
            return
        name = profile_label(self.profiles.pop(i).name)
        self._refresh_profile_model()
        self._store_profiles(tr("Perfil «{name}» eliminado", name=name))

    def _store_profiles(self, ok_msg: str):
        try:
            save_user_profiles(self.profiles)
        except OSError as e:
            self.win.toast(tr("No se pudieron guardar los perfiles: {error}", error=e.strerror))
            return
        self.win.toast(ok_msg)

    def _mode_changed(self, btn):
        if btn.get_active():
            mode = next(k for k, b in self.mode_btns.items() if b is btn)
            self.fan_stack.set_visible_child_name(mode)

    # --- aplicar ---
    def _apply(self):
        prof = self.current_profile()
        lim = self.lim
        try:
            validate(prof, (lim.power_min, lim.power_max) if lim.power_min is not None else None,
                     lim.core_offset[1:] if lim.core_offset else None,
                     lim.mem_offset[1:] if lim.mem_offset else None)
        except ValidationError as e:
            self.win.toast(str(e))
            return
        payload = json.dumps({"gpu": self.win.static.uuid, "profile": prof.to_dict()})
        self.win.run_helper(["apply"], payload, tr("Perfil «{name}» aplicado", name=profile_label(prof.name)),
                            lambda: self.status.set_label(tr("Perfil aplicado: {name}",
                                                             name=profile_label(prof.name))))

    def _reset(self):
        self.win.run_helper(["reset", self.win.static.uuid], None, tr("Valores de fábrica restaurados"),
                            self._after_reset)

    def _after_reset(self):
        lim = self.lim
        self.load_profile(Profile(power_limit=lim.power_default, fan_mode="auto"))
        self.status.set_label(tr("Valores de fábrica"))

    def show_errors(self, errors: list[str]):
        if errors:
            self.status.set_label(tr("Errores al aplicar: ") + "; ".join(map(tr_message, errors)))
        self.status.set_css_classes(["err-text" if errors else "small-dim"])

    def update(self, x: Sample):
        fan = x.fan_percent[0] if x.fan_percent else None
        self.curve.set_live(x.temp, fan)
        self.auto_big.set_label(fmt(fan, " %"))
        self.fan_live.set_label(
            tr("Ahora: {temp} · objetivo {target}", temp=fmt(x.temp, " °C"),
               target=fmt(x.fan_target[0] if x.fan_target else None, "%")) + "\n"
            + "\n".join(fan_lines(x.fan_channels)))
        self.fan_live.set_tooltip_text(tr(FAN_CHANNELS_HELP) if x.fan_channels else None)
