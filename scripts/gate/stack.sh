#!/bin/bash
# One private headless stack of the gate: mutter --headless -> nested Hyprland (one 2560x1440 output), own runtime dir,
# own dbus (mock UPower / power-profiles-daemon / tray) and env -i. Nothing of the live session is read or written.
# usage: gpu-job --shared scripts/gate/stack.sh <MacShell dir>   (the candidate's harness files, any revision's sources)
#   GATE_MODE=ui|fbo|leak  GATE_OUT=<dir for shots and log>  LIGHT=1  GATE_MEASURE=1 (real idle / reclaim windows)
#   FBO_RT=true|false (live glass)  FBO_Y
#   LEAK_ROUNDS=100  LEAK_SURFACES=all|name,name... (GATE_MODE=leak, see leak.py)
set -e
HERE=$(cd "$(dirname "$0")" && pwd); H=$(cd "$HERE/../../tests/e2e" && pwd)
if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; F="$L/result.txt"; S="$W/shots"; mkdir -p "$S"
fails=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1" >> "$F"; else echo "FAIL $1 (got $2, want $3)" >> "$F"; fails=$((fails + 1)); fi; }
AWWW=""
# awww-daemon goes before Hyprland: it aborts when its compositor vanishes and gpu-job quarantines the GPU for that dump
trap '[ -z "$AWWW" ] || { kill -KILL "$AWWW" 2> /dev/null; wait "$AWWW" 2> /dev/null || true; }' EXIT
wait_for() { local i; for i in $(seq "$1"); do eval "$2" && return 0; sleep 0.1; done; echo "FAIL timeout: $2" >> "$F"; exit 1; }
LD_PRELOAD="$W/nodump.so" mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
wait_for 200 '[ -S "$R/wl-host" ]'
LD_PRELOAD="$W/nodump.so" WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
sig=""
wait_for 300 'sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ]'
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
hyprctl output create headless DP-1 > /dev/null; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
export DBUS_SYSTEM_BUS_ADDRESS="$DBUS_SESSION_BUS_ADDRESS"
mkfifo "$W/mock.in"; python3 -I "$H/mock_power_tray.py" < "$W/mock.in" > "$L/mock.log" 2>&1 & exec 8> "$W/mock.in"
wait_for 100 'grep -q ready "$L/mock.log"'
echo "battery 72 2 0 12300 1" >&8
powerprofilesctl set power-saver
awww-daemon > "$L/awww.log" 2>&1 & AWWW=$!
wait_for 100 'awww query > /dev/null 2>&1'
awww img --transition-type none "$W/wall.png" >> "$L/awww.log" 2>&1
mkfifo "$W/vp"; VINPUT_ROOT="$R" WAYLAND_DISPLAY="$R/$WAYLAND_DISPLAY" "$W/vinput" 2560 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
qs -c MacShell > "$L/qs.log" 2>&1 & qspid=$!
wait_for 400 'grep -q "Configuration Loaded" "$L/qs.log"'
sleep 6
hyprctl dismissnotify > /dev/null
click() { echo "move $1 $2" >&7; sleep 0.1; echo click >&7; sleep 0.6; }
point() { echo "move $1 $2" >&7; sleep 0.3; }
shot() { sleep "${3:-0.4}"; grim -g "$2" "$S/$1.png"; }
full() { sleep "${2:-0.4}"; grim "$S/$1.png"; }
p0() { echo "P0 $1 alive=$(kill -0 "$qspid" 2> /dev/null && echo 1 || echo 0) wl_display=$(grep -c 'wl_display' "$L/qs.log" || true) fatal=$(grep -c 'fatal error' "$L/qs.log" || true) screencopy_fail=$(grep -c 'screencopy failure' "$L/qs.log" || true)" >> "$F"; }
qml_checks() {
  expect "qs alive" "$(kill -0 "$qspid" 2> /dev/null && echo 1 || echo 0)" 1
  # quickshell restarts itself after a crash and keeps its pid, so "alive" alone does not notice one
  expect "no crash" "$(grep -c 'has crashed' "$L/qs.log" || true)" 0
  [ ! -d "$HOME/.cache/quickshell/crashes" ] || cp -a "$HOME/.cache/quickshell/crashes" "$L/"
  expect "no wl_display/fatal" "$(grep -cE 'wl_display|fatal error' "$L/qs.log" || true)" 0
  expect "no QML errors" "$(grep -cE '(MacBar|MacWidgets|SettingsWindow|DockGlass|shell)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot|unavailable)' "$L/qs.log" || true)" 0
  echo "warn $(grep -cE 'WARN|ERROR' "$L/qs.log" || true)" >> "$F"
  grep -E 'WARN|ERROR' "$L/qs.log" | head -20 > "$L/warns.txt" || true
}
point 1280 900
echo "qspid=$qspid" >> "$L/steps.txt"
fw() { sleep 3600 | VINPUT_ROOT="$R" WAYLAND_DISPLAY="$R/$WAYLAND_DISPLAY" "$W/fakewin" "$1" "$2" "$3" 900 600 > "$L/fakewin-$1.log" 2>&1 & }
if [ "$GATE_MODE" = fbo ]; then
  mkfifo "$W/fc"; VINPUT_ROOT="$R" WAYLAND_DISPLAY="$R/$WAYLAND_DISPLAY" "$W/fakewin" fw-col Col c02020 900 600 < "$W/fc" > "$L/fakewin-col.log" 2>&1 & exec 9> "$W/fc"
  rc=0; python3 -I "$HERE/fbo_sample.py" "$S" "$L" "$qspid" 9 "${FBO_Y:-1040}" "${GATE_MEASURE:-0}" >> "$F" 2>> "$L/steps.txt" 9>&9 || rc=$?
  hyprctl clients > "$L/ipc.log" 2>&1
  p0 end
  qml_checks
  [ "$rc" = 0 ] || echo "FAIL fbo_sample exit $rc" >> "$F"
  exit 0
