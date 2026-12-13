#!/bin/bash
# M27-P3 on a private stack: mutter --headless --no-x11 -> nested Hyprland (one 2560x1440 output), own runtime dir, dbus and env -i.
#   Tinted widgets: Liquid Glass vs Tinted side by side, Reduce Transparency off and on, the style picker in Settings.
#   Dock: "Minimize windows into application icon" off, 0 then 2 minimized windows as tiles, a click on a tile restores it.
#   Control Center: Edit Controls shows "Suggested" (most used, not placed), a click adds one.
# Clicks come from vptr.c (zwlr_virtual_pointer_v1 into this compositor, never uinput). Screenshots go to $M27P3_KEEP.
# Usage: gpu-job --shared tests/e2e/m27-p3.sh [MacShell dir]   (exit 0 = pass, 77 = skipped)
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; F="$L/result.txt"; S="$W/shots"; mkdir -p "$S"
fails=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1" >> "$F"; else echo "FAIL $1 (got $2, want $3)" >> "$F"; fails=$((fails + 1)); fi; }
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
awww img --transition-type none "$W/wall.png" >> "$L/awww.log" 2>&1
wtype -s 3600000 -k F24 &      # one long-lived virtual keyboard keeps the keymap stable
startqs() {
  qs -c MacShell > "$L/qs-$1.log" 2>&1 & QS=$!
  for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs-$1.log" 2> /dev/null && break; sleep 0.2; done
  sleep 6
}
startqs 1
mkfifo "$W/vp"; "$W/vptr" 2560 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
click() { echo "move $1 $2" >&7; sleep 0.1; echo click >&7; sleep 0.6; }
point() { echo "move $1 $2" >&7; sleep 0.3; }
shot() { sleep "${3:-0.4}"; grim -g "$2" "$S/$1.png"; }
full() { sleep "${2:-0.4}"; grim "$S/$1.png"; }
WG="0,40 1560x430"; DK="0,1200 2560x240"
point 2500 700

