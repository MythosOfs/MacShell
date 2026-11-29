# Quickshell capture fix (optional)

Stops MacShell from being disconnected by Hyprland (`invalid object N`, qs exits with 255) when a window closes while
its glass is streaming, for example a video behind an open popover.

Why: MacShell asks Hyprland for a frame of a window (`capture_toplevel_with_wlr_toplevel_handle`). If the window was
unmapped a moment before the request arrives, Hyprland creates no frame and sends nothing. Quickshell 0.3.2 sends
`destroy` for that frame when the glass stops capturing the window (the window closed, the popover closed, the glass
switched windows), and Hyprland ends the connection because the frame never existed.
`quickshell-capture-fix.patch` destroys a frame only after the compositor answered it. A frame that is dropped before
its answer is handed to a small holder that sends a `wl_display.sync`: if the frame's first event arrives before the
sync's `done`, the frame exists and is destroyed; otherwise Hyprland ignored it and only the client side is freed.

How it fits together:

* `manage refresh` builds the installed Quickshell version with the patch into
  `~/.local/state/quickshell-capture-fix/<fingerprint>/bin/qs`. The fingerprint covers the packaged binary, the patch and
  the Qt packages, so every quickshell or Qt update gets its own build.
* The pacman hook runs `manage refresh` after those updates (as your user).
* `manage select` prints the build that matches the installed packages. `~/.config/macshell/env` hands it to
  `macshell-start` as `MACSHELL_QS`. Without a matching build (build failed, patch no longer applies) the packaged `qs`
  starts, and when the selected build fails twice right at start, `macshell-start` switches to the packaged `qs`.
* Qt updated but the quickshell package not yet rebuilt for it (`quickshell --private-check-compat` fails): if the
  patched build fails, `manage refresh` builds the same version without the patch, so the shell still gets a binary
  that matches the installed Qt. That build has an `unpatched` file next to `bin/`.

Install (Arch-based, needs `sudo pacman -S --needed cli11 cmake git ninja qt6-shadertools spirv-tools vulkan-headers wayland-protocols`):

```sh
install -Dm755 contrib/quickshell-capture-fix/manage ~/.local/share/quickshell-capture-fix/manage
install -Dm644 contrib/quickshell-capture-fix/quickshell-capture-fix.patch ~/.local/share/quickshell-capture-fix/quickshell-capture-fix.patch
sed "s|@USER@|$USER|g; s|@HOME@|$HOME|g" contrib/quickshell-capture-fix/97-quickshell-capture-fix.hook |
    sudo install -Dm644 /dev/stdin /etc/pacman.d/hooks/97-quickshell-capture-fix.hook
~/.local/share/quickshell-capture-fix/manage refresh
echo 'MACSHELL_QS=$("$HOME/.local/share/quickshell-capture-fix/manage" select 2>/dev/null)' >> ~/.config/macshell/env
```

Restart MacShell. `readlink /proc/$(pgrep -nx qs)/exe` then points into `~/.local/state/quickshell-capture-fix/`.
To undo, delete the `MACSHELL_QS=` line and the hook, then restart MacShell.

If neither binary starts after an update (`~/.local/state/macshell/MacShell.log` ends with "giving up", and
`~/.local/state/quickshell-capture-fix/last-build.log` shows a failed build), the installed Qt and quickshell packages do
not fit together. From a terminal: update again once the rebuilt quickshell package is out, or downgrade Qt to the
version quickshell was built for (`quickshell --private-check-compat` names it) with `sudo pacman -U` from
`/var/cache/pacman/pkg/`, then run `manage refresh` and `sh ~/.local/bin/macshell-start`.

Tested with Quickshell 0.3.2 on Hyprland 0.57.2. Check whether a newer Quickshell still needs it before installing.