fi
FWP=""
for spec in fw-alpha:Alpha:c0504a fw-beta:Beta:4a90c0 fw-gamma:Gamma:6ab04a fw-delta:Delta:b08a3a; do
  IFS=: read -r fa ft fc <<< "$spec"
  fw "$fa" "$ft" "$fc"; FWP="$FWP $!"
  sleep 0.5
done
if [ "$GATE_MODE" = leak ]; then
  sleep 2
  rc=0; python3 -I "$HERE/leak.py" "$S" "$qspid" "${LEAK_ROUNDS:-100}" "${LEAK_SURFACES:-all}" >> "$F" 2>> "$L/steps.txt" || rc=$?
  p0 end
  qml_checks
  [ "$rc" = 0 ] || echo "FAIL leak exit $rc" >> "$F"
  exit 0
fi
measure() { python3 -I "$HERE/mem.py" "$qspid"; }
cpu() { awk '{print $14+$15}' "/proc/$qspid/stat"; }
rec() { echo "VRAM $1 $(measure)" >> "$F"; }
if [ "${GATE_MEASURE:-0}" = 1 ]; then
  sleep 12
  c0=$(cpu); sleep 20; c1=$(cpu); echo "CPU idle_20s_ticks=$((c1 - c0)) hz=$(getconf CLK_TCK)" >> "$F"
else
  sleep 2
fi
rec idle_start; sleep 3; rec idle_start2
awww img --transition-type none "$W/wall2.png" >> "$L/awww.log" 2>&1; sleep 2; rec after_wallswap
shot bar-right "1700,0 860x120" 0.3
full desktop 0.3
for c in 1 2 3 4; do
  qs -c MacShell ipc call controlcenter open > /dev/null; sleep 1.5; [ $c != 1 ] || full cc 0.3
  qs -c MacShell ipc call controlcenter close > /dev/null; sleep 1
  qs -c MacShell ipc call spotlight toggle > /dev/null; sleep 1.8; [ $c != 1 ] || full spot 0.3
  qs -c MacShell ipc call spotlight toggle > /dev/null; sleep 1
  qs -c MacShell ipc call notifications open > /dev/null; sleep 1.5; [ $c != 1 ] || full notif 0.3
  qs -c MacShell ipc call notifications close > /dev/null; sleep 1
  click 2363 15; sleep 1.5; [ $c != 1 ] || full wifi 0.3
  click 1280 900; sleep 1
  click 2184 15; sleep 1.5; [ $c != 1 ] || full bt 0.3
  click 1280 900; sleep 1
  rec after_cyc$c
  [ "${GATE_MEASURE:-0}" = 1 ] || break      # further rounds only grow the memory figures
