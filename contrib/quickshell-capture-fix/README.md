# Quickshell capture fix (optional)

Stops MacShell from being disconnected by Hyprland (`invalid object N`, qs exits with 255) when a window closes while
its glass is streaming, for example a video behind an open popover.

v2/v3 (2026-12-05) add a **zero-sized buffer guard**: a toplevel being unmapped (a window closing, e.g. during Mission
Control's close flight) can answer a capture request with a degenerate frame size - 0, or a width that underflowed past 0 and wrapped to a huge uint32 (e.g. 4294967288 = (uint32)-8). Quickshell then builds a `wl_shm_pool` of
size 0 / a zero-stride buffer, a protocol error (`wl_shm_pool: error 1: Invalid stride, w, h, or offset`, and the
analogous dmabuf failure) that again disconnects the shell — the same root cause as the `invalid object N` crash above
(capturing a window that is being torn down), one layer deeper.

`WlBufferManager::createBuffer()` already rejects a zero-sized *request*, but that check runs before the dmabuf attempt;
the request is mutated to 0×0 by a reentrant buffer event **during** `createDmabuf`, so the dmabuf path then falls back
to `createShmbuf()` with the now-zero request and the early guard never fires. The fix therefore guards at the point the
buffer is actually built — `ShmbufManager::createShmbuf()` and the inner `LinuxDmabufManager::createDmabuf()` reject a
0×0 request — plus an early drop in `hyprland_toplevel_export_frame_v1_buffer_done()`. Reproduced with the Mission
Control open/close + window-close loop (`tests/e2e/mission-control.sh`, scene s6); QML-side capture guards alone could
not prevent it (the degenerate buffer is built inside Quickshell regardless of which owner holds the capture).

Why: MacShell asks Hyprland for a frame of a window (`capture_toplevel_with_wlr_toplevel_handle`). If the window was
unmapped a moment before the request arrives, Hyprland creates no frame and sends nothing. Quickshell 0.3.2 sends
`destroy` for that frame when the glass stops capturing the window (the window closed, the popover closed, the glass
switched windows), and Hyprland ends the connection because the frame never existed.
`quickshell-capture-fix.patch` destroys a frame only after the compositor answered it. A frame that is dropped before
its answer is handed to a small holder that sends a `wl_display.sync`: if the frame's first event arrives before the
sync's `done`, the frame exists and is destroyed; otherwise Hyprland ignored it and only the client side is freed.
libwayland keeps the id of an ignored frame reserved until the connection ends, so after 64 ignored captures the shell
stops capturing windows until its next start (`no more window captures until restart` in the log). Requests still
waiting for an answer count against those 64, so many views capturing at once stay within them too. The glass then keeps
the last frame it had, or its plain tint. In tests about one in 30 closes of a window whose glass streamed was ignored,
so that takes roughly 2000 such closes in one session.

How it fits together:

* `manage refresh` builds the installed Quickshell version with the patch into
  `~/.local/state/quickshell-capture-fix/<fingerprint>/bin/qs`. The fingerprint covers the packaged binary, the patch and
  the Qt packages, so every quickshell or Qt update gets its own build.
* The pacman hook runs `manage refresh` after those updates (as your user). The first build downloads the source and
  keeps it as `quickshell-<version>.tar.gz` in the same directory, so later rebuilds for a Qt update need no network.
* `manage select` prints the build that matches the installed packages. `~/.config/macshell/env` hands it to
  `macshell-start` as `MACSHELL_QS`. Without a matching build (build failed, patch no longer applies) the packaged `qs`
  starts, and when the selected build fails twice before its menu bar or dock has been up for 5 s, `macshell-start`
  switches to the packaged `qs`. It asks `hyprctl layers`; only when hyprctl never answers (started outside the
  Hyprland session) does 5 s alive count as started.
* Qt updated but the quickshell package not yet rebuilt for it (`quickshell --private-check-compat` fails): if the
  patched build fails, `manage refresh` builds the same version without the patch, so the shell still gets a binary
  that matches the installed Qt. That build has an `unpatched` file next to `bin/`. When the packaged `qs` then fails
  twice as well, `macshell-start` runs `manage recover` (`MACSHELL_QS_MANAGE` in the env file), which builds that
  unpatched version from the local source and starts it. This takes a few minutes with no shell on screen.

Install (Arch-based, needs `sudo pacman -S --needed cli11 cmake git ninja qt6-shadertools spirv-tools vulkan-headers wayland-protocols`):

```sh
install -Dm755 contrib/quickshell-capture-fix/manage ~/.local/share/quickshell-capture-fix/manage
install -Dm644 contrib/quickshell-capture-fix/quickshell-capture-fix.patch ~/.local/share/quickshell-capture-fix/quickshell-capture-fix.patch
sed "s|@USER@|$USER|g; s|@HOME@|$HOME|g" contrib/quickshell-capture-fix/97-quickshell-capture-fix.hook |
    sudo install -Dm644 /dev/stdin /etc/pacman.d/hooks/97-quickshell-capture-fix.hook
~/.local/share/quickshell-capture-fix/manage refresh
echo 'MACSHELL_QS_MANAGE=$HOME/.local/share/quickshell-capture-fix/manage' >> ~/.config/macshell/env
echo 'MACSHELL_QS=$("$MACSHELL_QS_MANAGE" select 2>/dev/null)' >> ~/.config/macshell/env
```

Restart MacShell. `readlink /proc/$(pgrep -nx qs)/exe` then points into `~/.local/state/quickshell-capture-fix/`.
To undo, delete the two `MACSHELL_QS` lines and the hook, then restart MacShell.

Back to the patched build after `manage recover` replaced it (the `unpatched` file next to `bin/`), once the cause of
the failed starts is gone:

```sh
m=~/.local/share/quickshell-capture-fix/manage; d=$(dirname "$(dirname "$("$m" select)")")
[ -e "$d/unpatched" ] && rm -r -- "$d" && "$m" refresh
```

Then restart MacShell. Without it the unpatched build stays until the next quickshell or Qt update.

If no binary starts after an update, not even the one `manage recover` built (`~/.local/state/macshell/MacShell.log`
shows "that build failed" or ends with "giving up", and `~/.local/state/quickshell-capture-fix/last-build.log` shows a
failed build), the installed Qt and quickshell packages do
not fit together. From a terminal: update again once the rebuilt quickshell package is out, or downgrade Qt to the
version quickshell was built for (`quickshell --private-check-compat` names it) with `sudo pacman -U` from
`/var/cache/pacman/pkg/`, then run `manage refresh` and `sh ~/.local/bin/macshell-start`.

Tested with Quickshell 0.3.2 on Hyprland 0.57.2. Check whether a newer Quickshell still needs it before installing.
