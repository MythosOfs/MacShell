#!/bin/bash
# Runs inside mission-control.sh's private env: builds the stack, then checks Mission Control from the outside only.
# Every output is recorded (lossless) while the scenes run; mc_frames.py checks the motion afterwards from the videos,
# the steady-state screenshots (shot-*.png) and the window lists (clients-*.json) left in $P.
P="$1"; PROF="$2"; R="$XDG_RUNTIME_DIR"; L="$P/log"; fails=0
ok() { echo "ok   $*" >> "$L/result.txt"; }
bad() { echo "FAIL $*" >> "$L/result.txt"; fails=$((fails + 1)); }
check() { local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
step() { echo "$(cut -d' ' -f1 /proc/uptime) $*" >> "$P/steps.log"; }

mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$P/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
for n in 1 2 3; do hyprctl output create headless "DP-$n" > /dev/null; done; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
hyprctl monitors -j > "$P/monitors.json"
# a headless seat has no keyboard; one that stays from before qs starts lets the shell bind wl_keyboard
wtype -s 3600000 -k F24 &
awww-daemon > "$L/awww.log" 2>&1 &
[ -f "$P/wall.jpg" ] && { sleep 0.5; awww img --transition-type none "$P/wall.jpg" > /dev/null 2>&1; }
# MACSHELL_CAPLOG names every capture view Mission Control creates and destroys and when it starts moving ("[mc] armed") or turns round mid-close ("[mc] turn <p>");
# MACSHELL_E2E_LATECAP holds mcH's snapshot back 2 s on its first open (s5), so that open starts on the 1.5 s cap and the picture lands late;
# MACSHELL_E2E_PICKMS widens the pick's 55 ms before the workspace switch to 100: the headless frame clock here stalls up to ~50 ms, so a
# reopen inside 55 ms often finds G not yet moved (s4early)
MACSHELL_CAPLOG=1 MACSHELL_E2E_LATECAP=mcH MACSHELL_E2E_PICKMS=100 qs -c MacShell > "$L/qs.log" 2>&1 &
QS=$!
for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
sleep 4
k() { kitty --class "$1" -o "background=$2" -o confirm_os_window_close=0 sh -c 'exec sleep 900' > /dev/null 2>&1 & }
addr() { hyprctl clients -j | python3 -c 'import json,sys; print(([c["address"] for c in json.load(sys.stdin) if c["class"]==sys.argv[1]]+[""])[0])' "$1"; }
k mcA '#8b1e1e'; k mcB '#1e5a8b'; k mcC '#1e8b3a'; k mcD '#6a1e8b'; k mcE '#8b4a1e'; k mcF '#8b6d1e'; k mcG '#1e7f8b'; k mcI '#8b1e6d'
for _ in $(seq 150); do [ "$(hyprctl clients -j | grep -c '"class": "mc')" -ge 8 ] && break; sleep 0.2; done
# tiled, like Leon's desktop
for cw in mcA:1 mcB:1 mcC:2 mcD:2 mcE:2 mcF:3 mcI:3 mcG:4; do
  hyprctl eval "hl.dispatch(hl.dsp.window.move({ workspace = \"${cw#*:}\", follow = false, window = \"address:$(addr "${cw%:*}")\" }))" > /dev/null
done
home() { hyprctl eval 'hl.dispatch(hl.dsp.focus({ workspace = "2" }))' > /dev/null; hyprctl eval 'hl.dispatch(hl.dsp.focus({ monitor = "DP-2" }))' > /dev/null; sleep 1; }
home
mc() { qs -c MacShell ipc call missioncontrol "$1" > /dev/null; }
layers() { hyprctl layers -j | grep -o '"namespace": "macmc"' | wc -l; }
gone() { for _ in $(seq 60); do [ "$(layers)" = 0 ] && return; sleep 0.05; done; false; }     # a loaded laptop can take 2 s to finish a close
# pixels of a window's kitty background on one output (cards are drawn above the dim, so their colour is exact)
px() { grim -t ppm -o "$1" - | python3 -c '
import sys
d=sys.stdin.buffer.read(); f=d.split(maxsplit=4); w,h=int(f[1]),int(f[2]); p=d[len(d)-w*h*3:]
c=bytes.fromhex(sys.argv[1]); print(sum(1 for i in range(0,len(p),3*7) if p[i:i+3]==c)*7)' "$2"; }
# every output's picture once it settled (two grabs 0.3 s apart agree): a snapshot still cross-fading in is not its tile's colour yet. A
# cut-off PNG (grim under load) is taken again
same() { python3 -c 'import sys; sys.exit(open(sys.argv[1], "rb").read() != open(sys.argv[2], "rb").read())' "$1" "$2" 2> /dev/null; }
shots() {
  local n f
  for n in 1 2 3; do
    f="$P/shot-$1-DP-$n.png"; rm -f "$f"
    for _ in 1 2 3 4 5 6; do
      grim -o "DP-$n" "$f.new" && tail -c 12 "$f.new" | grep -qa IEND || continue
      same "$f.new" "$f" && break
      mv "$f.new" "$f"; sleep 0.3
    done
    rm -f "$f.new"
  done
}
clients() { hyprctl clients -j > "$P/clients-$1.json"; }
# Mission Control capture views alive: created minus destroyed
mccaps() { echo $(($(grep -c '\[capture mc .*\] created' "$L/qs.log") - $(grep -c '\[capture mc .*\] destroyed' "$L/qs.log"))); }
armed() { timeout "${1:-1}" tail -n0 -F "$L/qs.log" 2> /dev/null | grep -q -m1 '\[mc\] armed'; }
TILE=30000  # a window tile is >100k px; a workspace-strip thumbnail stays well below this
# how long one `qs ipc call` takes to land: the pick-then-reopen scene has to hit the 100 ms (PICKMS) before the workspace switch
ipc_ms=$( { for _ in 1 2 3; do s=$(date +%s%N); mc close; echo $(( ($(date +%s%N) - s) / 1000000 )); done; } | sort -n | sed -n 2p)
wt_ms=$( { for _ in 1 2 3; do s=$(date +%s%N); wtype -s 1; echo $(( ($(date +%s%N) - s) / 1000000 )); done; } | sort -n | sed -n 2p)
echo "ipc call ${ipc_ms} ms, wtype ${wt_ms} ms" >> "$L/result.txt"
# qs stamps its "[mc]" lines in epoch ms; steps.log runs on uptime
clk=$(python3 -B -c 'import time; print(time.time() - float(open("/proc/uptime").read().split()[0]))')
inrange() { [ -n "$1" ] && awk "BEGIN { exit !($1 >= $2 && $1 <= $3) }"; }
# preview latency: from the ipc call (the keypress) to every card on every output showing its window's picture ("[mc] pics"), and to the end
# of the open morph ("[mc] landed"); the median of 9 opens, before the recorders load the machine
lat=""; land=""
for _ in $(seq 9); do
  n0=$(wc -l < "$L/qs.log"); t0=$(date +%s%3N); mc open; tp=""; tl=""
  for _ in $(seq 150); do
    s=$(tail -n +$((n0 + 1)) "$L/qs.log"); tp=$(grep -o -m1 '\[mc\] pics t=[0-9]*' <<< "$s" | cut -d= -f2); tl=$(grep -o -m1 '\[mc\] landed t=[0-9]*' <<< "$s" | cut -d= -f2)
    [ -n "$tp" ] && [ -n "$tl" ] && break; sleep 0.02
  done
  lat="$lat $([ -n "$tp" ] && echo $((tp - t0)) || echo none)"; land="$land $([ -n "$tl" ] && echo $((tl - t0)) || echo none)"
  sleep 0.5; mc close; gone; sleep 0.8
done
med() { tr ' ' '\n' <<< "$1" | grep . | sort -n | sed -n 5p; }
echo "preview latency ms:$lat (median $(med "$lat")); morph end ms:$land (median $(med "$land"))" >> "$L/result.txt"
check "previews all there before the open morph ends (median $(med "$lat") <= $(med "$land") ms)" test "$(med "$lat")" -le "$(med "$land")"
[ "$MC_E2E_ONLY" = lat ] && { kill $(jobs -p) 2> /dev/null; exit "$fails"; }
# after qs.log line $1: "<p> <pending captures>" of the last "[mc] close #k" whose overlay then unloaded ("[mc] unload #k"), waits up to 2 s
closed() {
  local s k
  for _ in $(seq 100); do
    s=$(tail -n +$(($1 + 1)) "$L/qs.log")
    k=$(grep -o '\[mc\] close #[0-9]*' <<< "$s" | tail -1 | cut -d'#' -f2)
    if [ -n "$k" ] && grep -q "\[mc\] unload #$k " <<< "$s"; then
      grep -o "\[mc\] close #$k p=[0-9.]* pending=[0-9-]*" <<< "$s" | sed 's/.*p=\([0-9.]*\) pending=\(.*\)/\1 \2/'; return
    fi
    sleep 0.02
  done
}
# waits for a log line (pattern, with its t=) after qs.log line $2, echoes the t= (epoch ms), empty after ~$3 ms
mcwait() {
  local m
  for _ in $(seq $((($3 + 19) / 20))); do
    m=$(tail -n +$(($2 + 1)) "$L/qs.log" | grep -o -m1 "$1")
    [ -z "$m" ] || { echo "${m##*t=}"; return; }
    sleep 0.02
  done
}

# follow-ups of the animation review (REVIEW-r5): a settled close's drain must let clicks through (no macmc surface
# while it runs, the delegates it drains stay alive), a reopen inside the drain's grace window must not cut the capture
# grace short (the unload waits the rest of SafeCapture's grace out), and a close before the flight ever started drains
# too (attached, pictureless captures get their grace instead of an instant unload)
mc_followups() {
  local n0 dt u l c ct ctt cp
  # s9. during the 400 ms drain the overlay is invisible; a click then has to reach the desktop
  step s9 open; mc open; sleep 1.5
  n0=$(wc -l < "$L/qs.log")
  step s9 close; mc close
  dt=$(mcwait '\[mc\] drain t=[0-9]*' "$n0" 2000)
  check "s9: a settled close ends in a drain" [ -n "$dt" ]
  l=3
  for _ in 1 2 3 4 5 6 7 8; do [ "$(layers)" = 0 ] && { l=0; break; }; sleep 0.02; done     # inside the drain window
  u=$(tail -n +$((n0 + 1)) "$L/qs.log" | grep -c '\[mc\] unload')
  c=$(mccaps)
  check "s9: no macmc surface during the drain (a click reaches the desktop)" [ "$l" = 0 ]
  check "s9: the drain really holds the delegates (captures alive, no unload yet)" test "$c" -gt 0 -a "$u" = 0
  sleep 1.5
  check "s9: overlays gone after the drain" [ "$(layers)" = 0 ]
  check "s9: capture views gone after the drain ($(mccaps) left)" [ "$(mccaps)" = 0 ]
  # s10. reopen right in the drain's grace window: the delegates' unload keeps the capture grace
  step s10 open; mc open; sleep 1.5
  n0=$(wc -l < "$L/qs.log")
  step s10 close; mc close
  dt=$(mcwait '\[mc\] drain t=[0-9]*' "$n0" 2000)
  step s10 reopen; mc open
  u=$(mcwait '\[mc\] unload #[0-9]* pending=[0-9-]* t=[0-9]*' "$n0" 2000)
  [ -n "$dt" ] && [ -n "$u" ] && echo "s10: unload $((u - dt)) ms after the drain began (want >= 240)" >> "$L/result.txt"
  check "s10: reopen in the early drain keeps the capture grace (unload >= 240 ms after the drain)" \
        test -n "$dt" -a -n "$u" -a $((u - dt)) -ge 240
  sleep 1.5
  check "s10: reopened after the drain" [ "$(layers)" = 3 ]
  step s10 end; mc close; sleep 1
  # s11. close before armed (progress 0, a card capture attached without a picture yet): drains instead of unloading at once
  step s11 open; mc open
  n0=$(wc -l < "$L/qs.log")
  for _ in $(seq 150); do tail -n +$((n0 + 1)) "$L/qs.log" | grep -q '\[capture mc .*\] attached' && break; sleep 0.01; done
  step s11 close; mc close
  ct=$(tail -n +$((n0 + 1)) "$L/qs.log" | grep -o '\[mc\] close #[0-9]* p=[0-9.]* pending=[0-9-]* t=[0-9]*' | head -1)
  ctt=${ct##*t=}; cp=${ct#*p=}; cp=${cp%% *}
  u=$(mcwait '\[mc\] unload #[0-9]* pending=[0-9-]* t=[0-9]*' "$n0" 2000)
  [ -n "$ctt" ] && [ -n "$u" ] && echo "s11: close at p=${cp:--}, unload $((u - ctt)) ms later (want >= 300)" >> "$L/result.txt"
  check "s11: a close before the flight (p=${cp:--}) drains: unload >= 300 ms after the close" \
        test -n "$ctt" -a -n "$u" -a $((u - ctt)) -ge 300 -a "$(awk "BEGIN { print (${cp:-2} < 0.05) }")" = 1
  # s12. (R6) a close while an early reopen still waits out the grace: the reopen is canceled, and the drain timer
  # itself must still unload the overlay — no input sequence may leave it loaded on captureDrain
  step s12 open; mc open; sleep 1.5
  n0=$(wc -l < "$L/qs.log")
  step s12 close; mc close
  dt=$(mcwait '\[mc\] drain t=[0-9]*' "$n0" 2000)
  step s12 reopen; mc open
  step s12 close2; mc close      # lands before the grace is over: cancels the pending reopen
  u=$(mcwait '\[mc\] unload #[0-9]* pending=[0-9-]* t=[0-9]*' "$n0" 2000)
  [ -n "$dt" ] && [ -n "$u" ] && echo "s12: close in the grace wait, unload $((u - dt)) ms after the drain began" >> "$L/result.txt"
  check "s12: a close in the grace wait unloads anyway (drain timer kept running, <= 450 ms)" \
        test -n "$dt" -a -n "$u" -a $((u - dt)) -le 450
  sleep 1
  check "s12: overlays gone" [ "$(layers)" = 0 ]
  check "s12: capture views gone ($(mccaps) left)" [ "$(mccaps)" = 0 ]
  sleep 1.5
  check "s9-s12: overlays gone" [ "$(layers)" = 0 ]
  check "s9-s12: qs alive" kill -0 $QS
  check "s9-s12: capture views gone ($(mccaps) left)" [ "$(mccaps)" = 0 ]
}

[ "$MC_E2E_ONLY" = drain ] && { mc_followups; kill $(jobs -p) 2> /dev/null; sleep 1; exit "$fails"; }

# Hyprland's window events with their time: a scene's change lands with its event, some ms after the step that asked for it
python3 -B -u -c '
import os, socket, sys
s = socket.socket(socket.AF_UNIX); s.connect(sys.argv[1])
for l in s.makefile("r"):
    if l.split(">>")[0] in ("openwindow", "closewindow", "movewindow", "fullscreen", "changefloatingmode"):
        print(open("/proc/uptime").read().split()[0], l.strip(), flush=True)
' "$R/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock" > "$P/events.log" 2> "$L/events.err" &
step rec
for n in 1 2 3; do
  wf-recorder -o "DP-$n" -c libx264rgb -p preset=ultrafast -p crf=0 -F scale=1280:-2:flags=neighbor -f "$P/rec-DP-$n.mkv" > "$L/rec-$n.log" 2>&1 &
done
sleep 2
# sync mark: every inactive window dims for a moment; mc_frames lines each video up on the first frame that changes
step sync; hyprctl eval 'hl.config({ decoration = { dim_inactive = true, dim_strength = 0.6 } })' > /dev/null; sleep 0.6
hyprctl eval 'hl.config({ decoration = { dim_inactive = false } })' > /dev/null; sleep 1.5

# 1. plain open / close on all three outputs
clients s1; step s1 open; mc open; sleep 1.5; shots s1; step s1 close; mc close; sleep 1.5
check "open: one overlay per output (s1)" [ -s "$P/shot-s1-DP-1.png" ]

# 2. SUPER+Up mid-open, again mid-close: ends open, the next toggle closes it. Sent once the motion runs, not after a fixed sleep
step s2 open; mc open; armed 3; sleep 0.04; step s2 toggle1; mc toggle; sleep 0.06; step s2 toggle2; mc toggle; sleep 1.5
check "interrupt open/close/open ends open" [ "$(layers)" = 3 ]
step s2 close; mc toggle; sleep 1.5
check "then toggle closes" [ "$(layers)" = 0 ]

# 3. pick a workspace on one screen: only that screen changes, the pick lands on that monitor
step s3 open; mc open; sleep 1.5
check "open: one overlay per output" [ "$(layers)" = 3 ]
open_caps=$(mccaps)
step s3 key4; wtype 4
# the picked workspace's snapshots arrive with the capture gate's stagger (slower under load): wait for G's tile, up to 6 s
for _ in $(seq 30); do [ "$(px DP-2 1e7f8b)" -gt $TILE ] && break; sleep 0.2; done
shots s3
a=$(px DP-1 8b1e1e); g1=$(px DP-1 1e7f8b); g2=$(px DP-2 1e7f8b); c2=$(px DP-2 1e8b3a); f3=$(px DP-3 8b6d1e); g3=$(px DP-3 1e7f8b)
echo "pick px: A@1=$a G@1=$g1 G@2=$g2 C@2=$c2 F@3=$f3 G@3=$g3" >> "$L/result.txt"
check "pick 4 on DP-2 shows WS4 there" test "$g2" -gt $TILE -a "$c2" -lt $TILE
check "DP-1 and DP-3 keep their own workspace" test "$a" -gt $TILE -a "$f3" -gt $TILE -a "$g1" -lt $TILE -a "$g3" -lt $TILE
step s3 return; wtype -k Return; sleep 1.5
ws=$(hyprctl monitors -j | python3 -c 'import json,sys; print(" ".join(f"{m["name"]}={m["activeWorkspace"]["id"]}" for m in sorted(json.load(sys.stdin),key=lambda m:m["name"])))')
check "Return focuses the pick on its monitor ($ws)" [ "$ws" = "DP-1=1 DP-2=4 DP-3=3" ]
check "focused window is G" sh -c 'hyprctl activewindow -j | grep -q "\"class\": \"mcG\""'
check "close: overlays gone" [ "$(layers)" = 0 ]
clients s3
# capture off after close: every capture view Mission Control made while open is gone again
sleep 1
n=$(mccaps); check "capture views gone after close ($n left, $open_caps while open)" test "$n" = 0 -a "$open_caps" -gt 0
home

# 4. pick WS4 on DP-2, Return, and SUPER+Up again: before the workspace switch (early, 100 ms here) and after it (late).
# G is flying home when the reopen lands and must turn round from where it is
dp2ws() { hyprctl monitors -j | python3 -c 'import json,sys; print([m["activeWorkspace"]["id"] for m in json.load(sys.stdin) if m["name"]=="DP-2"][0])'; }
for v in early late; do
  # The reopen must land after Return, and before the switch (early, DP-2 stays on 2) or after it (late, on 4), while G is still
  # flying: it turns at p (the "[mc] turn" log) no higher than 0.8, or a 15-25 fps recorder sees no frame of the dip, and no lower than
  # 0.1, or G is home (R) and the turn looks like a fresh open. lead = ms from Return to the reopen landing, steered by each miss.
  # No prep after the last try, so a miss stays visible to the checks; a try without a logged turn is a miss
  if [ $v = early ]; then want=2 lead=60 lo=0 hi=0.8; else want=4 lead=150 lo=0.1 hi=1; fi
  for try in 1 2 3 4 5 6 7 8; do
    [ $try = 1 ] || { mc close; sleep 1.5; home; }
    step "s4$v open"; mc open; sleep 1.5; wtype 4
    for _ in $(seq 30); do [ "$(px DP-2 1e7f8b)" -gt $TILE ] && break; sleep 0.2; done
    d=$((ipc_ms - wt_ms - lead))     # >= 0: the IPC call starts first, else the key
    n0=$(wc -l < "$L/qs.log")
    if [ $d -ge 0 ]; then step "s4$v reopen"; mc open & sleep "0.$(printf %03d $d)"; step "s4$v return"; wtype -k Return; wait $!
    else step "s4$v return"; wtype -k Return & sleep "0.$(printf %03d $((-d)))"; step "s4$v reopen"; mc open; wait $!; fi
    sleep 1; l=$(layers); w=$(dp2ws); tl=$(tail -n +$((n0 + 1)) "$L/qs.log" | grep -o '\[mc\] turn [0-9.]* t=[0-9]*' | tail -1)
    p=$(cut -d' ' -f3 <<< "$tl"); tt=${tl##*t=}
    echo "s4$v try $try: lead $lead ms, layers $l, DP-2 ws $w, turned at p ${p:--}" >> "$L/result.txt"
    if [ "$l" != 3 ]; then lead=$((lead + 15))                      # overtook Return, which then closed the overview
    elif [ "$w" != $want ]; then [ "$w" = 4 ] && lead=$((lead - 10)) || lead=$((lead + 15))
    elif [ -z "$p" ]; then lead=$((lead - 15))                      # no turn: G was home before the reopen
    elif awk "BEGIN { exit !($p > $hi) }"; then lead=$((lead + 5))
    elif awk "BEGIN { exit !($p < $lo) }"; then lead=$((lead - 15))
    else break; fi
  done
  # the turn of the try the checks see, on the steps' clock: mc_frames looks for G's dip and rise around it
  [ -n "$tt" ] && awk "BEGIN { printf \"%.3f s4$v turn\\n\", $tt / 1000 - $clk }" >> "$P/steps.log"
  check "s4$v: turned round at p=${p:--} (want $lo..$hi)" inrange "$p" $lo $hi
  sleep 1.5
  dp2ws > "$P/pick-$v.txt"
  check "s4$v: DP-2 on workspace $(cat "$P/pick-$v.txt") after the reopen (want $want: 2 = switch cancelled, 4 = switch done)" [ "$(cat "$P/pick-$v.txt")" = $want ]
  check "s4$v: reopened" [ "$(layers)" = 3 ]
  step "s4$v close"; mc close; sleep 1.5; home
done

# 5. a window opens right before Mission Control (its snapshot is held back past the start; its neighbours re-tile during the flight)
hyprctl eval 'hl.dispatch(hl.dsp.focus({ monitor = "DP-1" }))' > /dev/null; sleep 0.5; clients s5pre
k mcH '#5a8b1e'
for _ in $(seq 200); do [ -n "$(addr mcH)" ] && break; sleep 0.02; done
step s5 open; mc open; sleep 3; shots s5; clients s5
step s5 close; mc close; sleep 1.5; home

# 6. a window closes once the close flight runs (about 150 ms into it, p ~0.15): its card is seen flying before, then never lands on the
# place the window had. Timed from the return of the close call, so the flight has started; mc_frames checks that it was seen mid-flight
step s6 open; mc open; sleep 1.5; shots s6; clients s6pre
e=$(addr mcE)
step s6 close; mc close; step s6 closing; sleep 0.15
step s6 closewin; hyprctl eval "hl.dispatch(hl.dsp.window.close({ window = \"address:$e\" }))" > /dev/null; sleep 1.5
check "close while window closes: overlays gone" [ "$(layers)" = 0 ]
clients s6
step s6 reopen; mc open; sleep 1.5
check "reopen after that" [ "$(layers)" = 3 ]
check "closed window E not shown" [ "$(px DP-2 8b4a1e)" -lt 2000 ]
mc close; sleep 1.5; home

# 6b. the same with a fullscreen toggle (D on DP-2, C then hidden behind it) and a float toggle (A on DP-1) after the close has begun
step s6b open; mc open; sleep 1.5; shots s6b; clients s6bpre
d=$(addr mcD); a=$(addr mcA)
step s6b close; mc close; step s6b closing; sleep 0.15
step s6b change; hyprctl eval "hl.dispatch(hl.dsp.window.fullscreen({ mode = \"fullscreen\", action = \"toggle\", window = \"address:$d\" })); hl.dispatch(hl.dsp.window.float({ action = \"toggle\", window = \"address:$a\" }))" > /dev/null
sleep 1.5; clients s6b
check "fullscreen/float during close: overlays gone" [ "$(layers)" = 0 ]
step s6b restore; hyprctl eval "hl.dispatch(hl.dsp.window.fullscreen({ mode = \"fullscreen\", action = \"toggle\", window = \"address:$d\" })); hl.dispatch(hl.dsp.window.float({ action = \"toggle\", window = \"address:$a\" }))" > /dev/null
sleep 1; home

# 6c. close vs. a window event, every cell of {fullscreen, close, move} x {focused output DP-2, other output DP-1} x {just before the
# close (pre), early in the flight (early), late in it (late)}: no card whose window the event moved, re-tiled or hid lands opaque on the
# old place (mc_frames). The phase is checked from qs's own "[mc] event/close" lines. In flight, the event is sent alongside the close
# (hyprctl lands slower than qs's ipc, one after the other the event comes too late), its offset steered by how far qs saw it from target
respawn() {     # $1 class, $2 workspace, $3 colour: a closed window back, tiled (a kitty started again can come up maximized)
  hyprctl eval "hl.dispatch(hl.dsp.focus({ workspace = \"$2\" }))" > /dev/null; k "$1" "#$3"
  for _ in $(seq 150); do [ -n "$(addr "$1")" ] && break; sleep 0.02; done
  hyprctl eval "hl.dispatch(hl.dsp.window.fullscreen({ mode = \"maximized\", action = \"unset\", window = \"address:$(addr "$1")\" }))" > /dev/null; sleep 0.2
  check "$1 back tiled" [ "$(hyprctl clients -j | python3 -c 'import json,sys; print([c["fullscreen"] for c in json.load(sys.stdin) if c["class"]==sys.argv[1]])' "$1")" = "[0]" ]
}
ev() {     # $1 kind, $2 window class, $3 its workspace: the event the cell sends
  local x; x=$(addr "$2")
  case $1 in
    fs) hyprctl eval "hl.dispatch(hl.dsp.window.fullscreen({ mode = \"fullscreen\", action = \"toggle\", window = \"address:$x\" }))" ;;
    close) hyprctl eval "hl.dispatch(hl.dsp.window.close({ window = \"address:$x\" }))" ;;
    move) hyprctl eval "hl.dispatch(hl.dsp.window.move({ workspace = \"$([ "$3" = 1 ] && echo 3 || echo 4)\", follow = false, window = \"address:$x\" }))" ;;
  esac > /dev/null
}
undo() {   # puts the cell's window back where it was
  case $1 in
    fs) ev fs "$2" ;;
    close) respawn "$2" "$3" "$4" ;;
    move) hyprctl eval "hl.dispatch(hl.dsp.window.move({ workspace = \"$3\", follow = false, window = \"address:$(addr "$2")\" }))" > /dev/null ;;
  esac
  sleep 0.5; home
}
respawn mcE 2 8b4a1e; sleep 0.5; home     # s6 closed it: the matrix starts from the full tiled desktop
for cell in fs:f:mcD:2:6a1e8b fs:o:mcA:1:8b1e1e close:f:mcE:2:8b4a1e close:o:mcB:1:1e5a8b move:f:mcE:2:8b4a1e move:o:mcB:1:1e5a8b; do
  IFS=: read -r kind out w ws hex <<< "$cell"
  evn=$(case $kind in fs) echo fullscreen ;; close) echo closewindow ;; move) echo movewindow ;; esac)
  for ph in pre early late; do
    id="m-$kind-$out-$ph"; off=0; tgt=$([ $ph = late ] && echo 265 || echo 50)     # ms after the close: p 0.018 / 0.70
    for try in 1 2 3 4 5 6; do
      [ $try = 1 ] || undo "$kind" "$w" "$ws" "$hex"
      step "$id open"; mc open; sleep 1.5; shots "$id"; clients "${id}pre"; cp "$P/clients-${id}pre.json" "$P/clients-${id}pre-t$try.json"     # a respawn can tile elsewhere: every try's real places stay on the paths
      n0=$(wc -l < "$L/qs.log")
      if [ $ph = pre ]; then step "$id change"; ev $kind $w $ws; step "$id close"; mc close
      else
        step "$id close"
        ( sleep "$(awk -v o="$off" 'BEGIN { print (o > 0 ? o : 0) }')"; step "$id change"; ev $kind $w $ws ) &
        sleep "$(awk -v o="$off" 'BEGIN { print (o < 0 ? -o : 0) }')"; mc close; wait $!
      fi
      sleep 1.5; clients "$id"; cp "$P/clients-$id.json" "$P/clients-$id-t$try.json"; step "$id end"
      s=$(tail -n +$((n0 + 1)) "$L/qs.log")
      e=$(grep -o "\[mc\] event $evn p=[0-9.]* t=[0-9]*" <<< "$s" | head -1); c=$(grep -o '\[mc\] close #[0-9]* p=[0-9.]* .*t=[0-9]*' <<< "$s" | head -1)
      ep=$(sed 's/.* p=\([0-9.]*\) .*/\1/' <<< "$e"); et=${e##*t=}; ct=${c##*t=}
      echo "$id try $try: offset ${off}s, event ${e:--} / close ${c:--}" >> "$L/result.txt"
      case $ph in
        pre) [ -n "$e" ] && [ -n "$c" ] && [ $((ct - et)) -ge 0 ] && [ $((ct - et)) -lt 120 ] && break ;;     # qs got the event standing open, closed before the 120 ms debounced re-read
        early) inrange "$ep" 0.3 0.999 && break ;;
        late) inrange "$ep" 0.008 0.04 && break ;;
      esac
      [ -n "$e" ] && [ -n "$c" ] && off=$(awk -v o="$off" -v d=$((tgt - (et - ct))) -v g=$([ $try = 1 ] && echo 1 || echo 0.5) 'BEGIN { print o + g * d / 1000 }')     # damped: the lag jitters ~50 ms
    done
    case $ph in
      pre) check "$id: window event right before the close ($((ct - et)) ms)" [ -n "$e" -a -n "$c" -a $((ct - et)) -ge 0 -a $((ct - et)) -lt 120 ] ;;
      early) check "$id: window event early in the close flight (p=${ep:--})" inrange "$ep" 0.3 0.999 ;;
      late) check "$id: window event late in the close flight (p=${ep:--})" inrange "$ep" 0.008 0.04 ;;
    esac
    check "$id: overlays gone" gone
    undo "$kind" "$w" "$ws" "$hex"
  done