# 1) widgets: Liquid Glass | Tinted (weather, calendar, clock); Reduce Transparency off
shot widgets-tinted-rt-off "$WG" 1.5
# mean colour of the plain and the tinted weather widget: the tinted one leans to the accent (blue)
blue() { python3 -I -c '
import sys, PIL.Image as I
im = I.open(sys.argv[1]).convert("RGB"); x, y = int(sys.argv[2]), int(sys.argv[3])
px = [im.getpixel((x + i, y + j)) for i in range(0, 120, 6) for j in range(0, 60, 6)]
r = sum(p[0] for p in px) / len(px); b = sum(p[2] for p in px) / len(px); print(int(b - r > 40))' "$S/$1.png" "$2" "$3"; }
read -r WX1 WY1 WX2 WY2 <<< "${M27P3_WPROBE:-110 150 470 150}"
expect "Liquid Glass weather is not accent-washed" "$(blue widgets-tinted-rt-off "$WX1" "$WY1")" 0
expect "Tinted weather is washed with the accent" "$(blue widgets-tinted-rt-off "$WX2" "$WY2")" 1
qs -c MacShell ipc call settings pane widgets > /dev/null; full settings-widgets-style-picker 2.0
qs -c MacShell ipc call settings pane dock > /dev/null; full settings-dock-minimize-toggle 1.5
hyprctl eval 'hl.dispatch(hl.dsp.window.close({ window = "title:^(macshell Settings)$" }))' > /dev/null 2>&1; sleep 0.8

# 2) Dock with "Minimize windows into application icon" off (window previews off, so only minimized windows get a tile)
for n in 1 2 3; do
  kitty --class m27term --title "term$n" -o confirm_os_window_close=0 -o background=#2a4a7a sh -c 'sleep 600' > /dev/null 2>&1 &
  for _ in $(seq 60); do hyprctl clients -j | grep -q "\"title\": \"term$n\"" && break; sleep 0.25; done; sleep 0.4
  hyprctl eval "hl.dispatch(hl.dsp.window.move({ x = $((300 + n * 380)), y = 500, window = \"title:term$n\" }))" > /dev/null; sleep 0.3
done
point 1280 1420; shot dock-0-minimized "$DK" 1.5
minimized() { hyprctl clients -j | python3 -I -c 'import json,sys; print(sum(1 for c in json.load(sys.stdin) if c["workspace"]["name"]=="special:minimized"))'; }
for n in 1 2; do
  hyprctl eval "hl.dispatch(hl.dsp.focus({ window = \"title:term$n\" }))" > /dev/null; sleep 0.4
  qs -c MacShell ipc call minimize active > /dev/null; sleep 1.6
done
expect "two windows minimized" "$(minimized)" 2
point 1280 1420; shot dock-2-minimized "$DK" 1.5
# the tiles sit right before the Apps icon: rects from the Dock's genie rect file (Apps / folders / Trash are app cells)
read -r TX TY <<< "$(python3 -I -c '
import json, sys
r = json.load(open(sys.argv[1]))["__apps"]; x, y, w, h = r
print(int(x + w / 2 - w - 6 * 2 - 9), int(y + h / 2))' "$R/macshell-dock-rects-DP-1.json" 2> "$L/rects.err")"
echo "tile click at $TX,$TY" >> "$L/steps.txt"
click "$TX" "$TY"; sleep 1.6
expect "a click on a minimized tile restores that window" "$(minimized)" 1
point 1280 1420; shot dock-after-restore-click "$DK" 1.2
full dock-after-restore-full 0.2

# 3) Control Center: Edit Controls -> Suggested
for n in 1 2 3; do hyprctl eval "hl.dispatch(hl.dsp.window.close({ window = \"title:term$n\" }))" > /dev/null 2>&1; done; sleep 0.8
point 1280 700; grim "$S/dbg-cc-base.png"
qs -c MacShell ipc call controlcenter open > /dev/null; sleep 1.2; grim "$S/dbg-cc-open.png"
# the panel = where the two captures differ; Edit Controls is the pill centred at its bottom
read -r EX EY <<< "$(python3 -I -c '
import sys, PIL.Image as I, PIL.ImageChops as C
a, b = (I.open(f).convert("L") for f in sys.argv[1:3])
box = (1600, 40, a.width, a.height - 260)     # the panel opens under the bar at the right; the clock and pointer stay out
d = C.difference(a.crop(box), b.crop(box)).point(lambda v: 255 if v > 24 else 0); x0, y0, x1, y1 = d.getbbox()
print(box[0] + (x0 + x1) // 2, box[1] + y1 - 22)' "$S/dbg-cc-base.png" "$S/dbg-cc-open.png")"
echo "edit pill at $EX,$EY" >> "$L/steps.txt"
click "$EX" "$EY"; sleep 1.0
full cc-edit-suggested 0.4
# the suggested tiles carry the green "+" badge in one row above the Add Controls chips: click the first one
read -r SX SY <<< "$(python3 -I -c '
import sys, PIL.Image as I
im = I.open(sys.argv[1]).convert("RGB"); W, Hh = im.size
pts = [(x, y) for y in range(0, Hh, 2) for x in range(1500, W, 2) if (lambda p: p[1] > 180 and p[0] < 90 and p[2] < 130)(im.getpixel((x, y)))]
top = min(y for _, y in pts); row = [x for x, y in pts if y <= top + 16]
print(min(row) - 40, top + 34)' "$S/cc-edit-suggested.png")"
echo "suggestion at $SX,$SY" >> "$L/steps.txt"
click "$SX" "$SY"; sleep 1.0
full cc-suggestion-added 0.4
sleep 0.8
expect "one click adds the top suggestion (AirDrop, most used)" "$(python3 -I -c 'import json,sys; print(int("airdrop" in json.load(open(sys.argv[1]))["ccControls"]))' "$XDG_CONFIG_HOME/macbar/settings.json")" 1
expect "no QML errors from the changed files" "$(grep -cE '(MacBar|MacDock|MacWidgets|WidgetVisual|Widget|shell).qml:[0-9]+.*(TypeError|ReferenceError|Cannot)' "$L/qs-1.log" || true)" 0
qs -c MacShell ipc call controlcenter close > /dev/null; sleep 0.6

# 4) Reduce Transparency on: restart the shell with the setting saved, the tinted glass turns near solid
kill -KILL "$QS"; sleep 0.5
python3 -I -c 'import json,sys; p=sys.argv[1]; o=json.load(open(p)); o["reduceTransparency"]=True; json.dump(o, open(p,"w"))' "$XDG_CONFIG_HOME/macbar/settings.json"
startqs 2
point 2500 700; shot widgets-tinted-rt-on "$WG" 1.5
expect "Reduce Transparency: tinted weather stays accent-coloured" "$(blue widgets-tinted-rt-on "$WX2" "$WY2")" 1
expect "no QML errors after the restart" "$(grep -cE '\.qml:[0-9]+.*(TypeError|ReferenceError)' "$L/qs-2.log" || true)" 0
exit $((fails > 0))      # teardown: the outer script SIGKILLs the whole process group
fi

SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim kitty awww awww-daemon dbus-run-session setsid gcc wayland-scanner pkg-config; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/m3p.XXXXXX"); R=$(mktemp -d /tmp/m3p.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$M27P3_KEEP" ] && mkdir -p "$M27P3_KEEP" && cp -a "$W/shots/." "$M27P3_KEEP/" && cp -a "$W/log" "$M27P3_KEEP/log" 2> /dev/null
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in nmcli bluetoothctl; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
chmod +x "$W/stubs/"*
sed -n '/^cat > "\$W\/vp.xml"/,/^EOF$/p' "$H/bar-focus.sh" | sed '1d;$d' > "$W/vp.xml"
wayland-scanner client-header "$W/vp.xml" "$W/vp.h" && wayland-scanner private-code "$W/vp.xml" "$W/vp.c"
gcc -O2 -I"$W" -o "$W/vptr" "$H/vptr.c" "$W/vp.c" $(pkg-config --cflags --libs wayland-client)
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar" "$C/macdock" "$Hm/.local/bin"
cp -a "$SRC" "$C/quickshell/MacShell"
[ -d "$SRC/../shared" ] && cp -a "$SRC/../shared" "$C/quickshell/shared"
# a present genie helper makes the Dock publish its icon rects (the click on the tile finds its spot from them); it is never run here
printf '#!/bin/sh\nexit 0\n' > "$Hm/.local/bin/macshell-genie"; chmod +x "$Hm/.local/bin/macshell-genie"
# a colourful wallpaper, so glass, tint and the accent are told apart
python3 -I -c '
import sys, PIL.Image as I
w, h = 2560, 1440; im = I.new("RGB", (w, h))
im.putdata([(int(230 - 120 * y / h), int(150 + 60 * x / w), int(80 + 40 * y / h)) for y in range(h) for x in range(w)])
im.save(sys.argv[1])' "$W/wall.png"
cat > "$C/macwidgets/settings.json" << 'EOF'
{"widgetDim": "never", "widgets": [
 {"id": "w1", "type": "weather",  "style": "liquid", "size": "small", "x": 80,   "y": 120},
 {"id": "w2", "type": "weather",  "style": "tinted", "size": "small", "x": 440,  "y": 120},
 {"id": "w3", "type": "calendar", "style": "tinted", "size": "small", "x": 800,  "y": 120},
 {"id": "w4", "type": "clock",    "style": "tinted", "size": "small", "x": 1160, "y": 120}]}
EOF
printf '{"wallpaperPath": "%s", "hideMode": "never", "showThumbs": false, "minimizeToAppIcon": false, "minimizeEffect": "instant"}\n' "$W/wall.png" > "$C/macdock/settings.json"
cat > "$C/macbar/settings.json" << 'EOF'
{"accent": "#0a84ff", "reduceTransparency": false,
 "ccControls": ["wifi", "nowplaying", "bluetooth", "focus", "record", "display", "sound"],
 "ccUsage": {"airdrop": 5, "gaming": 3, "keepawake": 1}}
EOF
cat > "$W/hypr.lua" << 'EOF'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true } })
hl.window_rule({ name = "m27-float", match = { class = "^m27term$" }, float = true, size = { 360, 240 } })
hl.animation({ leaf = "windows", enabled = false })
EOF
cat > "$W/bus.conf" << EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF
set +e
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" M27P3_WPROBE="${M27P3_WPROBE:-}" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/m27-p3.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""      # SIGKILL teardown of the whole nested stack
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
