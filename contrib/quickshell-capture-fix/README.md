# Quickshell capture fix (optional)

Stops MacShell from being disconnected by Hyprland (`invalid object N`, qs exits with 255) when a window closes while
its glass is streaming, for example a video behind an open popover.

Why: MacShell asks Hyprland for a frame of a window (`capture_toplevel_with_wlr_toplevel_handle`). If the window was
unmapped a moment before the request arrives, Hyprland creates no frame and sends nothing. Quickshell 0.3.2 then sends
`destroy` for that frame once the window is gone, and Hyprland ends the connection because the frame never existed.
`quickshell-capture-fix.patch` sends `destroy` only for a frame the compositor answered or whose window is still open,
and otherwise drops the frame on the client side. A frame Hyprland did create always sends its first event before the
window's `closed` event, so nothing is leaked.

How it fits together:

* `manage refresh` builds the installed Quickshell version with the patch into
  `~/.local/state/quickshell-capture-fix/<fingerprint>/bin/qs`. The fingerprint covers the packaged binary, the patch and
  the Qt packages, so every quickshell or Qt update gets its own build.
* The pacman hook runs `manage refresh` after those updates (as your user).
* `manage select` prints the build that matches the installed packages. `~/.config/macshell/env` puts it first in `PATH`
  for `macshell-start`. Without a matching build (build failed, patch no longer applies) the packaged `qs` starts.

Install (Arch-based, needs `sudo pacman -S --needed cli11 cmake git ninja qt6-shadertools spirv-tools vulkan-headers wayland-protocols`):

```sh
install -Dm755 contrib/quickshell-capture-fix/manage ~/.local/share/quickshell-capture-fix/manage
install -Dm644 contrib/quickshell-capture-fix/quickshell-capture-fix.patch ~/.local/share/quickshell-capture-fix/quickshell-capture-fix.patch
sed "s|@USER@|$USER|g; s|@HOME@|$HOME|g" contrib/quickshell-capture-fix/97-quickshell-capture-fix.hook |
    sudo install -Dm644 /dev/stdin /etc/pacman.d/hooks/97-quickshell-capture-fix.hook
~/.local/share/quickshell-capture-fix/manage refresh
echo 'qsfix=$("$HOME/.local/share/quickshell-capture-fix/manage" select 2>/dev/null) && PATH="$qsfix:$PATH"' >> ~/.config/macshell/env
```

Restart MacShell. `readlink /proc/$(pgrep -nx qs)/exe` then points into `~/.local/state/quickshell-capture-fix/`.
To undo, delete the `qsfix=` line and the hook, then restart MacShell.

Tested with Quickshell 0.3.2 on Hyprland 0.57.2. Check whether a newer Quickshell still needs it before installing.
