# Quickshell capture fix (optional)

Stops MacShell from being disconnected by Hyprland (`invalid object N`, qs exits with 255) when a window closes while
its glass is streaming, for example a video behind an open popover.

`manage refresh` builds the installed Quickshell version with `quickshell-capture-fix.patch` under
`~/.local/state/quickshell-capture-fix/` and caches its source tarball for offline Qt rebuilds; the pacman hook runs it
after Quickshell or Qt updates, and `macshell-start` falls back to packaged `qs` or `manage recover` on repeated early
start failures (details live in `quickshell-capture-fix.patch` and `manage`).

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
