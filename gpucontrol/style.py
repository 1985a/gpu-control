"""Hoja de estilos de la interfaz."""

CSS = """
window.gpu, .gpu-bg { background-color: #0e1014; color: #e8ecf1; }
.gpu headerbar { background-color: #12151a; box-shadow: inset 0 -1px #252b34; }
.sidebar { background-color: #101318; border-right: 1px solid #252b34; }
.sidebar row { border-radius: 8px; padding: 10px 12px; margin: 2px 0; color: #b4bdc9; }
.sidebar row:selected { background-color: #1b2028; color: #e8ecf1; font-weight: 600; }
.sidebar row:selected image { color: #3ddc97; }
.panel { background-color: #161a20; border: 1px solid #252b34; border-radius: 14px; padding: 16px 18px; }
.tile { background-color: #161a20; border: 1px solid #252b34; border-radius: 12px; padding: 12px 14px; }
.tile-title { color: #9aa4b2; font-size: 12px; }
.tile-sub { color: #c7cfda; font-size: 13px; }
.ring-value { font-family: "JetBrains Mono", monospace; font-weight: 600; font-size: 15px; }
.mono { font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace; }
.kicker { color: #9aa4b2; font-size: 12px; letter-spacing: 1px; }
.gpu-title { font-size: 26px; font-weight: 700; }
.section-title { font-size: 14px; font-weight: 600; color: #c7cfda; }
.pill { background-color: #1f252e; color: #c7cfda; border-radius: 999px; padding: 3px 10px;
        font-family: "JetBrains Mono", monospace; font-size: 12px; }
.pill.ok { background-color: #15241d; color: #7ff0bd; }
.pill.warn { background-color: #2a2116; color: #ffc77a; }
.spec-key { color: #9aa4b2; }
.spec-row { border-bottom: 1px solid #222831; padding: 7px 0; }
.big-value { font-family: "JetBrains Mono", monospace; font-weight: 600; }
.bar trough { min-height: 8px; border-radius: 4px; background-color: #252b34; }
.bar progress { min-height: 8px; border-radius: 4px; background-color: #3ddc97; }
.bar.blue progress { background-color: #6aa8ff; }
.bar.violet progress { background-color: #a78bfa; }
.small-dim { color: #8b95a3; font-size: 11px; }
.limiter { background-color: #1b2028; border-radius: 10px; padding: 10px 12px; }
.statusbar { background-color: #101318; border-top: 1px solid #252b34; padding: 6px 16px;
             color: #8b95a3; font-size: 12px; }
.chart-value { font-family: "JetBrains Mono", monospace; font-size: 13px; }
.proc-row { padding: 8px 4px; border-bottom: 1px solid #222831; }
.warn-text { color: #ffc77a; }
.err-text { color: #f87171; }

/* --- estética moderna: insignias con icono, chips, degradados y transiciones --- */
.tone-accent { color: #3ddc97; } .tone-orange { color: #ffb454; } .tone-blue { color: #6aa8ff; }
.tone-pink { color: #f472b6; } .tone-violet { color: #a78bfa; } .tone-red { color: #f87171; }
.badge { border-radius: 11px; background-color: #1f252e; color: #9aa4b2; }
.badge.big { border-radius: 20px; }
.badge.small-badge { border-radius: 8px; }
.badge.accent { background-color: rgba(61, 220, 151, 0.13); color: #3ddc97; }
.badge.orange { background-color: rgba(255, 180, 84, 0.13); color: #ffb454; }
.badge.blue { background-color: rgba(106, 168, 255, 0.13); color: #6aa8ff; }
.badge.pink { background-color: rgba(244, 114, 182, 0.13); color: #f472b6; }
.badge.violet { background-color: rgba(167, 139, 250, 0.14); color: #c4b5fd; }
.badge.ok { background-color: rgba(61, 220, 151, 0.13); color: #3ddc97; }
.badge.warn { background-color: rgba(255, 199, 122, 0.13); color: #ffc77a; }
.badge.fail { background-color: rgba(248, 113, 113, 0.15); color: #ff8a8a; }
.badge.idle { background-color: rgba(106, 168, 255, 0.12); color: #9fc4ff; }
.tile, .panel, .badge, .pill, .hb-chip, .limiter {
    transition: border-color 250ms ease, background-color 250ms ease, color 250ms ease; }
.tile:hover { background-color: #1a1f26; }
.gauge.warn { border-color: #5a4524;
              background-image: linear-gradient(160deg, rgba(255, 199, 122, 0.08), rgba(255, 199, 122, 0) 55%); }
.gauge.fail { border-color: #6a2a2f;
              background-image: linear-gradient(160deg, rgba(248, 113, 113, 0.10), rgba(248, 113, 113, 0) 55%); }
.hero { background: linear-gradient(135deg, #10261d 0%, #161a20 58%); border: 1px solid #1f4a39;
        border-radius: 16px; padding: 18px 20px; }
.hero-glow { background: radial-gradient(circle, rgba(61, 220, 151, 0.18), rgba(61, 220, 151, 0) 70%);
             border-radius: 999px; }
.page-title { font-size: 20px; font-weight: 700; }
.page-sub { color: #9aa4b2; }
.section-icon { color: #3ddc97; }
.pill image { color: #3ddc97; }
.pill.warn image { color: #ffc77a; }
.pill.off image { color: #8b95a3; }
.pill.violet { background-color: rgba(167, 139, 250, 0.14); color: #c4b5fd; }
.pill.violet image { color: #c4b5fd; }
.pill.blue { background-color: rgba(106, 168, 255, 0.13); color: #9fc4ff; }
.pill.blue image { color: #9fc4ff; }
.big-button { padding: 8px 16px; font-weight: 600; }
.limiter { border: 1px solid transparent; }
.limiter.ok { background-color: rgba(61, 220, 151, 0.08); border-color: rgba(61, 220, 151, 0.25); }
.limiter.warn { background-color: rgba(255, 199, 122, 0.08); border-color: rgba(255, 199, 122, 0.30); }
.limiter.idle { background-color: rgba(106, 168, 255, 0.07); border-color: rgba(106, 168, 255, 0.22); }
.limiter-title { font-weight: 700; }
.clock-icon { color: #8b95a3; }
.mode-btn image { margin-right: 2px; }
.proc-row { transition: background-color 200ms ease; border-radius: 8px; }
.proc-row:hover { background-color: #1a1f26; }
.proc-head { color: #8b95a3; font-size: 12px; }
.count-chip { background-color: #1f252e; color: #c7cfda; border-radius: 999px; padding: 2px 10px;
              font-family: "JetBrains Mono", monospace; font-size: 12px; }
.empty-icon { color: #3a434f; }

/* barra lateral */
.sidebar row { margin: 2px 8px; transition: background-color 200ms ease, color 200ms ease; }
.sidebar row:hover { background-color: #171b21; }
.sidebar row:selected { box-shadow: inset 3px 0 #3ddc97; }
.sidebar list { background-color: transparent; }
.side-title { color: #6b7482; font-size: 11px; font-weight: 600; letter-spacing: 1px; margin: 16px 20px 4px 20px; }
.side-card { background-color: #14181e; border: 1px solid #252b34; border-radius: 12px; padding: 10px 12px;
             margin: 10px; }
.side-stat { font-family: "JetBrains Mono", monospace; font-size: 12px; color: #c7cfda; }
.side-stat-key { color: #8b95a3; font-size: 11px; }

/* barra de título */
.gpu headerbar { background-image: linear-gradient(180deg, #151920, #12151a);
                 box-shadow: inset 0 -1px #252b34, inset 0 -2px rgba(61, 220, 151, 0.06); }
.brand { font-size: 15px; font-weight: 800; letter-spacing: 0.5px; }
.brand-sub { font-size: 10px; color: #8b95a3; letter-spacing: 0.5px; }
.hb-chip { border-radius: 999px; padding: 3px 12px 3px 4px; font-size: 12px; font-weight: 600;
           background-color: #1b2028; border: 1px solid #2c333e; color: #c7cfda; }
.hb-dot { border-radius: 999px; background-color: #2c333e; color: #c7cfda; }
.hb-chip.ok { background-color: rgba(61, 220, 151, 0.09); border-color: rgba(61, 220, 151, 0.32); color: #7ff0bd; }
.hb-chip.ok .hb-dot { background-color: #3ddc97; color: #0b1d15; }
.hb-chip.warn { background-color: rgba(255, 199, 122, 0.09); border-color: rgba(255, 199, 122, 0.32);
                color: #ffd9a3; }
.hb-chip.warn .hb-dot { background-color: #ffc77a; color: #2a1c08; }
.hb-chip.fail { background-color: rgba(248, 113, 113, 0.12); border-color: rgba(248, 113, 113, 0.45);
                color: #ffb3b3; }
.hb-chip.fail .hb-dot { background-color: #f87171; color: #2a0b0b; }
.hb-chip.violet { background-color: rgba(167, 139, 250, 0.10); border-color: rgba(167, 139, 250, 0.35);
                  color: #d8ccff; }
.hb-chip.violet .hb-dot { background-color: #a78bfa; color: #160d2e; }
.statusbar image { color: #3ddc97; }
.statusbar.recording image { color: #f87171; }

/* tamaños: normal, .compact (portátiles) y .narrow (media pantalla) */
.page { padding: 20px 24px; }
.compact .page { padding: 12px 16px; }
.compact .panel { padding: 10px 14px; }
.compact .tile { padding: 8px 10px; }
.compact .hero { padding: 8px 14px; }
.compact .gpu-title { font-size: 20px; }
.compact .spec-row { padding: 5px 0; }
.compact .sidebar row { padding: 7px 12px; }
.narrow .sidebar row { padding: 9px 8px; }
"""

# libadwaita 1.6+ usa variables CSS para el color de acento; versiones previas, @define-color.
CSS_ACCENT_OLD = """
@define-color accent_bg_color #3ddc97;
@define-color accent_color #3ddc97;
@define-color accent_fg_color #0b1410;
"""
CSS_ACCENT_VARS = """
:root { --accent-bg-color: #3ddc97; --accent-color: #3ddc97; --accent-fg-color: #0b1410; }
"""
