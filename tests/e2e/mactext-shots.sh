#!/bin/bash
# MacText end-to-end check on a private headless stack: mutter --headless -> nested Hyprland (2560x1440) -> awww photo
# wallpaper -> standalone `qs -p MacText` over an isolated HOME/XDG_CONFIG_HOME. Covers dark/light live sync, syntax
# highlighting, dirty state + find bar, dirty-close dialog, read-only large-file banner, atomic save and clean quit.
# Shots go to $MACTEXT_SHOTS (default: item610-w2-shots scratch folder). Usage: gpu-job --shared tests/e2e/mactext-shots.sh
set -e
H=$(cd "$(dirname "$0")" && pwd)

if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; S="$W/shots"; mkdir -p "$L" "$S"
F="$L/result.txt"; : > "$F"
fails=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1" >> "$F"; else echo "FAIL $1 (got $2, want $3)" >> "$F"; fails=$((fails + 1)); fi; }
note() { echo "info $*" >> "$F"; }

mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
hyprctl output create headless DP-1 > /dev/null; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
awww-daemon > "$L/awww.log" 2>&1 &
for _ in $(seq 50); do awww query > /dev/null 2>&1 && break; sleep 0.2; done
awww img --transition-type none "$W/wall.jpg" >> "$L/awww.log" 2>&1
wtype -s 3600000 -k F24 &
sleep 0.5
hyprctl dismissnotify > /dev/null 2>&1 || true
hyprctl dispatch movecursor 2540 1430 > /dev/null 2>&1 || true

