# MacShell macOS Feature Parity Roadmap

This roadmap tracks features bringing **MacShell** (Hyprland + Quickshell) to full feature parity with modern **macOS (Sequoia / Tahoe)**.

---

## Quick Wins (Partially Implemented)

- [x] **Expose remaining extra widgets** — `batteries`, `notes`, `photos`, `alarms`, and `stocks` widgets are registered and selectable in Settings.
- [x] **Built-in window decorations & minimize effects** — Opt-in Settings controls in *Desktop & Dock → Behavior*, `windecor` / `minimize` IPC handlers, and Dock/Menu Bar minimize & restore integration.
- [x] **D-Bus notification action buttons & inline reply** — Named D-Bus action buttons and an inline reply box on both toasts and Notification Center cards.
- [x] **Search System Settings panes in Spotlight** — Spotlight searches System Settings panes by name and keywords and opens the matched Settings pane directly.

---

## 1. Window Management & Multitasking

- [x] **Mission Control** — Overview of open windows across workspaces, a top Spaces bar with proportional workspace thumbnails, drag-and-drop of windows between workspaces, creating/closing workspaces, and `missioncontrol` IPC (`SUPER + Up`).
- [x] **App Exposé** — Spreads out all open windows of a single application (plus a bottom tray for minimized windows) via `expose` IPC (`SUPER + Down`), Dock right-click (*Show All Windows*), Shift+Click on Dock app icons, Menu Bar (*Window → App Exposé*), and Hot Corners.
- [x] **Stage Manager** — Opt-in left-edge strip grouping inactive apps into live-thumbnail stages (`special:stage`), with click-to-switch, Shift+Click / `+` merge into the active stage, optional auto-hide, Settings & Menu Bar toggles, `stagemanager` IPC, and automatic window restore on disable/exit.
- [x] **macOS Window Tiling & Snap-to-Edges** — Halves, quarters, thirds, Fill, Center, Left & Right pair arrangement, pre-tile Restore, live edge/corner drag-snap preview, green traffic-light hover tile menu, *Window → Move & Resize* menu items, and `tile` IPC.
- [x] **Hot Corners (Active Screen Corners)** — Configurable per-corner triggers (`Mission Control`, `App Exposé`, `Show Desktop`, `Notification Center`, `Quick Note`, `Lock Screen`, `Start Screen Saver`, `Spotlight`) with dwell delay, fullscreen suppression, zero-window idle overhead, and built-in floating Quick Note sheet.
- [x] **Click Wallpaper to Reveal Desktop** — Clicking empty desktop space (configurable: *Always* / *Stage Manager* / *Off*) moves open workspace windows aside (`special:desktop-peek`) with a macOS-style edge vignette frame and restores them on the next click, edge click, or new window (`desktop` IPC).

---

## 2. Menu Bar & Control Center

- [x] **Real Global Menu (`DBusMenu`)** — Claims `com.canonical.AppMenu.Registrar`, queries real `com.canonical.dbusmenu` menu trees (with nested submenus, shortcuts, and checkmarks) for the focused app with automatic fallback to built-in menus, and adds a macOS-style searchable *Help* menu filtering all active app menu items.
- [x] **Auto-hide Menu Bar** — Configurable in *Settings → Menu Bar* (`Never` / `Full Screen` / `Always`) and via `menubar autohide` IPC; releases top bar space when hidden and slides smoothly back in when hovering the top screen edge.
- [x] **Reorder & Hide Menu Bar Items** — Hold `Alt` (or `Meta`) and drag status items horizontally to reorder them (persisted), or drag downward off the bar to hide them.
- [x] **Live Activities in Menu Bar** — macOS Tahoe–style compact status pills in the menu bar for active Clock timers/stopwatches/ringing alarms, screen recordings, and active Discord voice calls.
- [x] **Real Focus Modes** — *Settings → Focus* and Control Center's Focus sub-page provide customizable profiles (`Do Not Disturb`, `Work`, `Sleep`, `Personal`, `Gaming`) with schedules (including overnight ranges), per-app notification allowlists, optional per-Focus wallpapers, Game Mode linking, and `focus` IPC.
- [x] **Additional Control Center Modules** — Keyboard Brightness slider (`kbbacklight`), Screen Mirroring / Display Casting tile + monitor/cast sub-page (`mirroring`), and AirDrop / Nearby Share toggle (`airdrop`, LocalSend / KDE Connect / Warpinator).

---

## 3. Dock

- [x] **Dock Folders / Stacks** — Pin folders (e.g. Downloads, Documents, Pictures) next to Trash with switchable Fan, Grid, and List popovers, right-click view switching, and Settings controls.
- [x] **Left & Right Dock Positioning** — `bottom` | `left` | `right` positioning in *Settings → Dock* and `dock position` IPC adapts anchors, vertical layout, Y-axis magnification, glass backdrop offsets, and popovers.
- [x] **Notification Badges** — Red macOS unread counters on Dock app icons (auto-cleared on app focus or Notification Center open) plus `dock badge` IPC overrides.
- [x] **Recent Apps Section** — Persisted section between pinned/running apps and Trash showing the last N recently closed unpinned apps, with *Keep in Dock* and *Remove from Recent* context actions and a Settings toggle.
- [x] **Drag & Drop Files onto Dock App Icons** — Dragging Desktop icons or external file-manager URLs onto any Dock app icon opens them with that app (and onto Dock folders moves them in).

---

