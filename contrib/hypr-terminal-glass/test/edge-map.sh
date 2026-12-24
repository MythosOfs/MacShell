#!/bin/bash
# Black-box check in a private nested Hyprland (hypr-test, never touches the live session): does the rim refract exactly the
# backdrop behind it? The backdrop encodes each pixel's distance from the nearest terminal edge in its colour (R = 24 + 6 * dx,
# G = 24 + 6 * dy, clamped, so a sample from far away saturates instead of wrapping; B = 255 so the ring's coverage can be divided
# out), the terminal is opaque black, the plugin runs with tint, light edge, dispersion and frost off, and the ring pixels 1..3 px
# inside each edge (the outermost one blends with the terminal's antialiased edge), 25 px from a corner, are decoded back to the
# backdrop pixel they show, averaged over 9 pixels along the edge.
# Pass: on all four edges the sample lies 0..ring px inward along the edge normal, at most 1 px off along the edge, and never
# moves back outward deeper into the ring (no mirrored strip). Runs on a second monitor at x = 1280 with downscale 1
# and 2. Usage: edge-map.sh [termglass.so] (default: build from this checkout)
set -eu
DIR=$(cd "$(dirname "$0")/.." && pwd); W=$(mktemp -d); SO=${1:-}
export HYPR_TEST_CONF="$W/hyprland.lua" XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
# hypr-test stop sends SIGTERM only: wait until this config's instance is really gone, so the next start gets a fresh one
nest_stop() { hypr-test stop >/dev/null 2>&1; for _ in $(seq 50); do pgrep -f "^Hyprland -c $HYPR_TEST_CONF\$" >/dev/null || return 0; sleep 0.2; done; pkill -9 -f "^Hyprland -c $HYPR_TEST_CONF\$"; }
trap 'pkill -f "^kitty --class gm_" || true; nest_stop || true; rm -rf "$W"' EXIT
[ -n "$SO" ] || { cmake -S "$DIR" -B "$W/b" -DCMAKE_BUILD_TYPE=Release >/dev/null && cmake --build "$W/b" >/dev/null; SO="$W/b/termglass.so"; }
python3 -I - "$W/code.png" <<'PY'
import sys
from PIL import Image
L, T, R, B = 290, 280, 489, 459                     # terminal box on HEADLESS-1
near = lambda v, lo, hi: v - lo if v < (lo + hi) / 2 else hi - v
im = Image.new('RGB', (1280, 720)); px = im.load()
for y in range(720):
    for x in range(1280):
        px[x, y] = (max(0, min(255, 24 + 6 * near(x, L, R))), max(0, min(255, 24 + 6 * near(y, T, B))), 255)
