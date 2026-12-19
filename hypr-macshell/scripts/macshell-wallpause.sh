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
fi
# a Game Mode SIGSTOP blocks mpv from handling the IPC packet: wake it first
pkill -CONT -x mpvpaper >/dev/null 2>&1

# One JSON line to an mpv IPC socket. `nc -U -N` needs openbsd-netcat (not a dependency, and the pause then silently
# did nothing): socat first, then python3, and netcat only as the last resort (BUG-215).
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

for s in "$run"/macshell-mpv-*.sock; do
    [ -S "$s" ] || continue
    o=${s##*/macshell-mpv-}; o=${o%.sock}
    case "$1" in all) ;; *) [ "$o" = "$1" ] || continue ;; esac
    ipc_send "$s" "$(printf '{"command":["set_property","pause",%s]}' "$v")"
    # remember the state so the supervisor re-applies it after restarting mpvpaper
    printf '%s\n' "$v" > "$run/macshell-mpv-$o.paused"
done
