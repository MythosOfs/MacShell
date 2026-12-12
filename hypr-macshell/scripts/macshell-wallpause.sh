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
for s in "$run"/macshell-mpv-*.sock; do
    [ -S "$s" ] || continue
    o=${s##*/macshell-mpv-}; o=${o%.sock}
    case "$1" in all) ;; *) [ "$o" = "$1" ] || continue ;; esac
    printf '{"command":["set_property","pause",%s]}\n' "$v" | timeout 1 nc -U -N "$s" >/dev/null 2>&1
    # remember the state so the supervisor re-applies it after restarting mpvpaper
    printf '%s\n' "$v" > "$run/macshell-mpv-$o.paused"
done
