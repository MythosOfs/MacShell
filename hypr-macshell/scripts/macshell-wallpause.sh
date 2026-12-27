#!/bin/sh
# Pause / resume the animated wallpaper on one monitor (or all) through mpv's IPC socket.
#   macshell-wallpause.sh <output|all> <pause|resume>
# Exit 2 on an unknown output or action, so a typo cannot silently turn into a resume.
case "$1" in
    ''|*[!A-Za-z0-9_.:-]*) echo "invalid output: $1" >&2; exit 2 ;;
esac
case "$2" in
    pause) v=true ;;
    resume) v=false ;;
    *) echo "invalid action: $2 (expected pause|resume)" >&2; exit 2 ;;
esac
# Mirror macshell-setwall.sh's runtime-dir choice, so the sockets are found even without XDG_RUNTIME_DIR.
if [ -n "${XDG_RUNTIME_DIR:-}" ] && [ -d "$XDG_RUNTIME_DIR" ]; then
    run="$XDG_RUNTIME_DIR"
else
    run="${XDG_STATE_HOME:-$HOME/.local/state}/macshell"
    mkdir -p "$run" && chmod 700 "$run" || exit 1
fi

# Only OUR players: the mpvpaper processes in the process group of the MacShell wallpaper supervisor (pid in $supfile,
# see macshell-setwall.sh). Never `pkill -x mpvpaper`: that also hit mpvpaper instances the user started.
# Without a valid supervisor group nothing is signalled.
supfile="${XDG_CACHE_HOME:-$HOME/.cache}/macshell/wallsup.pid"
own_players() {
    [ -f "$supfile" ] && [ ! -L "$supfile" ] || return 0
    _g=""
    IFS= read -r _g 2>/dev/null < "$supfile"
    case "$_g" in ''|*[!0-9]*|0*) return 0 ;; esac
    if grep -aq 'macshell-wallsupervisor\.sh' "/proc/$_g/cmdline" 2>/dev/null || pgrep -g "$_g" -x mpvpaper >/dev/null 2>&1; then
        pgrep -g "$_g" -x mpvpaper 2>/dev/null
    fi
}
sig_players() { # sig_players <STOP|CONT>
    for _p in $(own_players); do kill "-$1" "$_p" 2>/dev/null; done
}
# Game Mode keeps the players stopped: never wake them and send no IPC, only persist the marker.
gaming=0
[ -e "$run/macshell-gaming.state" ] && gaming=1
# a Game Mode SIGSTOP blocks mpv from handling the IPC packet: wake it first (only outside Game Mode)
[ "$gaming" = 1 ] || sig_players CONT

# One JSON line to an mpv IPC socket. `nc -U -N` needs openbsd-netcat (not a dependency, and the pause then silently
# did nothing): socat first, then python3, and netcat only as the last resort.
ipc_send() { # ipc_send <socket> <json>
    if command -v socat >/dev/null 2>&1; then
        printf '%s\n' "$2" | timeout 1 socat - "UNIX-CONNECT:$1" >/dev/null 2>&1
    elif command -v python3 >/dev/null 2>&1; then
        printf '%s\n' "$2" | timeout 2 python3 -c 'import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(1.0)
s.connect(sys.argv[1])
s.sendall(sys.stdin.buffer.read())
s.shutdown(socket.SHUT_WR)' "$1" >/dev/null 2>&1
    else
        printf '%s\n' "$2" | timeout 1 nc -U -N "$1" >/dev/null 2>&1
    fi
}

# the marker is written even when the socket does not exist yet, so a supervisor that is about to (re)spawn that
# output starts paused
mark() {
    _m="$run/macshell-mpv-$1.paused"
    if [ -L "$_m" ] || { [ -e "$_m" ] && [ ! -f "$_m" ]; }; then
        echo "refusing unsafe pause marker: $_m" >&2
        return 1
    fi
    printf '%s\n' "$v" > "$_m"
}
seen=""
if [ "$1" = all ]; then
    for s in "$run"/macshell-mpv-*.sock "$run"/macshell-mpv-*.paused; do
        [ -e "$s" ] || continue
        o=${s##*/macshell-mpv-}; o=${o%.sock}; o=${o%.paused}
        case " $seen " in *" $o "*) continue ;; esac
        seen="$seen $o"
        s="$run/macshell-mpv-$o.sock"
        [ "$gaming" = 1 ] || { [ -S "$s" ] && ipc_send "$s" "$(printf '{"command":["set_property","pause",%s]}' "$v")"; }
        mark "$o" || exit 1
    done
else
    s="$run/macshell-mpv-$1.sock"
    [ "$gaming" = 1 ] || { [ -S "$s" ] && ipc_send "$s" "$(printf '{"command":["set_property","pause",%s]}' "$v")"; }
    mark "$1" || exit 1
fi
exit 0
