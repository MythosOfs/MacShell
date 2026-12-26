#!/usr/bin/env bash
# PC -> iPhone control for MacShell: runs mac-iphone-hid (Bluetooth LE mouse + keyboard) as one detached, tracked process.
#   iphone-hid-ctl.sh status          -> key=value lines, then the state: unavailable | stopped | running
#                                        (need=<code> when a requirement is missing; link= capture= pairing= passkey=
#                                        from the running bridge)
#   iphone-hid-ctl.sh start [NAME]    -> starts the bridge advertised as NAME (default: hostname); prints the status
#   iphone-hid-ctl.sh stop            -> stops it (mouse and keyboard are given back first); prints the status
#   iphone-hid-ctl.sh capture         -> mouse and keyboard now control the iPhone (Ctrl+Alt+Esc gives them back)
#   iphone-hid-ctl.sh release         -> give mouse and keyboard back to the PC
#   iphone-hid-ctl.sh pair            -> accept a new pairing for 3 minutes
#   (these three signal the running bridge and print the status; exit 1 when it is not running)
# macshell.lua binds Super+Ctrl+I to `qs -c MacShell ipc call iphone control`, which runs `capture`.
# Needs no /etc change and no `bluetoothd --experimental`: BlueZ >= 5.56 with an LE adapter that can be a peripheral,
# python-dbus, python-gobject, python-evdev, and read access to /dev/input (group `input`). `status` names what is missing.
# Same process model as uxplay-ctl.sh: own session (setsid), pid file + /proc check (no kill after pid reuse), flock.
set -u

run="${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}"
dir="$run/macshell-iphone-hid"
pidf="$dir/bridge.pid"
log="$dir/bridge.log"
bridge="$(cd "$(dirname "$0")" && pwd)/mac-iphone-hid"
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

ours() {   # prints the pid of the bridge we started, if it is still that process
    [ -f "$pidf" ] && [ ! -L "$pidf" ] || return 1
    local pid
    pid=$(cat "$pidf" 2>/dev/null) || return 1
    case $pid in '' | *[!0-9]*) return 1 ;; esac
    tr '\0' '\n' <"/proc/$pid/cmdline" 2>/dev/null | grep -qx -- "$bridge" && alive "$pid" || return 1
    printf '%s\n' "$pid"
}

alive() {   # running and not yet a zombie waiting to be reaped
    local st
    st=$(cat "/proc/$1/stat" 2>/dev/null) || return 1
    st=${st##*) }
    [ "${st%% *}" != Z ]
}

status() {
    local need
    if ours >/dev/null; then
        if [ -f "$dir/state" ] && [ ! -L "$dir/state" ]; then
            grep -E '^(link|capture|pairing|passkey)=' "$dir/state" 2>/dev/null
        fi
        echo running
    elif ! command -v python3 >/dev/null 2>&1; then
        echo need=python
        echo unavailable
    else
        need=$(python3 "$bridge" preflight 2>/dev/null | grep '^need=')
        if [ -n "$need" ]; then printf '%s\n' "$need"; echo unavailable; else echo stopped; fi
    fi
}

stop() {
    local pid
    if pid=$(ours); then
        kill -TERM "$pid" 2>/dev/null
        for _ in $(seq 40); do
            alive "$pid" || break
            sleep 0.1
        done
        # a hung bridge: SIGKILL also drops its input grabs (the kernel releases them with the fds)
        alive "$pid" && kill -KILL -- "-$pid" 2>/dev/null
    fi
    rm -f "$pidf" "$dir/state"
}

start() {
    local name=$1 pid
    ours >/dev/null && return 0
    command -v python3 >/dev/null 2>&1 || { echo "python3 is not installed" >&2; return 1; }
    name=$(printf '%s' "$name" | tr -d '\000-\037\177' | cut -c1-63)
    [ -n "$name" ] || name=$(cat /proc/sys/kernel/hostname 2>/dev/null)
    rm -f "$dir/state"
    # setsid without -f: the background child is not a group leader, so it calls setsid() itself and $! is the bridge.
    # 9>&-: the bridge must not inherit the lock, or every later command would wait on it.
    setsid python3 "$bridge" run "$dir" "$name" </dev/null >"$log" 2>&1 9>&- &
    pid=$!
    printf '%s\n' "$pid" >"$pidf"
    for _ in $(seq 50); do   # up to 5 s for BlueZ to take the GATT app and the advertisement
        alive "$pid" || break
        if [ -f "$dir/state" ] && [ ! -L "$dir/state" ] && grep -qx 'ready=1' "$dir/state" 2>/dev/null; then
            return 0
        fi
        sleep 0.1
    done
    if alive "$pid"; then
        stop
        echo "the Bluetooth service did not answer in time" >&2
    else
        wait "$pid" 2>/dev/null
        rm -f "$pidf"
        echo "$(tail -n 3 "$log" 2>/dev/null | tr '\n' ' ')" >&2
    fi
    return 1
}

signal_bridge() {   # capture / release / pair: a signal to the running bridge
    local pid
    pid=$(ours) || { echo "not running" >&2; return 1; }
    kill "-$1" "$pid"
}

cmd=${1:-status}
case $cmd in
    status) status; exit 0 ;;
    capture | release | pair)   # a signal to the running bridge, then the status (the bridge updates it on its own)
        case $cmd in capture) sig=USR1 ;; release) sig=USR2 ;; *) sig=HUP ;; esac
        signal_bridge "$sig" || { status; exit 1; }
        sleep 0.2
        status; exit 0 ;;
    start | stop) ;;
    *) echo "usage: $0 status | start [NAME] | stop | capture | release | pair" >&2; exit 2 ;;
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
    stop) stop ;;
esac
status
exit "$rc"