done

# 7. a fullscreen window on DP-3 with a tiled neighbour behind it
f=$(addr mcF)
hyprctl eval "hl.dispatch(hl.dsp.focus({ window = \"address:$f\" }))" > /dev/null
hyprctl eval "hl.dispatch(hl.dsp.window.fullscreen({ mode = \"fullscreen\", action = \"toggle\", window = \"address:$f\" }))" > /dev/null; sleep 1
clients s7; step s7 open; mc open; sleep 1.5; shots s7; step s7 close; mc close; sleep 1.5
home

# 8. open/close storm, still recorded: (a) closed while a capture's first frame is in flight (attached, no picture yet: a frame reply on a
# destroyed object kills the shell's Wayland connection), (b) closed mid-flight after the start, so the overlay unloads at the end of the
# turned-round flight. Each close is coupled to the state it needs; qs logs that state as the close arrives ("[mc] close #k p= pending=")
# and the overlay's unload after it ("[mc] unload #k"); the counts say how often both were really reached
clients s8; mc open; sleep 1.5; shots s8; mc close; sleep 1.5
pend=0
step s8a
for i in 1 2 3 4 5 6; do
  n0=$(wc -l < "$L/qs.log"); mc open
  for _ in $(seq 150); do tail -n +$((n0 + 1)) "$L/qs.log" | grep -q '\[capture mc .*\] attached' && break; sleep 0.01; done
  mc close; c=$(closed "$n0")
  echo "s8a try $i: close at p/pending ${c:-- (no unload)}" >> "$L/result.txt"
  [ -n "$c" ] && [ "${c#* }" -gt 0 ] && pend=$((pend + 1))
  sleep 0.6
