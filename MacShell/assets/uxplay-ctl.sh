#!/usr/bin/env bash
# iPhone Mirroring (AirPlay receiver) for MacShell: runs uxplay as one detached, tracked process.
#   uxplay-ctl.sh status            -> prints missing | stopped | running
#   uxplay-ctl.sh start [NAME]      -> starts uxplay advertised as NAME (default: hostname); prints the status
#   uxplay-ctl.sh restart [NAME]    -> stop, then start (a new name needs a new mDNS announcement)
#   uxplay-ctl.sh stop              -> stops the uxplay this script started; prints the status
# uxplay runs in its own session (setsid), so the shell restarting or crashing neither kills it nor leaves a zombie: its
# parent (this script) exits right away and the user's service manager reaps it. A pid file plus a /proc check makes
# start idempotent and stop never hit an unrelated process that reused the pid. Start and stop serialise on a lock.
set -u

run="${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}"
dir="$run/macshell-uxplay"
pidf="$dir/uxplay.pid"
log="$dir/uxplay.log"
chmod_bin=$(command -v chmod 2>/dev/null || printf '%s' /bin/chmod)
stat_bin=$(command -v stat 2>/dev/null || printf '%s' /bin/stat)

prepare_dir() {
    mkdir -p "$dir" || return 1
    [ -d "$dir" ] && [ ! -L "$dir" ] || return 1
    [ "$("$stat_bin" -c '%u' -- "$dir" 2>/dev/null)" = "$(id -u)" ] || return 1
    "$chmod_bin" 700 "$dir" || return 1
    [ "$("$stat_bin" -c '%a' -- "$dir" 2>/dev/null)" = 700 ] || return 1
    [ ! -L "$dir/lock" ] || return 1
    if [ -e "$dir/lock" ]; then
        [ -f "$dir/lock" ] || return 1
        [ "$("$stat_bin" -c '%u' -- "$dir/lock" 2>/dev/null)" = "$(id -u)" ] || return 1
    fi
    for f in "$pidf" "$log" "$dir/state"; do
        [ ! -L "$f" ] || return 1
        if [ -e "$f" ]; then
            [ -f "$f" ] || return 1
            [ "$("$stat_bin" -c '%u' -- "$f" 2>/dev/null)" = "$(id -u)" ] || return 1
        fi
    done
}

ours() {   # prints the pid of the uxplay we started, if it is still that process
    [ -f "$pidf" ] && [ ! -L "$pidf" ] || return 1
    local pid
    pid=$(cat "$pidf" 2>/dev/null) || return 1
    case $pid in '' | *[!0-9]*) return 1 ;; esac
    [ "$(cat "/proc/$pid/comm" 2>/dev/null)" = uxplay ] && alive "$pid" || return 1
    printf '%s\n' "$pid"
}

alive() {   # running and not yet a zombie waiting to be reaped
    local st
    st=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
    st=${st##*) }
    [ "${st%% *}" != Z ]
}

status() {
    if ours >/dev/null; then echo running
    elif command -v uxplay >/dev/null 2>&1; then echo stopped
    else echo missing
    fi
}

stop() {
    local pid
    if pid=$(ours); then
        kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
        for _ in $(seq 30); do
            alive "$pid" || break
            sleep 0.1
        done
        alive "$pid" && kill -KILL -- "-$pid" 2>/dev/null
    fi
    rm -f "$pidf"
}

start() {
    local name=$1 pid vs=()
    ours >/dev/null && return 0
    command -v uxplay >/dev/null 2>&1 || { echo "uxplay is not installed" >&2; return 1; }
    # AirPlay names are UTF-8; drop control characters and keep it short. Empty -> hostname.
    name=$(printf '%s' "$name" | tr -d '\000-\037\177' | cut -c1-63)
    [ -n "$name" ] || name=$(cat /proc/sys/kernel/hostname 2>/dev/null)
    [ -n "$name" ] || name=MacShell
    # Hyprland: a native Wayland window; otherwise let GStreamer pick.
    if [ -n "${WAYLAND_DISPLAY:-}" ] && gst-inspect-1.0 waylandsink >/dev/null 2>&1; then vs=(-vs waylandsink); fi
    # setsid without -f: the background child is not a group leader, so it calls setsid() itself and $! is uxplay.
    # 9>&-: uxplay must not inherit the lock, or every later start/stop would wait on it.
    setsid uxplay -n "$name" -nh "${vs[@]}" </dev/null >"$log" 2>&1 9>&- &
    pid=$!
    printf '%s\n' "$pid" >"$pidf"
    sleep 0.6
    if ! alive "$pid"; then
        wait "$pid" 2>/dev/null
        rm -f "$pidf"
        echo "uxplay exited: $(tail -n 3 "$log" 2>/dev/null | tr '\n' ' ')" >&2
        return 1
    fi
}

cmd=${1:-status}
case $cmd in
    status) status; exit 0 ;;
    start | restart | stop) ;;
    *) echo "usage: $0 status | start [NAME] | restart [NAME] | stop" >&2; exit 2 ;;
esac
if [ -z "${XDG_RUNTIME_DIR:-}" ]; then mkdir -p "$run" && "$chmod_bin" 700 "$run" || exit 1; fi
prepare_dir || { echo "unsafe lock directory: $dir" >&2; exit 1; }
exec 9>"$dir/lock"
# Wait for the lock for at most MACSHELL_LOCK_TIMEOUT seconds (tests shorten it; anything but a positive
# number falls back to the 10 s default, so the value can never reach the shell as code).
lock_to=${MACSHELL_LOCK_TIMEOUT:-10}
case $lock_to in '' | .* | *. | *[!0-9.]* | *.*.*) lock_to=10 ;; esac
case $lock_to in *[1-9]*) ;; *) lock_to=10 ;; esac
LC_ALL=C LC_NUMERIC=C flock -w "$lock_to" 9 || { echo "busy" >&2; status; exit 1; }
rc=0
case $cmd in
    start) start "${2:-}" || rc=1 ;;
    restart) stop; start "${2:-}" || rc=1 ;;
    stop) stop ;;
esac
status
exit "$rc"
