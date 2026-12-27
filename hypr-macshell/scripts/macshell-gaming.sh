#!/bin/sh
# MacShell Game Mode: frees the GPU/CPU for games, and puts everything back afterwards.
#   macshell-gaming.sh on | off | status
# on : saves the current Hyprland blur / shadow / animation settings and the power profile, then turns blur,
#      shadows and animations off, pauses the animated wallpaper (mpvpaper gets SIGSTOP: no decoding at all) and
#      switches to the performance power profile.
# off: restores exactly what was saved. Safe to call twice; "off" without a saved state does nothing.
# MacShell itself drops Liquid Glass to plain blur and stops its live window captures while Game Mode is on.
if [ -n "${XDG_RUNTIME_DIR:-}" ] && [ -d "$XDG_RUNTIME_DIR" ]; then
    state_dir="$XDG_RUNTIME_DIR"
else
    state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/macshell"
    mkdir -p "$state_dir" && chmod 700 "$state_dir" || exit 1
fi
state="$state_dir/macshell-gaming.state"

# Only OUR players: the mpvpaper processes in the process group of the MacShell wallpaper supervisor (pid in $supfile,
# see macshell-setwall.sh). Never `pkill -x mpvpaper`: that also hit mpvpaper instances the user started (R3-BUG-002).
# Without a valid supervisor group nothing is signalled.
supfile="${XDG_CACHE_HOME:-$HOME/.cache}/macshell/wallsup.pid"
own_players() {
    _g=$(cat "$supfile" 2>/dev/null)
    case "$_g" in ''|*[!0-9]*|0*) return 0 ;; esac
    if grep -aq 'macshell-wallsupervisor\.sh' "/proc/$_g/cmdline" 2>/dev/null || pgrep -g "$_g" -x mpvpaper >/dev/null 2>&1; then
        pgrep -g "$_g" -x mpvpaper 2>/dev/null
    fi
}
sig_players() { # sig_players <STOP|CONT>
    for _p in $(own_players); do kill "-$1" "$_p" 2>/dev/null; done
}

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

opt() { hyprctl getoption "$1" 2>/dev/null | awk 'NR==1 {print $2}'; }
lua_bool() { case "$1" in 1|true) echo true ;; *) echo false ;; esac; }

case "$1" in
on)
    if [ ! -f "$state" ]; then
        tmp=$(mktemp "$state_dir/macshell-gaming.XXXXXX") || exit 1
        {
            echo "blur=$(opt decoration:blur:enabled)"
            echo "shadow=$(opt decoration:shadow:enabled)"
            echo "anim=$(opt animations:enabled)"
            echo "profile=$(powerprofilesctl get 2>/dev/null | tr -cd 'a-z-')"
        } > "$tmp" && mv -f "$tmp" "$state" || { rm -f "$tmp"; exit 1; }
    fi
    hyprctl eval 'hl.config({ decoration = { blur = { enabled = false }, shadow = { enabled = false } }, animations = { enabled = false } })' >/dev/null 2>&1
    sig_players STOP
    powerprofilesctl set performance 2>/dev/null
    ;;
off)
    [ -f "$state" ] || exit 0
    blur=""; shadow=""; anim=""; profile=""
    # parse key=value lines instead of sourcing the file, so nothing in it is ever executed
    while IFS='=' read -r k v || [ -n "$k" ]; do
        case "$k" in
            blur) blur=$v ;;
            shadow) shadow=$v ;;
            anim) anim=$v ;;
            profile) profile=$v ;;
        esac
    done < "$state"
    sig_players CONT
    # a monitor that was covered (paused) before/while Game Mode was on must stay paused after it (R3-BUG-001)
    for pf in "$state_dir"/macshell-mpv-*.paused; do
        [ -f "$pf" ] || continue
        pv=""; IFS= read -r pv < "$pf" 2>/dev/null
        [ "$pv" = true ] || continue
        po=${pf##*/macshell-mpv-}; po=${po%.paused}
        [ -S "$state_dir/macshell-mpv-$po.sock" ] || continue
        ipc_send "$state_dir/macshell-mpv-$po.sock" '{"command":["set_property","pause",true]}'
    done
    case "$profile" in power-saver|balanced|performance) powerprofilesctl set "$profile" 2>/dev/null ;; esac
    # last, and the saved state only goes once Hyprland took it: a busy Hyprland must not leave the video frozen
    if ! hyprctl eval "hl.config({ decoration = { blur = { enabled = $(lua_bool "${blur:-1}") }, shadow = { enabled = $(lua_bool "${shadow:-1}") } }, animations = { enabled = $(lua_bool "${anim:-1}") } })" >/dev/null 2>&1; then
        exit 1
    fi
    rm -f "$state"
    ;;
status)
    [ -f "$state" ] && echo on || echo off
    ;;
*)
    echo "usage: $0 on|off|status" >&2; exit 2 ;;
esac
