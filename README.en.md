# GPU Control

[Español](README.md)

Monitor and control NVIDIA GPUs on Linux, in the style of GPU-Z, with a modern interface.
Native **Wayland** (GTK4 + libadwaita); it does not use X11, XWayland or `nvidia-settings`.

![GPU Control: summary](docs/capturas/en/resumen.png)

| | |
|---|---|
| ![Sensors](docs/capturas/en/sensores.png) | ![Control and OC](docs/capturas/en/control.png) |
| **Sensors**: 1, 5 and 30 min history | **Control and OC**: power, offsets and fan curve |
| ![Displays](docs/capturas/en/monitores.png) | |
| **Displays**: resolution and refresh rate | |

The screenshots use simulated data.

## What it does

- **Summary**: chip, architecture, process node, transistors, die, shaders, ROPs/TMUs, Tensor/RT, memory, bus,
  bandwidth, current vs. maximum PCIe, VBIOS, driver, CUDA, kernel module and what is limiting performance
  (power, thermal…).
- **Sensors**: temperature, clock, power, fan, usage and VRAM charts (1/5/30 min), PCIe link and traffic,
  NVENC/NVDEC, and CSV recording (saved to your Documents folder).
- **Control and OC**: power limit, core and memory offsets, and automatic, fixed or curve-based fans (drag points,
  double-click adds, right-click removes) with hysteresis. It shows how many fan channels the card reports and the
  speed of each one (one channel can drive several fans). Profiles can be saved and applied at system startup.
- **Displays**: resolution, refresh rate, VRR and HDR of each display, offering only what it supports. Works on Sway,
  KDE Plasma, GNOME and desktops compatible with `wlr-randr` (Hyprland, labwc, Wayfire…). If you do not confirm
  within 15 seconds, it goes back to the previous mode. It also shows what each display supports and whether VRR and
  HDR are on, off or not supported, and turns them on or off.
- **Processes**: which programs use the GPU and how much VRAM.

## Language

The interface is available in English and Spanish. By default it follows the system language (English unless it is
Spanish). Change it with the **EN** button in the title bar; the choice is saved in
`~/.config/gpu-control/config.json`. `GPU_CONTROL_LANG=en` forces a language for one run. The service log
(`journalctl -u gpu-control`) is in Spanish.

## How it works

| Part | Runs as | Purpose |
|---|---|---|
| `gpu-control` (interface) | your user | Reads everything through NVML (`libnvidia-ml.so.1`) |
| `gpu-control-helper` | root via `pkexec` | Validates the profile against the real limits and saves it to `/etc/gpu-control/active.json` |
| `gpu-control.service` | root (systemd) | Applies power/offsets and maintains the fan curve every second |

When the service stops, the fans return to the driver's automatic control, even if it stops because of an error or can
no longer read the temperature. Power and offsets stay as they are until you use **Reset to factory** or restart the
computer.

### Displays

The “Displays” page needs no password. It uses what each desktop provides:

| Desktop | How | Remembered? | VRR | HDR |
|---|---|---|---|---|
| Sway | its socket | Yes, in a GPU Control file | on or off | yes, with the Vulkan renderer |
| KDE Plasma | `kscreen-doctor` (`libkscreen` package) | Yes, by Plasma | automatic (full screen) or off | yes, together with wide color gamut |
| GNOME | Mutter's D-Bus | Yes, once you keep it in GNOME's prompt | if GNOME offers it for that display | if GNOME offers it for that display |
| Hyprland, labwc, Wayfire… | `wlr-randr` | No, it lasts for the session | on or off | no, the tool does not allow it |

**What has been tested:** Sway is used daily with two real displays. On KDE Plasma, GNOME and with `wlr-randr`, reading
and rearranging displays was tested with the real programs on virtual screens; changing VRR or HDR, only with simulated
responses, because those screens do not have it. Hyprland, labwc and Wayfire have not been tested. If you use one of
them, tell us how it went in [Issues](https://github.com/1985a/gpu-control/issues).

With VRR on, some NVIDIA cards keep the memory at full speed and draw much more power when idle. That is why the
confirmation shows the power draw before and after turning it on.

On Sway, what you confirm is saved to `~/.config/gpu-control/monitores.conf` by make, model and serial number, so it does
not matter which connector each display uses. To apply it at login, the program offers to add this line to the end of
your sway configuration the first time:

```
include ~/.config/gpu-control/monitores.conf
```

VRR is saved along with the mode and turned on a few seconds after login. If your configuration already changes
`adaptive_sync`, remove those lines so they do not conflict.

The **Turn HDR on** button only appears on displays that support it, when the desktop offers it. On Sway, start the
session with `WLR_RENDERER=vulkan` and do not set an ICC color profile on that display. Once confirmed, it is saved as
`output … hdr on` or `hdr off`; if your configuration already changes `hdr` from an `exec` line, remove it: it runs later
and would override what was saved. With HDR on, the desktop and anything that is not HDR may look slightly dull.

If a display is not as it should be (for example, because its cable was moved to another port), the page says so and
**Fix** corrects it. If a mode cannot be set, it goes back to how it was and explains the likely cause and what to try.
**Something wrong?** gives the steps for a black or odd-looking display without changing anything.

## Install (Arch)

```bash
git clone https://github.com/1985a/gpu-control.git
cd gpu-control
makepkg -si
```

**Sway** needs a polkit agent to show the password window. Add to your config:

```
exec /usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1
```

To try it without touching the card (simulated 3080 Ti): `make mock`

## Notes

- Offsets use the NVML API. The NVML memory offset is half the “transfer rate offset” shown by `nvidia-settings`:
  +500 here ≈ +1000 there.
- With a curve or fixed speed, the fan does not go below the minimum reported by the driver (30 % on many 3080 Ti cards),
  so the 0 RPM mode is lost. Use Automatic to get it back.
- To see what happened when applying: `journalctl -u gpu-control`.
- To remove every setting: **Reset to factory**.

## Development

```bash
make test    # tests with a simulated card
make lint    # ruff, configured in pyproject.toml
make mock    # the interface with a simulated RTX 3080 Ti
make icons   # regenerates the symbolic icons in data/icons
```

The code is written in Spanish. Visible text goes through `tr("…")` and its translation is in
`gpucontrol/i18n/en.json`; a test fails if any is missing.

## License

Copyright (C) 2026 Wagner

This program is free software: you can redistribute it and/or modify it under the terms of the **GNU General Public
License version 3** or (at your option) any later version. It comes with **no warranty**; changing power, clocks and fans
is at your own risk. Full text in [LICENSE](LICENSE).

`SPDX-License-Identifier: GPL-3.0-or-later`
