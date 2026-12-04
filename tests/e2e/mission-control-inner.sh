#!/bin/bash
# Runs inside mission-control.sh's private env: builds the stack, then checks Mission Control from the outside only.
W="$1"; R="$XDG_RUNTIME_DIR"; L="$W/log"; fails=0
ok() { echo "ok   $*" >> "$L/result.txt"; }
bad() { echo "FAIL $*" >> "$L/result.txt"; fails=$((fails + 1)); }
check() { local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$2" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
for n in 1 2 3; do hyprctl output create headless "DP-$n" > /dev/null; done; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
# a headless seat has no keyboard; one that stays from before qs starts lets the shell bind wl_keyboard
wtype -s 3600000 -k F24 &
awww-daemon > "$L/awww.log" 2>&1 &
# MACSHELL_CAPLOG names every capture view Mission Control creates and destroys: that is how "capture off after close" is observed
MACSHELL_CAPLOG=1 qs -c MacShell > "$L/qs.log" 2>&1 &
QS=$!
for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
sleep 4
k() { kitty --class "$1" -o "background=$2" -o confirm_os_window_close=0 sh -c 'exec sleep 600' > /dev/null 2>&1 & }
k mcA '#8b1e1e'; k mcB '#1e5a8b'; k mcC '#1e8b3a'; k mcD '#6a1e8b'; k mcE '#8b4a1e'; k mcF '#8b6d1e'; k mcG '#1e7f8b'
for _ in $(seq 150); do [ "$(hyprctl clients -j | grep -c '"class": "mc')" -ge 7 ] && break; sleep 0.2; done
# tiled, like Leon's desktop (the float-all rule does not match on Hyprland 0.57)
for cw in mcA:1 mcB:1 mcC:2 mcD:2 mcE:2 mcF:3 mcG:4; do
  a=$(hyprctl clients -j | python3 -c 'import json,sys; print([c["address"] for c in json.load(sys.stdin) if c["class"]==sys.argv[1]][0])' "${cw%:*}")
  hyprctl eval "hl.dispatch(hl.dsp.window.move({ workspace = \"${cw#*:}\", follow = false, window = \"address:$a\" }))" > /dev/null
done
home() { hyprctl eval 'hl.dispatch(hl.dsp.focus({ workspace = "2" }))' > /dev/null; hyprctl eval 'hl.dispatch(hl.dsp.focus({ monitor = "DP-2" }))' > /dev/null; sleep 1; }
home
mc() { qs -c MacShell ipc call missioncontrol "$1" > /dev/null; }
layers() { hyprctl layers -j | grep -o '"namespace": "macmc"' | wc -l; }
# pixels of a window's kitty background on one output (cards are drawn above the dim, so their colour is exact)
px() { grim -t ppm -o "$1" - | python3 -c '
import sys
d=sys.stdin.buffer.read(); f=d.split(maxsplit=4); w,h=int(f[1]),int(f[2]); p=d[len(d)-w*h*3:]
c=bytes.fromhex(sys.argv[1]); print(sum(1 for i in range(0,len(p),3*7) if p[i:i+3]==c)*7)' "$2"; }
# Mission Control capture views alive: created minus destroyed
mccaps() { echo $(($(grep -c '\[capture mc .*\] created' "$L/qs.log") - $(grep -c '\[capture mc .*\] destroyed' "$L/qs.log"))); }
TILE=30000  # a window tile is >100k px; a workspace-strip thumbnail stays well below this

# 1. pick a workspace on one screen: only that screen changes, the pick lands on that monitor
mc open; sleep 1.5
check "open: one overlay per output" [ "$(layers)" = 3 ]
open_caps=$(mccaps)
wtype 4
# the picked workspace's snapshots arrive with the capture gate's stagger (slower under load): wait for G's tile, up to 6 s
for _ in $(seq 20); do [ "$(px DP-2 1e7f8b)" -gt $TILE ] && break; sleep 0.3; done
a=$(px DP-1 8b1e1e); g1=$(px DP-1 1e7f8b); g2=$(px DP-2 1e7f8b); c2=$(px DP-2 1e8b3a); f3=$(px DP-3 8b6d1e); g3=$(px DP-3 1e7f8b)
echo "pick px: A@1=$a G@1=$g1 G@2=$g2 C@2=$c2 F@3=$f3 G@3=$g3" >> "$L/result.txt"
check "pick 4 on DP-2 shows WS4 there" test "$g2" -gt $TILE -a "$c2" -lt $TILE
check "DP-1 and DP-3 keep their own workspace" test "$a" -gt $TILE -a "$f3" -gt $TILE -a "$g1" -lt $TILE -a "$g3" -lt $TILE
wtype -k Return; sleep 1.5
ws=$(hyprctl monitors -j | python3 -c 'import json,sys; print(" ".join(f"{m["name"]}={m["activeWorkspace"]["id"]}" for m in sorted(json.load(sys.stdin),key=lambda m:m["name"])))')
check "Return focuses the pick on its monitor ($ws)" [ "$ws" = "DP-1=1 DP-2=4 DP-3=3" ]
check "focused window is G" sh -c 'hyprctl activewindow -j | grep -q "\"class\": \"mcG\""'
check "close: overlays gone" [ "$(layers)" = 0 ]
# 2. capture off after close: every capture view Mission Control made while open is gone again
sleep 1
n=$(mccaps); check "capture views gone after close ($n left, $open_caps while open)" test "$n" = 0 -a "$open_caps" -gt 0
home
# 3. SUPER+Up mid-open, again mid-close: ends open; the next toggle closes it
mc toggle; sleep 0.2; mc toggle; sleep 0.12; mc toggle; sleep 1.2
check "interrupt open/close/open ends open" [ "$(layers)" = 3 ]
mc toggle; sleep 1.2
check "then toggle closes" [ "$(layers)" = 0 ]
# 4. a window closes while Mission Control closes: no crash, nothing left behind, reopens cleanly without it
mc open; sleep 1.5
e=$(hyprctl clients -j | python3 -c 'import json,sys; print([c["address"] for c in json.load(sys.stdin) if c["class"]=="mcE"][0])')
hyprctl eval "hl.dispatch(hl.dsp.window.close({ window = \"address:$e\" }))" > /dev/null; sleep 0.05; mc toggle; sleep 1.2
check "close while window closes: overlays gone" [ "$(layers)" = 0 ]
mc open; sleep 1.5
check "reopen after that" [ "$(layers)" = 3 ]
check "closed window E not shown" [ "$(px DP-2 8b4a1e)" -lt 2000 ]
mc close; sleep 1.2
check "qs alive" kill -0 $QS
check "final close: overlays gone" [ "$(layers)" = 0 ]
check "final close: capture views gone ($(mccaps) left)" [ "$(mccaps)" = 0 ]
kill $(jobs -p) 2> /dev/null; sleep 1
[ "$fails" = 0 ]