## 4. Spotlight (macOS Tahoe Parity)

- [x] **Full-Text & Metadata File Search** — Ranked filename + ripgrep full-text content search (showing matching line snippets), file size/mtime metadata, and `pdftotext` PDF excerpt support.
- [x] **Quick Look Preview Pane** — Split-view preview pane rendering images, screenshots, text/code/PDF excerpts, directory listings, file metadata, and Open / Copy Path actions alongside Spotlight results.
- [x] **Spotlight Actions & Quick Keys** — Expanded *Actions* tab with system/window/media commands, user-defined `spotlightActions`, and quick keys (`t 5m` / `timer`, `note`, `remind`, `focus`).
- [x] **Inline Knowledge Cards** — Live currency conversion (`100 USD to EUR`, `50€ in $` with cached FX rates), dictionary definitions (`define <word>`), and inline weather (`weather`) & stock (`stock AAPL` / `$AAPL`) summary cards in Spotlight.

---

## 5. Notifications, Widgets & Desktop

- [x] **Grouped / Stacked Notifications** — Collapses multiple notifications from the same app into expandable stacks with a `+N more` / `Show less` toggle pill.
- [x] **Combined Notification Center + Widgets Sidebar** — Clicking the Menu Bar clock opens the unified Notification Center + Widgets Sidebar (showing mini Calendar and Weather cards alongside notifications; right-click opens standalone Calendar).
- [x] **Multi-Monitor Desktop Widgets** — Widgets persist their target display, render on all connected displays, and can be moved across monitors in edit mode.
- [x] **Desktop Stacks** — Right-click Desktop → *Use Stacks* (`Kind` / `Date`) groups desktop files into expandable stacks with a floating stack popover.
- [x] **System-Wide Quick Look (`Space`)** — Instant floating Liquid Glass preview for images, PDFs, code/markdown/text, folders, and media metadata via Desktop `Space`/Quick Preview, Spotlight Quick Look button, and `quicklook` IPC.

---

## 6. Screenshots, System Dialogs & Settings

- [x] **Floating Screenshot Thumbnail** — Bottom-right preview thumbnail after capture with hover pause, auto-dismiss, Copy, and click-to-Markup.
- [x] **Built-in Markup / Annotation Editor** — Canvas annotation tools (Arrow, Box, Pen, Redact, Text), color palette, Undo, and Save & Copy directly on captured screenshots (`capture markup <path>`).
- [x] **Capture Toolbar (`Cmd+Shift+5` style)** — Bottom-center Liquid Glass bar (`capture toolbar` IPC) switching between Entire Screen, Window, Selection, and Screen Recording with 0s/5s/10s countdown delay.
- [x] **Liquid Glass Polkit Auth Agent** — Native macOS-style authentication prompt with password verification, `fprintd` fingerprint detection, and `polkit` IPC.
- [x] **Force Quit Dialog & Native Activity Monitor** — `Force Quit Applications` dialog (`forcequit` IPC / Apple menu) and native tabbed Liquid Glass Activity Monitor (`activity` IPC / Menu Bar System Monitor / Apple menu).
- [x] **System Settings Panes** (all searchable in Spotlight):
  - [x] **Storage** — Color-coded disk usage breakdown bar and Trash / MacShell cache cleanup helpers.
  - [x] **Privacy & Security** — Active mic/camera/screen consumers and firewall (`ufw`/`firewall-cmd`) status.
  - [x] **Accessibility** — Reduce Motion, Hyprland screen zoom slider, and cursor size controls.
  - [x] **Autostart Apps** — Spotlight-style app picker over `DesktopEntries.applications`, XDG `~/.config/autostart/*.desktop` entries (`Hidden` toggle, background start, per-app target monitor via Hyprland Lua dispatch).
  - [x] **Date & Time** — Timezone display, NTP toggle (`timedatectl`), and 24-hour/date/seconds options.
  - [x] **Printers & Scanners** — CUPS printer status (`lpstat`) and CUPS Admin quick launch.
  - [x] **Sharing** — Hostname and SSH, SMB/Samba, and Screen Sharing (`wayvnc`) controls.
  - [x] **System Software Update** — Distro package update checker (`checkupdates`/`pacman`/`apt`/`dnf`) alongside MacShell updates.

---

## 7. Ecosystem & Linux Integrations

- [x] **AirDrop / Continuity / Phone Mirroring** — Integrates KDE Connect / GSConnect (device discovery, Universal Clipboard send, Ring, file share), LocalSend, and `scrcpy` phone mirroring into Continuity Hub (`continuity` IPC), Control Center, Spotlight, and Desktop *Share via AirDrop…* context menus.
- [x] **Time Machine UI** — Visual snapshot browser and non-destructive file restore UI backed by Btrfs + Snapper (`snapper --csvout list`) with Timeshift fallback, Quick Look preview, and `timemachine` IPC.
- [x] **Aerial Screensavers** — Slow-motion video screensavers on the lock screen (`aerialVideo` / `aerialRate` in `~/.config/maclock/settings.json`) that smoothly decelerate and freeze into the desktop on unlock.
- [x] **Finder Integration / Companion** — Built-in Liquid Glass Finder Companion (`finder` IPC / Spotlight) with Favorites sidebar, 3-column Miller View, persistent Finder Color Tags (`~/.config/macshell/finder-tags.json`), and live Inspector with Quick Actions (Open, Quick Look, Markup, AirDrop Share, Copy Path).