done
[ "${GATE_MEASURE:-0}" != 1 ] || { sleep 65; rec after_wait; sleep 3; rec after_wait2; }
shot bar-right-final "1700,0 860x120" 0.3
point 1280 900
python3 -I "$HERE/settings_open.py" > "$L/settings_open.json" 2>> "$L/steps.txt"; cat "$L/settings_open.json" >> "$F"
qs -c MacShell ipc call settings pane displays > /dev/null; sleep 2.5; full set-displays 0.3
qs -c MacShell ipc call settings toggle > /dev/null; sleep 1.5
p0 before_close
kill $FWP 2> /dev/null; sleep 2
p0 after_close
point 1280 700
qs -c MacShell ipc call desktopmenu menu > /dev/null; sleep 1.5; full desktop-menu 0.3
click 1280 900; sleep 0.8
full final-desktop 0.3
p0 end
qml_checks
cat "$L/mock.log" >> "$L/steps.txt"
exit $((fails > 0))      # teardown: the outer script SIGKILLs the whole process group
fi

SRC=$(cd "$1" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs grim awww awww-daemon dbus-run-session setsid gcc wayland-scanner pkg-config powerprofilesctl; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL, gi' 2> /dev/null || { echo "missing: python3 PIL / gi"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/msh-gate.XXXXXX"); R=$(mktemp -d /tmp/msh-gate.XXXXXX); PG=""
cleanup() {
    trap '' TERM INT HUP      # a second signal must not cut the cleanup short
    if [ -n "$PG" ]; then
        pkill -KILL -g "$PG" -x awww-daemon 2> /dev/null || true
        kill -KILL -- "-$PG" 2> /dev/null || true
    fi
    pkill -KILL --env "XDG_RUNTIME_DIR=$R" 2> /dev/null || true      # daemons that left the group
    [ -z "$GATE_OUT" ] || { mkdir -p "$GATE_OUT/log" && cp -a "$W/shots/." "$GATE_OUT/" && cp -a "$W/log/." "$GATE_OUT/log/"; } 2> /dev/null || true
    rm -rf "$W" "$R"
}
trap cleanup EXIT
trap 'trap "" TERM INT HUP; exit 143' TERM INT HUP      # ignore the second signal at once
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber spd-say wtype ydotool xdotool dotool sudo pkexec pacman yay paru wpctl pactl reboot poweroff shutdown hyprlock flatpak git; do
    printf '#!/bin/sh\necho "STUB $0 $*" >&2\nexit 1\n' > "$W/stubs/$s"
done
for s in killall nmcli bluetoothctl; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
# only this stack's own processes: the cgroup is shared by all stacks of one job
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" --env "XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
chmod +x "$W/stubs/"*
# the qs that macshell-start runs: stock Quickshell crashes when a captured window closes (contrib/quickshell-capture-fix)
qsbin=$("$HOME/.local/share/quickshell-capture-fix/manage" select 2> /dev/null || true); [ ! -x "$qsbin" ] || ln -s "$qsbin" "$W/stubs/qs"
printf '#include <sys/prctl.h>\n__attribute__((constructor)) static void nodump(void) { prctl(PR_SET_DUMPABLE, 0); }\n' > "$W/nodump.c"; gcc -shared -fPIC -o "$W/nodump.so" "$W/nodump.c"
wayland-scanner client-header "$H/protocols/wlr-virtual-pointer-unstable-v1.xml" "$W/vp.h"; wayland-scanner private-code "$H/protocols/wlr-virtual-pointer-unstable-v1.xml" "$W/vp.c"
wayland-scanner client-header "$H/protocols/virtual-keyboard-unstable-v1.xml" "$W/vk.h"; wayland-scanner private-code "$H/protocols/virtual-keyboard-unstable-v1.xml" "$W/vk.c"
gcc -O2 -I"$W" -o "$W/vinput" "$H/vinput.c" "$W/vp.c" "$W/vk.c" $(pkg-config --cflags --libs wayland-client xkbcommon)
wayland-scanner client-header /usr/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml "$W/xdg-shell.h"; wayland-scanner private-code /usr/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml "$W/xdg-shell.c"
gcc -O2 -I"$W" -o "$W/fakewin" "$H/fakewin.c" "$W/xdg-shell.c" $(pkg-config --cflags --libs wayland-client xkbcommon)
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar" "$C/macdock"
cp -a "$SRC" "$C/quickshell/MacShell"
[ ! -d "$SRC/../shared" ] || cp -a "$SRC/../shared" "$C/quickshell/shared"
cp -a "$SRC/../MacLock" "$C/quickshell/MacLock"
# sandbox-only instrumentation, never the repo: log every FBO on/off edge of the Dock glass
[ "$GATE_MODE" != fbo ] || python3 -I "$HERE/instrument.py" "$C/quickshell/MacShell/DockGlass.qml"
python3 -I - "$W/wall.png" "$W/wall2.png" "${LIGHT:-0}" << 'PY'
import sys, PIL.Image as I
w, h, light = 2560, 1440, sys.argv[3] == "1"
def save(path, px):
    im = I.new("RGB", (w, h)); im.putdata([px(x, y) for y in range(h) for x in range(w)]); im.save(path)
save(sys.argv[1], (lambda x, y: (int(215 + 30 * y / h), int(225 + 20 * x / w), int(235 + 20 * y / h))) if light
     else (lambda x, y: (int(40 + 60 * y / h), int(70 + 50 * x / w), int(120 + 80 * y / h))))
save(sys.argv[2], lambda x, y: (int(90 + 40 * x / w), int(40 + 60 * y / h), int(110 + 90 * x / w)))
PY
echo '{"tempUnit": "C", "widgets": []}' > "$C/macwidgets/settings.json"
# the desktop widget's last forecast: the menu bar item shows it without a fetch of its own (curl is stubbed out here)
python3 -I -c '
import json, sys, time
hrs = [{"h": "Now", "t": 7, "k": "cloud"}] + [{"h": f"{h}PM", "t": t, "k": k} for h, t, k in [(3, 8, "sun"), (4, 8, "sun"), (5, 6, "cloud"), (6, 5, "rain"), (7, 4, "rain")]]
dys = [{"d": "Today", "lo": 3, "hi": 9, "k": "cloud"}] + [{"d": d, "lo": 2, "hi": 8, "k": "sun"} for d in ("Fri", "Sat", "Sun", "Mon")]
json.dump({"city": "Berlin", "temp": 7, "hi": 9, "lo": 3, "code": 3, "day": True, "unit": "C", "hourly": hrs, "daily": dys,
           "at": int(time.time() * 1000)}, open(sys.argv[1], "w"))' "$C/macwidgets/weather-cache.json"
GLASS=""
[ "$GATE_MODE" != fbo ] || GLASS=", \"glassLive\": ${FBO_RT:-false}"
printf '{"wallpaperPath": "%s", "hideMode": "never", "showThumbs": false%s}\n' "$W/wall.png" "$GLASS" > "$C/macdock/settings.json"
cat > "$C/macbar/settings.json" << 'EOF'
{"accent": "#0a84ff",
 "barWidgets": ["appleMenu", "appMenus", "workspaces", "volume", "keyboard", "notifications", "wifi", "bluetooth", "privacy", "controlCenter", "clock", "weather"],
 "barItemModes": ["airdrop:always", "nightshift:always", "mirroring:always", "timer:never"],
 "clockStyle": "analog", "clockFlashSep": true, "trayBlocked": ["chatmock"], "energyModeShow": "active",
 "ccControls": ["wifi", "nowplaying", "bluetooth", "focus", "record", "display", "sound"]}
EOF
[ "$LIGHT" != 1 ] || sed -i 's/"accent": "#0a84ff",/"accent": "#0a84ff", "darkMode": false, "appearanceMode": "light",/' "$C/macbar/settings.json"
cat > "$W/hypr.lua" << 'EOF'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true } })
hl.animation({ leaf = "windows", enabled = false })
EOF
[ "$GATE_MODE" != fbo ] || echo 'hl.window_rule({ name = "fw-float", match = { class = "^(fw-.*)$" }, float = true })' >> "$W/hypr.lua"
cat > "$W/bus.conf" << EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF
set +e
# the allocator settings this revision's own start script gives the shell
MC=$(sed -n 's/^export MALLOC_CONF="${MALLOC_CONF:-\(.*\)}"$/\1/p' "$SRC/../install.sh" | head -n 1)
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 MALLOC_CONF="$MC" PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
  GATE_MODE="$GATE_MODE" GATE_MEASURE="${GATE_MEASURE:-0}" FBO_Y="${FBO_Y:-}" LEAK_ROUNDS="${LEAK_ROUNDS:-}" LEAK_SURFACES="${LEAK_SURFACES:-}" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$HERE/stack.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
