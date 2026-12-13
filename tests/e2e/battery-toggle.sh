#!/bin/bash
# Item 395: the battery status item in the menu bar can be switched off, also on a desktop (no battery, performance profile:
# only the energy mode badge kept it visible). Private stack like r2-menubar.sh: mutter --headless -> nested Hyprland, own
# runtime dir, dbus with mock UPower / power-profiles-daemon (mock_power_tray.py), env -i, vptr.c clicks, SIGKILL teardown.
#   bar with the badge -> battery popover -> Settings › Menu Bar "Show battery in menu bar" off -> bar without it ->
#   saved showBattery=false survives a shell restart -> switch on again.
# Coordinates (BT_BAT = the bar item, BT_SW = the switch on 2560x1440) fit the defaults; screenshots go to $BT_KEEP.
# Usage: gpu-job --shared tests/e2e/battery-toggle.sh [MacShell dir]   (exit 0 = pass, 77 = skipped)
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
echo "nobattery" >&8
powerprofilesctl set performance
awww-daemon > "$L/awww.log" 2>&1 &
for _ in $(seq 50); do awww query > /dev/null 2>&1 && break; sleep 0.2; done
awww img --transition-type none "$W/wall.png" >> "$L/awww.log" 2>&1
wtype -s 3600000 -k F24 &      # one long-lived virtual keyboard keeps the keymap stable
startqs() {
  : > "$L/qs.log"; qs -c MacShell >> "$L/qs.log" 2>&1 & QS=$!
  for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
  sleep 6; hyprctl dismissnotify > /dev/null
}
startqs
mkfifo "$W/vp"; "$W/vptr" 2560 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
click() { echo "move $1 $2" >&7; sleep 0.1; echo click >&7; sleep 0.6; }
point() { echo "move $1 $2" >&7; sleep 0.3; }
shot() { sleep "${3:-0.4}"; grim -g "$2" "$S/$1.png"; }
full() { sleep "${2:-0.4}"; grim "$S/$1.png"; }
setting() { python3 -I -c 'import json,sys; v=json.load(open(sys.argv[1])).get(sys.argv[2]); print(json.dumps(v))' "$XDG_CONFIG_HOME/macbar/settings.json" "$1"; }
point 1280 900

# 1) desktop: no battery, performance profile -> the energy badge shows in the battery slot; a click opens its popover
full 01-bar-with-battery 1.0
shot 01-bar-right-with-battery "1200,0 1360x34" 0.2
read -r BX <<< "${BT_BAT:-2290}"
if [ "$BX" -gt 0 ]; then
  click "$BX" 15; sleep 0.8
  shot 02-battery-popover "1300,0 1260x600" 0.4
  click 1280 900; sleep 0.6
fi

# 2) Settings › Menu Bar: switch it off
qs -c MacShell ipc call settings pane menubar > /dev/null; sleep 2.0
full 03-settings-menubar 0.4
read -r SWX SWY SCR <<< "${BT_SW:-1619 556 2}"
if [ "$SCR" -gt 0 ]; then point 1400 800; for _ in $(seq "$SCR"); do echo "scroll 5" >&7; sleep 0.25; done; full 03b-settings-scrolled 0.6; fi
if [ "$SWX" -gt 0 ]; then
  click "$SWX" "$SWY"; sleep 1.0
  full 04-settings-battery-off 0.4
  expect "the switch saves showBattery=false" "$(setting showBattery)" false
  qs -c MacShell ipc call settings toggle > /dev/null; sleep 0.8
  shot 05-bar-right-without-battery "1200,0 1360x34" 0.4
  full 05-bar-without-battery 0.2
  # 3) persistence: a restarted shell keeps it hidden
  kill -KILL "$QS"; sleep 1; startqs; point 1280 900
  shot 06-bar-right-after-restart "1200,0 1360x34" 0.4
  expect "showBattery still false after restart" "$(setting showBattery)" false
  # 4) and on again
  qs -c MacShell ipc call settings pane menubar > /dev/null; sleep 2.0
  if [ "$SCR" -gt 0 ]; then point 1400 800; for _ in $(seq "$SCR"); do echo "scroll 5" >&7; sleep 0.25; done; sleep 0.6; fi
  click "$SWX" "$SWY"; sleep 1.0
  full 07-settings-battery-on 0.4
  expect "the switch saves showBattery=true" "$(setting showBattery)" true
  qs -c MacShell ipc call settings toggle > /dev/null; sleep 0.8
  shot 08-bar-right-battery-back "1200,0 1360x34" 0.4
fi
expect "no QML errors from the changed files" "$(grep -cE '(MacBar|SettingsWindow|shell)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot|unavailable)' "$L/qs.log" || true)" 0
exit $((fails > 0))      # teardown: the outer script SIGKILLs the whole process group
fi

SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim awww awww-daemon dbus-run-session setsid gcc wayland-scanner pkg-config powerprofilesctl; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL, gi' 2> /dev/null || { echo "missing: python3 PIL / gi"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/bt395.XXXXXX"); R=$(mktemp -d /tmp/bt395.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$BT_KEEP" ] && mkdir -p "$BT_KEEP" && cp -a "$W/shots/." "$BT_KEEP/" && cp -a "$W/log" "$BT_KEEP/log" 2> /dev/null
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
printf '{"wallpaperPath": "%s", "hideMode": "never", "showThumbs": false}\n' "$W/wall.png" > "$C/macdock/settings.json"
echo '{"accent": "#0a84ff"}' > "$C/macbar/settings.json"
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
  BT_BAT="${BT_BAT:-}" BT_SW="${BT_SW:-}" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/battery-toggle.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""      # SIGKILL teardown of the whole nested stack
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
