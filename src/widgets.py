"""Reusable UI components for arch-gtk."""
import threading

from gi.repository import Adw, GLib, Gtk, Pango

import pkg_install
import power
from constants import detect_full_de_settings


def _bar_class(fraction: float) -> str:
    if fraction < 0.5:
        return "low"
    if fraction < 0.8:
        return "medium"
    return "high"


def _build_section_header(title: str, icon_name: str) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    box.add_css_class("section-title-box")

    icon = Gtk.Image.new_from_icon_name(icon_name)
    icon.add_css_class("category-icon")
    box.append(icon)

    label = Gtk.Label(label=title)
    label.add_css_class("section-title-label")
    box.append(label)

    return box


def _build_monitor_card(
    label: str,
    unit: str,
    icon_name: str,
    initial_value: str = "—",
    tag_text: str | None = None,
    tag_class: str | None = None,
) -> Gtk.Box:
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    card.add_css_class("monitor-card")
    card.set_hexpand(True)

    top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    top_row.set_hexpand(True)

    icon = Gtk.Image.new_from_icon_name(icon_name)
    icon.add_css_class("monitor-icon")
    top_row.append(icon)

    name_lbl = Gtk.Label(label=label)
    name_lbl.add_css_class("monitor-name-label")
    name_lbl.set_halign(Gtk.Align.START)
    name_lbl.set_hexpand(True)
    top_row.append(name_lbl)

    if tag_text and tag_class:
        tag_lbl = Gtk.Label(label=tag_text)
        tag_lbl.add_css_class("monitor-tag-badge")
        tag_lbl.add_css_class(tag_class)
        tag_lbl.set_halign(Gtk.Align.END)
        top_row.append(tag_lbl)

    card.append(top_row)

    val_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    val_row.set_halign(Gtk.Align.START)
    val_row.set_margin_top(8)

    val_lbl = Gtk.Label(label=initial_value)
    val_lbl.add_css_class("monitor-value-label")
    val_lbl.set_ellipsize(Pango.EllipsizeMode.END)
    val_lbl.set_halign(Gtk.Align.START)
    val_row.append(val_lbl)

    unit_lbl = None
    if unit:
        unit_lbl = Gtk.Label(label=unit)
        unit_lbl.add_css_class("monitor-unit-label")
        unit_lbl.set_valign(Gtk.Align.END)
        unit_lbl.set_margin_bottom(6)
        val_row.append(unit_lbl)
    card.append(val_row)

    card._val_lbl = val_lbl
    card._unit_lbl = unit_lbl
    return card


def _build_monitor_card_with_bar(
    label: str,
    unit: str,
    icon_name: str,
    max_limit: float = 100.0,
    tag_text: str | None = None,
    tag_class: str | None = None,
) -> Gtk.Box:
    card = _build_monitor_card(label, unit, icon_name, "—", tag_text, tag_class)

    bar = Gtk.ProgressBar()
    bar.add_css_class("usage-bar")
    bar.set_fraction(0.0)
    card.append(bar)

    card._bar = bar
    card._max_limit = max_limit

    def update_val(new_val: float | None):
        if new_val is not None:
            card._val_lbl.set_text(f"{new_val:.1f}")
            limit = card._max_limit
            frac = min(1.0, max(0.0, new_val / limit)) if limit and limit > 0 else 0.0
            card._bar.set_fraction(frac)
            for cls in ("low", "medium", "high"):
                card._bar.remove_css_class(cls)
            card._bar.add_css_class(_bar_class(frac))
        else:
            card._val_lbl.set_text("—")
            card._bar.set_fraction(0.0)

    card.update_val = update_val
    return card


def _build_fetch_row(key_text: str, val_text: str) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
    box.set_margin_bottom(6)
    box.set_hexpand(True)

    key_lbl = Gtk.Label(label=f"{key_text}:")
    key_lbl.add_css_class("fetch-key")
    key_lbl.set_halign(Gtk.Align.START)
    key_lbl.set_xalign(0.0)

    val_lbl = Gtk.Label(label=val_text)
    val_lbl.add_css_class("fetch-val")
    val_lbl.set_halign(Gtk.Align.START)
    val_lbl.set_xalign(0.0)
    val_lbl.set_hexpand(True)
    val_lbl.set_selectable(True)
    val_lbl.set_wrap(True)
    val_lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    val_lbl.set_max_width_chars(60)

    box.append(key_lbl)
    box.append(val_lbl)
    box._val_lbl = val_lbl
    return box


def _build_color_palette_row() -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
    box.set_halign(Gtk.Align.START)

    colors = ["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"]
    for c in colors:
        pill = Gtk.Box()
        pill.add_css_class("color-pill")
        pill.add_css_class(f"color-{c}")
        pill.set_tooltip_text(f"Color: {c.capitalize()}")
        box.append(pill)

    return box


def prevent_scroll_hijack(scale: Gtk.Scale) -> None:
    """Disable Gtk.Scale wheel scrolling so page scrolling passes cleanly to Gtk.ScrolledWindow."""
    disabled = False
    controllers = scale.observe_controllers()
    if controllers is not None:
        for i in range(controllers.get_n_items()):
            ctrl = controllers.get_item(i)
            if isinstance(ctrl, Gtk.EventControllerScroll):
                ctrl.set_propagation_phase(Gtk.PropagationPhase.NONE)
                disabled = True
        del controllers
    if not disabled:
        ctrl = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        ctrl.connect("scroll", lambda *_args: True)
        scale.add_controller(ctrl)