done
check "s8a: closed with a capture frame in flight, then unloaded ($pend of 6)" [ "$pend" -ge 3 ]
fl=0
step s8b
for d in 0 0.1 0.2; do for _ in 1 2; do
  n0=$(wc -l < "$L/qs.log"); mc open; a=0; armed 3 && a=1; sleep $d; mc close; c=$(closed "$n0")
  echo "s8b try: armed $a, close at p/pending ${c:-- (no unload)}" >> "$L/result.txt"
  [ $a = 1 ] && [ -n "$c" ] && awk "BEGIN { exit !(${c% *} > 0 && ${c% *} < 1) }" && fl=$((fl + 1))
  sleep 0.8
done; done
check "s8b: closed mid-flight after the start (0 < p < 1), then unloaded ($fl of 6)" [ "$fl" = 6 ]
step s8 end
sleep 1
pkill -INT -x wf-recorder; for _ in $(seq 50); do pgrep -x wf-recorder > /dev/null || break; sleep 0.2; done
check "open/close storm before and right after the start: qs alive" kill -0 $QS
check "qs alive" kill -0 $QS
check "final close: overlays gone" [ "$(layers)" = 0 ]
check "final close: capture views gone ($(mccaps) left)" [ "$(mccaps)" = 0 ]
mc_followups
kill $(jobs -p) 2> /dev/null; sleep 1
[ "$fails" = 0 ]
