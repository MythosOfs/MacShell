#!/bin/bash
# Black-box regression for the shell crashing when it is asked to quit right after a live config reload (Leon, 06.12.2026:
# a deploy copied QML into the running config, Quickshell reloaded, `qs kill` 14-15 s later segfaulted in the teardown).
# After a reload there is more than one engine generation for a while (the reload popup has its own, the previous one may
# still be tearing down); stock Quickshell 0.3.2 then leaves the event loop and deletes the shell's windows after the
# application. The fix is in contrib/quickshell-capture-fix (IpcKillCommand quits the shell's generation).
# Private stack like mission-control.sh: mutter --headless --no-x11 -> nested Hyprland (3 outputs), own runtime dir, dbus
# and env -i, Xwayland off. Each round starts the shell, edits a QML file (Quickshell reloads), waits RX_GAP s and asks it
# to quit with `qs kill`; a round fails when no reload was seen, the shell prints "Quickshell has crashed" or it does not
# end within 20 s.
# Usage: gpu-job --shared tests/e2e/reload-exit.sh [MacShell dir]   (exit 0 = pass, 77 = skipped)
#   RX_QS     qs binary (default: qs in PATH)        RX_ROUNDS  rounds (default 5)
#   RX_GAP    seconds between reload and kill (default 0, while the reload popup is up)   RX_RELOAD=0  no reload (control)
#   RX_KEEP   directory that keeps the logs             RX_LEON=1  use copies of ~/.config/{macbar,macdock,macshell}
#   RX_KILLS  qs kill calls sent back to back (default 1; 2 = a second kill during the first one's teardown)
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" != --inner ]; then
    SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
    [ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
    QS=$(command -v "${RX_QS:-qs}") || { echo "missing: qs"; exit 77; }
    for t in cc mutter Hyprland hyprctl dbus-run-session setsid; do command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }; done
    x11() { ls -A /tmp/.X11-unix 2> /dev/null || true; }
    X0=$(x11)
    W=$(mktemp -d "$HOME/.cache/rxe.XXXXXX"); R=$(mktemp -d /tmp/rxe.XXXXXX); PG=""
    cleanup() {
        [ -n "$PG" ] && kill -TERM -- "-$PG" 2> /dev/null && sleep 1 && kill -KILL -- "-$PG" 2> /dev/null
        [ -n "$RX_KEEP" ] && mkdir -p "$RX_KEEP" && cp -a "$W/." "$RX_KEEP/"
        [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
        return 0
    }
    trap cleanup EXIT
    chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus" "$W/svc" "$W/home/.config/quickshell"
    CG=$(cut -d: -f3- /proc/self/cgroup)
    # no hardware, network, logind or systemd side effects; pgrep/pkill only see this stack
    for s in awww awww-daemon brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run notify-send; do
        printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"
    done
    printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
    for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
    # A crashing shell is what this test looks for; its core dump would make gpu-job quarantine the GPU for every agent.
    # Non-dumpable processes get no core at all (the kernel skips core_pattern), so qs runs with this preloaded.
    printf '#include <sys/prctl.h>\n__attribute__((constructor)) static void nodump(void) { prctl(PR_SET_DUMPABLE, 0); }\n' > "$W/nodump.c"
    cc -shared -fPIC -o "$W/nodump.so" "$W/nodump.c"
    printf '#!/bin/sh\nLD_PRELOAD="%s" exec "%s" "$@"\n' "$W/nodump.so" "$QS" > "$W/stubs/qs"
    chmod +x "$W/stubs/"*
    cp -a "$SRC" "$W/home/.config/quickshell/MacShell"
    [ -d "$SRC/../shared" ] && cp -a "$SRC/../shared" "$W/home/.config/quickshell/shared"
    # RX_LEON=1: the real settings (Liquid Glass bar/dock, wallpaper, widgets), copied, so the shell builds what Leon's does
    [ "$RX_LEON" = 1 ] && for d in macbar macdock macshell; do [ -d "$HOME/.config/$d" ] && cp -a "$HOME/.config/$d" "$W/home/.config/"; done
    cat > "$W/bus.conf" << EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth><servicedir>$W/svc</servicedir>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF
    set +e
    setsid -w env -i HOME="$W/home" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
      RX_ROUNDS="${RX_ROUNDS:-5}" RX_GAP="${RX_GAP:-0}" RX_RELOAD="${RX_RELOAD:-1}" RX_KILLS="${RX_KILLS:-1}" \
      XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$W/home/.config" XDG_DATA_HOME="$W/home/.local/share" \
      XDG_CACHE_HOME="$W/home/.cache" XDG_STATE_HOME="$W/home/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
      dbus-run-session --config-file="$W/bus.conf" -- "$H/reload-exit.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
    PG=$!
    wait $PG; rc=$?
    kill -TERM -- "-$PG" 2> /dev/null; PG=""
    for s in $(x11); do
        grep -qx "$s" <<< "$X0" && continue
        ss -xlpn 2> /dev/null | grep -F "/tmp/.X11-unix/$s" | grep -o 'pid=[0-9]*' | cut -d= -f2 | while read -r p; do
            grep -qF "$CG" "/proc/$p/cgroup" 2> /dev/null && echo "FAIL X11 socket $s from pid $p of this stack" >> "$W/log/result.txt"
        done
    done
    grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
    cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
    exit $rc
fi

# ---- inner: runs inside the private env ----
set +e
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; C="$XDG_CONFIG_HOME/quickshell/MacShell"
mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
cat > "$W/hypr.lua" << 'EOF'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0",    scale = 1 })
hl.monitor({ output = "DP-2", mode = "2560x1440@60", position = "2560x0", scale = 1 })
hl.monitor({ output = "DP-3", mode = "2560x1440@60", position = "5120x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true } })
EOF
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
HY=$!
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
for n in 1 2 3; do hyprctl output create headless "DP-$n" > /dev/null; done; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
loaded() { grep -c "Configuration Loaded" "$1" 2> /dev/null || true; }
pass=0
for i in $(seq "$RX_ROUNDS"); do
    log="$L/qs-$i.log"
    qs -c MacShell > "$log" 2>&1 &
    QS=$!
    for _ in $(seq 300); do [ "$(loaded "$log")" -ge 1 ] && break; sleep 0.1; done
    sleep 3
    if [ "$RX_RELOAD" = 1 ]; then
        # what a file-by-file deploy does to the running shell: a changed QML file under the watched config dir
        printf '\n' >> "$C/MacBar.qml"
        for _ in $(seq 300); do [ "$(loaded "$log")" -ge 2 ] && break; sleep 0.1; done
    fi
    reloaded=$(loaded "$log")
    sleep "$RX_GAP"
    # RX_KILLS=2: a second kill while the first one's teardown runs
    for _ in $(seq "$RX_KILLS"); do qs -c MacShell kill > /dev/null 2>&1; done
    for _ in $(seq 200); do kill -0 $QS 2> /dev/null || break; grep -q "has crashed" "$log" && break; sleep 0.1; done
    if [ "$RX_RELOAD" = 1 ] && [ "$reloaded" -lt 2 ]; then
        # without the reload the round only tested the control case and must not count as a pass
        echo "FAIL round $i: no reload seen" >> "$L/result.txt"
        kill -KILL $QS 2> /dev/null
    elif grep -q "has crashed" "$log"; then
        echo "FAIL round $i: $(grep -m1 'has crashed' "$log")" >> "$L/result.txt"
        kill -KILL $QS 2> /dev/null
    elif kill -0 $QS 2> /dev/null; then
        echo "FAIL round $i: shell still running 20 s after qs kill" >> "$L/result.txt"
        kill -KILL $QS 2> /dev/null
    else
        pass=$((pass + 1))
    fi
    wait $QS 2> /dev/null
    pkill -KILL -f "(^|/)(qs|quickshell)( |\$)" 2> /dev/null   # the crash handler's relaunch and reporter
    sleep 1
done
echo "rounds passed: $pass/$RX_ROUNDS (reload=$RX_RELOAD gap=${RX_GAP}s kills=$RX_KILLS)" >> "$L/result.txt"
# The nested Hyprland 0.57 segfaults when SIGTERM ends it (and ignores hl.dsp.exit() here); its core dump would make
# gpu-job quarantine the GPU. SIGKILL leaves no core. Crashes during the rounds still dump.
kill -KILL $HY 2> /dev/null; wait $HY 2> /dev/null
kill $(jobs -p) 2> /dev/null
[ "$pass" = "$RX_ROUNDS" ]
