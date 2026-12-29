# Luciole patches

A patch series for [Luciole](https://github.com/noctalia-dev/luciole) 1.0.0 (tag `v1.0.0`, MIT, by the Noctalia project).
Each patch builds and was run on a private Wayland display. Apply with `git am *.patch` in a Luciole checkout.

1. `go_desktop`, `go_documents`, `go_downloads`, `go_applications`: keybind commands, unassigned by default.
2. A script with a `luciole-shortcut: Ctrl+D` line in its first 1 KiB runs on the selection for that chord.
3. `alt_drag_copies`: Alt+drag copies like Ctrl+drag.
4. `show_path_in_status_bar`: the status bar starts with a clickable folder path, like the Finder path bar.
5. Gallery view (`view_gallery`, unassigned): the preview docked on top, a short strip of small icons below. Not remembered per folder.

6. Colour tags: a dot after the name for the first colour in a file's `user.xdg.tags` (Red, Orange, Yellow, Green, Blue, Purple, Gray; any other tag shows grey), and `tag:red` in the search box matches tags instead of names (also in recursive search). Read only: the `Tag Red` ... `Tag Clear` scripts in `../scripts` toggle tags with `setfattr`. Local files only, no sidebar tag list, no tag column.

Luciole's SCOPE.md rules file tagging out ("does not belong in this project"), so this patch stays in the series and is not an upstream candidate.

7. `sidebar_glass`: Liquid Glass sidebar without compositor blur. The window chrome (tabs, toolbar, sidebar, status bar) is drawn at 70 % opacity (30 % see-through, never above `background_opacity`), so the wallpaper shines through, and the sidebar gets a floating panel. Opacity, the Dock's corner radius (18) and the dark hairline match the MacShell terminal glass (`--terminal-glass`); the light rim (stronger on top), the highlight fading downwards and the dark inner tint are Luciole's own. The file area keeps its own fill, so it stays readable. No refraction: that needs a copy of what is behind the window, which Luciole cannot get without the compositor.
