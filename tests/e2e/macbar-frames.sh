#!/bin/bash
# Item 232: does the menu bar still show a frame without the bar (the window resized for a popover, toast or Control Center
# and one presented frame has an empty scene)? Counts hits over many opens: a lossless recording of one output while the shell
# resizes its bar window MF_N times (Control Center, notification centre, a toast), then macbar_frames.py compares every
# frame of the bar strip's left part (menus, no clock, no tray) with the steady bar.
# Private stack like mem-growth.sh: mutter --headless --no-x11 -> nested Hyprland (headless output DP-1), own runtime dir,
# dbus and env -i, Xwayland off, no input device but the shell's IPC. Never touches the real desktop.
# Usage: gpu-job --shared tests/e2e/macbar-frames.sh [MacShell dir]   (exit 0 = no hit, 1 = hit or invalid run, 77 = skipped)
#   MF_N rounds (default 40)    MF_QS qs binary    MF_KEEP directory that keeps logs, recording and the hit frames
#   MF_WLDEBUG=1 logs the shell's Wayland protocol (qs.log) to see set_size / commit / buffer order
#   MF_STATIC_RULE=1 puts the bar's no_anim layer rule into the private config (otherwise only the shell's runtime rule applies)
#   MF_SCALE monitor scale (default 1)    MF_TOAST=0 skip the toast step
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" != --inner ]; then
    SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
    [ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
    QS=$(command -v "${MF_QS:-qs}") || { echo "missing: qs"; exit 77; }
    for t in mutter Hyprland hyprctl dbus-run-session setsid wf-recorder ffmpeg ffprobe gdbus cc python3; do command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }; done
    python3 -c 'import numpy, PIL' 2> /dev/null || { echo "missing: python3 numpy/PIL"; exit 77; }
    W=$(mktemp -d "$HOME/.cache/mfe.XXXXXX"); R=$(mktemp -d /tmp/mfe.XXXXXX); PG=""
    cleanup() {
        [ -n "$PG" ] && kill -TERM -- "-$PG" 2> /dev/null && sleep 1 && kill -KILL -- "-$PG" 2> /dev/null
        [ -n "$MF_KEEP" ] && mkdir -p "$MF_KEEP" && cp -a "$W/log" "$W/rec.mkv" "$MF_KEEP/" 2> /dev/null
        [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
        return 0
    }
    trap cleanup EXIT
    chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus" "$W/svc" "$W/home/.config/quickshell"
    CG=$(cut -d: -f3- /proc/self/cgroup)
    for s in awww awww-daemon brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run notify-send; do
        printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"
    done
    printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
    for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
    printf '#include <sys/prctl.h>\n__attribute__((constructor)) static void nodump(void) { prctl(PR_SET_DUMPABLE, 0); }\n' > "$W/nodump.c"
    cc -shared -fPIC -o "$W/nodump.so" "$W/nodump.c"
    printf '#!/bin/sh\nLD_PRELOAD="%s" exec "%s" "$@"\n' "$W/nodump.so" "$QS" > "$W/stubs/qs"
    chmod +x "$W/stubs/"*
    cp -a "$SRC" "$W/home/.config/quickshell/MacShell"
    cat > "$W/bus.conf" << EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth><servicedir>$W/svc</servicedir>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF
    set +e
    setsid -w env -i HOME="$W/home" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
      MF_N="${MF_N:-40}" MF_SCALE="${MF_SCALE:-1}" MF_TOAST="${MF_TOAST:-1}" MF_WLDEBUG="$MF_WLDEBUG" MF_STATIC_RULE="$MF_STATIC_RULE" \
      XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$W/home/.config" XDG_DATA_HOME="$W/home/.local/share" \
      XDG_CACHE_HOME="$W/home/.cache" XDG_STATE_HOME="$W/home/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
      dbus-run-session --config-file="$W/bus.conf" -- "$H/$(basename "$0")" --inner "$W" > "$W/log/scope.log" 2>&1 &
    PG=$!
    wait $PG
    kill -TERM -- "-$PG" 2> /dev/null; PG=""
    [ -s "$W/rec.mkv" ] || { echo "FAIL no recording"; tail -20 "$W/log/scope.log"; exit 1; }
    grep -qi "has crashed" "$W/log/qs.log" && { echo "FAIL shell crashed"; exit 1; }
    python3 -B "$H/macbar_frames.py" "$W/rec.mkv" "$W/log/steps.txt" "${MF_KEEP:+$MF_KEEP/hits}"
    exit $?
fi

# ---- inner: runs inside the private env ----
set +e
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"
[ -n "$W" ] && [ -n "$R" ] && [ "$R" != "/run/user/$(id -u)" ] || { echo "refusing: no private runtime dir"; exit 1; }
unset HYPRLAND_INSTANCE_SIGNATURE WAYLAND_DISPLAY
mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
cat > "$W/hypr.lua" << EOF
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0", scale = $MF_SCALE })
$([ -n "$MF_STATIC_RULE" ] && echo 'hl.layer_rule({ name = "macbar", match = { namespace = "macbar" }, no_anim = true })')
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true } })
EOF
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
[ -n "$sig" ] || { echo "no private Hyprland"; exit 1; }
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
hyprctl output create headless DP-1 > /dev/null; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
[ -n "$wl" ] || { echo "no private wayland socket"; exit 1; }
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
ipc() { qs -c MacShell ipc call "$@" > /dev/null 2>&1; }
if [ -n "$MF_WLDEBUG" ]; then WAYLAND_DEBUG=client qs -c MacShell > "$L/qs.log" 2>&1 & else qs -c MacShell > "$L/qs.log" 2>&1 & fi
for _ in $(seq 300); do grep -q "Configuration Loaded" "$L/qs.log" && break; sleep 0.1; done
sleep 15
# does the shell's runtime no_anim rule for the bar layer exist here? (Lua global it sets through hyprctl eval)
hyprctl eval 'return tostring(macshell_bar_rule)' > "$L/rule.txt" 2>&1
hyprctl layers > "$L/layers.txt" 2>&1
wf-recorder -o DP-1 -c libx264rgb -p preset=ultrafast -p crf=0 -f "$W/rec.mkv" > "$L/rec.log" 2>&1 &
REC=$!
sleep 3
step() { echo "$(cut -d' ' -f1 /proc/uptime) $*" >> "$L/steps.txt"; }
toast() { gdbus call --session --dest org.freedesktop.Notifications --object-path /org/freedesktop/Notifications --method org.freedesktop.Notifications.Notify mf 0 "" "Test $1" "body" '[]' '{}' 4000 > /dev/null 2>&1; }
for i in $(seq "$MF_N"); do
    step cc-open $i;    ipc controlcenter open;   sleep 1.5
    step cc-close $i;   ipc controlcenter close;  sleep 1.5
    step np-open $i;    ipc notifications open;   sleep 1.5
    step np-close $i;   ipc notifications close;  sleep 1.5
    [ "$MF_TOAST" = 1 ] && { step toast $i; toast "$i"; sleep 5.5; }
done
step end
kill -INT $REC; for _ in $(seq 100); do kill -0 $REC 2> /dev/null || break; sleep 0.2; done
qs -c MacShell kill > /dev/null 2>&1; sleep 1
kill $(jobs -p) 2> /dev/null
exit 0
