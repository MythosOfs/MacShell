#!/bin/bash
# MacPreview headless E2E on a private stack: mutter --headless -> nested Hyprland (one 1440x900 output),
# own runtime dir, dbus, isolated XDG_CONFIG_HOME, a real photo wallpaper behind the translucent window.
# Captures dark/light: Fit, 400 % zoom + pan, Info popover, Empty; measures cold start and peak RSS; checks
# that closing the window ends the process and leaves no QML errors.
# Shots go to $MP_KEEP. Usage: TMPDIR=/tmp TMP=/tmp gpu-job --shared bash tests/e2e/macpreview-shots.sh
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; F="$L/result.txt"; S="$W/shots"; mkdir -p "$S" "$L"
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

mkfifo "$W/vp"; "$W/vptr" 1440 900 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
vpt() { echo "$1" >&7; }
move() { vpt "move $1 $2"; sleep 0.12; }
click() { move "$1" "$2"; vpt click; sleep 0.35; }

set_dark() {
  printf '{"accent": "#0a84ff", "darkMode": %s, "fontFamily": "Open Runde"}\n' "$1" > "$XDG_CONFIG_HOME/macbar/settings.json"
  sleep 0.9
}

geo() {
  python3 -I - "$L/clients.json" << 'PY'
import json, sys
try:
    cs = json.load(open(sys.argv[1]))
except Exception:
    cs = []
c = [x for x in cs if x.get("title") == "Preview"]
if not c:
    print("")
else:
    (x, y), (w, h) = c[0]["at"], c[0]["size"]
    print(f"{x} {y} {w} {h}")
PY
}

wait_win() {
  local pid="$1" t0 t1
  t0=$(date +%s%N)
  for _ in $(seq 300); do
    hyprctl -j clients > "$L/clients.json" 2> /dev/null || true
    if [ -n "$(geo)" ]; then
      t1=$(date +%s%N); echo $(( (t1 - t0) / 1000000 )); return 0
    fi
    sleep 0.05
  done
  echo "-1"; return 1
}

quit_app() {
  local pid="$1"
  wtype -k q
  for _ in $(seq 100); do kill -0 "$pid" 2> /dev/null || return 0; sleep 0.05; done
  return 1
}

monitor_rss() {
  local pid="$1" out="$2"
  ( peak=0; while kill -0 "$pid" 2> /dev/null; do
      v=$(awk '/VmHWM/ {print $2}' "/proc/$pid/status" 2> /dev/null || true)
      [ -n "$v" ] && [ "$v" -gt "$peak" ] && peak=$v
      sleep 0.05
    done; echo "$peak" > "$out" ) &
}

start_app() {
  local tag="$1"; shift
  env MACPREVIEW_FILE="$1" qs -p "$XDG_CONFIG_HOME/quickshell/MacPreview" "${@:2}" > "$L/qs-$tag.log" 2>&1 &
  QS=$!
  monitor_rss "$QS" "$L/rss-$tag.txt"
  local ms; ms=$(wait_win "$QS")
  note "startup-$tag-ms $ms"
  sleep 0.5
  local sel='window = "title:^(Preview)$"'
  hyprctl dispatch 'hl.dsp.window.float({ action = "enable", ' "$sel" ' })' > /dev/null 2>&1 || true
  hyprctl dispatch 'hl.dsp.window.set_prop({ prop = "border_size", value = "0", ' "$sel" ' })' > /dev/null 2>&1 || true
  hyprctl dispatch 'hl.dsp.window.set_prop({ prop = "rounding", value = "18", ' "$sel" ' })' > /dev/null 2>&1 || true
  hyprctl dispatch 'hl.dsp.window.resize({ x = 1100, y = 700, "exact", ' "$sel" ' })' > /dev/null 2>&1 || true
  hyprctl dispatch 'hl.dsp.window.center({ ' "$sel" ' })' > /dev/null 2>&1 || true
  sleep 0.5
  hyprctl -j clients > "$L/clients.json"
  read -r WX WY WW WH <<< "$(geo)"
  if [ -z "$WX" ]; then echo "FAIL window not mapped ($tag)" >> "$F"; fails=$((fails + 1)); return 1; fi
  note "window-$tag ${WW}x${WH} at $WX,$WY"
  expect "window is 1100x700 ($tag)" "${WW}x${WH}" "1100x700"
}

crop_shot() {
  local name="$1"
  sleep "${2:-0.3}"
  grim -g "$WX,$WY ${WW}x${WH}" "$S/$name.png"
}

zoom400() {
  local pillx pctx pcty menux menuy
  pillx=$(( WX + (WW - 363) / 2 ))
  pctx=$(( pillx + 326 ))
  pcty=$(( WY + WH - 34 ))
  move $(( WX + WW / 2 )) $(( WY + WH / 2 ))
  click "$pctx" "$pcty"
  sleep 0.3
  menux=$(( pillx + 231 ))
  menuy=$(( WY + WH - 246 ))
  click $(( menux + 66 )) $(( menuy + 160 ))
  sleep 0.7
}

