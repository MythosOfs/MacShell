# Luciole as the file manager (opt-in)

[Luciole](https://github.com/noctalia-dev/luciole) is a native Wayland file manager with
grid, list and Miller-column views, Quick Look, tabs and a portal file dialog. It is MIT licensed and written by the Noctalia project. This folder makes it behave like the macOS
Finder, using `config.toml`, `colors.toml`, context-menu scripts and a small patch series (`patches/`, applied to Luciole v1.0.0).

```sh
bash install.sh --luciole          # builds Luciole v1.0.0 + patches into ~/.local/share/macshell/luciole (git, meson, ninja, C++ compiler, Luciole's libraries)
bash install.sh --luciole-status
bash install.sh --remove-luciole   # restores your previous folder default, portal choice and files, and deletes the build
```

What it sets, each backed up first and restored by `--remove-luciole`:

| Item | Where |
|---|---|
| Finder-style settings and shortcuts | `~/.config/luciole/config.toml` |
| macOS dark/light palette | `~/.config/luciole/colors.toml` |
| Duplicate, New Folder with Selection, Tag Red ... Tag Clear | `~/.local/share/luciole/scripts/` |
| Luciole's own icon for the Dock and Spotlight | `~/.local/share/icons/hicolor/scalable/apps/dev.noctalia.luciole.svg` |
| Folder default | `xdg-mime default dev.noctalia.luciole.desktop inode/directory` |
| "Show in Folder" | user D-Bus service for `org.freedesktop.FileManager1` |
| Open/Save dialogs | `FileChooser=luciole;<previous>` in your xdg-desktop-portal config |

Cmd is Ctrl here: Luciole rejects Super chords because the compositor owns them. Enter renames, Ctrl+Down opens,
Ctrl+Up goes up, Ctrl+Backspace trashes, Ctrl+I shows info, Ctrl+Shift+G goes to a folder, Space or Ctrl+Y is Quick Look.
Nothing restarts the portal or the Dock: log out and in afterwards.

The config uses keys only the patched build knows (`alt_drag_copies`, `show_path_in_status_bar`, `sidebar_glass`, `go_*`, `view_gallery`). The installer checks it against the build first and writes nothing if the check fails, for example with the stock package.

Luciole is MIT licensed, copyright the Noctalia project. The patches keep its license and are not sent upstream.