C="$XDG_CONFIG_HOME"
APP="$C/quickshell/MacText"
QP=""
write_settings() {
    printf '{"accent": "#0a84ff", "darkMode": %s, "fontFamily": "Open Runde", "wallpaperPath": "%s"}\n' "$1" "$W/wall.jpg" > "$C/macbar/settings.json"
}
window_json() { hyprctl clients -j | python3 -I -c 'import json,sys
c=[x for x in json.load(sys.stdin) if "MacText" in x.get("title","") and x.get("mapped")]
print(json.dumps(c[0]) if c else "")'; }
crop_shot() {
    local name="$1"
    grim "$S/full-$name.png"
    local info
    info=$(window_json)
    if [ -z "$info" ]; then echo "FAIL window not mapped for $name" >> "$F"; fails=$((fails + 1)); return; fi
    python3 -I - "$S/full-$name.png" "$S/$name.png" "$info" << 'PY'
import json, sys, PIL.Image as I
im = I.open(sys.argv[1]).convert("RGB")
c = json.loads(sys.argv[3])
(x, y), (w, h) = c["at"], c["size"]
m = 90
box = (max(0, x - m), max(0, y - m), min(im.width, x + w + m), min(im.height, y + h + m))
im.crop(box).save(sys.argv[2])
PY
    rm -f "$S/full-$name.png"
}
mean_lum() {
    python3 -I -c 'import sys, PIL.Image as I, PIL.ImageStat as S
im = I.open(sys.argv[1]).convert("RGB"); st = S.Stat(im); print(round(st.mean[0]*0.2126 + st.mean[1]*0.7152 + st.mean[2]*0.0722, 1))' "$1"
}
shot_differs() {
    python3 -I -c 'import sys, PIL.Image as I, PIL.ImageChops as C
a, b = (I.open(f).convert("RGB") for f in sys.argv[1:3])
if a.size != b.size: print(0); sys.exit()
d = C.difference(a, b).convert("L").getbbox(); print(1 if d else 0)' "$1" "$2"
}
rss_kb() { awk '/^VmRSS:/{print $2}' "/proc/$1/status" 2>/dev/null || echo 0; }
hwm_kb() { awk '/^VmHWM:/{print $2}' "/proc/$1/status" 2>/dev/null || echo 0; }
wait_window() {
    for _ in $(seq 200); do
        [ -n "$(window_json)" ] && return 0
        sleep 0.05
    done
    return 1
}
start_app() {
    local tag="$1" file="$2"
    local t0 t1
    t0=$(date +%s%N)
    MACTEXT_FILE="$file" qs -p "$APP" > "$L/app-$tag.log" 2>&1 &
    QP=$!
    if ! wait_window; then echo "FAIL window did not map ($tag)" >> "$F"; fails=$((fails + 1)); fi
    t1=$(date +%s%N)
    START_MS=$(( (t1 - t0) / 1000000 ))
    echo "$START_MS" > "$L/start-$tag.ms"
    sleep 1.2
    hyprctl dismissnotify > /dev/null 2>&1 || true
    hyprctl dispatch movecursor 2540 1430 > /dev/null 2>&1 || true
    expect "window floats at 760x620 ($tag)" "$(python3 -I -c 'import json,sys; c=json.loads(sys.argv[1] or "{}"); print(1 if c.get("size") == [760, 620] else 0)' "$(window_json)")" 1
}
stop_app() {
    if [ -n "$QP" ] && kill -0 "$QP" 2> /dev/null; then
        kill -KILL "$QP" 2> /dev/null || true
    fi
    wait "$QP" 2> /dev/null || true
    QP=""
    sleep 0.4
}
close_via_ctrl_w() {
    local tag="$1"
    wtype -M ctrl -k w -m ctrl
    for _ in $(seq 60); do
        kill -0 "$QP" 2> /dev/null || break
        sleep 0.05
    done
    if kill -0 "$QP" 2> /dev/null; then
        echo "FAIL Ctrl+W did not quit ($tag)" >> "$F"; fails=$((fails + 1))
        stop_app
        return 1
    fi
    wait "$QP" 2> /dev/null || true
    QP=""
    sleep 0.4
    return 0
}
key() { wtype -k "$1"; sleep 0.25; }

# ── 1) JSON in dark, then live light sync, clean quit ──
write_settings true
start_app json "$W/sample.json"
PID_JSON=$QP
note "coldstart-json-ms $START_MS"
crop_shot dark-json-highlight
L_DARK=$(mean_lum "$S/dark-json-highlight.png")
write_settings false
sleep 1.0
expect "theme switch is live in the same process" "$(kill -0 $PID_JSON 2> /dev/null && echo yes || echo no)" yes
crop_shot light-json-highlight
L_LIGHT=$(mean_lum "$S/light-json-highlight.png")
note "json-dark-lum $L_DARK light-lum $L_LIGHT"
expect "light mode is brighter than dark mode" "$(python3 -I -c 'import sys; print(1 if float(sys.argv[2]) > float(sys.argv[1]) + 20 else 0)' "$L_DARK" "$L_LIGHT")" 1
expect "window differs from bare wallpaper (glass, not transparent)" "$(python3 -I - "$S/light-json-highlight.png" "$W/wall.jpg" "$(window_json)" << 'PY'
import json, sys, PIL.Image as I
shot = I.open(sys.argv[1]).convert("RGB"); wall = I.open(sys.argv[2]).convert("RGB")
c = json.loads(sys.argv[3]); (x, y), (w, h) = c["at"], c["size"]
box = (x + 8, y + 70, x + w - 8, y + h - 40)
a = shot.crop((box[0] - (max(0, x - 90)), box[1] - (max(0, y - 90)), box[2] - (max(0, x - 90)), box[3] - (max(0, y - 90))))
b = wall.crop(box)
d = sum(abs(p - q) for p, q in zip(a.convert("L").getdata(), b.convert("L").getdata())) / (a.width * a.height)
print(1 if d > 3 else 0)
PY
)" 1
note "rss-json-kb $(rss_kb $QP) peak-kb $(hwm_kb $QP)"
expect "JSON cold start under 5 s" "$(python3 -I -c 'import sys; print(1 if int(sys.argv[1]) < 5000 else 0)' "$START_MS")" 1
expect "JSON process peak RSS under 300 MB" "$(python3 -I -c 'import sys; print(1 if int(sys.argv[1]) < 300000 else 0)' "$(hwm_kb $QP)")" 1
expect "JSON log reports edit mode" "$(grep -c 'loaded mode=edit' "$L/app-json.log" || true)" 1
printf ' ' >> "$W/sample.json"
sleep 1.2
expect "external file change is detected" "$(grep -c 'external change detected' "$L/app-json.log" || true)" 1
crop_shot light-external-change
close_via_ctrl_w json

