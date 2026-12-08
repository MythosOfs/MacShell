# Finder compared with patched Luciole

Reference: Apple's public Finder documentation and behaviour; no Apple images are in this repo. Evidence is the screenshot
(taken on a private Wayland display, kept outside the repo in `~/bench/luciole-20261207/screens/`) or a test.

| Finder | Patched Luciole | Evidence | Status |
|---|---|---|---|
| Icon, List, Column views (Cmd+1/2/3) | Same; Luciole's defaults are Ctrl+1 icons, Ctrl+2 list, Ctrl+3 columns | 01, 02, 03 | match |
| Gallery view (Cmd+4) | Large preview over a strip; also shows a details card and open buttons, not remembered per folder | 04 | partial |
| Quick Look (Space) | Modal preview, arrows page; Finder has no info box | 05 | partial |
| Path bar | Clickable crumbs in the status bar (`show_path_in_status_bar`), plus the toolbar crumbs | 06 | match |
| Context menu | Open, copy, rename, trash, Scripts submenu with Duplicate, New Folder with Selection, Tag colours | 07 | partial (no Share, no Quick Actions) |
| Go to Desktop/Documents/Downloads/Applications | Ctrl+Shift+D/O/L/A via new `go_*` commands | `runs/p4` | match |
| Duplicate (Cmd+D) | Script with `luciole-shortcut: Ctrl+D` | `runs/p4`, `tests` | match |
| Option+drag copies | `alt_drag_copies`, synthetic drag test | `runs/g3`, `runs/g3off` | match |
| Colour tags | Dot after the name (grid: on the icon), `tag:red` search, `Tag *` scripts toggle them; no sidebar tag list, no tag column, one dot per file | 10, 11, `file-tags` test | partial |
| Sidebar translucency (Liquid Glass) | `sidebar_glass`: 70 % translucent chrome, glass panel with rim and highlight, no blur, no refraction; file area opaque | `gl-glass` shots | partial |
| Inactive window greys the selection | no | n/a | gap |
| iCloud, AirDrop, Share menu | no | n/a | gap, out of scope |
| Dock folder opens in Finder; Show in Folder | `open-folder.sh` and FileManager1 open Luciole | 08, 09 | match |

Tags are stored in the standard `user.xdg.tags` attribute, so other tools that read it (Dolphin, Nemo, `getfattr`) agree. Finder's own tags live in
`com.apple.metadata:_kMDItemUserTags` and are not read.