im.save(sys.argv[1])
PY
cat > "$W/hyprland.lua" <<'EOL'
hl.config({ decoration = { blur = { enabled = false }, shadow = { enabled = false } }, animations = { enabled = false } })
hl.monitor({ output = "WAYLAND-1", mode = "1280x720", position = "0x0", scale = 1 })
hl.monitor({ output = "HEADLESS-1", mode = "1920x1080", position = "1280x0", scale = 1 })
hl.window_rule({ name = "gm-b", match = { class = "^(gm_back)$" }, float = true, border_size = 0, rounding = 0 })
hl.window_rule({ name = "gm-t", match = { class = "^(gm_term)$" }, float = true, border_size = 0, rounding = 18 })
EOL
fail=0
for ds in 1 2; do
    nest_stop; hypr-test start >/dev/null || { echo "edge map: nested Hyprland did not start"; exit 1; }; sleep 3
    HYPRLAND_INSTANCE_SIGNATURE=$(cat "$XDG_RUNTIME_DIR/hypr-test/signature")
    export HYPRLAND_INSTANCE_SIGNATURE
    WAYLAND_DISPLAY=$(sed -n 2p "$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/hyprland.lock")
    export WAYLAND_DISPLAY
    export KITTY_CACHE_DIRECTORY="$W/kitty-$ds"   # kitty restores the last window state from here: a maximized gm_term cannot be resized
    cp "$SO" "$W/tg-$ds.so"; hyprctl plugin load "$W/tg-$ds.so" >/dev/null
    hyprctl eval "hl.config({ plugin = { termglass = { classes = '^(gm_term)\$', tint = 0, rim = 0, dispersion = 0, downscale = $ds } } })" >/dev/null
    hyprctl eval "hl.config({ plugin = { termglass = { blur = 0 } } })" >/dev/null || true   # frost off (a build without it rejects the key)
    hyprctl eval 'hl.dispatch(hl.dsp.focus({monitor="HEADLESS-1"}))' >/dev/null
    kitty --class gm_back -o background_image="$W/code.png" -o background_image_layout=clamped -o window_padding_width=0 -o confirm_os_window_close=0 sleep 600 >/dev/null 2>&1 &
    sleep 1.5
    kitty --class gm_term -o background_opacity=1 -o background=#000000 -o confirm_os_window_close=0 sleep 600 >/dev/null 2>&1 &
    sleep 2
    for c in 'resize({x=1200,y=700,relative=false,window="class:gm_back"})' 'move({x=1280,y=0,window="class:gm_back"})' \
             'resize({x=200,y=180,relative=false,window="class:gm_term"})' 'move({x=1570,y=280,window="class:gm_term"})'; do
        hyprctl eval "hl.dispatch(hl.dsp.window.$c)" >/dev/null
    done
    hyprctl eval 'hl.dispatch(hl.dsp.focus({window="class:gm_term"}))' >/dev/null; sleep 1.5
    grim -o HEADLESS-1 "$W/shot-$ds.png"
    python3 -I - "$W/shot-$ds.png" "$ds" <<'PY' || fail=1
import sys
from PIL import Image
px = Image.open(sys.argv[1]).convert('RGB').load()
L, T, R, B, RING = 290, 280, 489, 459, 12          # terminal box on HEADLESS-1, default ring width
def dec(x, y, lift=5.1):   # (dx, dy) of the backdrop pixel shown at (x, y): ring = coverage * (backdrop + 0.020 light) over black
    r, g, b = px[x, y]
    a = b / 255.0                                   # blue saturates, so it carries the coverage alone
    return (r / a - lift - 24) / 6, (g / a - lift - 24) / 6
errs = []
if dec(L - 3, T + 25, 0) != (-3, 25): errs.append('backdrop does not decode outside the window: %s' % (dec(L - 3, T + 25, 0),))
# edge name, pixel at depth t and offset k along the edge, (inward depth, offset along the edge) of the decoded sample
edges = {'left':   (lambda t, k: (L + t, T + 25 + k), lambda dx, dy: (dx, dy - 25)),
         'right':  (lambda t, k: (R - t, T + 25 + k), lambda dx, dy: (dx, dy - 25)),
         'top':    (lambda t, k: (L + 25 + k, T + t), lambda dx, dy: (dy, dx - 25)),
         'bottom': (lambda t, k: (L + 25 + k, B - t), lambda dx, dy: (dy, dx - 25))}
for name, (at, rel) in edges.items():
    depths = []
    for t in (1, 2, 3):
        ds = [rel(*dec(*at(t, k))) for k in range(-4, 5)]
        d = sum(v[0] for v in ds) / 9; side = sum(v[1] - k for v, k in zip(ds, range(-4, 5))) / 9
        depths.append(round(d, 1))
        if not (-0.5 <= d <= RING) or abs(side) > 1: errs.append('%s edge t=%d shows the backdrop %+.1f px inward, %+.1f px along the edge' % (name, t, d, side))
    if any(b < a - 0.2 for a, b in zip(depths, depths[1:])) or depths[2] < depths[0] + 1: errs.append('%s edge mirrored: depths %s' % (name, depths))
    print('downscale %s %-6s edge: sample depth for t=1..3 -> %s' % (sys.argv[2], name, depths))
for e in errs: print('FAIL:', e)
sys.exit(1 if errs else 0)
PY
    pkill -f '^kitty --class gm_' || true
done
[ $fail = 0 ] && echo "edge map: ok" || { echo "edge map: FAIL"; exit 1; }
