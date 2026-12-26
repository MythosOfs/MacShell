# hypr-terminal-glass

Liquid Glass edge for kitty and Luciole windows as a Hyprland plugin, **without `decoration:blur`**.
Installed with `macshell-install --glass-plugin` (removed with `--no-glass-plugin`).

## How it works
Two window decorations share one texture. The UNDER decoration copies the scene that is already rendered behind the window
(framebuffer blit, half resolution by default, mipmapped) and draws it back frosted under the whole window (a 16-tap Gaussian
disk on the mipmaps, so the cost does not grow with the radius). The translucent terminal shows that frost through its own
background. The OVER decoration draws the glass edge from the same copy: an edge lens that squeezes the backdrop toward the edge
(every pixel shows the backdrop at the same spot or further inward, never mirrored), dispersion, dark tint and the light rim
from `MacShell/liquidglass.frag`, fading in from the inside.
Pass order is Z order, so other windows and the Dock cover the ring correctly. The ring is drawn in the same frame as the window,
so it follows moving, resizing and fading windows without lag. Whenever a frame damages anything inside the window, the whole
window box is redrawn, so the copy never contains stale pixels.

## Safety: a plugin for another Hyprland build can take the session down
- `macshell-glass-plugin load` (run by the autostart) loads only if the plugin's stamp (Hyprland version line plus a hash of the
  installed Hyprland/hyprutils/aquamarine headers) matches the installed Hyprland **and** the running compositor is the installed
  build. If the stamp differs it rebuilds first (`nice`, at most 4 jobs). A build that lost to a running package update or to low memory is tried up to three times.
- If the rebuild fails nothing is loaded and a notification says why (through Hyprland itself while no notification daemon is up).
  `macshell-glass-plugin status` and the doctor repeat the reason until a build succeeds; the compiler output is in `last.log`.
  "changed its plugin API" means the plugin source is too old for this Hyprland: `macshell-update`.
- The plugin itself refuses to load when its compile-time ABI hash differs from the compositor's (clean "API version mismatch").
- Not loaded means: the blur-free terminal glass stays (rim, rounding, hairline), configured in the `else` branch of the generated
  `macshell.lua`.
- The installer never loads or unloads anything in a running session.

## Settings (`hl.config`, only valid once the plugin is loaded)
```lua
if hl.plugin and hl.plugin.termglass ~= nil then
    hl.config({ plugin = { termglass = {
        classes    = "^(kitty|dev\\.noctalia\\.luciole)$", -- windows that get the edge (regex on the app id)
        radius     = 18,    -- logical px, keep equal to the window rounding
        ring       = 12,    -- width of the refracting edge
        thickness  = 14,    -- how strongly the edge lens squeezes the backdrop toward the edge
        blur       = 40,    -- frost radius over the whole window in logical px, 0 = no frost, sharp edge lens
        dispersion = 0.025,
        tint       = 0.4,
        rim        = 0.35,
        dark       = 1.0,   -- 1 = dark acrylic tint, 0 = light
        downscale  = 2,     -- snapshot resolution divider, 1 = full (4x the VRAM)
    } } })
end
```

## Own config instead of the generated block
If your Hyprland config is not the one the installer writes (for example `custom/hyprland.lua`), add the same lines yourself:
```lua
hl.on("hyprland.start", function() hl.exec_cmd("bash ~/.local/bin/macshell-glass-plugin load") end)
```
and put the `hl.plugin.termglass` block above next to your window rules (rounding 18 for the same classes).

## Known limits
- While a window is closing, Hyprland draws it from a snapshot without decorations: the ring disappears when the close animation
  starts, the window fades out without it.
- Untested: a lower window that overlaps only a corner of the terminal while the damage is small and elsewhere in the window
  (the whole-box damage is added while Hyprland builds the pass; whether Hyprland then still redraws that lower window is not verified).
- Unloading the plugin frees its GL objects (program, VAO, textures, FBOs), though `hl.plugin.termglass` may stay set until the next login.
- Monitor rotation/transform is not handled.
- Fullscreen windows (covering the whole monitor) get no ring.
- Tested on a second monitor with an offset (nested `test/edge-map.sh`); not tested: fractional scaling, HDR / fp16 framebuffers.
- Optional pacman hook (rebuild right after a Hyprland update instead of at the next login): run
  `macshell-glass-plugin build` from a PostTransaction hook for `hyprland`, `hyprutils`, `aquamarine`, `hyprgraphics`.

## Tests (private nested Hyprland via `hypr-test`, never the live session)
- `test/edge-map.sh [termglass.so]`: decodes which backdrop pixel the edge shows on all four edges, downscale 1 and 2, on an
  offset monitor; fails on a mirrored strip or a sample from the wrong place.
- `test/nested-shots.sh`: screenshots and damage checks.

## Build by hand
```
cmake -S contrib/hypr-terminal-glass -B /tmp/tg -DCMAKE_BUILD_TYPE=Release && cmake --build /tmp/tg
```
