# Luciole as the file manager (opt-in)

[Luciole](https://github.com/noctalia-dev/luciole) is a native Wayland file manager with
grid, list and Miller-column views, Quick Look, tabs and a portal file dialog. It is MIT licensed and written by the Noctalia project. This folder makes it behave like the macOS
Finder, using only what Luciole already offers: `config.toml`, `colors.toml` and context-menu scripts. No Luciole code is changed.

```sh
bash install.sh --luciole          # needs the luciole package; the installer offers pacman -S luciole
bash install.sh --luciole-status
bash install.sh --remove-luciole   # restores your previous folder default, portal choice and files
```

What it sets, each backed up first and restored by `--remove-luciole`:

| Item | Where |
|---|---|
| Finder-style settings and shortcuts | `~/.config/luciole/config.toml` |
| macOS dark/light palette | `~/.config/luciole/colors.toml` |
| Duplicate, New Folder with Selection | `~/.local/share/luciole/scripts/` |
| Folder default | `xdg-mime default dev.noctalia.luciole.desktop inode/directory` |
| "Show in Folder" | user D-Bus service for `org.freedesktop.FileManager1` |
| Open/Save dialogs | `FileChooser=luciole;<previous>` in your xdg-desktop-portal config |

Cmd is Ctrl here: Luciole rejects Super chords because the compositor owns them. Enter renames, Ctrl+Down opens,
Ctrl+Up goes up, Ctrl+Backspace trashes, Ctrl+I shows info, Ctrl+Shift+G goes to a folder, Space or Ctrl+Y is Quick Look.
Nothing restarts the portal or the Dock: log out and in afterwards.
