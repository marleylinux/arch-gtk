"""Storage & Drives settings page (mounted drives, USB mount/eject, Trash, SSD TRIM)."""
import threading

from gi.repository import Adw, Gio, GLib, Gtk, Pango

import pkg_install
import storage
from widgets import _bar_class, _build_section_header


class StoragePageController:
    """Manages drive usage cards, removable USB mount/eject, Trash cleanup, and SSD TRIM."""

    def __init__(self, app):
        self.app = app
        self._state: dict = {}
        self._refreshing = False
        self._busy_devs: set[str] = set()
        self._trimming = False

        self.root = self._build_ui()

    def _build_ui(self) -> Gtk.ScrolledWindow:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_name("storage")
        scrolled.get_title = lambda: "Storage"

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        scrolled.set_child(self.stack)

        # Page 1: Unavailable
        self.status_page = Adw.StatusPage()
        self.status_page.set_icon_name("drive-harddisk-symbolic")
        self.status_page.set_title("Storage Info Unavailable")
        self.status_page.set_description("Could not query drives via lsblk.")
        self.stack.add_named(self.status_page, "unavailable")

        # Page 2: Ready
        clamp = Adw.Clamp()
        clamp.set_maximum_size(1000)
        clamp.set_margin_top(24)
        clamp.set_margin_bottom(32)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        clamp.set_child(main_box)
        self.stack.add_named(clamp, "ready")
        self.stack.set_visible_child_name("ready")

        # Hero Banner
        hero_center = Gtk.CenterBox()
        hero_center.add_css_class("hero-box")

        hero_start = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        hero_start.set_valign(Gtk.Align.CENTER)
        self.status_pill = Gtk.Label(label="● Storage")
        self.status_pill.add_css_class("live-status-pill")
        hero_start.append(self.status_pill)
        hero_center.set_start_widget(hero_start)

        hero_mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero_mid.set_halign(Gtk.Align.CENTER)
        hero_mid.set_valign(Gtk.Align.CENTER)

        hero_icon = Gtk.Image.new_from_icon_name("drive-harddisk-symbolic")
        hero_icon.set_pixel_size(48)
        hero_icon.add_css_class("hero-icon")
        hero_mid.append(hero_icon)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)

        hero_title = Gtk.Label(label="Storage & Drives")
        hero_title.add_css_class("hero-title")
        hero_title.set_halign(Gtk.Align.START)
        text_box.append(hero_title)

        sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        sub_lbl = Gtk.Label(label="Capacity")
        sub_lbl.add_css_class("hero-subtitle")
        sub_box.append(sub_lbl)

        self.hero_badge = Gtk.Label(label="Scanning…")
        self.hero_badge.add_css_class("hero-cpu-badge")
        self.hero_badge.set_ellipsize(Pango.EllipsizeMode.END)
        self.hero_badge.set_max_width_chars(36)
        sub_box.append(self.hero_badge)
        text_box.append(sub_box)

        hero_mid.append(text_box)
        hero_center.set_center_widget(hero_mid)
        main_box.append(hero_center)

        # Optional udisks2 missing banner (hidden when udisksctl is installed)
        self.udisks_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.udisks_banner.add_css_class("display-notice-banner")
        self.udisks_banner.set_visible(False)
        self.udisks_banner.append(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        ud_lbl = Gtk.Label(label="Install udisks2 to enable one-click safe mount and eject for USB drives.")
        ud_lbl.set_wrap(True)
        ud_lbl.set_halign(Gtk.Align.START)
        ud_lbl.set_hexpand(True)
        self.udisks_banner.append(ud_lbl)
        self.udisks_banner.append(
            pkg_install.make_install_button(self.app, "Install udisks2", ["udisks2"], suggested=False)
        )
        main_box.append(self.udisks_banner)

        # ── Mounted Drives Section ─────────────────────────────────────────────
        main_box.append(_build_section_header("Mounted Drives", "drive-harddisk-solidstate-symbolic"))
        self.mounted_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        main_box.append(self.mounted_box)

        # ── Removable / Unmounted Drives Section ───────────────────────────────
        self.removable_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.removable_section.set_visible(False)
        self.removable_section.append(_build_section_header("Removable Drives", "drive-removable-media-symbolic"))

        self.removable_list = Gtk.ListBox()
        self.removable_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.removable_list.add_css_class("boxed-list")
        self.removable_section.append(self.removable_list)
        main_box.append(self.removable_section)

        # ── Cleanup & SSD Maintenance ──────────────────────────────────────────
        main_box.append(_build_section_header("Cleanup & Maintenance", "edit-clear-all-symbolic"))

        grp_maint = Adw.PreferencesGroup()

        self.row_trash = Adw.ActionRow()
        self.row_trash.set_use_markup(False)
        self.row_trash.set_title("Trash")
        self.row_trash.set_subtitle("Scanning…")
        self.row_trash.set_icon_name("user-trash-symbolic")
        self.btn_empty_trash = Gtk.Button(label="Empty Trash")
        self.btn_empty_trash.add_css_class("destructive-action")
        self.btn_empty_trash.add_css_class("pill")
        self.btn_empty_trash.set_valign(Gtk.Align.CENTER)
        self.btn_empty_trash.connect("clicked", self._on_empty_trash_clicked)
        self.row_trash.add_suffix(self.btn_empty_trash)
        grp_maint.add(self.row_trash)

        self.row_trim = Adw.ActionRow()
        self.row_trim.set_use_markup(False)
        self.row_trim.set_title("SSD TRIM (fstrim)")
        self.row_trim.set_subtitle("Discard unused blocks on mounted SSDs to keep write speeds fast")
        self.row_trim.set_icon_name("drive-harddisk-solidstate-symbolic")

        trim_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        trim_box.set_valign(Gtk.Align.CENTER)
        self.trim_spinner = Gtk.Spinner()
        self.trim_spinner.set_visible(False)
        trim_box.append(self.trim_spinner)

        self.btn_trim = Gtk.Button(label="Run TRIM")
        self.btn_trim.add_css_class("net-action-btn")
        self.btn_trim.add_css_class("pill")
        self.btn_trim.connect("clicked", self._on_trim_clicked)
        trim_box.append(self.btn_trim)
        self.row_trim.add_suffix(trim_box)
        grp_maint.add(self.row_trim)

        main_box.append(grp_maint)

        return scrolled

    # ── Async Data Load ────────────────────────────────────────────────────────

    def refresh_async(self) -> None:
        if self._refreshing:
            self._pending_refresh = True
            return
        self._refreshing = True
        self._pending_refresh = False

        def worker():
            state = storage.get_storage_state()
            GLib.idle_add(self._apply_state, state, True)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_state(self, state: dict, from_refresh: bool = False) -> bool:
        if from_refresh:
            self._refreshing = False
        self._state = state

        if not state.get("available"):
            self.status_page.set_description(state.get("error") or "Could not query drives.")
            self.stack.set_visible_child_name("unavailable")
            if from_refresh and getattr(self, "_pending_refresh", False):
                self.refresh_async()
            return False

        self.stack.set_visible_child_name("ready")
        self.udisks_banner.set_visible(not bool(state.get("has_udisksctl")))
        mounted = state.get("mounted") or []
        removable_unmounted = state.get("removable_unmounted") or []

        # Hero summary (deduplicate by block device so Btrfs subvolumes aren't counted multiple times)
        seen_devs: set[str] = set()
        total_used = 0
        total_size = 0
        for v in mounted:
            if v["mountpoint"].startswith("/boot"):
                continue
            dev_key = v.get("device") or v["mountpoint"]
            if dev_key in seen_devs:
                continue
            seen_devs.add(dev_key)
            total_used += v["used_bytes"]
            total_size += v["total_bytes"]
        self.status_pill.set_label(f"● {len(mounted)} Mounted")
        if total_size > 0:
            self.hero_badge.set_label(f"{storage.format_bytes(total_used)} / {storage.format_bytes(total_size)}")
        else:
            self.hero_badge.set_label(f"{len(mounted)} volume(s)")

        # Mounted drive cards
        while child := self.mounted_box.get_first_child():
            self.mounted_box.remove(child)
        for vol in mounted:
            self.mounted_box.append(self._make_volume_card(vol))

        # Unmounted removable drives
        while child := self.removable_list.get_first_child():
            self.removable_list.remove(child)
        self.removable_section.set_visible(bool(removable_unmounted))
        for drv in removable_unmounted:
            self.removable_list.append(self._make_unmounted_row(drv))

        # Trash row
        t_bytes = state.get("trash_bytes", 0)
        t_items = state.get("trash_items", 0)
        if t_items > 0:
            self.row_trash.set_icon_name("user-trash-full-symbolic")
            self.row_trash.set_subtitle(f"{storage.format_bytes(t_bytes)} across {t_items} item(s)")
            self.btn_empty_trash.set_sensitive(not getattr(self, "_emptying_trash", False))
        else:
            self.row_trash.set_icon_name("user-trash-symbolic")
            self.row_trash.set_subtitle("Trash is empty")
            self.btn_empty_trash.set_sensitive(False)

        self.btn_trim.set_sensitive(bool(state.get("has_fstrim")) and not self._trimming)
        if from_refresh and getattr(self, "_pending_refresh", False):
            self.refresh_async()
        return False

    def _make_volume_card(self, vol: dict) -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("audio-volume-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        top.set_valign(Gtk.Align.CENTER)

        if vol["removable"]:
            icon_name = "drive-removable-media-symbolic"
        elif vol["tran"] == "nvme":
            icon_name = "drive-harddisk-solidstate-symbolic"
        else:
            icon_name = "drive-harddisk-symbolic"

        icon_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        icon_box.add_css_class("audio-app-icon-box")
        icon_box.set_valign(Gtk.Align.CENTER)
        ic = Gtk.Image.new_from_icon_name(icon_name)
        ic.set_pixel_size(20)
        ic.set_hexpand(True)
        ic.set_halign(Gtk.Align.CENTER)
        icon_box.append(ic)
        top.append(icon_box)

        info_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        info_col.set_hexpand(True)
        info_col.set_valign(Gtk.Align.CENTER)

        mp = vol["mountpoint"]
        title_str = vol["label"] or ("System Root (/)" if mp == "/" else ("Home (/home)" if mp == "/home" else mp))
        lbl = Gtk.Label(label=title_str)
        lbl.add_css_class("audio-device-title")
        lbl.set_halign(Gtk.Align.START)
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        info_col.append(lbl)

        sub_parts = [vol["model"], vol["device"]]
        if title_str != mp:
            sub_parts.append(mp)
        sub = Gtk.Label(label=" • ".join(p for p in sub_parts if p))
        sub.add_css_class("audio-device-subtitle")
        sub.set_halign(Gtk.Align.START)
        sub.set_ellipsize(Pango.EllipsizeMode.END)
        info_col.append(sub)
        top.append(info_col)

        # Badges (filesystem + optional drive temp)
        fs_pill = Gtk.Label(label=vol["fstype"].upper())
        fs_pill.add_css_class("info-chip")
        fs_pill.set_valign(Gtk.Align.CENTER)
        top.append(fs_pill)

        if vol.get("temp_c") is not None:
            temp_pill = Gtk.Label(label=f"{vol['temp_c']:.0f} °C")
            temp_pill.add_css_class("battery-pill")
            temp_pill.set_valign(Gtk.Align.CENTER)
            top.append(temp_pill)

        # Open folder button
        btn_open = Gtk.Button(icon_name="folder-open-symbolic")
        btn_open.add_css_class("flat")
        btn_open.set_valign(Gtk.Align.CENTER)
        btn_open.set_tooltip_text(f"Open {mp} in file manager")
        btn_open.connect("clicked", self._on_open_mount, mp)
        top.append(btn_open)

        # Eject button for removable drives
        dev = vol["device"]
        if vol["removable"] and self._state.get("has_udisksctl"):
            if dev in self._busy_devs:
                sp = Gtk.Spinner()
                sp.start()
                sp.set_valign(Gtk.Align.CENTER)
                top.append(sp)
            else:
                btn_eject = Gtk.Button(icon_name="media-eject-symbolic")
                btn_eject.add_css_class("flat")
                btn_eject.set_valign(Gtk.Align.CENTER)
                btn_eject.set_tooltip_text("Safely unmount and eject drive")
                btn_eject.connect("clicked", self._on_eject_clicked, vol)
                top.append(btn_eject)

        card.append(top)

        # Usage bar
        frac = vol["used_pct"] / 100.0
        bar = Gtk.ProgressBar()
        bar.add_css_class("usage-bar")
        bar.add_css_class(_bar_class(frac))
        bar.set_fraction(frac)
        card.append(bar)

        # Footer stats
        foot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        used_lbl = Gtk.Label(
            label=f"{storage.format_bytes(vol['used_bytes'])} used of {storage.format_bytes(vol['total_bytes'])} ({vol['used_pct']:.0f}%)"
        )
        used_lbl.add_css_class("audio-device-subtitle")
        used_lbl.set_hexpand(True)
        used_lbl.set_halign(Gtk.Align.START)
        foot.append(used_lbl)

        free_lbl = Gtk.Label(label=f"{storage.format_bytes(vol['avail_bytes'])} free")
        free_lbl.add_css_class("audio-device-subtitle")
        free_lbl.set_halign(Gtk.Align.END)
        foot.append(free_lbl)
        card.append(foot)

        return card

    def _make_unmounted_row(self, drv: dict) -> Adw.ActionRow:
        dev = drv["device"]
        row = Adw.ActionRow()
        row.set_use_markup(False)
        title = drv["label"] or drv["model"]
        row.set_title(title)

        fs_txt = f" • {drv['fstype'].upper()}" if drv["fstype"] else ""
        row.set_subtitle(f"{dev} • {storage.format_bytes(drv['size_bytes'])}{fs_txt} • Not mounted")
        row.set_icon_name("drive-removable-media-symbolic")

        if dev in self._busy_devs:
            sp = Gtk.Spinner()
            sp.start()
            sp.set_valign(Gtk.Align.CENTER)
            row.add_suffix(sp)
        elif self._state.get("has_udisksctl"):
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            box.set_valign(Gtk.Align.CENTER)

            if drv["fstype"]:
                btn_mount = Gtk.Button(label="Mount")
                btn_mount.add_css_class("net-action-btn")
                btn_mount.add_css_class("pill")
                btn_mount.connect("clicked", self._on_mount_clicked, drv)
                box.append(btn_mount)

            if drv["parent_disk"]:
                btn_off = Gtk.Button(icon_name="media-eject-symbolic")
                btn_off.add_css_class("flat")
                btn_off.set_tooltip_text("Safely power off drive")
                btn_off.connect("clicked", self._on_poweroff_clicked, drv)
                box.append(btn_off)

            row.add_suffix(box)
        return row

    # ── Handlers ───────────────────────────────────────────────────────────────

    def _on_open_mount(self, _btn, mountpoint: str) -> None:
        try:
            gfile = Gio.File.new_for_path(mountpoint)
            launcher = Gtk.FileLauncher.new(gfile)
            launcher.launch(self.app.win, None, None)
        except Exception as e:
            self.app._show_toast(f"Could not open folder: {e}")

    def _on_mount_clicked(self, _btn, drv: dict) -> None:
        dev = drv["device"]
        if dev in self._busy_devs:
            return
        self._busy_devs.add(dev)
        self._apply_state(self._state)

        def worker():
            ok, msg = storage.mount_partition(dev)
            state = storage.get_storage_state()
            GLib.idle_add(self._on_dev_action_done, dev, msg, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_eject_clicked(self, _btn, vol: dict) -> None:
        dev = vol["device"]
        if dev in self._busy_devs:
            return
        self._busy_devs.add(dev)
        self._apply_state(self._state)

        def worker():
            ok, msg = storage.eject_drive(dev, vol.get("parent_disk", ""), power_off=True)
            state = storage.get_storage_state()
            GLib.idle_add(self._on_dev_action_done, dev, msg, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_poweroff_clicked(self, _btn, drv: dict) -> None:
        dev = drv["device"]
        if dev in self._busy_devs:
            return
        self._busy_devs.add(dev)
        self._apply_state(self._state)

        def worker():
            ok, msg = storage.power_off_disk(drv["parent_disk"])
            state = storage.get_storage_state()
            GLib.idle_add(self._on_dev_action_done, dev, msg, state)

        threading.Thread(target=worker, daemon=True).start()

    def _on_dev_action_done(self, dev: str, msg: str, state: dict) -> bool:
        self._busy_devs.discard(dev)
        self.app._show_toast(msg)
        self._apply_state(state)
        return False

    def _on_empty_trash_clicked(self, _btn) -> None:
        if getattr(self, "_emptying_trash", False):
            return
        t_bytes = self._state.get("trash_bytes", 0)
        t_items = self._state.get("trash_items", 0)
        if t_items <= 0:
            return
        dialog = Adw.AlertDialog.new(
            "Empty Trash?",
            f"This permanently deletes {t_items} item(s) ({storage.format_bytes(t_bytes)}) from your Trash folder.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("empty", "Empty Trash")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("empty", Adw.ResponseAppearance.DESTRUCTIVE)

        def on_response(_d, response):
            if response == "empty" and not getattr(self, "_emptying_trash", False):
                self._emptying_trash = True
                self.btn_empty_trash.set_sensitive(False)

                def worker():
                    ok, msg = storage.empty_trash()
                    state = storage.get_storage_state()
                    GLib.idle_add(self._on_trash_done, msg, state)

                threading.Thread(target=worker, daemon=True).start()

        dialog.connect("response", on_response)
        dialog.present(self.app.win)

    def _on_trash_done(self, msg: str, state: dict) -> bool:
        self._emptying_trash = False
        self.app._show_toast(msg)
        self._apply_state(state)
        return False

    def _on_trim_clicked(self, _btn) -> None:
        if self._trimming:
            return
        self._trimming = True
        self.trim_spinner.set_visible(True)
        self.trim_spinner.start()
        self.btn_trim.set_sensitive(False)

        def worker():
            ok, msg = storage.run_ssd_trim()
            GLib.idle_add(self._on_trim_done, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_trim_done(self, msg: str) -> bool:
        self._trimming = False
        self.trim_spinner.stop()
        self.trim_spinner.set_visible(False)
        self.btn_trim.set_sensitive(True)
        self.app._show_toast(msg)
        return False
