#!/bin/bash
# R2 Batch 1 (menu bar & Control Center) on a private stack: mutter --headless --no-x11 -> nested Hyprland (one 2560x1440 output),
# own runtime dir, dbus (mock UPower / power-profiles-daemon / two tray items from mock_power_tray.py) and env -i.
#   Menu bar: pinned Control Center items (Always), the Weather item from the desktop widget's cache, the analog clock,
#   the Low Power energy badge, a tray app kept out by "Allow in the Menu Bar"; a click on Weather opens its popover.
#   Control Center edit mode: "Search Controls" filters the catalog; a tile dragged into the menu bar is pinned there.
#   Settings › Menu Bar: Clock Options, Show Energy Mode, Menu Bar Controls (Always / When Active / Never), Allow in the Menu Bar.
# Clicks come from vptr.c (zwlr_virtual_pointer_v1 into this compositor, never uinput). Screenshots go to $R2_KEEP.
# Usage: gpu-job --shared tests/e2e/r2-menubar.sh [MacShell dir]   (exit 0 = pass, 77 = skipped)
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
export DBUS_SYSTEM_BUS_ADDRESS="$DBUS_SESSION_BUS_ADDRESS"
mkfifo "$W/mock.in"; python3 -I "$H/mock_power_tray.py" < "$W/mock.in" > "$L/mock.log" 2>&1 & exec 8> "$W/mock.in"
for _ in $(seq 50); do grep -q ready "$L/mock.log" && break; sleep 0.1; done
echo "battery 72 2 0 12300 1" >&8
powerprofilesctl set power-saver
awww-daemon > "$L/awww.log" 2>&1 &
for _ in $(seq 50); do awww query > /dev/null 2>&1 && break; sleep 0.2; done
awww img --transition-type none "$W/wall.png" >> "$L/awww.log" 2>&1
wtype -s 3600000 -k F24 &      # one long-lived virtual keyboard keeps the keymap stable
qs -c MacShell > "$L/qs.log" 2>&1 &
for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
sleep 6
hyprctl dismissnotify > /dev/null
mkfifo "$W/vp"; "$W/vptr" 2560 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
click() { echo "move $1 $2" >&7; sleep 0.1; echo click >&7; sleep 0.6; }
point() { echo "move $1 $2" >&7; sleep 0.3; }
shot() { sleep "${3:-0.4}"; grim -g "$2" "$S/$1.png"; }
full() { sleep "${2:-0.4}"; grim "$S/$1.png"; }
setting() { python3 -I -c 'import json,sys; v=json.load(open(sys.argv[1])).get(sys.argv[2]); print(json.dumps(v))' "$XDG_CONFIG_HOME/macbar/settings.json" "$1"; }
point 1280 900

# 1) the menu bar: pinned items, Weather, Low Power badge, analog clock
full menubar-full 1.0
shot menubar-right "1200,0 1360x34" 0.2
# Coordinates (R2_WX, R2_SEARCH, R2_DRAG) fit the seeded settings on 2560x1440; 0 skips a step
read -r WXX <<< "${R2_WX:-2163}"
if [ "$WXX" -gt 0 ]; then
  click "$WXX" 15; sleep 0.8
  shot weather-popover "1100,0 1460x560" 0.4
  click 1280 900; sleep 0.6
fi

