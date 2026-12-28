# Paquete local: ejecuta `makepkg -si` dentro de esta carpeta.
pkgname=gpu-control
pkgver=0.6.0
pkgrel=1
pkgdesc="Monitor y control de GPUs NVIDIA al estilo GPU-Z, nativo Wayland (GTK4 + libadwaita, NVML)"
arch=('any')
license=('GPL-3.0-or-later')
depends=('python' 'python-gobject' 'python-cairo' 'gtk4' 'libadwaita' 'librsvg' 'polkit' 'nvidia-utils')
optdepends=(
  'sway: cambiar la resolución, la frecuencia, el VRR y el HDR de los monitores en Sway'
  'libkscreen: lo mismo en KDE Plasma'
  'wlr-randr: lo mismo en Hyprland, labwc, Wayfire y otros'
  'ttf-jetbrains-mono: tipografía para los valores numéricos'
  'polkit-gnome: agente de autenticación para Sway u otros compositores sin agente propio'
)
backup=()
install=gpu-control.install

package() {
  cd "$startdir"
  make DESTDIR="$pkgdir" PREFIX=/usr install
}