pan_image() {
  local cx=$(( WX + WW / 2 )) cy=$(( WY + WH / 2 ))
  move "$cx" "$cy"
  vpt press; sleep 0.1
  for i in $(seq 1 12); do vpt "move $(( cx - i * 8 )) $(( cy - i * 5 ))"; sleep 0.03; done
  vpt release; sleep 0.6
}

# ── run 1: env file, dark + live light switch, zoom/pan/info ──
set_dark true
start_app main "$W/imgs/01-photo.png"
move $(( WX + WW / 2 )) $(( WY + WH / 2 ))
crop_shot macpreview-dark-fit 0.5

zoom400
pan_image
move $(( WX + 24 )) $(( WY + 78 ))
crop_shot macpreview-dark-zoom400-pan 0.4

move $(( WX + WW / 2 )) $(( WY + WH / 2 ))
wtype -k Right; sleep 0.8
wtype -k i; sleep 1.2
crop_shot macpreview-dark-info 0.4
wtype -k i; sleep 0.4

set_dark false
move $(( WX + WW / 2 )) $(( WY + WH / 2 ))
crop_shot macpreview-light-fit 0.5

zoom400
pan_image
move $(( WX + 24 )) $(( WY + 78 ))
crop_shot macpreview-light-zoom400-pan 0.4

move $(( WX + WW / 2 )) $(( WY + WH / 2 ))
wtype -k i; sleep 1.0
crop_shot macpreview-light-info 0.4
wtype -k i; sleep 0.3

expect "quit ends the process (run 1)" "$(quit_app "$QS" && echo yes || echo no)" yes
sleep 0.4
hyprctl -j clients > "$L/clients.json"
expect "no window left after quit" "$(python3 -I -c 'import json,sys; print(sum(1 for c in json.load(open(sys.argv[1])) if c.get("title")=="Preview"))' "$L/clients.json")" 0
sleep 0.2; RSS1=$(cat "$L/rss-main.txt" 2>/dev/null || echo 999999)
note "peak-rss-kb-main $RSS1"
expect "peak RSS under 300 MB" "$([ "${RSS1:-999999}" -lt 307200 ] && echo yes || echo no)" yes
expect "run 1 log has no QML errors" "$(grep -cE '(PreviewCanvas|PreviewToolbar|ZoomPill|InfoPopover|shell)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot|is not a function|Error)' "$L/qs-main.log" || true)" 0

# ── run 2: empty state dark + light ──
set_dark true
start_app empty ""
move $(( WX + WW / 2 )) $(( WY + WH / 2 ))
crop_shot macpreview-dark-empty 0.5
set_dark false
move $(( WX + WW / 2 )) $(( WY + WH / 2 ))
crop_shot macpreview-light-empty 0.5
expect "quit ends the process (empty)" "$(quit_app "$QS" && echo yes || echo no)" yes
sleep 0.2; RSS2=$(cat "$L/rss-empty.txt" 2>/dev/null || echo 999999)
note "peak-rss-kb-empty $RSS2"

# ── run 3: animated GIF + Space pause ──
env MACPREVIEW_FILE="$W/imgs/03-anim.gif" qs -p "$XDG_CONFIG_HOME/quickshell/MacPreview" > "$L/qs-cli.log" 2>&1 &
QS=$!
monitor_rss "$QS" "$L/rss-cli.txt"
CLI_MS=$(wait_win "$QS")
note "startup-cli-ms $CLI_MS"
sleep 0.8
move $(( WX + WW / 2 )) $(( WY + WH / 2 ))
wtype -k space; sleep 0.4
crop_shot macpreview-cli-gif-paused 0.3
expect "quit ends the process (gif)" "$(quit_app "$QS" && echo yes || echo no)" yes
sleep 0.2; RSS3=$(cat "$L/rss-cli.txt" 2>/dev/null || echo 999999)
note "peak-rss-kb-cli $RSS3"
expect "run 3 log has no QML errors" "$(grep -cE '(PreviewCanvas|PreviewToolbar|ZoomPill|InfoPopover|shell)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot|is not a function|Error)' "$L/qs-cli.log" || true)" 0

for f in macpreview-dark-fit macpreview-dark-zoom400-pan macpreview-dark-info macpreview-dark-empty \
         macpreview-light-fit macpreview-light-zoom400-pan macpreview-light-info macpreview-light-empty; do
  [ -s "$S/$f.png" ] && echo "ok   screenshot $f" >> "$F" || echo "FAIL screenshot $f" >> "$F"
done
cat "$F"
exit $((fails > 0))
fi

