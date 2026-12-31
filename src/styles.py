"""CSS styles for arch-gtk UI (modern GTK 4.16+ / Libadwaita custom properties)."""

CSS = """
:root {
    --semantic-green: #30d158;
    --semantic-yellow: #ffd60a;
    --semantic-red: #ed1c24;
    --arch-sidebar-bg: color-mix(in srgb, var(--window-bg-color) 98%, var(--window-fg-color));
    --cpu-badge-fg: #4cc9f0;
    --cpu-badge-bg: rgba(76, 201, 240, 0.14);
    --gpu-badge-fg: #c77dff;
    --gpu-badge-bg: rgba(199, 125, 255, 0.14);
    --thermal-badge-fg: #ff9f0a;
    --thermal-badge-bg: rgba(255, 159, 10, 0.14);
    --voltage-badge-fg: #ffd60a;
    --voltage-badge-bg: rgba(255, 214, 10, 0.14);
    --live-badge-fg: #30d158;
    --live-badge-bg: rgba(48, 209, 88, 0.14);
    --memory-badge-fg: #5ac8fa;
    --memory-badge-bg: rgba(90, 200, 250, 0.14);
}

/* ─── Window & Background ─────────────────────────────────── */
window.arch-gtk-win {
    background-color: var(--window-bg-color);
}

/* ─── Header bar ──────────────────────────────────────────── */
.main-header,
.sidebar-header {
    background-color: transparent;
    box-shadow: none;
    border-bottom: none;
}

/* ─── Fetch Overview Panel ────────────────────────────────── */
.fetch-container {
    background-color: color-mix(in srgb, var(--window-fg-color) 2%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 6%, transparent);
    border-radius: 18px;
    padding: 24px;
    margin-bottom: 16px;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.05);
}

.fetch-logo-box {
    margin-right: 24px;
    padding: 12px;
    border-radius: 16px;
    background: radial-gradient(
        circle at center,
        color-mix(in srgb, var(--accent-bg-color) 16%, transparent) 0%,
        transparent 78%
    );
}

.fetch-logo-image {
    -gtk-icon-shadow: 0 8px 24px color-mix(in srgb, var(--accent-bg-color) 32%, transparent);
}

.fetch-title {
    font-size: 20px;
    font-weight: 900;
    color: var(--accent-color);
    letter-spacing: -0.5px;
}

.fetch-separator {
    background-color: color-mix(in srgb, var(--window-fg-color) 15%, transparent);
    margin: 8px 0 12px 0;
}

.fetch-key {
    font-size: 15px;
    font-weight: 800;
    color: var(--accent-color);
    margin-right: 12px;
    padding: 2px 0;
}

.fetch-val {
    font-size: 15px;
    color: var(--window-fg-color);
    padding: 2px 0;
}

/* Terminal-style color circles */
.color-pill {
    min-width: 24px;
    min-height: 24px;
    border-radius: 50%;
    margin-right: 8px;
    margin-top: 16px;
    border: 1px solid rgba(0, 0, 0, 0.12);
    box-shadow: 0 2px 4px rgba(0, 0, 0, 0.12);
    transition: transform 0.2s ease, box-shadow 0.2s ease;
}

.color-pill:hover {
    transform: scale(1.2);
    box-shadow: 0 4px 8px rgba(0, 0, 0, 0.22);
}

.color-black { background-color: #1e1e2e; }
.color-red { background-color: #f38ba8; }
.color-green { background-color: #a6e3a1; }
.color-yellow { background-color: #f9e2af; }
.color-blue { background-color: #89b4fa; }
.color-magenta { background-color: #f5c2e7; }
.color-cyan { background-color: #89dceb; }
.color-white { background-color: #cdd6f4; }

/* ─── Hero Banner ─────────────────────────────────────────── */
.hero-box {
    padding: 24px;
    margin-bottom: 16px;
    background: radial-gradient(
        circle at top center,
        color-mix(in srgb, var(--accent-bg-color) 18%, transparent) 0%,
        color-mix(in srgb, var(--accent-bg-color) 5%, transparent) 40%,
        transparent 100%
    );
    border-radius: 24px;
    border: 1px solid color-mix(in srgb, var(--accent-bg-color) 15%, transparent);
}

.hero-icon {
    color: var(--accent-color);
    -gtk-icon-shadow: 0 0 20px color-mix(in srgb, var(--accent-bg-color) 50%, transparent);
}

.hero-title {
    font-size: 30px;
    font-weight: 1000;
    letter-spacing: -1.2px;
    color: var(--window-fg-color);
    text-shadow: 0 2px 4px rgba(0, 0, 0, 0.15);
}

.hero-subtitle {
    font-size: 13px;
    font-weight: 700;
    color: color-mix(in srgb, var(--window-fg-color) 62%, transparent);
}

.hero-cpu-badge {
    background-color: color-mix(in srgb, var(--accent-bg-color) 10%, transparent);
    color: var(--accent-color);
    border: 1px solid color-mix(in srgb, var(--accent-bg-color) 25%, transparent);
    border-radius: 8px;
    padding: 2px 10px;
    font-weight: 900;
    font-size: 11px;
    margin-left: 8px;
}

.live-status-pill {
    background-color: color-mix(in srgb, var(--semantic-green) 20%, transparent);
    color: var(--semantic-green);
    border: 1px solid color-mix(in srgb, var(--semantic-green) 40%, transparent);
    border-radius: 14px;
    padding: 4px 12px;
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 0.5px;
    text-transform: uppercase;
}

.live-status-pill.off {
    background-color: color-mix(in srgb, var(--window-fg-color) 8%, transparent);
    color: color-mix(in srgb, var(--window-fg-color) 55%, transparent);
    border-color: color-mix(in srgb, var(--window-fg-color) 16%, transparent);
}

.live-status-pill.failed {
    background-color: color-mix(in srgb, var(--semantic-red) 18%, transparent);
    color: var(--semantic-red);
    border-color: color-mix(in srgb, var(--semantic-red) 40%, transparent);
}

.live-status-pill.warn {
    background-color: color-mix(in srgb, var(--semantic-yellow) 16%, transparent);
    color: var(--semantic-yellow);
    border-color: color-mix(in srgb, var(--semantic-yellow) 38%, transparent);
}

/* ─── Services & Arch Maintenance Pills & Log View ────────── */
.filter-pill {
    border-radius: 16px;
    padding: 4px 12px;
    min-height: 28px;
    font-size: 12px;
    font-weight: 700;
    background-color: color-mix(in srgb, var(--window-fg-color) 5%, transparent);
    color: color-mix(in srgb, var(--window-fg-color) 75%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 10%, transparent);
    transition: all 0.2s ease;
}

.filter-pill:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 12%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 30%, transparent);
}

.filter-pill:checked {
    background-color: color-mix(in srgb, var(--accent-bg-color) 20%, transparent);
    border-color: var(--accent-bg-color);
    color: var(--accent-color);
}

.filter-pill.suggested-action {
    background-color: var(--accent-bg-color);
    border-color: var(--accent-bg-color);
    color: var(--accent-fg-color);
}

.filter-pill.suggested-action:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 88%, var(--window-fg-color));
    border-color: var(--accent-bg-color);
    color: var(--accent-fg-color);
}

.service-pill-active {
    background-color: color-mix(in srgb, var(--semantic-green) 15%, transparent);
    color: var(--semantic-green);
    border: 1px solid color-mix(in srgb, var(--semantic-green) 35%, transparent);
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 800;
}

.service-pill-failed {
    background-color: color-mix(in srgb, var(--semantic-red) 16%, transparent);
    color: var(--semantic-red);
    border: 1px solid color-mix(in srgb, var(--semantic-red) 38%, transparent);
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 800;
}

.service-pill-inactive {
    background-color: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
    color: color-mix(in srgb, var(--window-fg-color) 55%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 12%, transparent);
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 700;
}

.update-pill-official {
    background-color: color-mix(in srgb, var(--accent-bg-color) 14%, transparent);
    color: var(--accent-color);
    border: 1px solid color-mix(in srgb, var(--accent-bg-color) 32%, transparent);
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 800;
}

.update-pill-aur {
    background-color: var(--gpu-badge-bg);
    color: oklab(from var(--gpu-badge-fg) var(--standalone-color-oklab));
    border: 1px solid color-mix(in srgb, var(--gpu-badge-fg) 38%, transparent);
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 800;
}

.log-view {
    font-size: 12px;
    background-color: color-mix(in srgb, var(--window-fg-color) 2%, transparent);
    color: var(--window-fg-color);
}

.log-view text {
    background-color: transparent;
    color: var(--window-fg-color);
}

.clock-hero-time {
    font-variant-numeric: tabular-nums;
}

.preset-btn.active-profile {
    border-width: 2px;
    box-shadow: 0 0 20px color-mix(in srgb, var(--accent-bg-color) 32%, transparent);
}

.scheme-choice-btn {
    min-height: 42px;
    border-radius: 14px;
    padding: 8px 14px;
    font-size: 13px;
}

.wallpaper-preview-box {
    border-radius: 16px;
    background-color: color-mix(in srgb, var(--window-fg-color) 5%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 10%, transparent);
}

.wallpaper-thumb-btn {
    border-radius: 12px;
    padding: 0;
    background-color: color-mix(in srgb, var(--window-fg-color) 5%, transparent);
    border: 2px solid color-mix(in srgb, var(--window-fg-color) 10%, transparent);
    transition: all 0.2s ease;
}

.wallpaper-thumb-btn:hover {
    border-color: color-mix(in srgb, var(--accent-bg-color) 55%, transparent);
}

.wallpaper-thumb-btn.selected {
    border-color: var(--accent-bg-color);
    box-shadow: 0 0 16px color-mix(in srgb, var(--accent-bg-color) 32%, transparent);
}

.connected-pill {
    background-color: color-mix(in srgb, var(--semantic-green) 15%, transparent);
    color: var(--semantic-green);
    border: 1px solid color-mix(in srgb, var(--semantic-green) 35%, transparent);
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 800;
}

.battery-pill {
    background-color: color-mix(in srgb, var(--accent-bg-color) 12%, transparent);
    color: var(--accent-color);
    border: 1px solid color-mix(in srgb, var(--accent-bg-color) 30%, transparent);
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 800;
    font-variant-numeric: tabular-nums;
}

.battery-pill.low {
    background-color: color-mix(in srgb, var(--semantic-red) 14%, transparent);
    color: var(--semantic-red);
    border-color: color-mix(in srgb, var(--semantic-red) 38%, transparent);
}

.info-chip {
    background-color: color-mix(in srgb, var(--window-fg-color) 5%, transparent);
    color: color-mix(in srgb, var(--window-fg-color) 75%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 8%, transparent);
    border-radius: 10px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
}

.info-chip-btn {
    background-color: color-mix(in srgb, var(--window-fg-color) 5%, transparent);
    color: color-mix(in srgb, var(--window-fg-color) 78%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 9%, transparent);
    border-radius: 10px;
    padding: 3px 10px;
    min-height: 26px;
    font-size: 12px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    transition: all 0.2s ease;
}

.info-chip-btn:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 14%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 32%, transparent);
    color: var(--accent-color);
}

.info-chip-btn.revealed {
    background-color: color-mix(in srgb, var(--accent-bg-color) 10%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 28%, transparent);
    color: var(--window-fg-color);
}

.info-chip-copy {
    min-width: 26px;
    min-height: 26px;
    padding: 2px 6px;
    border-radius: 8px;
}

.net-action-btn {
    padding: 4px 14px;
    font-size: 12px;
    font-weight: 700;
    background-color: color-mix(in srgb, var(--window-fg-color) 7%, transparent);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 10%, transparent);
    transition: all 0.2s ease;
}

.net-action-btn:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 16%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 35%, transparent);
    color: var(--accent-color);
}

/* ─── Displays Arrangement Tiles & Notice Banner ──────────── */
.display-tile {
    border-radius: 14px;
    padding: 8px 10px;
    background-color: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
    border: 2px solid color-mix(in srgb, var(--window-fg-color) 14%, transparent);
    transition: all 0.2s cubic-bezier(0.16, 1, 0.3, 1);
}

.display-tile:hover {
    background-color: color-mix(in srgb, var(--window-fg-color) 10%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 45%, transparent);
}

.display-tile.selected {
    background-color: color-mix(in srgb, var(--accent-bg-color) 16%, transparent);
    border-color: var(--accent-bg-color);
    box-shadow: 0 0 18px color-mix(in srgb, var(--accent-bg-color) 28%, transparent);
}

.display-tile.disabled-display {
    opacity: 0.5;
    border-style: dashed;
}

.display-tile-title {
    font-size: 12px;
    font-weight: 800;
    color: var(--window-fg-color);
}

.display-tile.selected .display-tile-title {
    color: var(--accent-color);
}

.display-tile-sub {
    font-size: 10px;
    font-weight: 600;
    color: color-mix(in srgb, var(--window-fg-color) 55%, transparent);
    font-variant-numeric: tabular-nums;
}

.display-notice-banner {
    background-color: color-mix(in srgb, var(--semantic-yellow) 12%, transparent);
    border: 1px solid color-mix(in srgb, var(--semantic-yellow) 32%, transparent);
    color: var(--semantic-yellow);
    border-radius: 14px;
    padding: 12px 16px;
    margin-bottom: 12px;
    font-size: 13px;
}

.de-info-banner {
    background-color: color-mix(in srgb, var(--accent-bg-color) 10%, transparent);
    border: 1px solid color-mix(in srgb, var(--accent-bg-color) 28%, transparent);
    color: color-mix(in srgb, var(--window-fg-color) 88%, transparent);
    border-radius: 14px;
    padding: 10px 16px;
    margin-bottom: 12px;
    font-size: 13px;
}

.de-info-banner image {
    color: var(--accent-color);
}

/* ─── Category Section Headers ────────────────────────────── */
.section-title-box {
    margin-top: 24px;
    margin-bottom: 12px;
    padding: 0 4px;
}

.section-title-box:first-child {
    margin-top: 0;
}

.section-title-label {
    font-size: 15px;
    font-weight: bold;
    color: var(--window-fg-color);
}

.category-icon {
    color: var(--accent-color);
    margin-right: 8px;
    -gtk-icon-size: 18px;
}

/* ─── Glassmorphic Monitor & Audio Cards ──────────────────── */
.monitor-card {
    background-color: color-mix(in srgb, var(--window-fg-color) 3%, transparent);
    background-image: linear-gradient(
        145deg,
        color-mix(in srgb, var(--window-fg-color) 2%, transparent),
        transparent
    );
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 8%, transparent);
    border-radius: 20px;
    padding: 16px;
    transition: all 0.25s cubic-bezier(0.16, 1, 0.3, 1);
    box-shadow: 0 2px 4px rgba(0, 0, 0, 0.03);
}

.monitor-card:hover {
    background-color: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 35%, transparent);
    transform: translateY(-4px);
    box-shadow: 0 8px 16px rgba(0, 0, 0, 0.08);
}

.audio-volume-card {
    background-color: color-mix(in srgb, var(--window-fg-color) 3%, transparent);
    background-image: linear-gradient(
        145deg,
        color-mix(in srgb, var(--window-fg-color) 2%, transparent),
        transparent
    );
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 8%, transparent);
    border-radius: 20px;
    padding: 18px 20px;
    margin-bottom: 12px;
    transition: border-color 0.2s ease, background-color 0.2s ease;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.04);
}

.audio-volume-card:hover {
    background-color: color-mix(in srgb, var(--window-fg-color) 4.5%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 28%, transparent);
}

.audio-device-title {
    font-size: 14px;
    font-weight: 800;
    color: var(--window-fg-color);
}

.audio-device-subtitle {
    font-size: 12px;
    color: color-mix(in srgb, var(--window-fg-color) 55%, transparent);
}

.audio-vol-badge {
    background-color: color-mix(in srgb, var(--accent-bg-color) 12%, transparent);
    color: var(--accent-color);
    border: 1px solid color-mix(in srgb, var(--accent-bg-color) 30%, transparent);
    border-radius: 14px;
    padding: 4px 12px;
    font-size: 12px;
    font-weight: 900;
    font-variant-numeric: tabular-nums;
    min-width: 56px;
}

.audio-vol-badge.muted {
    background-color: color-mix(in srgb, var(--semantic-red) 15%, transparent);
    color: var(--semantic-red);
    border-color: color-mix(in srgb, var(--semantic-red) 35%, transparent);
}

.audio-vol-badge.overamp {
    background-color: color-mix(in srgb, var(--semantic-yellow) 16%, transparent);
    color: var(--semantic-yellow);
    border-color: color-mix(in srgb, var(--semantic-yellow) 40%, transparent);
}

.audio-mute-btn {
    min-width: 38px;
    min-height: 38px;
    border-radius: 50%;
    padding: 0;
    background-color: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
    color: var(--window-fg-color);
    border: 1px solid color-mix(in srgb, var(--window-fg-color) 8%, transparent);
    transition: all 0.2s ease;
}

.audio-mute-btn:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 15%, transparent);
    border-color: color-mix(in srgb, var(--accent-bg-color) 35%, transparent);
    color: var(--accent-color);
}

.audio-mute-btn.muted {
    background-color: color-mix(in srgb, var(--semantic-red) 18%, transparent);
    border-color: color-mix(in srgb, var(--semantic-red) 40%, transparent);
    color: var(--semantic-red);
}

.audio-stream-row {
    padding: 10px 14px;
    border-radius: 14px;
    transition: background-color 0.2s ease;
}

.audio-stream-row:hover {
    background-color: color-mix(in srgb, var(--window-fg-color) 3%, transparent);
}

.audio-app-icon-box {
    min-width: 36px;
    min-height: 36px;
    border-radius: 10px;
    background-color: color-mix(in srgb, var(--accent-bg-color) 10%, transparent);
    color: var(--accent-color);
}

.audio-route-dropdown {
    min-width: 150px;
}

.monitor-name-label {
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 0.5px;
    text-transform: uppercase;
    color: color-mix(in srgb, var(--window-fg-color) 62%, transparent);
}

.monitor-tag-badge {
    font-size: 9.5px;
    font-weight: bold;
    border-radius: 8px;
    padding: 2px 6px;
}

.monitor-tag-badge.system,
.monitor-tag-badge.perf,
.monitor-tag-badge.cpu {
    color: var(--cpu-badge-fg);
    background-color: var(--cpu-badge-bg);
    border: 1px solid color-mix(in srgb, var(--cpu-badge-fg) 40%, transparent);
}

.monitor-tag-badge.gpu {
    color: var(--gpu-badge-fg);
    background-color: var(--gpu-badge-bg);
    border: 1px solid color-mix(in srgb, var(--gpu-badge-fg) 40%, transparent);
}

.monitor-tag-badge.thermal {
    color: var(--thermal-badge-fg);
    background-color: var(--thermal-badge-bg);
    border: 1px solid color-mix(in srgb, var(--thermal-badge-fg) 40%, transparent);
}

.monitor-tag-badge.voltage {
    color: var(--voltage-badge-fg);
    background-color: var(--voltage-badge-bg);
    border: 1px solid color-mix(in srgb, var(--voltage-badge-fg) 40%, transparent);
}

.monitor-tag-badge.live,
.monitor-tag-badge.energy {
    color: var(--live-badge-fg);
    background-color: var(--live-badge-bg);
    border: 1px solid color-mix(in srgb, var(--live-badge-fg) 40%, transparent);
}

.monitor-tag-badge.memory {
    color: var(--memory-badge-fg);
    background-color: var(--memory-badge-bg);
    border: 1px solid color-mix(in srgb, var(--memory-badge-fg) 40%, transparent);
}

.monitor-value-label {
    font-size: 24px;
    font-weight: 900;
    color: var(--accent-color);
    font-variant-numeric: tabular-nums;
}

.monitor-unit-label {
    font-size: 12px;
    font-weight: bold;
    color: color-mix(in srgb, var(--window-fg-color) 58%, transparent);
    margin-bottom: 3px;
}

.monitor-icon {
    color: color-mix(in srgb, var(--window-fg-color) 58%, transparent);
    margin-right: 6px;
    -gtk-icon-size: 16px;
}

/* ─── Usage Level Bars ────────────────────────────────────── */
progressbar.usage-bar {
    min-height: 8px;
    margin-top: 8px;
    margin-bottom: 4px;
}

progressbar.usage-bar trough {
    border-radius: 4px;
    background-color: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
    min-height: 8px;
    border: none;
}

progressbar.usage-bar progress {
    border-radius: 4px;
    min-height: 8px;
    border: none;
    transition: background-color 0.4s ease;
}

progressbar.usage-bar.low progress {
    background-color: var(--semantic-green);
    box-shadow: 0 0 12px color-mix(in srgb, var(--semantic-green) 30%, transparent);
}

progressbar.usage-bar.medium progress {
    background-color: var(--semantic-yellow);
    box-shadow: 0 0 12px color-mix(in srgb, var(--semantic-yellow) 30%, transparent);
}

progressbar.usage-bar.high progress {
    background-color: var(--semantic-red);
    box-shadow: 0 0 12px color-mix(in srgb, var(--semantic-red) 30%, transparent);
}

progressbar.mic-level-bar {
    min-height: 6px;
    margin-top: 2px;
    margin-bottom: 0;
}

progressbar.mic-level-bar trough,
progressbar.mic-level-bar progress {
    min-height: 6px;
    border-radius: 3px;
}

progressbar.mic-level-bar progress {
    transition: background-color 0.12s ease;
}

/* ─── Navigation & Sidebar (Ptyxis Style) ────────────────── */
.sidebar-pane {
    background-color: var(--arch-sidebar-bg);
    border-right: 1px solid color-mix(in srgb, var(--window-fg-color) 5%, transparent);
}

.sidebar-search-wrap {
    padding: 4px 10px 8px 10px;
}

.sidebar-search-wrap entry {
    min-height: 32px;
    border-radius: 10px;
    font-size: 13px;
}

.sidebar-nav-list {
    padding: 2px 8px 8px 8px;
}

.sidebar-section-sep {
    background-color: color-mix(in srgb, var(--window-fg-color) 7%, transparent);
    margin: 6px 6px;
}

.sidebar-nav-btn,
.sidebar-cat-btn {
    border-radius: 10px;
    padding: 8px 10px;
    font-size: 13.5px;
    font-weight: 700;
    transition: all 0.2s ease;
}

.sidebar-nav-btn:hover,
.sidebar-cat-btn:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 9%, transparent);
    color: var(--accent-color);
}

.sidebar-nav-btn:hover .sidebar-row-icon,
.sidebar-cat-btn:hover .sidebar-cat-icon {
    color: var(--accent-color);
    opacity: 1.0;
}

.sidebar-nav-btn.active {
    background-color: color-mix(in srgb, var(--accent-bg-color) 14%, transparent);
    color: var(--accent-color);
}

.sidebar-nav-btn.active .sidebar-row-icon {
    color: var(--accent-color);
    opacity: 1.0;
}

.sidebar-row-icon {
    -gtk-icon-size: 18px;
    opacity: 0.78;
}

.sidebar-cat-btn {
    margin-top: 2px;
    color: color-mix(in srgb, var(--window-fg-color) 88%, transparent);
}

.sidebar-cat-btn.has-active {
    color: var(--accent-color);
}

.sidebar-cat-icon {
    -gtk-icon-size: 18px;
    color: var(--accent-color);
    opacity: 0.85;
}

.sidebar-cat-label {
    font-size: 13.5px;
    font-weight: 800;
}

.sidebar-cat-dot {
    min-width: 6px;
    min-height: 6px;
    border-radius: 50%;
    background-color: var(--accent-bg-color);
}

.sidebar-chevron {
    -gtk-icon-size: 14px;
    opacity: 0.55;
}

.sidebar-children-box {
    margin-left: 14px;
    padding-left: 8px;
    margin-top: 2px;
    margin-bottom: 4px;
    border-left: 1px solid color-mix(in srgb, var(--window-fg-color) 9%, transparent);
}

.sidebar-child-btn {
    padding: 6px 10px;
    font-size: 13px;
    font-weight: 600;
}

.sidebar-footer-sep {
    background-color: color-mix(in srgb, var(--window-fg-color) 7%, transparent);
    margin: 4px 12px;
}

.sidebar-pinned-btn {
    border-radius: 10px;
    margin: 4px 8px 10px 8px;
    padding: 8px 10px;
    font-size: 13.5px;
    font-weight: 700;
    transition: all 0.2s ease;
}

.sidebar-pinned-btn:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 9%, transparent);
    color: var(--accent-color);
}

.sidebar-pinned-btn:hover .sidebar-row-icon {
    color: var(--accent-color);
    opacity: 1.0;
}

.sidebar-pinned-btn.active {
    background-color: color-mix(in srgb, var(--accent-bg-color) 14%, transparent);
    color: var(--accent-color);
}

.sidebar-pinned-btn.active .sidebar-row-icon {
    color: var(--accent-color);
    opacity: 1.0;
}

.sidebar-pinned-btn.search-match {
    background-color: color-mix(in srgb, var(--accent-bg-color) 16%, transparent);
    border: 1px solid color-mix(in srgb, var(--accent-bg-color) 42%, transparent);
    color: var(--accent-color);
}

.sidebar-pinned-btn.search-match .sidebar-row-icon {
    color: var(--accent-color);
    opacity: 1.0;
}

.sidebar-count-pill {
    border-radius: 10px;
    padding: 1px 7px;
    font-size: 11px;
    font-weight: 800;
    font-variant-numeric: tabular-nums;
}

.sidebar-count-pill.warn {
    background-color: color-mix(in srgb, var(--semantic-yellow) 18%, transparent);
    color: var(--semantic-yellow);
    border: 1px solid color-mix(in srgb, var(--semantic-yellow) 36%, transparent);
}

.sidebar-count-pill.failed {
    background-color: color-mix(in srgb, var(--semantic-red) 18%, transparent);
    color: var(--semantic-red);
    border: 1px solid color-mix(in srgb, var(--semantic-red) 38%, transparent);
}

/* ─── Bottom Action Buttons (Floating Pill Feel) ─────────── */
.preset-row {
    padding: 16px 24px;
    background-color: transparent;
    border: none;
}

.preset-btn {
    border-radius: 28px;
    padding: 10px 28px;
    font-weight: 900;
    font-size: 15px;
    transition: all 0.25s cubic-bezier(0.16, 1, 0.3, 1);
    min-height: 48px;
    border: 1px solid transparent;
}

.preset-btn:hover {
    transform: translateY(-4px);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.2);
}

.btn-power-saving {
    background-color: color-mix(in srgb, var(--semantic-green) 18%, transparent);
    color: var(--semantic-green);
    border-color: color-mix(in srgb, var(--semantic-green) 40%, transparent);
}

.preset-btn.btn-power-saving:hover {
    background-color: color-mix(in srgb, var(--semantic-green) 30%, transparent);
    border-color: var(--semantic-green);
}

.btn-balance {
    background-color: color-mix(in srgb, var(--semantic-yellow) 18%, transparent);
    color: var(--semantic-yellow);
    border-color: color-mix(in srgb, var(--semantic-yellow) 40%, transparent);
}

.preset-btn.btn-balance:hover {
    background-color: color-mix(in srgb, var(--semantic-yellow) 30%, transparent);
    border-color: var(--semantic-yellow);
}

.btn-max-performance {
    background-color: color-mix(in srgb, var(--semantic-red) 18%, transparent);
    color: var(--semantic-red);
    border-color: color-mix(in srgb, var(--semantic-red) 40%, transparent);
}

.preset-btn.btn-max-performance:hover {
    background-color: color-mix(in srgb, var(--semantic-red) 30%, transparent);
    border-color: var(--semantic-red);
}

.apply-btn {
    background-color: var(--accent-bg-color);
    color: var(--accent-fg-color);
    border-radius: 28px;
    padding: 10px 32px;
    font-weight: 900;
    font-size: 15px;
    min-height: 48px;
    transition: all 0.3s cubic-bezier(0.16, 1, 0.3, 1);
    box-shadow: 0 6px 16px color-mix(in srgb, var(--accent-bg-color) 35%, transparent);
}

.apply-btn:hover {
    background-color: color-mix(in srgb, var(--accent-bg-color) 85%, white);
    transform: translateY(-4px);
    box-shadow: 0 12px 28px color-mix(in srgb, var(--accent-bg-color) 50%, transparent);
}

/* ─── Companion Hardware Recommendations ─────────────────── */
.companion-installed-row {
    padding: 2px 6px;
}

.companion-installed-icon {
    color: var(--semantic-green);
    -gtk-icon-size: 13px;
    opacity: 0.85;
}

.companion-installed-lbl {
    font-size: 12px;
    font-weight: 400;
    color: var(--window-fg-color);
    opacity: 0.62;
}
"""
