# Luciole patches

A patch series for [Luciole](https://github.com/noctalia-dev/luciole) 1.0.0 (tag `v1.0.0`, MIT, by the Noctalia project).
Each patch builds and was run on a private Wayland display. Apply with `git am *.patch` in a Luciole checkout.

1. `go_desktop`, `go_documents`, `go_downloads`, `go_applications`: keybind commands, unassigned by default.
2. A script with a `luciole-shortcut: Ctrl+D` line in its first 1 KiB runs on the selection for that chord.
3. `alt_drag_copies`: Alt+drag copies like Ctrl+drag.
4. `show_path_in_status_bar`: the status bar starts with a clickable folder path, like the Finder path bar.
5. Gallery view (`view_gallery`, unassigned): the preview docked on top, a short strip of small icons below. Not remembered per folder.

Not done: tags. Luciole's SCOPE.md rules file tagging out; a local xattr (`user.xdg.tags`) column plus sidebar filter touches the model, sorting, scanning and UI, so it stays a separate project.
