#!/bin/bash
# Battery popover, Accessibility "Show borders" / "Increase contrast" and the tray hover tooltip (Item 370 Batch B) on a
# private stack: mutter --headless --no-x11 -> nested Hyprland (one 2560x1440 output), own runtime dir, dbus and env -i.
# mock_power_tray.py serves UPower, power-profiles-daemon and two tray items on the private bus (DBUS_SYSTEM_BUS_ADDRESS
# points there too), so the host's battery and power profile are never read or changed. Clicks from vptr.c, keys from wtype.
# Usage: gpu-job --shared tests/e2e/battery-a11y.sh [MacShell dir] [baseline MacShell dir]
#   exit 0 = pass, 77 = skipped; captures and logs are kept in $BA_KEEP if set. With a baseline dir (e.g. the tree before this
#   change) its Control Center and Dock, toggles off, must be pixel-identical to this tree's.
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = --inner ]; then
set +e
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; F="$L/result.txt"; S="$XDG_CONFIG_HOME/macbar/settings.json"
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
wtype -s 3600000 -k F24 &
mkfifo "$W/vp"; "$W/vptr" 2560 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
QP=""
start_qs() {   # $1 config dir name, $2 log
  qs -c "$1" > "$L/$2" 2>&1 & QP=$!
  for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/$2" 2> /dev/null && break; sleep 0.2; done
  sleep 6
  hyprctl dismissnotify > /dev/null   # Hyprland's "started without start-hyprland" banner would sit in the captures
}
stop_qs() { kill -KILL "$QP" 2> /dev/null; wait "$QP" 2> /dev/null; QP=""; sleep 1; }
click() { echo "move $1 $2" >&7; sleep 0.1; echo click >&7; sleep 0.6; }
point() { echo "move $1 $2" >&7; sleep 0.2; }
key() { for k in "$@"; do wtype -k "$k"; sleep 0.15; done; sleep 0.4; }
grab() { grim -g "$1" "$W/shots/$2.png"; }      # $1 "x,y wxh"
fails=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1" >> "$F"; else echo "FAIL $1 (got $2, want $3)" >> "$F"; fails=$((fails + 1)); fi; }
# changed pixels between two captures (|grey diff| > 24)
ndiff() { python3 -I -c '
import sys, PIL.Image as I
a, b = (I.open(f).convert("L") for f in sys.argv[1:3])
print(sum(1 for x, y in zip(a.getdata(), b.getdata()) if abs(x - y) > 24))' "$W/shots/$1.png" "$W/shots/$2.png"; }
exact() { python3 -I -c '
import sys, PIL.Image as I, PIL.ImageChops as C
a, b = (I.open(f).convert("RGBA") for f in sys.argv[1:3])
print(int(a.size == b.size and C.difference(a, b).getbbox() is None))' "$W/shots/$1.png" "$W/shots/$2.png"; }
# x of the leftmost / rightmost column in the bar (y 4..26) that differs from capture $1 in capture $2
cols() { python3 -I -c '
import sys, PIL.Image as I
a, b = (I.open(f).convert("L") for f in sys.argv[1:3])
xs = [x for x in range(a.size[0]) if any(abs(a.getpixel((x, y)) - b.getpixel((x, y))) > 30 for y in range(4, 26))]
print(xs[0], xs[-1]) if xs else print(-1, -1)' "$W/shots/$1.png" "$W/shots/$2.png"; }
profile() { powerprofilesctl get 2> /dev/null; }
mkdir -p "$W/shots"
BAR="0,0 2560x32"; POPR="1500,30 1060x560"; CCR="1880,36 680x820"; DOCKR="0,1240 2560x200"; TIPR="1100,30 1460x60"

# ── A: no battery, toggles off ──
start_qs MacShell qs-a.log
point 1280 900
grab "$DOCKR" a-dock-off
qs -c MacShell ipc call controlcenter open > /dev/null; sleep 1.2; grab "$CCR" a-cc-off
qs -c MacShell ipc call controlcenter close > /dev/null; sleep 0.8
if [ -n "$BA_BASE" ]; then
  stop_qs; start_qs MacShellBase qs-base.log; point 1280 900
  grab "$BAR" base-bar; grab "$DOCKR" base-dock
  qs -c MacShellBase ipc call controlcenter open > /dev/null; sleep 1.2; grab "$CCR" base-cc
  qs -c MacShellBase ipc call controlcenter close > /dev/null; sleep 0.8
  expect "toggles off: Control Center pixel-identical to the baseline tree" "$(exact base-cc a-cc-off)" 1
  expect "toggles off: Dock pixel-identical to the baseline tree" "$(exact base-dock a-dock-off)" 1
  stop_qs; start_qs MacShell qs-a2.log; point 1280 900
fi
grab "$BAR" a-bar-nobat

# tray: the mock items' icon names do not resolve in this env -i stack, so Quickshell draws its magenta/black "missing
# icon" checkers; their centres are the two magenta column clusters in the bar
read -r T1 T2 <<< "$(python3 -I -c '
import sys, PIL.Image as I
a = I.open(sys.argv[1]).convert("RGB")
xs = [x for x in range(a.size[0]) if any((lambda p: p[0] > 200 and p[1] < 60 and p[2] > 200)(a.getpixel((x, y))) for y in range(4, 28))]
cl = []
for x in xs:
    if cl and x - cl[-1][1] <= 3: cl[-1][1] = x
    else: cl.append([x, x])
c = [(c[0] + c[1]) // 2 for c in cl]
print(c[0], c[-1]) if len(c) >= 2 else print(-1, -1)' "$W/shots/a-bar-nobat.png")"
echo "tray guess $T1 $T2" >> "$L/notes.txt"
# hover: nothing at 300 ms, the tooltip at 800 ms; moving to the neighbour keeps it up (no flicker) with the new text
point "$T1" 14; sleep 0.3; grab "$TIPR" tip-300ms; sleep 0.5; grab "$TIPR" tip-800ms
point 1280 900; sleep 0.6; grab "$TIPR" tip-none
expect "tray tooltip hidden before 600 ms" "$([ "$(ndiff tip-none tip-300ms)" -lt 150 ] && echo 1 || echo 0)" 1
expect "tray tooltip shown after 600 ms" "$([ "$(ndiff tip-none tip-800ms)" -gt 150 ] && echo 1 || echo 0)" 1
point "$T1" 14; sleep 0.9
flick=0
point "$T2" 14
for i in 1 2 3 4 5 6; do grab "$TIPR" "tip-move-$i"; [ "$(ndiff tip-none "tip-move-$i")" -gt 150 ] || flick=1; sleep 0.05; done
expect "tray tooltip stays up while moving to the neighbour icon (no flicker)" "$flick" 0
sleep 0.5; grab "$TIPR" tip-neighbour
expect "tray tooltip follows to the neighbour icon" "$([ "$(ndiff tip-800ms tip-neighbour)" -gt 100 ] && echo 1 || echo 0)" 1
click "$T2" 14; sleep 0.2; grab "$TIPR" tip-after-click
sleep 1; grab "$TIPR" tip-after-click-wait
expect "click hides the tooltip and it does not come back while the pointer rests" "$([ "$(ndiff tip-none tip-after-click-wait)" -lt 150 ] && echo 1 || echo 0)" 1
key Escape; point 1280 900; sleep 0.6
[ -n "$BA_TIP_ONLY" ] && exit $((fails > 0))

# ── battery appears (mock: 72 %, discharging, 3:25 left) ──
grab "$BAR" a-bar-pre   # right before, so the clock cannot have ticked in between
echo "battery 72 2 0 12300 1" >&8; sleep 1.5
grab "$BAR" a-bar-bat
read -r BX0 BX1 <<< "$(cols a-bar-pre a-bar-bat)"
echo "battery cols $BX0 $BX1" >> "$L/notes.txt"
expect "battery icon appears only with a battery" "$([ "$BX0" -gt 0 ] && echo 1 || echo 0)" 1
# the battery's own columns: the widest new cluster (the items right of it only shift)
BX=$(python3 -I -c '
import sys, PIL.Image as I
a, b = (I.open(f).convert("L") for f in sys.argv[1:3])
w = a.size[0]; bg = b.getpixel((w // 2, 3))
xs = [x for x in range(int(sys.argv[3]), int(sys.argv[4]) + 1) if any(abs(b.getpixel((x, y)) - bg) > 60 for y in range(8, 22))]
cl = []
for x in xs:
    if cl and x - cl[-1][1] <= 4: cl[-1][1] = x
    else: cl.append([x, x])
c = max(cl, key=lambda c: c[1] - c[0]) if cl else [0, 0]
print((c[0] + c[1]) // 2)' "$W/shots/a-bar-pre.png" "$W/shots/a-bar-bat.png" "$BX0" "$BX1")
echo "battery x $BX" >> "$L/notes.txt"
click "$BX" 14; sleep 1.5; grab "$POPR" bat-pop; grab "$BAR" bat-pop-bar
expect "profile before toggling is balanced" "$(profile)" balanced
sleep 1; grab "$POPR" bat-pop-noapps
# the Low Power switch, from the popover layout (fullW 300, padding 14, rows above it)
SW=$(python3 -I -c '
import sys
bx = int(sys.argv[1]); w = 300
x0 = max(6, min(2560 - w - 8, bx - w // 2))
# header 24 + source ~19 + status ~17 + 7 + 1 + 7 + "Energy Mode" ~20 + row 34/2
print(x0 + w - 14 - 23, 32 + 6 + 14 + 24 + 19 + 17 + 15 + 20 + 17)' "$BX")
echo "switch $SW" >> "$L/notes.txt"
click $SW; t0=$(date +%s%N)
p=""; for _ in $(seq 20); do p=$(profile); [ "$p" = power-saver ] && break; sleep 0.05; done; t1=$(date +%s%N)
expect "Low Power on: powerprofilesctl get = power-saver" "$p" power-saver
expect "... within 1 s" "$([ $(( (t1 - t0) / 1000000 )) -lt 1000 ] && echo 1 || echo 0)" 1
sleep 0.5; grab "$POPR" bat-pop-lowpower
# an app over 20 % CPU shows up in the list
"$W/stress" -c 1 & SP=$!
sleep 4.5; grab "$POPR" bat-pop-stress
expect "stress shows up as an app using significant energy" "$([ "$(ndiff bat-pop-lowpower bat-pop-stress)" -gt 100 ] && echo 1 || echo 0)" 1
kill -KILL "$SP"; wait "$SP" 2> /dev/null
# Settings > Battery shows the same profile (the "Low Power" segment)
key Escape; sleep 0.5
qs -c MacShell ipc call settings pane battery > /dev/null; sleep 2.5; grim "$W/shots/settings-battery-lowpower.png"
# back in the popover: Low Power off restores balanced
hyprctl eval 'hl.dispatch(hl.dsp.window.close({ window = "title:.*Settings.*" }))' > /dev/null 2>&1; sleep 1
point 1280 900; click "$BX" 14; sleep 1.5
click $SW
p=""; for _ in $(seq 20); do p=$(profile); [ "$p" = balanced ] && break; sleep 0.05; done
expect "Low Power off: back to balanced" "$p" balanced
sleep 0.5; grab "$POPR" bat-pop-lowpower-off
# charging and full
echo "battery 64 1 2700 0 0" >&8; sleep 1.2; grab "$POPR" bat-pop-charging
echo "battery 100 4 0 0 0" >&8; sleep 1.2; grab "$POPR" bat-pop-full
# no tooltip while a popover is open
# reference: popover open, pointer away from the tray; hovering the tray must not change the strip
grab "$TIPR" tip-none2
point "$T1" 14; sleep 1; grab "$TIPR" tip-under-popover; grab "$POPR" bat-pop-hover-tray
key Escape; point 1280 900; sleep 0.6
expect "no tooltip while a popover is open" "$(python3 -I -c '
import sys, PIL.Image as I
a, b = (I.open(f).convert("L") for f in sys.argv[1:3])
# only the strip just below the bar where the tooltip would be (y 36..60 of the capture, x around the icon)
x = int(sys.argv[3]) - 1100
print(int(sum(1 for xx in range(max(0, x - 80), min(a.size[0], x + 80)) for y in range(36, 60) if abs(a.getpixel((xx, y)) - b.getpixel((xx, y))) > 24) < 60))' "$W/shots/tip-none2.png" "$W/shots/tip-under-popover.png" "$T1")" 1
echo nobattery >&8; sleep 1.2; grab "$BAR" a-bar-nobat-again
# only the battery's columns; a clock tick changes its width and shifts the right-aligned row by a few px
expect "battery icon hidden again without a battery" "$(python3 -I -c '
import sys, PIL.Image as I
a, b = (I.open(f).convert("L") for f in sys.argv[1:3])
bx = int(sys.argv[3])
print(int(any(all(abs(a.getpixel((x, y)) - b.getpixel((x + d, y))) <= 30 for x in range(bx - 20, bx + 20) for y in range(4, 26)) for d in range(-8, 9))))' "$W/shots/a-bar-pre.png" "$W/shots/a-bar-nobat-again.png" "$BX")" 1

# ── B: borders + contrast on, read back after a restart ──
stop_qs
python3 -I -c '
import json, sys
import os; p = sys.argv[1]; d = json.load(open(p)) if os.path.exists(p) else {}; d["showBorders"] = True; d["increaseContrast"] = True
json.dump(d, open(p, "w"), indent=1)' "$S"
start_qs MacShell qs-b.log
point 1280 900
qs -c MacShell ipc call controlcenter open > /dev/null; sleep 1.2; grab "$CCR" b-cc-on
qs -c MacShell ipc call controlcenter close > /dev/null; sleep 0.8
grab "$DOCKR" b-dock-on; grab "$BAR" b-bar-on
expect "borders + contrast change the Control Center" "$([ "$(ndiff a-cc-off b-cc-on)" -gt 500 ] && echo 1 || echo 0)" 1
expect "borders draw around the Dock" "$([ "$(ndiff a-dock-off b-dock-on)" -gt 300 ] && echo 1 || echo 0)" 1
echo "battery 72 2 0 12300 1" >&8; sleep 1.2
click "$BX" 14; sleep 1.5; grab "$POPR" b-bat-pop-on
key Escape; point 1280 900; sleep 0.6
point "$T1" 14; sleep 1; grab "$TIPR" b-tip-on; point 1280 900; sleep 0.4
qs -c MacShell ipc call settings pane accessibility > /dev/null; sleep 2.5; grim "$W/shots/settings-accessibility-on.png"
grep -q '"showBorders": true' "$S" && grep -q '"increaseContrast": true' "$S"; expect "settings still on after the restart" "$?" 0

# ── C: both off again → same pixels as A ──
stop_qs
python3 -I -c '
import json, sys
import os; p = sys.argv[1]; d = json.load(open(p)) if os.path.exists(p) else {}; d["showBorders"] = False; d["increaseContrast"] = False
json.dump(d, open(p, "w"), indent=1)' "$S"
echo nobattery >&8
start_qs MacShell qs-c.log
point 1280 900
qs -c MacShell ipc call controlcenter open > /dev/null; sleep 1.2; grab "$CCR" c-cc-off
qs -c MacShell ipc call controlcenter close > /dev/null; sleep 0.8; grab "$DOCKR" c-dock-off
expect "toggles off again: Control Center identical to A" "$(exact a-cc-off c-cc-off)" 1
expect "toggles off again: Dock identical to A" "$(exact a-dock-off c-dock-off)" 1
stop_qs
cat "$L/mock.log" >> "$L/notes.txt"
exit $((fails > 0))
fi

SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
BASE=""; [ -n "$2" ] && BASE=$(cd "$2" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim dbus-run-session setsid gcc wayland-scanner pkg-config powerprofilesctl; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL, gi' 2> /dev/null || { echo "missing: python3 PIL / gi"; exit 77; }
QS=$(command -v qs); CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/bae.XXXXXX"); R=$(mktemp -d /tmp/bae.XXXXXX); PG=""
cleanup() {
    # SIGKILL: a nested Hyprland 0.57 that is asked to quit can dump core, and a core makes gpu-job quarantine the GPU
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$BA_KEEP" ] && mkdir -p "$BA_KEEP" && cp -a "$W/shots" "$W/log" "$BA_KEEP/"
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run nmcli bluetoothctl; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
# no core dumps from this stack (see reload-exit.sh)
printf '#include <sys/prctl.h>\n__attribute__((constructor)) static void nodump(void) { prctl(PR_SET_DUMPABLE, 0); }\n' > "$W/nodump.c"
gcc -shared -fPIC -o "$W/nodump.so" "$W/nodump.c"
printf '#!/bin/sh\nLD_PRELOAD="%s" exec "%s" "$@"\n' "$W/nodump.so" "$QS" > "$W/stubs/qs"
chmod +x "$W/stubs/"*
# `stress -c 1` stand-in (stress is not installed everywhere): one busy CPU under the command name "stress"
printf 'int main(void) { for (;;) __asm__ volatile(""); }\n' > "$W/stress.c"; gcc -O1 -o "$W/stress" "$W/stress.c"
cat > "$W/vp.xml" << 'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<protocol name="wlr_virtual_pointer_unstable_v1">
  <interface name="zwlr_virtual_pointer_v1" version="1">
    <request name="motion"><arg name="time" type="uint"/><arg name="dx" type="fixed"/><arg name="dy" type="fixed"/></request>
    <request name="motion_absolute"><arg name="time" type="uint"/><arg name="x" type="uint"/><arg name="y" type="uint"/><arg name="x_extent" type="uint"/><arg name="y_extent" type="uint"/></request>
    <request name="button"><arg name="time" type="uint"/><arg name="button" type="uint"/><arg name="state" type="uint"/></request>
    <request name="axis"><arg name="time" type="uint"/><arg name="axis" type="uint"/><arg name="value" type="fixed"/></request>
    <request name="frame"/>
    <request name="axis_source"><arg name="axis_source" type="uint"/></request>
    <request name="axis_stop"><arg name="time" type="uint"/><arg name="axis" type="uint"/></request>
    <request name="axis_discrete"><arg name="time" type="uint"/><arg name="axis" type="uint"/><arg name="value" type="fixed"/><arg name="discrete" type="int"/></request>
    <request name="destroy" type="destructor"/>
  </interface>
  <interface name="zwlr_virtual_pointer_manager_v1" version="1">
    <request name="create_virtual_pointer"><arg name="seat" type="object" interface="wl_seat" allow-null="true"/><arg name="id" type="new_id" interface="zwlr_virtual_pointer_v1"/></request>
    <request name="destroy" type="destructor"/>
  </interface>
</protocol>
EOF
wayland-scanner client-header "$W/vp.xml" "$W/vp.h" && wayland-scanner private-code "$W/vp.xml" "$W/vp.c"
gcc -O2 -I"$W" -o "$W/vptr" "$H/vptr.c" "$W/vp.c" $(pkg-config --cflags --libs wayland-client)
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets"
cp -a "$SRC" "$C/quickshell/MacShell"
[ -d "$SRC/../shared" ] && cp -a "$SRC/../shared" "$C/quickshell/shared"
[ -n "$BASE" ] && cp -a "$BASE" "$C/quickshell/MacShellBase"
[ -n "$BASE" ] && [ -d "$BASE/../shared" ] && cp -a "$BASE/../shared" "$C/quickshell/shared"
echo '{"widgets":[]}' > "$C/macwidgets/settings.json"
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
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" BA_BASE="$BASE" BA_TIP_ONLY="$BA_TIP_ONLY" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/battery-a11y.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