SRC=$(cd "${1:-$H/../../MacPreview}" && pwd)
REPO=$(cd "$SRC/.." && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim awww awww-daemon dbus-run-session setsid gcc wayland-scanner pkg-config python3; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
OUT="${MP_KEEP:-$HOME/.config/orca/chat-scratch/a58428f8f44bd0d198a083c27c646351/item610-w1-shots}"
W=$(mktemp -d /tmp/macpreview.XXXXXX); R=$(mktemp -d /tmp/macpreview-run.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    mkdir -p "$OUT"
    [ -d "$W/shots" ] && cp -a "$W/shots/." "$OUT/" 2> /dev/null
    [ -d "$W/log" ] && mkdir -p "$OUT/log" && cp -a "$W/log/." "$OUT/log/" 2> /dev/null
    [ -e "$W" ] && rm -rf "$W"; [ -e "$R" ] && rm -rf "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus" "$W/imgs"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber spd-say; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in nmcli bluetoothctl; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
printf '#include <sys/prctl.h>\n__attribute__((constructor)) static void nodump(void) { prctl(PR_SET_DUMPABLE, 0); }\n' > "$W/nodump.c"
gcc -shared -fPIC -o "$W/nodump.so" "$W/nodump.c"
printf '#!/bin/sh\nLD_PRELOAD="%s" exec /usr/bin/qs "$@"\n' "$W/nodump.so" > "$W/stubs/qs"
chmod +x "$W/stubs/"*
sed -n '/^cat > "\$W\/vp.xml"/,/^EOF$/p' "$H/bar-focus.sh" | sed '1d;$d' > "$W/vp.xml"
wayland-scanner client-header "$W/vp.xml" "$W/vp.h" && wayland-scanner private-code "$W/vp.xml" "$W/vp.c"
gcc -O2 -I"$W" -o "$W/vptr" "$H/vptr.c" "$W/vp.c" $(pkg-config --cflags --libs wayland-client)

Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macbar" "$C/macdock"
cp -a "$SRC" "$C/quickshell/MacPreview"
cp -a "$REPO/shared" "$C/quickshell/shared"

python3 -I - "$W" << 'PY'
import math, sys
from pathlib import Path
from PIL import Image, ImageDraw
wdir = Path(sys.argv[1])
imgs = wdir / "imgs"
w, h = 1440, 900
wall = Image.new("RGB", (w, h))
d = ImageDraw.Draw(wall)
for y in range(h):
    t = y / h
    d.line([(0, y), (w, y)], fill=(int(18 + 80 * (1 - t)), int(36 + 120 * (1 - t)), int(86 + 150 * (1 - t))))
for i in range(1800):
    x = (i * 7919) % w; y = h // 2 + (i * 104729) % (h // 2); r = 10 + (i * 31) % 70
    d.ellipse([x - r, y - r, x + r, y + r], fill=(20 + (i * 13) % 80, 90 + (i * 17) % 110, 30 + (i * 11) % 90))
d.ellipse([w * 0.74 - 140, 120, w * 0.74 + 140, 400], fill=(255, 214, 140))
wall.save(wdir / "wall.jpg", quality=90)

p = Image.new("RGB", (1200, 800))
pd = ImageDraw.Draw(p)
for y in range(800):
    for x in range(0, 1200, 8):
        pd.line([(x, y), (x + 7, y)], fill=(int(30 + 180 * x / 1200), int(60 + 120 * y / 800), int(200 - 130 * x / 1200)))
for i in range(0, 1200, 100):
    pd.line([(i, 0), (i, 800)], fill=(255, 255, 255), width=3)
for j in range(0, 800, 100):
    pd.line([(0, j), (1200, j)], fill=(20, 20, 20), width=3)
pd.ellipse([420, 220, 780, 580], outline=(255, 230, 60), width=14)
p.save(imgs / "01-photo.png")

j = Image.new("RGB", (900, 600), (190, 120, 70))
jd = ImageDraw.Draw(j)
for i in range(0, 900, 45):
    jd.line([(i, 0), (900 - i, 600)], fill=(240, 220, 180), width=4)
ex = Image.Exif()
ex[0x010F] = "MacPreviewCam"
ex[0x0110] = "Test 1"
ex[0x0132] = "2026:02:03 04:05:06"
j.save(imgs / "02-exif.jpg", exif=ex)

frames = []
for k in range(4):
    fr = Image.new("RGB", (400, 300), (30 + k * 50, 80, 160 - k * 30))
    fd = ImageDraw.Draw(fr)
    fd.ellipse([40 + k * 70, 80, 160 + k * 70, 200], fill=(255, 200, 60))
    frames.append(fr)
frames[0].save(imgs / "03-anim.gif", save_all=True, append_images=frames[1:], duration=180, loop=0)

(imgs / "04-vector.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300"><rect width="400" height="300" fill="#2d6cdf"/><circle cx="200" cy="150" r="90" fill="#ffd45e"/></svg>')
PY

cat > "$C/macdock/settings.json" << EOF
{"wallpaperPath": "$W/wall.jpg", "hideMode": "never", "showThumbs": false}
EOF
printf '{"accent": "#0a84ff", "darkMode": true, "fontFamily": "Open Runde"}\n' > "$C/macbar/settings.json"
cat > "$W/hypr.lua" << 'EOF'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "1440x900@60", position = "0x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true } })
hl.animation({ leaf = "windows", enabled = false })
EOF
cat > "$W/bus.conf" << EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF
set +e
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/macpreview-shots.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