def append_de_notice_if_needed(container: Gtk.Box, area: str = "These settings") -> None:
    """Append a subtle info banner on full DEs noting that their own settings app may manage this tab."""
    de_settings = detect_full_de_settings()
    if not de_settings:
        return
    banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    banner.add_css_class("de-info-banner")
    ic = Gtk.Image.new_from_icon_name("dialog-information-symbolic")
    ic.set_valign(Gtk.Align.CENTER)
    banner.append(ic)
    lbl = Gtk.Label(
        label=f"{area} may also be managed by {de_settings}. You can still use the controls below, though arch-gtk is built for Wayland window managers."
    )
    lbl.set_wrap(True)
    lbl.set_xalign(0.0)
    lbl.set_hexpand(True)
    banner.append(lbl)
    container.append(banner)


def create_companion_section() -> Gtk.Box:
    """Create a hidden-by-default container for detected hardware software recommendations."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.set_margin_top(16)
    box.set_visible(False)
    return box


def populate_companion_section(container: Gtk.Box, app, recs: list[dict]) -> None:
    """Render per-device companion software recommendations and subtle installed ticks."""
    while child := container.get_first_child():
        container.remove(child)

    if not recs:
        container.set_visible(False)
        return

    uninstalled = [r for r in recs if not r.get("installed")]
    installed = [r for r in recs if r.get("installed")]

    if uninstalled:
        container.append(_build_section_header("Recommended for Your Hardware", "system-software-install-symbolic"))
        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        listbox.add_css_class("boxed-list")

        for rec in uninstalled:
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(rec["device_name"])
            row.set_subtitle(f"Recommended: {rec['tool_name']} ({rec['reason']})")
            row.set_icon_name(rec.get("icon", "system-software-install-symbolic"))
            row.set_title_lines(1)
            row.set_subtitle_lines(2)

            btn = pkg_install.make_install_button(
                app,
                f"Install {rec['tool_name']}",
                rec["packages"],
                enable_service=rec.get("enable_service"),
                aur=bool(rec.get("aur", False)),
                suggested=False,
            )
            row.add_suffix(btn)
            listbox.append(row)

        container.append(listbox)

    for rec in installed:
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        line.add_css_class("companion-installed-row")
        line.set_halign(Gtk.Align.START)

        tick = Gtk.Image.new_from_icon_name("object-select-symbolic")
        tick.add_css_class("companion-installed-icon")
        tick.set_valign(Gtk.Align.CENTER)
        line.append(tick)

        lbl = Gtk.Label(label=f"{rec['tool_name']} is installed for {rec['device_name']}")
        lbl.add_css_class("companion-installed-lbl")
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        lbl.set_xalign(0.0)
        line.append(lbl)

        container.append(line)

    container.set_visible(True)


def _build_reboot_banner(app) -> Gtk.Box:
    """Build a reusable kernel-upgrade reboot notice banner with confirmation dialog."""
    banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    banner.add_css_class("display-notice-banner")
    banner.set_margin_bottom(12)
    banner.set_visible(False)

    icon = Gtk.Image.new_from_icon_name("system-reboot-symbolic")
    icon.set_pixel_size(24)
    icon.set_valign(Gtk.Align.CENTER)
    banner.append(icon)

    text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    text_box.set_hexpand(True)
    text_box.set_valign(Gtk.Align.CENTER)

    title_lbl = Gtk.Label(label="Reboot Required")
    title_lbl.add_css_class("heading")
    title_lbl.set_halign(Gtk.Align.START)
    text_box.append(title_lbl)

    desc_lbl = Gtk.Label(label="A kernel upgrade has been installed. Restart to load the new kernel modules.")
    desc_lbl.add_css_class("dim-label")
    desc_lbl.set_halign(Gtk.Align.START)
    desc_lbl.set_xalign(0.0)
    desc_lbl.set_wrap(True)
    text_box.append(desc_lbl)

    banner.append(text_box)

    btn = Gtk.Button(label="Restart Now")
    btn.add_css_class("suggested-action")
    btn.add_css_class("pill")
    btn.set_valign(Gtk.Align.CENTER)

    def _on_restart_clicked(_btn):
        dlg = Adw.AlertDialog(
            heading="Restart Computer?",
            body="Unsaved work in open applications may be lost. Do you want to restart now?",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("reboot", "Restart")
        dlg.set_response_appearance("reboot", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def _on_resp(_d, resp):
            if resp == "reboot":
                def worker():
                    ok, err = power.run_power_action("reboot")
                    if not ok and hasattr(app, "_show_toast"):
                        GLib.idle_add(app._show_toast, f"Failed to reboot: {err}")

                threading.Thread(target=worker, daemon=True).start()

        dlg.connect("response", _on_resp)
        dlg.present(getattr(app, "win", None))

    btn.connect("clicked", _on_restart_clicked)
    banner.append(btn)

    def _update(needed: bool, running: str = "", installed: str = "") -> None:
        if not needed:
            banner.set_visible(False)
            return
        if running and installed and installed != running:
            desc_lbl.set_text(
                f"Running kernel {running}, but {installed} is installed. Restart to load new kernel modules."
            )
        elif running:
            desc_lbl.set_text(
                f"Running kernel {running} was upgraded. Restart to load the new kernel modules."
            )
        else:
            desc_lbl.set_text(
                "A kernel upgrade has been installed. Restart to load the new kernel modules."
            )
        banner.set_visible(True)

    banner.update_reboot_state = _update
    return banner
