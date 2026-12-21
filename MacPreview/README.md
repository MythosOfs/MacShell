# MacPreview

Standalone Liquid-Glass image viewer for MacShell, built as its own Quickshell config (`qs -p MacPreview`).

## Run

```sh
MACPREVIEW_FILE=/path/to/image.png qs -p MacPreview
# or
qs -p MacPreview -- /path/to/image.png
```

Closing the window quits the process (`Qt.quit()`); nothing stays in the background.

## Features

- Transparent window (`#1c1c1e` @ 0.78 dark / `#f2f2f7` @ 0.78 light) with shared Liquid Glass pills and a plain frosted fallback when the shader fails.
- Live theme sync from `~/.config/macbar/settings.json` (`darkMode`, `accent`, `fontFamily`).
- Cursor-anchored zoom (wheel/trackpad, pinch, keyboard `+`/`-`, presets, double-click fit ↔ 100 %), drag pan with momentum and rubber-band clamping, 90° rotation, fit / 100 % / 200 %.
- Animated GIF/WebP with `Space` pause/play, nearest-neighbour rendering above 800 %, downscale guard for images above 64 MP.
- Folder navigation with natural sorting (`←`/`→` and the bottom pill), info popover with lazy EXIF/metadata (`exif-info.py`), copy to clipboard (`wl-copy`), `gio trash` with 5 s undo toast, fullscreen, empty dropzone, loading ring after 150 ms, error/unsupported state.
- Keyboard: `+`/`-`, `0` Fit, `1` 100 %, `2` 200 %, `←`/`→`, `R`/`Shift+R`, `I`, `Space`, `Ctrl+C`, `Delete`, `F`/`F11`, `Ctrl+O`, `Esc`/`Ctrl+W`/`Q`.

## Files

- `shell.qml` — window, theme sync, state, shortcuts, processes.
- `PreviewCanvas.qml` — image rendering, zoom/pan/rotation gestures.
- `PreviewToolbar.qml`, `ZoomPill.qml`, `InfoPopover.qml` — glass chrome.
- `zoom_math.js`, `folder_images.js` — pure logic tested with Node.
- `exif-info.py` — local Pillow/exiv2 metadata helper (JSON, no network).
- `trash-uri.py` — resolves the freedesktop `trash://` URI for an original path and restores directly when `gio` has no trash daemon.

## Tests

```sh
node --test tests/test_macpreview_math.mjs
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -p 'test_macpreview_*.py' -v
TMPDIR=/tmp TMP=/tmp gpu-job --shared bash tests/e2e/macpreview-shots.sh
```