# 2) Control Center edit mode: Search Controls
point 1280 900; grim "$S/dbg-cc-base.png"
qs -c MacShell ipc call controlcenter open > /dev/null; sleep 1.2; grim "$S/dbg-cc-open.png"
read -r EX EY PX0 PY0 PX1 PY1 <<< "$(python3 -I -c '
import sys, PIL.Image as I, PIL.ImageChops as C
a, b = (I.open(f).convert("L") for f in sys.argv[1:3])
box = (1600, 40, a.width, a.height - 260)
d = C.difference(a.crop(box), b.crop(box)).point(lambda v: 255 if v > 24 else 0); x0, y0, x1, y1 = d.getbbox()
print(box[0] + (x0 + x1) // 2, box[1] + y1 - 22, box[0] + x0, box[1] + y0, box[0] + x1, box[1] + y1)' "$S/dbg-cc-base.png" "$S/dbg-cc-open.png")"
echo "edit pill at $EX,$EY panel $PX0,$PY0-$PX1,$PY1" >> "$L/steps.txt"
click "$EX" "$EY"; sleep 1.0
full cc-edit 0.4
read -r SX SY <<< "${R2_SEARCH:-2330 644}"
if [ "$SX" -gt 0 ]; then
  click "$SX" "$SY"; sleep 0.4
  wtype "air"; sleep 0.8
  full cc-edit-search 0.4
  wtype -k Escape; sleep 0.5
fi
# drag a grid tile (Screen Recording) up into the menu bar: it is pinned there as "Always"
read -r DX DY <<< "${R2_DRAG:-2477 211}"
if [ "$DX" -gt 0 ]; then
  echo "move $DX $DY" >&7; sleep 0.3; echo press >&7; sleep 0.3
  for y in $(seq "$DY" -40 60); do echo "move $((DX - 2)) $y" >&7; sleep 0.04; done
  echo "move $((DX - 4)) 16" >&7; sleep 0.5
  full cc-drag-over-bar 0.2
  echo release >&7; sleep 1.0
  expect "a tile dropped on the menu bar is pinned (record:always)" "$(setting barItemModes | grep -c '"record:always"')" 1
  full cc-dropped-pinned 0.4
fi
qs -c MacShell ipc call controlcenter close > /dev/null; sleep 0.8
shot menubar-right-after-pin "1200,0 1360x34" 0.4

# 3) Settings › Menu Bar
qs -c MacShell ipc call settings pane menubar > /dev/null; sleep 2.0
full settings-menubar-1 0.4
read -r SWX SWY <<< "${R2_SETSCROLL:-1400 800}"
point "$SWX" "$SWY"
for i in 1 2 3 4 5 6; do
  echo "scroll 5" >&7; sleep 0.25
  full "settings-menubar-$((i + 1))" 0.4
done

expect "settings kept the seeded modes" "$(setting barItemModes | grep -c '"airdrop:always"')" 1
expect "no QML errors from the changed files" "$(grep -cE '(MacBar|MacWidgets|SettingsWindow|shell)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot|unavailable)' "$L/qs.log" || true)" 0
cat "$L/mock.log" >> "$L/steps.txt"
exit $((fails > 0))      # teardown: the outer script SIGKILLs the whole process group
fi

SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim awww awww-daemon dbus-run-session setsid gcc wayland-scanner pkg-config powerprofilesctl; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL, gi' 2> /dev/null || { echo "missing: python3 PIL / gi"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/r2m.XXXXXX"); R=$(mktemp -d /tmp/r2m.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$R2_KEEP" ] && mkdir -p "$R2_KEEP" && cp -a "$W/shots/." "$R2_KEEP/" && cp -a "$W/log" "$R2_KEEP/log" 2> /dev/null
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber spd-say; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in nmcli bluetoothctl; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
chmod +x "$W/stubs/"*
sed -n '/^cat > "\$W\/vp.xml"/,/^EOF$/p' "$H/bar-focus.sh" | sed '1d;$d' > "$W/vp.xml"
wayland-scanner client-header "$W/vp.xml" "$W/vp.h" && wayland-scanner private-code "$W/vp.xml" "$W/vp.c"
gcc -O2 -I"$W" -o "$W/vptr" "$H/vptr.c" "$W/vp.c" $(pkg-config --cflags --libs wayland-client)
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar" "$C/macdock"
cp -a "$SRC" "$C/quickshell/MacShell"
[ -d "$SRC/../shared" ] && cp -a "$SRC/../shared" "$C/quickshell/shared"
python3 -I -c '
import sys, PIL.Image as I
w, h = 2560, 1440; im = I.new("RGB", (w, h))
im.putdata([(int(40 + 60 * y / h), int(70 + 50 * x / w), int(120 + 80 * y / h)) for y in range(h) for x in range(w)])
im.save(sys.argv[1])' "$W/wall.png"
echo '{"tempUnit": "C", "widgets": []}' > "$C/macwidgets/settings.json"
# the desktop widget's last forecast: the menu bar item shows it without a fetch of its own (curl is stubbed out here)
python3 -I -c '
import json, sys, time
hrs = [{"h": "Now", "t": 7, "k": "cloud"}] + [{"h": f"{h}PM", "t": t, "k": k} for h, t, k in [(3, 8, "sun"), (4, 8, "sun"), (5, 6, "cloud"), (6, 5, "rain"), (7, 4, "rain")]]
dys = [{"d": "Today", "lo": 3, "hi": 9, "k": "cloud"}] + [{"d": d, "lo": 2, "hi": 8, "k": "sun"} for d in ("Fri", "Sat", "Sun", "Mon")]
json.dump({"city": "Berlin", "temp": 7, "hi": 9, "lo": 3, "code": 3, "day": True, "unit": "C", "hourly": hrs, "daily": dys,
           "at": int(time.time() * 1000)}, open(sys.argv[1], "w"))' "$C/macwidgets/weather-cache.json"
printf '{"wallpaperPath": "%s", "hideMode": "never", "showThumbs": false}\n' "$W/wall.png" > "$C/macdock/settings.json"
cat > "$C/macbar/settings.json" << 'EOF'
{"accent": "#0a84ff",
 "barWidgets": ["appleMenu", "appMenus", "workspaces", "volume", "keyboard", "notifications", "wifi", "bluetooth", "privacy", "controlCenter", "clock", "weather"],
 "barItemModes": ["airdrop:always", "nightshift:always", "mirroring:always", "timer:never"],
 "clockStyle": "analog", "clockFlashSep": true, "trayBlocked": ["chatmock"], "energyModeShow": "active",
 "ccControls": ["wifi", "nowplaying", "bluetooth", "focus", "record", "display", "sound"]}
EOF
cat > "$W/hypr.lua" << 'EOF'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0", scale = 1 })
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
  R2_WX="${R2_WX:-}" R2_SEARCH="${R2_SEARCH:-}" R2_DRAG="${R2_DRAG:-}" R2_SETSCROLL="${R2_SETSCROLL:-}" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/r2-menubar.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""      # SIGKILL teardown of the whole nested stack
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