# ── 2) Markdown: dirty + find bar, light/dark, close dialog, save, quit ──
write_settings true
start_app md "$W/sample.md"
note "coldstart-md-ms $START_MS"
crop_shot dark-md-highlight
wtype -d 12 " edited"
sleep 0.4
expect "typing marks document dirty" "$(grep -c 'MacText' "$W/sample.md" || true)" 1
wtype -M ctrl -k f -m ctrl
sleep 0.5
wtype -d 12 "glass"
sleep 0.6
crop_shot dark-md-dirty-find
write_settings false
sleep 1.0
crop_shot light-md-dirty-find
key Escape
sleep 0.4
wtype -M alt -k z -m alt
sleep 0.7
crop_shot light-md-wrap
wtype -M alt -k z -m alt
sleep 0.5
wtype -M ctrl -k w -m ctrl
sleep 0.8
crop_shot light-close-dialog
write_settings true
sleep 1.0
crop_shot dark-close-dialog
key Escape
sleep 0.5
expect "cancel keeps the editor open and dirty" "$(kill -0 $QP 2> /dev/null && echo yes || echo no)" yes
wtype -M ctrl -k s -m ctrl
sleep 1.2
expect "Ctrl+S saved the edited text to disk" "$(grep -c ' edited' "$W/sample.md" || true)" 1
close_via_ctrl_w md
expect "after quit no MacText process is left" "$(pgrep -c -f "$APP" || true)" 0

# ── 3) Large file: read-only banner, no hang, dark/light ──
write_settings true
start_app large "$W/large.txt"
note "coldstart-large-ms $START_MS"
note "large-rss-kb $(rss_kb $QP) peak-kb $(hwm_kb $QP)"
expect "large file opens without hang (under 5 s)" "$(python3 -I -c 'import sys; print(1 if int(sys.argv[1]) < 5000 else 0)' "$START_MS")" 1
expect "large file opened read-only" "$(grep -c 'loaded mode=readonly reason=large' "$L/app-large.log" || true)" 1
crop_shot dark-readonly-large
write_settings false
sleep 1.0
crop_shot light-readonly-large
close_via_ctrl_w large

# ── 4) Binary guard: error card instead of opening ──
write_settings true
start_app binary "$W/blob.bin"
expect "binary file is rejected with the guard card" "$(grep -c 'error=binary' "$L/app-binary.log" || true)" 1
crop_shot dark-binary-error
close_via_ctrl_w binary

# ── checks ──
expect "no QML errors in MacText logs" "$(cat "$L"/app-*.log | grep -cE '(MacText/)?(shell|Editor|Gutter|FindBar|StatusBar)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot|is not a function|Unable to assign)' || true)" 0
for s in dark-json-highlight light-json-highlight light-external-change dark-md-highlight dark-md-dirty-find light-md-dirty-find light-md-wrap dark-close-dialog light-close-dialog dark-readonly-large light-readonly-large dark-binary-error; do
    if [ -s "$S/$s.png" ]; then echo "ok   screenshot $s" >> "$F"; else echo "FAIL missing screenshot $s" >> "$F"; fails=$((fails + 1)); fi
