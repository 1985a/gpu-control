# GPU Control

Monitor y control de GPUs NVIDIA para Linux, al estilo de GPU-Z, con interfaz moderna.
Nativo **Wayland** (GTK4 + libadwaita); no usa X11, XWayland ni `nvidia-settings`.

![GPU Control: resumen](docs/capturas/resumen.png)

| | |
|---|---|
| ![Sensores](docs/capturas/sensores.png) | ![Control y OC](docs/capturas/control.png) |
| **Sensores**: historial de 1, 5 y 30 min | **Control y OC**: potencia, offsets y curva del ventilador |

## Qué hace

- **Resumen**: chip, arquitectura, proceso, transistores, die, shaders, ROPs/TMUs, Tensor/RT,
  memoria, bus, ancho de banda, PCIe actual vs. máximo, VBIOS, driver, CUDA, módulo del kernel
  y qué está limitando el rendimiento (potencia, térmico…).
- **Sensores**: gráficas de temperatura, reloj, consumo, ventilador, uso y VRAM (1/5/30 min),
  enlace y tráfico PCIe, NVENC/NVDEC, y grabación a CSV (se guarda en tu carpeta Documentos).
- **Control y OC**: límite de potencia, offset de núcleo y memoria, ventilador automático, fijo
  o con curva editable (arrastrar puntos, doble clic agrega, clic derecho quita) con histéresis.
  Perfiles guardables y opción de aplicarlos al iniciar el sistema.
- **Procesos**: qué programas usan la GPU y cuánta VRAM.

## Cómo funciona

| Pieza | Corre como | Para qué |
|---|---|---|
| `gpu-control` (interfaz) | tu usuario | Lee todo por NVML (`libnvidia-ml.so.1`) |
| `gpu-control-helper` | root vía `pkexec` | Valida el perfil contra los límites reales y lo guarda en `/etc/gpu-control/active.json` |
| `gpu-control.service` | root (systemd) | Aplica potencia/offsets y mantiene la curva del ventilador cada segundo |

Al detener el servicio los ventiladores vuelven al control automático del driver, también si se
detiene por un error o si deja de poder leer la temperatura. La potencia y los offsets se quedan
como estén hasta **Restablecer de fábrica** o reiniciar el equipo.

## Instalar (Arch)

```bash
git clone https://github.com/1985a/gpu-control.git
cd gpu-control
makepkg -si
```

En **Sway** hace falta un agente de polkit para que salga la ventana de contraseña. Agrega a tu config:

```
exec /usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1
```

Probar sin tocar la tarjeta (3080 Ti simulada): `make mock`

## Notas

- Los offsets usan la API de NVML (`nvmlDeviceSetClockOffsets`, o las funciones VfOffset en
  drivers más viejos). El offset de memoria de NVML es la mitad del «transfer rate offset»
  que mostraba `nvidia-settings`: +500 aquí ≈ +1000 allá.
- Con curva o velocidad fija, el ventilador no baja del mínimo que reporta el driver
  (en muchas 3080 Ti es 30 %), así que se pierde el modo 0 RPM. Para recuperarlo, usa Automático.
- Ver qué pasó al aplicar: `journalctl -u gpu-control`.
- Quitar todo ajuste: botón **Restablecer de fábrica**.

## Desarrollo

```bash
make test    # pruebas con una tarjeta simulada (perfiles, curva, servicio, helper, datos dañados)
make lint    # ruff, con la configuración de pyproject.toml
make mock    # la interfaz con una RTX 3080 Ti simulada, sin tocar la tarjeta
make icons   # regenera los iconos simbólicos de data/icons con tools/make-icons.py
```

La ventana (`app.py`) tiene un módulo por página (`page_*.py`), las piezas comunes en `common.py`
y los estilos en `style.py`. Se adapta desde 880 px de ancho.

Los iconos de la interfaz (`gpuc-*-symbolic`) son SVG hechos solo con rellenos: GTK los
recolorea según el estado (verde, ámbar, rojo) igual que los de Adwaita.

La parte que corre como root (`helper.py` y `daemon.py`) valida todo lo que recibe contra
los límites reales de NVML y nunca ejecuta nada a través de una shell.

## Licencia

Copyright (C) 2026 Wagner

Este programa es software libre: puedes redistribuirlo y modificarlo bajo los términos de
la **GNU General Public License versión 3** o (a tu elección) cualquier versión posterior.
Se distribuye **sin ninguna garantía**; cambiar potencia, relojes y ventiladores es bajo tu
responsabilidad. Texto completo en [LICENSE](LICENSE).

`SPDX-License-Identifier: GPL-3.0-or-later`
