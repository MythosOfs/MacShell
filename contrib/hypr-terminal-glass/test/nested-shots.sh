#!/bin/bash
# Black-box check in a private nested Hyprland (hypr-test: mutter headless, never touches the live session):
# builds the plugin, installs MacShell into a throwaway HOME for each variant (basis = plain transparency, a = --terminal-glass,
# c = --glass-plugin), takes an edge screenshot of a scrolling kitty window over a checkerboard, and compares an incremental-damage
# frame with a forced full redraw (plugin variant must show no difference). Usage: nested-shots.sh <outdir>
set -eu
REPO=$(cd "$(dirname "$0")/../../.." && pwd); OUT=$(realpath -m "${1:?outdir}"); W=$(mktemp -d); mkdir -p "$OUT"
export HYPR_TEST_CONF="$W/hyprland.lua" XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
trap 'pkill -f "^kitty --class gh_" 2>/dev/null || true; hypr-test stop >/dev/null 2>&1 || true; rm -rf "$W"' EXIT
python3 - "$W/wall.png" <<'PY'
import sys
from PIL import Image, ImageDraw
im = Image.new('RGB', (1280, 720)); d = ImageDraw.Draw(im)
cols = [(230, 90, 60), (40, 170, 200), (240, 200, 60), (120, 60, 200)]
for y in range(0, 720, 40):
    for x in range(0, 1280, 40):
        d.rectangle([x, y, x + 39, y + 39], fill=cols[((x // 40) + (y // 40) * 2) % 4] if (x // 40 + y // 40) % 2 == 0 else (235, 235, 235))
im.save(sys.argv[1])
PY
printf 'i=0; while :; do i=$((i+1)); printf "%%s\\n" "line $i  the quick brown fox 0123456789 abcdefghijklmnopqrstuvwxyz"; sleep 0.016; done\n' > "$W/scroll.sh"
variant() { # variant <basis|a|c> -> $W/glass.lua: the block install.sh really generates, with the test class added
    local h="$W/home-$1"; mkdir -p "$h/.config/kitty"
    case $1 in basis) : > "$W/glass.lua"; return ;; a) set -- a --terminal-glass ;; c) set -- c --glass-plugin ;; esac
    env -i HOME="$h" PATH=/usr/bin:/bin TERM=dumb bash "$REPO/install.sh" -y --no-deps --no-services --no-start --no-verify --no-gui --no-lock --local --from-dir "$REPO" "$2" >/dev/null 2>&1
    python3 - "$h/.config/hypr/macshell.lua" "$W/glass.lua" "$h/.local/share/macshell/glass-plugin" <<'PY'
import sys
s = open(sys.argv[1]).read(); i = s.index('-- Liquid Glass look for the terminal'); j = s.index('-- <<< MacShell module <<<')
b = s[i:j].replace('^(kitty', '^(kitty|gh_term').replace('^(kitty|gh_term)$', '^(kitty|gh_term)$')
b = b.replace('hl.exec_cmd("bash ', 'hl.exec_cmd("env MACSHELL_GLASS_HOME=%s bash ' % sys.argv[3])
open(sys.argv[2], 'w').write(b)
PY
}
cat > "$W/hyprland.lua" <<EOL
hl.config({ decoration = { blur = { enabled = false } } })
hl.window_rule({ name = "g-b", match = { class = "^(gh_back)\$" }, float = true, size = {1280,720} })
hl.window_rule({ name = "g-t", match = { class = "^(gh_term)\$" }, float = true, size = {300,160} })
dofile("$W/glass.lua")
EOL
nest() {
    HYPRLAND_INSTANCE_SIGNATURE=$(cat "$XDG_RUNTIME_DIR/hypr-test/signature")
    export HYPRLAND_INSTANCE_SIGNATURE
    WAYLAND_DISPLAY=$(sed -n 2p "$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/hyprland.lock")
    export WAYLAND_DISPLAY
}
for v in basis a c; do
    variant $v
    hypr-test stop >/dev/null 2>&1; sleep 2; hypr-test start >&2; sleep 8; nest
    [ $v = c ] && { hyprctl plugin list | grep -q '^Plugin termglass' || { echo "FAIL: plugin not loaded"; exit 1; }; }
    pkill -f '^kitty --class gh_' || true; sleep 0.3
    kitty --class gh_back -o background=#20242c -o background_image="$W/wall.png" -o background_image_layout=scaled -o background_opacity=1 -o confirm_os_window_close=0 sleep 3600 >/dev/null 2>&1 &
    sleep 1.5
    kitty --class gh_term -o background_opacity=0.7 -o confirm_os_window_close=0 -o background=#17191b -o foreground=#e6e6e6 sh "$W/scroll.sh" >/dev/null 2>&1 &
    sleep 2.5
    hyprctl eval 'hl.dispatch(hl.dsp.window.move({x=0,y=0,window="class:gh_back"}))' >/dev/null
    hyprctl eval 'hl.dispatch(hl.dsp.window.resize({x=300,y=160,relative=false,window="class:gh_term"}))' >/dev/null
    hyprctl eval 'hl.dispatch(hl.dsp.window.move({x=230,y=150,window="class:gh_term"}))' >/dev/null
    sleep 2; pkill -STOP -f "$W/scroll.sh"
    grim -o WAYLAND-1 "$OUT/edge-$v.png"
    if [ $v = c ]; then
        hyprctl reload >/dev/null; sleep 1.5; grim -o WAYLAND-1 "$W/full.png"
        python3 -W ignore - "$OUT/edge-c.png" "$W/full.png" <<'PY'
import sys
from PIL import Image, ImageChops
a, b = (Image.open(p).convert('RGB').crop((440, 280, 1080, 640)) for p in sys.argv[1:3])
bad = sum(1 for p in ImageChops.difference(a, b).getdata() if max(p) > 6)
print("damage check: pixels differing between incremental and full redraw:", bad)
sys.exit(1 if bad > 200 else 0)
PY
    fi
    pkill -CONT -f "$W/scroll.sh" || true
done
python3 - "$OUT" <<'PY'
import sys
from PIL import Image, ImageDraw
o = sys.argv[1]; g = Image.new('RGB', (1440, 360))
for i, (v, n) in enumerate([('basis', 'Basis'), ('a', 'A: blur-free'), ('c', 'C: plugin')]):
    im = Image.open(f'{o}/edge-{v}.png').crop((440, 280, 600, 400)).resize((480, 360), Image.NEAREST)
    ImageDraw.Draw(im).text((6, 6), n, fill=(255, 0, 0)); g.paste(im, (i * 480, 0))
g.save(f'{o}/edge-grid.png'); print("wrote", f'{o}/edge-grid.png')
PY
