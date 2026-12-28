# GPU Control

[English](README.en.md)

Monitor y control de GPUs NVIDIA para Linux, al estilo de GPU-Z, con interfaz moderna.
Nativo **Wayland** (GTK4 + libadwaita); no usa X11, XWayland ni `nvidia-settings`.

![GPU Control: resumen](docs/capturas/resumen.png)

| | |
|---|---|
| ![Sensores](docs/capturas/sensores.png) | ![Control y OC](docs/capturas/control.png) |
| **Sensores**: historial de 1, 5 y 30 min | **Control y OC**: potencia, offsets y curva del ventilador |
| ![Monitores](docs/capturas/monitores.png) | |
| **Monitores**: resolución y frecuencia | |

## Qué hace

- **Resumen**: chip, arquitectura, proceso, transistores, die, shaders, ROPs/TMUs, Tensor/RT,
  memoria, bus, ancho de banda, PCIe actual vs. máximo, VBIOS, driver, CUDA, módulo del kernel
  y qué está limitando el rendimiento (potencia, térmico…).
- **Sensores**: gráficas de temperatura, reloj, consumo, ventilador, uso y VRAM (1/5/30 min),
  enlace y tráfico PCIe, NVENC/NVDEC, y grabación a CSV (se guarda en tu carpeta Documentos).
- **Control y OC**: límite de potencia, offset de núcleo y memoria, ventilador automático, fijo
  o con curva editable (arrastrar puntos, doble clic agrega, clic derecho quita) con histéresis.
  Muestra cuántos canales de ventilador declara la tarjeta y la velocidad de cada uno (un canal
  puede mover varios ventiladores).
  Perfiles guardables y opción de aplicarlos al iniciar el sistema.
- **Monitores**: resolución, frecuencia, VRR y HDR de cada monitor, solo con lo que admite. En Sway, KDE Plasma, GNOME y los
  escritorios compatibles con `wlr-randr` (Hyprland, labwc, Wayfire…).
  Si no confirmas en 15 segundos, vuelve al modo anterior. También muestra lo que aguanta cada uno:
  resolución nativa, todas sus frecuencias, HDR, sincronización adaptativa, color y tamaño.
  Dice si el VRR y el HDR de cada uno están activos, apagados o no son compatibles, y los enciende o apaga.
- **Procesos**: qué programas usan la GPU y cuánta VRAM.

## Idioma

La interfaz está en español e inglés. De fábrica sigue el idioma del sistema (inglés si no es español) y se cambia con
el botón **ES** de la barra de título; la elección se guarda en `~/.config/gpu-control/config.json`.
`GPU_CONTROL_LANG=es` fuerza un idioma para una sola ejecución. El registro del servicio está siempre en español.

## Cómo funciona

| Pieza | Corre como | Para qué |
|---|---|---|
| `gpu-control` (interfaz) | tu usuario | Lee todo por NVML (`libnvidia-ml.so.1`) |
| `gpu-control-helper` | root vía `pkexec` | Valida el perfil contra los límites reales y lo guarda en `/etc/gpu-control/active.json` |
| `gpu-control.service` | root (systemd) | Aplica potencia/offsets y mantiene la curva del ventilador cada segundo |

Al detener el servicio los ventiladores vuelven al control automático del driver, también si se
detiene por un error o si deja de poder leer la temperatura. La potencia y los offsets se quedan
como estén hasta **Restablecer de fábrica** o reiniciar el equipo.

### Monitores

La página «Monitores» no necesita contraseña. Usa lo que ofrece cada escritorio:

| Escritorio | Cómo | ¿Se recuerda? | VRR | HDR |
|---|---|---|---|---|
| Sway | su socket | Sí, en un archivo de GPU Control | encendido o apagado | sí, con el renderizador Vulkan |
| KDE Plasma | `kscreen-doctor` (paquete `libkscreen`) | Sí, lo hace Plasma | automático (a pantalla completa) o apagado | sí, junto con la gama de color amplia |
| GNOME | D-Bus de Mutter | Sí, al conservarlo en el aviso de GNOME | si GNOME lo ofrece para ese monitor | si GNOME lo ofrece para ese monitor |
| Hyprland, labwc, Wayfire… | `wlr-randr` | No, dura la sesión | encendido o apagado | no, la herramienta no lo permite |

**Qué está probado:** en Sway se usa a diario con dos monitores reales. En KDE Plasma, GNOME y con `wlr-randr`, leer y
recolocar los monitores se probó con los programas reales en pantallas virtuales; cambiar el VRR o el HDR, solo con respuestas
simuladas, porque esas pantallas no lo tienen. Hyprland, labwc y Wayfire no se han probado. Si lo usas en uno de ellos,
cuenta cómo te fue en [Issues](https://github.com/1985a/gpu-control/issues).

Con el VRR activo, algunas tarjetas NVIDIA dejan la memoria a la máxima velocidad y gastan mucho más en reposo. Por eso,
al activarlo, la confirmación muestra el consumo de antes y el de ahora.

En Sway, al cambiar el VRR se guarda junto con el modo y se enciende unos segundos después de entrar. Si tu configuración
ya cambia `adaptive_sync` por su cuenta, quita esas líneas para que no se contradigan.

El botón **Activar HDR** sale solo en los monitores que lo admiten y cuando el escritorio lo ofrece. En Sway hace falta
iniciar la sesión con `WLR_RENDERER=vulkan` y no tener un perfil de color ICC en ese monitor. Al confirmarlo se guarda
como `output … hdr on` u `hdr off`; si tu configuración ya cambia `hdr` con una línea `exec`, quítala: se ejecuta después
y mandaría sobre lo guardado. Con el HDR activo, el escritorio y lo que no es HDR pueden verse algo apagados.

Al cambiar la resolución de un monitor corre los que tiene a la derecha o debajo, para que no se solapen ni quede un
hueco. En Sway, lo que confirmas se guarda en
`~/.config/gpu-control/monitores.conf`, por marca, modelo y serie: da igual en qué conector esté cada
uno. Para que se aplique al iniciar sesión, la primera vez ofrece añadir esta línea al final de tu
configuración de sway:

```
include ~/.config/gpu-control/monitores.conf
```

Si un monitor no está como debería (por ejemplo, porque se cambió el cable de puerto), la página lo avisa y
**Corregir** lo arregla. Cuando no toma el modo, le corta la señal un momento y después prueba frecuencias más
bajas; si aun así no lo consigue, vuelve a como estaba y explica la causa probable y qué hacer, de menos a más
molesto: cable, monitor, puerto, cerrar la sesión o reiniciar el equipo.

A veces un puerto falla con un monitor y sirve con otro. Los avisos de conexión dicen qué puertos de la misma tarjeta
están sin monitor o con cuál intercambiar el cable. El programa no puede saber si el panel muestra imagen: si está en
negro o se ve raro, **¿No se ve bien?** da los pasos sin cambiar nada. También avisa cuando un monitor guardado
no aparece en ningún puerto.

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

Los textos visibles van dentro de `tr("…")` y su traducción en `gpucontrol/i18n/en.json`; una prueba falla si falta alguna.
Los avisos del helper y del servicio salen en español y la interfaz los traduce al recibirlos.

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
