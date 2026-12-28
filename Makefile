PREFIX  ?= /usr
DESTDIR ?=
LIBDIR  := $(DESTDIR)$(PREFIX)/lib/gpu-control

.PHONY: install uninstall run mock test lint icons

install:
	install -Dm644 -t $(LIBDIR)/gpucontrol gpucontrol/*.py
	install -Dm644 -t $(LIBDIR)/gpucontrol/i18n gpucontrol/i18n/*.json
	install -Dm644 -t $(LIBDIR)/data/icons data/icons/*.svg
	install -Dm755 bin/gpu-control-helper $(LIBDIR)/gpu-control-helper
	install -Dm755 bin/gpu-control-daemon $(LIBDIR)/gpu-control-daemon
	install -Dm755 bin/gpu-control $(DESTDIR)$(PREFIX)/bin/gpu-control
	install -Dm644 data/org.gpucontrol.policy $(DESTDIR)$(PREFIX)/share/polkit-1/actions/org.gpucontrol.policy
	install -Dm644 data/gpu-control.service $(DESTDIR)$(PREFIX)/lib/systemd/system/gpu-control.service
	install -Dm644 data/org.gpucontrol.GpuControl.desktop $(DESTDIR)$(PREFIX)/share/applications/org.gpucontrol.GpuControl.desktop
	install -Dm644 data/org.gpucontrol.GpuControl.svg $(DESTDIR)$(PREFIX)/share/icons/hicolor/scalable/apps/org.gpucontrol.GpuControl.svg

uninstall:
	rm -rf $(LIBDIR)
	rm -f $(DESTDIR)$(PREFIX)/bin/gpu-control \
	      $(DESTDIR)$(PREFIX)/share/polkit-1/actions/org.gpucontrol.policy \
	      $(DESTDIR)$(PREFIX)/lib/systemd/system/gpu-control.service \
	      $(DESTDIR)$(PREFIX)/share/applications/org.gpucontrol.GpuControl.desktop \
	      $(DESTDIR)$(PREFIX)/share/icons/hicolor/scalable/apps/org.gpucontrol.GpuControl.svg

# Ejecutar desde el repositorio sin instalar (solo lectura de sensores)
run:
	./bin/gpu-control

# Probar la interfaz con una RTX 3080 Ti simulada
mock:
	GPU_CONTROL_MOCK=1 ./bin/gpu-control

# Pruebas con una tarjeta simulada (sin GPU ni root)
test:
	python3 -m unittest discover -s tests -v

# Análisis estático (configuración en pyproject.toml)
lint:
	uvx ruff check .

# Regenerar los iconos simbólicos de data/icons (gpuc-*)
icons:
	python3 tools/make-icons.py
