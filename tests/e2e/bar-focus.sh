#!/bin/bash
# Keyboard focus of the menu bar on a private stack (Review 276-P1): mutter --headless --no-x11 -> nested Hyprland with two
# 2560x1440 outputs, own runtime dir, dbus and env -i; leaves the user's session untouched.
# A menu or popover open must not keep typing from an app clicked below the bar's surface (it is ~930 px high) or on the other
# output, and menus/popovers opened by mouse or Ctrl+F2 (`ipc menubar focus`) must still take Esc, arrows and Return.
# R1-R5 do the same for the Wi-Fi, Bluetooth, volume, notification and hub popovers (nmcli / bluetoothctl are stubs).
# The private bus has no service dir: nothing (portals, ...) is ever activated from it.
# Clicks come from vptr.c (zwlr_virtual_pointer_v1 into this compositor, never uinput), keys from wtype.
# Usage: gpu-job tests/e2e/bar-focus.sh [MacShell dir]   (exit 0 = pass, 77 = skipped; artifacts in $BAR_FOCUS_KEEP if set)
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; F="$L/result.txt"
mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
for n in 1 2; do hyprctl output create headless "DP-$n" > /dev/null; done; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
# a headless seat has no keyboard; one that stays from before qs starts lets the shell bind wl_keyboard
wtype -s 3600000 -k F24 &
qs -c MacShell > "$L/qs.log" 2>&1 &
for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
sleep 5
mkfifo "$W/vp"; "$W/vptr" 5120 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
click() { echo "move $1 $2" >&7; sleep 0.1; echo click >&7; sleep 0.5; }
point() { echo "move $1 $2" >&7; sleep 0.3; }
key() { for k in "$@"; do wtype -k "$k"; sleep 0.15; done; sleep 0.4; }
grab() { grim -g "$1" "$W/f-$2.png"; }      # $1 "x,y wxh"
# 1 when two captures differ in more than 200 pixels (a menu, popover or highlight), else 0
differs() { python3 -I -c '
import sys, PIL.Image as I
a, b = (I.open(f).convert("L") for f in sys.argv[1:3])
print(int(sum(1 for x, y in zip(a.getdata(), b.getdata()) if abs(x - y) > 24) > 200))' "$W/f-$1.png" "$W/f-$2.png"; }
fails=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1" >> "$F"; else echo "FAIL $1 (got $2, want $3)" >> "$F"; fails=$((fails + 1)); fi; }
typed() { sleep 0.6; grep -qF "$2" "$W/typed-$1.txt" 2> /dev/null && echo 1 || echo 0; }
term() {   # $1 name, $2 monitor, $3 $4 position: a floating kitty that appends every typed line to typed-$1.txt
  hyprctl eval "hl.dispatch(hl.dsp.focus({ monitor = \"$2\" }))" > /dev/null; sleep 0.3
  kitty --class bfterm --title "$1" -o confirm_os_window_close=0 sh -c "stty -echo; exec cat >> '$W/typed-$1.txt'" > /dev/null 2>&1 &
  for _ in $(seq 60); do hyprctl clients -j | grep -q "\"title\": \"$1\"" && break; sleep 0.25; done; sleep 0.5
  hyprctl eval "hl.dispatch(hl.dsp.window.move({ x = $3, y = $4, window = \"title:$1\" }))" > /dev/null; sleep 0.5
}
center() { hyprctl clients -j | python3 -I -c 'import json,sys
c=[c for c in json.load(sys.stdin) if c["title"]==sys.argv[1]][0]; print(c["at"][0]+c["size"][0]//2, c["at"][1]+c["size"][1]//2)' "$1"; }
term dp2 DP-2 3200 500; term dp1 DP-1 1500 1050
read -r X1 Y1 <<< "$(center dp1)"; read -r X2 Y2 <<< "$(center dp2)"
expect "app on DP-1 sits below the bar surface (y $Y1)" "$([ "$Y1" -gt 960 ] && echo 1 || echo 0)" 1
MB="0,0 900x520"; CCB="1900,40 660x860"; AM="0,30 300x420"; APPLE="22 12"; CC="${BAR_FOCUS_CC:-2413 12}"
PR="1700,36 860x760"; PL="0,36 760x760"     # where the status-item popovers and the hub popover drop down
click "$X1" "$Y1"; wtype start; key Return; expect "app types with nothing open" "$(typed dp1 start)" 1
point 1200 700; grab "$MB" base; grab "$CCB" cc-base; grab "$AM" am-base; grab "$PR" pr-base; grab "$PL" pl-base
grim -g "0,0 2560x40" "$W/bar.png"
# menu opened by mouse: arrows move the highlight, Esc closes
click $APPLE; point 40 14; grab "$MB" m-open; key Down Down; grab "$MB" m-down; key Escape; point 1200 700; grab "$MB" m-esc
expect "mouse menu opens" "$(differs base m-open)" 1; expect "mouse menu: Down moves the highlight" "$(differs m-open m-down)" 1
expect "mouse menu: Esc closes" "$(differs base m-esc)" 0
# menu open, click an app below the surface on the same output, type (the Review 276-P1 finding)
click $APPLE; grab "$MB" t2-open; click "$X1" "$Y1"; wtype below; key Return
expect "menu open, then click app below the bar surface: typing reaches it" "$(differs base t2-open)$(typed dp1 below)" 11
key Escape; click 1200 700
# menu open, click an app on the other output, type
click $APPLE; grab "$MB" t3-open; click "$X2" "$Y2"; wtype other; key Return
expect "menu open, then click app on the other output: typing reaches it" "$(differs base t3-open)$(typed dp2 other)" 11
hyprctl eval 'hl.dispatch(hl.dsp.focus({ monitor = "DP-1" }))' > /dev/null; click "$X1" "$Y1"; key Escape; click 1200 700
# Ctrl+F2 path: keyboard only, then a click into an app still takes the keyboard
click "$X1" "$Y1"; point 1200 700
qs -c MacShell ipc call menubar focus > /dev/null; sleep 0.8; grab "$MB" k-open; key Down Down; grab "$MB" k-down; key Escape; grab "$MB" k-esc
expect "Ctrl+F2 opens, Down moves, Esc closes" "$(differs base k-open)$(differs k-open k-down)$(differs base k-esc)" 110
qs -c MacShell ipc call menubar focus > /dev/null; sleep 0.8; click "$X1" "$Y1"; wtype kbpath; key Return
expect "Ctrl+F2 menu open, then click app below: typing reaches it" "$(typed dp1 kbpath)" 1
key Escape; click 1200 700
# Control Center opened by mouse (opens on release, unlike menus): Esc closes it
click $CC; sleep 1; grab "$CCB" cc-open; key Escape; sleep 0.6; point 1200 700; grab "$CCB" cc-esc
expect "mouse Control Center opens, Esc closes" "$(differs cc-base cc-open)$(differs cc-base cc-esc)" 10
click "$X1" "$Y1"; wtype end; key Return; expect "app types after all closed" "$(typed dp1 end)" 1
# menu opened by mouse: Down + Return runs the highlighted item and closes the menu
click $APPLE; point 40 14; grab "$AM" r-open; key Down Return; sleep 0.6; point 1200 700; grab "$AM" r-ret
expect "mouse menu: Down + Return runs the item and closes" "$(differs am-base r-open)$(differs am-base r-ret)" 10
# R1-R5: the popovers (Wi-Fi, Bluetooth, volume, notifications, hub) take Esc and, like the menus, never keep typing from an app
# clicked below the bar surface; R1 also from an app on the other output. Default x = this stack's bar (BAR_FOCUS_POPS overrides).
popcase() {   # $1 case, $2 x of the bar item, $3 capture region, $4 its empty capture
  click "$2" 12; sleep 0.8; grab "$3" "$1-open"; key Escape; point 1200 700; grab "$3" "$1-esc"
  click "$2" 12; sleep 0.8; click "$X1" "$Y1"; wtype "$1below"; key Return
  expect "$1 popover opens, Esc closes; open again, click app below: typing reaches it" \
    "$(differs "$4" "$1-open")$(differs "$4" "$1-esc")$(typed dp1 "$1below")" 101
  key Escape; click 1200 700
}
read -r XW XB XV XN XH <<< "${BAR_FOCUS_POPS:-2347 2263 2291 2319 50}"
popcase r1 "$XW" "$PR" pr-base
click "$XW" 12; sleep 0.8; click "$X2" "$Y2"; wtype r1other; key Return
expect "r1 popover open, then click app on the other output: typing reaches it" "$(typed dp2 r1other)" 1
hyprctl eval 'hl.dispatch(hl.dsp.focus({ monitor = "DP-1" }))' > /dev/null; click "$X1" "$Y1"; key Escape; click 1200 700
popcase r2 "$XB" "$PR" pr-base
popcase r3 "$XV" "$PR" pr-base
popcase r4 "$XN" "$PR" pr-base
popcase r5 "$XH" "$PL" pl-base
click "$X1" "$Y1"; wtype last; key Return; expect "app types after the popovers" "$(typed dp1 last)" 1
exit $((fails > 0))
fi

SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
# the stack must stay in the cgroup gpu-job guards (and kills on a GPU fault), so no systemd scope of its own
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs kitty wtype grim dbus-run-session setsid gcc wayland-scanner pkg-config; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
x11() { ls -A /tmp/.X11-unix 2> /dev/null || true; }
X0=$(x11)
# the runtime dir stays short: Hyprland's socket path must fit in 108 bytes
W=$(mktemp -d "$HOME/.cache/bfe.XXXXXX"); R=$(mktemp -d /tmp/bfe.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -TERM -- "-$PG" 2> /dev/null && sleep 1 && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$BAR_FOCUS_KEEP" ] && mkdir -p "$BAR_FOCUS_KEEP" && cp -a "$W/." "$BAR_FOCUS_KEEP/"
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
# no hardware, network, logind or systemd side effects; pgrep/pkill only see this stack
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
# NetworkManager / BlueZ never change on the host: canned Wi-Fi answers for the Wi-Fi popover, every action a no-op
cat > "$W/stubs/nmcli" << 'EOF'
#!/bin/sh
case "$*" in
*"IN-USE,SSID,SIGNAL,SECURITY dev wifi list"*) printf '*:Testnetz:82:WPA2\n :Nachbar:41:WPA2\n :Cafe:63:\n' ;;
*"NAME,TYPE,DEVICE connection show"*) printf 'Testnetz:802-11-wireless:wlan0\n' ;;
*"NAME,TYPE connection show"*) printf 'Testnetz:802-11-wireless\n' ;;
*"DEVICE,TYPE,STATE,CONNECTION dev"*) printf 'wlan0:wifi:connected:Testnetz\n' ;;
*"DEVICE,TYPE dev"*) printf 'wlan0:wifi\n' ;;
esac
exit 0
EOF
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/bluetoothctl"
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
chmod +x "$W/stubs/"*
# the subset of wlr-protocols' wlr-virtual-pointer-unstable-v1 that vptr.c uses (not packaged on every distro)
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
# no live widgets (clock, sysmon) under the menus the captures compare
echo '{"widgets":[]}' > "$C/macwidgets/settings.json"
cat > "$W/hypr.lua" << 'EOF'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0",    scale = 1 })
hl.monitor({ output = "DP-2", mode = "2560x1440@60", position = "2560x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true, disable_watchdog_warning = true } })
hl.window_rule({ name = "bf-float", match = { class = "^bfterm$" }, float = true })
hl.animation({ leaf = "windows", enabled = false })
EOF
cat > "$W/bus.conf" << EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF
set +e
# own session: the whole stack is one process group the trap can end, inside gpu-job's cgroup
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" BAR_FOCUS_CC="${BAR_FOCUS_CC:-}" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/bar-focus.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -TERM -- "-$PG" 2> /dev/null; PG=""
# nothing of this stack may have served X11 (Xwayland is off; a socket from someone else's job is not ours)
for s in $(x11); do
    grep -qx "$s" <<< "$X0" && continue
    ss -xlpn 2> /dev/null | grep -F "/tmp/.X11-unix/$s" | grep -o 'pid=[0-9]*' | cut -d= -f2 | while read -r p; do
        grep -qF "$CG" "/proc/$p/cgroup" 2> /dev/null && echo "FAIL X11 socket $s from pid $p of this stack" >> "$W/log/result.txt"
    done
done
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
