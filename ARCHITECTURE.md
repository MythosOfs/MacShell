# Architecture: MacShell

One page for finding your way. Usage is in [README.md](README.md), working rules in [AGENTS.md](AGENTS.md).

## Boundaries
- Three separate Quickshell configs: the shell (`MacShell/`), the lock screen (`MacLock/`) and the installer (`MacInstaller/`), which also holds the app installer window. The lock screen stays its own process, so a shell crash cannot take it down.
- Code that several of them need lives once in `shared/`; the configs reach it through a symlink named `shared`. Copies are an error.
- Everything in `contrib/` is optional and must not be required by the shell.
- User settings live in `~/.config/macbar` and `~/.config/macdock`, never in the repo.
- Target is Hyprland 0.55+ with Lua config (`hl.*`).

## Entry points
- `MacShell/shell.qml`: root file with the pragmas only; it loads `MacShell/ShellMain.qml`, the actual shell.
- `MacShell/MacBar.qml`, `MacShell/MacDock.qml`: menu bar and Dock, the two roots of most features.
- `MacLock/shell.qml`: lock screen process, drawn by `MacLock/LockScreen.qml`.
- `MacGreeter/run-greeter.sh`: login screen under greetd.
- `MacShell/macshell.lua`: autostart, keybinds and rules that the installer adds to Hyprland.
- `install.sh`: installer and updater; `MacInstaller/shell.qml` is its graphical front end.
- `MacInstaller/mac-app-installer.sh`: opens `.flatpakref`, `.flatpak` and `.AppImage` files in `MacInstaller/AppInstaller.qml`, its own process; `MacInstaller/app-installer.py` reads and installs them.
- `scripts/check.sh`: checks before a commit. `scripts/gate.sh`: full release gate.

## Critical paths
- **Lock and login:** `MacLock/LockScreen.qml`, `MacLock/lock-via-ipc.sh`, `MacLock/enable-sleep-lock.sh`. The greeter copies the lock screen from the installation, so a change there also changes the login.
- **Start and reload:** `MacShell/shell.qml` loads the shell differently on the first start and on a reload; its header explains why.
- **Update:** `MacShell/macshell-update` and `install.sh` replace the running installation and must be able to roll back.
- **Installing apps:** `MacInstaller/app-installer.py` handles downloaded files; it adds a new Flatpak source only after a question and removes it again on cancel. `MacShell/assets/open-path.sh` sends untrusted AppImages there.
- **Glass and memory:** `shared/liquidglass.frag`, `MacShell/ScreenGlass.qml`, `MacShell/SafeCapture.qml`. Shader sources need their `.qsb` rebuilt.
- **Shared files:** `scripts/sync-shared.sh` fails on any copy or broken symlink.

## Folders
- `MacShell/`: the shell, about 200 files in one flat folder. Find them by prefix: `MacBar*` bar and its backends, `Bar*` bar items, `Dock*` Dock, `Settings*` System Settings, `Spotlight*` search, `ShellAi*` and `WritingTools*` AI, `Notif*` notifications, `Window*` window management, `Glass*` glass, `*Popover` bar popovers, `*Widget` desktop widgets. Logic without UI is in `.js` files.
- `MacShell/assets/`: images of the shell only.
- `MacLock/`: lock screen, own process and own shaders.
- `MacGreeter/`: greetd login screen and its sync scripts.
- `MacInstaller/`: graphical installer of the shell (one file) and the app installer (window, Python helper, starter).
- `shared/`: QML, JS, shaders, fonts and translations used by several configs.
- `apps/`: two native Qt 6 programs.
- `apps/common/`: small UI layer of both programs.
- `apps/preview/`: image viewer "mac-preview".
- `apps/text/`: text editor "mac-text".
- `applications/`: desktop entries of the two programs and the app installer.
- `contrib/`: optional extras, most with their own README.
- `contrib/genie/`: minimize animation into the Dock.
- `contrib/helium-tab-mixer/`: volume per browser tab.
- `contrib/hypr-terminal-glass/`: Hyprland plugin for the glass edge of terminals.
- `contrib/luciole/`: installer, patches and scripts for the file manager Luciole.
- `contrib/macshell-vision/`: user service for the local vision model.
- `contrib/quickshell-capture-fix/`: Quickshell patch against disconnects by Hyprland.
- `compat/`: QML replacements for older Qt versions.
- `hypr-macshell/`: helper scripts for wallpaper, sounds and gaming mode, plus the emoji font rule.
- `icons/`: icon files that get installed.
- `scripts/`: checks, builds of helper libraries, generators.
- `scripts/gate/`: parts of the release gate: captures, timings, memory.
- `scripts/check-container/`: container for the checks on the laptop.
- `scripts/deptrace/`: tracer that records which files a check reads.
- `tests/`: unit and contract tests, flat, plus the headless `tests/e2e_interactive_hyprland.py`.
- `tests/e2e/`: single headless scenarios and their mock services.
- `tests/fixtures/`: recorded inputs for tests.
- `tools/`: one-off benchmarks and training of the small shell model, not shipped.
- `docs/`: Debian notes, research and measurement reports.