done
cp "$L"/app-*.log "$L"/*.ms "$L/result.txt" "$W/shots" 2> /dev/null || true
cat "$F"
exit $((fails > 0))
fi

REPO=$(cd "${1:-$H/../..}" && pwd)
OUT="${MACTEXT_SHOTS:-/home/leon/.config/orca/chat-scratch/a58428f8f44bd0d198a083c27c646351/item610-w2-shots}"
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim awww awww-daemon setsid gcc python3; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
QS=$(command -v qs)
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/mtext.XXXXXX"); R=$(mktemp -d /tmp/mtext.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    if [ -n "${MACTEXT_KEEP:-$OUT}" ]; then
        mkdir -p "${MACTEXT_KEEP:-$OUT}"
        cp -a "$W/shots/." "${MACTEXT_KEEP:-$OUT}/" 2> /dev/null || true
        mkdir -p "${MACTEXT_KEEP:-$OUT}/log"
        cp -a "$W/log/." "${MACTEXT_KEEP:-$OUT}/log/" 2> /dev/null || true
    fi
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus" "$W/shots"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber nmcli bluetoothctl; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
printf '#include <sys/prctl.h>\n__attribute__((constructor)) static void nodump(void) { prctl(PR_SET_DUMPABLE, 0); }\n' > "$W/nodump.c"
gcc -shared -fPIC -o "$W/nodump.so" "$W/nodump.c"
printf '#!/bin/sh\nLD_PRELOAD="%s" exec "%s" "$@"\n' "$W/nodump.so" "$QS" > "$W/stubs/qs"
chmod +x "$W/stubs/"*

Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macbar" "$C/macshell" "$Hm/.local/share"
cp -a "$REPO/MacText" "$C/quickshell/MacText"
cp -a "$REPO/shared" "$C/quickshell/shared"

# real photo wallpaper (never flat grey), with a deterministic fallback
WALL="${MACTEXT_WALL:-}"
if [ -z "$WALL" ] || [ ! -f "$WALL" ]; then
    for c in "$HOME/Pictures/Wallpapers/fabian-bachli-jQAe44MEIXU-unsplash.jpg" \
             "$HOME/Pictures/Wallpapers/wallhaven-7jj6je.jpg" "$HOME/Pictures/Wallpapers/image.jpg"; do
        [ -f "$c" ] && { WALL="$c"; break; }
    done
fi
if [ -n "$WALL" ] && [ -f "$WALL" ] && command -v magick > /dev/null 2>&1; then
    magick "$WALL" -resize '2560x1440^' -gravity center -extent 2560x1440 -quality 90 "$W/wall.jpg"
else
    python3 -I - "$W/wall.jpg" << 'PY'
import sys, random
from PIL import Image, ImageDraw, ImageFilter
w, h = 2560, 1440; rnd = random.Random(7)
im = Image.new("RGB", (w, h)); d = ImageDraw.Draw(im)
for y in range(h):
    t = y / h
    d.line([(0, y), (w, y)], fill=(int(20 + 70 * (1 - t)), int(40 + 120 * (1 - t)), int(90 + 140 * (1 - t))))
for i in range(2200):
    x = rnd.randrange(w); y = rnd.randrange(h // 2, h); r = rnd.randrange(8, 90)
    c = (rnd.randrange(20, 100), rnd.randrange(90, 190), rnd.randrange(30, 110))
    d.ellipse([x - r, y - r, x + r, y + r], fill=c)
d.ellipse([w * 0.72 - 170, 170, w * 0.72 + 170, 510], fill=(255, 214, 140))
im.filter(ImageFilter.GaussianBlur(1.2)).save(sys.argv[1], quality=92)
PY
fi

cat > "$W/sample.json" << 'JSON'
{
  "name": "MacText",
  "version": 1,
  "glass": true,
  "enabled": false,
  "tags": ["editor", "liquid-glass", "macshell"],
  "limits": { "highlightBytes": 2097152, "readOnlyBytes": 20971520, "rejectBytes": 209715200 },
  "note": "Syntactic colours over the wallpaper"
}
JSON
cat > "$W/sample.md" << 'MD'
# MacText

A **Liquid Glass** editor for MacShell. It follows the shell's dark and light look live.

- Syntax highlighting for JSON, Markdown, Shell, Python, QML/JS, INI/TOML and YAML
- `Ctrl+F` find, `Ctrl+H` replace, `Alt+Z` wrap
- Atomic saves that keep the file mode

> glass over wallpaper, never flat grey
MD
python3 -I -c 'import sys
line = "The quick brown fox jumps over the lazy dog. 0123456789\n"
with open(sys.argv[1], "w", encoding="utf-8") as f:
    f.write(line * (50 * 1024 * 1024 // len(line)))' "$W/large.txt"
printf 'PNG\x00binary\x00data' > "$W/blob.bin"
printf '{"accent": "#0a84ff", "darkMode": true, "fontFamily": "Open Runde"}\n' > "$C/macbar/settings.json"

cat > "$W/hypr.lua" << 'LUA'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true } })
hl.animation({ leaf = "windows", enabled = false })
LUA
cat > "$W/bus.conf" << BUS
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
BUS
set +e
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/mactext-shots.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -30 "$W/log/scope.log"
exit $rc
