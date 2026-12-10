# Quickshell capture fix (optional)

Stops MacShell from being disconnected by Hyprland (`invalid object N`, qs exits with 255) when a window closes while
its glass is streaming, for example a video behind an open popover.

v4 (2026-12-05) adds a **non-positive buffer size guard**: a toplevel being unmapped (a window closing, e.g. during
Mission Control's close flight) can answer a capture request with a degenerate frame size, 0 or a width that underflowed
past 0 and wrapped to a huge uint32 (observed 4294967288x9 = (uint32)-8 x 9). Quickshell casts the request size to int
for the `QSize`, so the wrapped width becomes negative and the `wl_shm_pool` or dmabuf is built with an invalid stride:
protocol error `wl_shm_pool: error 1: Invalid stride, w, h, or offset`, qs exits with 255. Same root cause as above
(capturing a window that is being torn down), one layer deeper.

v5 (2026-12-06) adds a **quit-after-reload fix**: `qs kill` (deploys, the installer's shell restart) within a few
seconds of a live config reload segfaulted in the teardown (`QShortcutMap::removeShortcut` or `QQuickItemView` destructor
under `RootWrapper::~RootWrapper`). After a reload the reload popup has an engine generation of its own and the previous
one may still be tearing down; with more than one generation Quickshell 0.3.2's kill leaves the event loop directly, so
the shell's windows are deleted after the application. The patch makes the kill quit the shell's generation instead,
which exits once its root is gone. `tests/e2e/reload-exit.sh` reproduces it (stock: 0 of 4 rounds pass, patched: 10 of 10).
v5.1 (2026-12-10): a second `qs kill` while the first one's quit is still tearing down gets that quitting generation
again and waits for its exit, instead of leaving the event loop in the middle of the teardown (`RX_KILLS=2`).
Without the patch (packaged `qs`, e.g. after `macshell-start` fell back to it) the crash stays; the installer's Stop and
Restart therefore wait until the shell's files have been unchanged for 20 s before they send `qs kill`.

The compositor test is not part of `scripts/check.sh` (it starts mutter and a nested Hyprland, so it runs only through
`gpu-job`). Run it after changing the patch, against a build of the patch in the repo, not the installed one:
`MACSHELL_E2E=1 RX_QS=<path to that build's qs> python3 -m unittest tests.test_quickshell_capture_fix.ReloadExitE2E`.

The stock `createBuffer()` guard only checks `width == 0` and runs before the dmabuf attempt, so it misses the wrap and
the dmabuf-to-SHM fallback (the request is mutated during `createDmabuf`). The patch therefore rejects any dimension
whose int cast is `<= 0` where the buffer is built: `ShmbufManager::createShmbuf()`, the inner
`LinuxDmabufManager::createDmabuf()` and `hyprland_toplevel_export_frame_v1_buffer_done()`. QML-side guards alone cannot
prevent it, the buffer is built inside Quickshell.

Why: if a window unmaps just before a capture request arrives, Hyprland creates no frame; when the glass later stops
capturing (the window closed, the popover closed, or the glass switched windows), Quickshell 0.3.2 sends `destroy` for
that nonexistent frame and Hyprland drops the connection. `quickshell-capture-fix.patch` only sends `destroy` after the
compositor answers the frame and frees unanswered frames client-side only.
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
