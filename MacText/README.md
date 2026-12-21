# MacText

A small Liquid-Glass text editor for MacShell. It runs as its own `qs -p MacText` process, follows the shell's
look (`~/.config/macbar/settings.json`: dark/light, accent, font) live, and exits with the window, so it leaves no
idle process behind.

## Run

```sh
MACTEXT_FILE=/path/to/file qs -p MacText
qs -p MacText                      # untitled document
```

`MACTEXT_FILE` is the reliable entry point with Quickshell 0.3.2 (`qs` does not accept positional arguments after
the config path yet); when a newer Quickshell exposes `Quickshell.args`, the first non-flag argument is used as
the file too. A wrapper can therefore be a one-liner: `exec env MACTEXT_FILE="$1" qs -p "$DIR"`.

## Features

- Frameless floating window (radius 18), transparent window tint (dark `#1e1e20` @ 0.80, light `#fafafa` @ 0.82),
  floating glass toolbar (40 px) with traffic lights, filename, modified dot, toggles for wrap, line numbers,
  monospace/proportional and search, plus a glass status bar (24 px).
- Concentric radii 18 -> 14 -> 10. Backgrounds use the shared `liquidglass` shader through `GlassSlab`; if the
  shader fails to load, every surface falls back to a plain tinted pane.
- All colours come from one reactive `pal` object; no colours are hard-coded in the layout components. Strings use
  `shared/I18n.js` (English source, German translations where present).
- Editor: undo/redo, Tab/Shift+Tab indent and unindent (multi-line), auto-indent after `{ [ (` and `:` in
  Python/YAML, `Ctrl+/` comment toggle for code/config languages, find/replace with case, whole-word and regex
  options, match highlights, `F3`/`Shift+F3`, replace one/all.
- Files: open (`Ctrl+O`), save (`Ctrl+S`), save as (`Ctrl+Shift+S`), new window (`Ctrl+N`), close (`Ctrl+W`/`Ctrl+Q`).
  Unsaved changes always ask (Save / Don't Save / Cancel; Enter saves, Esc cancels). Saves go through
  `file-io.py`: temp file in the same directory, fsync, mode preserved, `os.replace`.
- External edits are detected with a `FileView` watcher and offer Reload / Keep.
- Guards: > 2 MiB disables syntax highlighting, > 20 MiB opens read-only with a truncated preview and banner
  ("Edit anyway" still saves only via Save As, never over the source), > 200 MiB and binary files (NUL in the first
  8 KiB) are rejected with an explanation. Files without write permission open read-only.
- Font size (`Ctrl+=`/`Ctrl+-`/`Ctrl+0`, 8-48 pt), wrap (`Alt+Z`), line numbers and mono/proportional persist in
  `~/.config/macshell/mactext.json`.

## Syntax overlay spike

QML has no `QSyntaxHighlighter`, so `Highlight.js` tokenizes the visible viewport and `Editor.qml` draws plain line
`Text` items plus coloured token `Text` items at the exact positions returned by `TextEdit.positionToRectangle()`.
That keeps selection, cursor and scrolling pixel-aligned with the transparent `TextEdit`, preserves whitespace
(unlike rich text), and never emits raw HTML. With wrap enabled the overlay is disabled automatically so there can
never be doubled or shifted text. The tokenizer is deterministic and covered by golden tests; it refuses files
above 2 MiB.

## Tests

```sh
node --test tests/test_mactext_logic.mjs
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -p 'test_mactext_*.py' -v
TMPDIR=/tmp TMP=/tmp gpu-job --shared bash tests/e2e/mactext-shots.sh
```

The E2E script runs a private headless Hyprland stack with a real photo wallpaper, checks dark/light live sync,
syntax colours, dirty + find bar, dirty-close dialog, atomic save, external change banner, large-file guard and
clean quit, and writes screenshots to `$MACTEXT_SHOTS` (default: the item610-w2-shots scratch folder).
