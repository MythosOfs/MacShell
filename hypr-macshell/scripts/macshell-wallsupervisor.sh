#!/bin/sh
# Internal supervisor for macshell-setwall.sh. Keeps one mpvpaper per monitor alive for the chosen animated
# wallpaper, follows monitor hotplug, restores the per-monitor pause state after a restart and logs a give-up.
#   macshell-wallsupervisor.sh <src> <play> <state> <mpv-opts> <supfile> <run-dir> <log> [output...]
# Started detached (setsid) by macshell-setwall.sh in its own process group; stop_video kills that group.
src="$1"; play="$2"; state="$3"; opts="$4"; supfile="$5"; run="$6"; log="$7"; shift 7
# fork-free: `read` is a builtin, `$(cat ...)` forked a subshell and a cat on every call
state_ok() { cur=""; IFS= read -r cur 2>/dev/null < "$state"; [ "$cur" = "$src" ]; }

# Register as THE supervisor under the same lock macshell-setwall.sh holds for check -> stop_video -> start_video, and
# only if this wallpaper is still the chosen one: a late supervisor of an older pick must never overwrite the pidfile
# of the newer one. The lock fd is closed before any player is spawned, so players never inherit it.
if command -v flock >/dev/null 2>&1; then
    if [ -L "$run/macshell-setwall.lock" ]; then
        exit 1
    fi
    exec 9>"$run/macshell-setwall.lock" && flock 9
fi
state_ok || exit 0
printf '%s\n' "$$" > "$supfile"
# a fresh supervisor (start_video already stopped the old group) must not trust stale per-output pidfiles
rm -f "$run"/macshell-mpv-*.sup.pid
exec 9>&-

# Send one JSON line to mpv's IPC socket. `nc -U -N` needs openbsd-netcat, which is not a dependency, so the video
# wallpaper never paused on setups that only have busybox/traditional netcat. socat first, then python3
# (a MacShell dependency), and only then netcat - if it supports -N at all.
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

spawn_out() {
    out="$1"
    (
        fails=0; delay=1
        while state_ok; do
            t=$(date +%s)
            mpvpaper -o "$opts input-ipc-server=\"$run/macshell-mpv-$out.sock\"" "$out" "$play" >/dev/null 2>&1 </dev/null &
            mpid=$!
            # re-apply the pause state MacShell set before this (re)start, once the IPC socket answers
            i=0
            while [ "$i" -lt 20 ]; do
                [ -S "$run/macshell-mpv-$out.sock" ] && break
                kill -0 "$mpid" 2>/dev/null || break
                i=$((i + 1)); sleep 0.1
            done
            paused=""
            [ -f "$run/macshell-mpv-$out.paused" ] && IFS= read -r paused < "$run/macshell-mpv-$out.paused" 2>/dev/null
            if [ -S "$run/macshell-mpv-$out.sock" ] && [ "$paused" = true ]; then
                ipc_send "$run/macshell-mpv-$out.sock" '{"command":["set_property","pause",true]}'
            fi
            # Game Mode is on: a (re)spawned player must not decode while the game runs
            [ -e "$run/macshell-gaming.state" ] && kill -STOP "$mpid" 2>/dev/null
            wait "$mpid"
            state_ok || exit 0
            if [ $(( $(date +%s) - t )) -lt 10 ]; then
                fails=$((fails + 1))
                delay=$((delay * 2)); [ "$delay" -gt 60 ] && delay=60
            else
                fails=0; delay=1
            fi
            if [ "$fails" -ge 5 ]; then
                printf '%s give-up %s after %s rapid restarts\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$out" "$fails" >> "$log"
                # keep the log bounded: rotate to the last 200 lines once it exceeds 64 KiB (atomic, fork-light)
                if [ "$(wc -c < "$log" 2>/dev/null || echo 0)" -gt 65536 ]; then
                    _lt="$log.tmp.$$"
                    tail -n 200 "$log" > "$_lt" && mv -f "$_lt" "$log" || rm -f "$_lt"
                fi
                # a marker keeps the reconciler from respawning this output forever; a new wallpaper clears it
                : > "$run/macshell-mpv-$out.gaveup"
                exit 1
            fi
            sleep "$delay"
        done
    ) &
    printf '%s\n' "$!" > "$run/macshell-mpv-$out.sup.pid"
}

for out in "$@"; do
    spawn_out "$out"
done

# Follow the monitor list: start children for new outputs, stop and clean up children whose output is gone.
reconcile() {
    now=$(hyprctl -j monitors 2>/dev/null | jq -r '.[].name' 2>/dev/null)
    [ -n "$now" ] || return 0
    now_flat=" $(printf '%s' "$now" | tr '\n' ' ') "
    for o in $now; do
        pf="$run/macshell-mpv-$o.sup.pid"
        if [ -f "$pf" ]; then
            p=$(cat "$pf" 2>/dev/null)
            case "$p" in
                ''|*[!0-9]*) rm -f "$pf" ;;
                *) kill -0 "$p" 2>/dev/null || rm -f "$pf" ;;
            esac
        fi
        if [ -f "$run/macshell-mpv-$o.gaveup" ]; then
            rm -f "$pf"          # do not resurrect an output that already gave up for this wallpaper
            continue
        fi
        [ -f "$pf" ] || spawn_out "$o"
    done
    for pf in "$run"/macshell-mpv-*.sup.pid; do
        [ -f "$pf" ] || continue
        o=${pf##*/macshell-mpv-}; o=${o%.sup.pid}
        case "$now_flat" in
            *" $o "*) ;;
            *)
                p=$(cat "$pf" 2>/dev/null)
                case "$p" in
                    ''|*[!0-9]*) : ;;
                    *) pkill -CONT -P "$p" 2>/dev/null; pkill -TERM -P "$p" 2>/dev/null; kill -TERM "$p" 2>/dev/null ;;
                esac
                rm -f "$pf" "$run/macshell-mpv-$o.sock" "$run/macshell-mpv-$o.gaveup" "$run/macshell-mpv-$o.paused"
                ;;
        esac
    done
    return 0
}

reconcile

# Hyprland announces hotplug on its event socket (.socket2.sock): listening there costs no forks while nothing
# happens, and a new or removed monitor is handled as soon as the event arrives. The old loop forked
# `hyprctl -j monitors | jq` every 2 s forever, i.e. 60 forks a minute while the user is idle.
sock2=""
case "${HYPRLAND_INSTANCE_SIGNATURE:-}" in
    '') ;;
    *)
        _uid=$(id -u)
        for d in "${XDG_RUNTIME_DIR:-}" "/run/user/$_uid" "/tmp"; do
            _s="$d/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket2.sock"
            [ -n "$d" ] && [ -S "$_s" ] || continue
            # /tmp is world-writable: only trust a socket there if it belongs to our own UID
            if [ "$d" = "/tmp" ] && [ "$(stat -c '%u' -- "$_s" 2>/dev/null)" != "$_uid" ]; then continue; fi
            sock2="$_s"
            break
        done
        ;;
esac
# newest live Hyprland event socket (the signature changes when Hyprland restarts)
resolve_sock2() {
    _best=""
    for _c in "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"/hypr/*/.socket2.sock; do
        [ -S "$_c" ] || continue
        if [ -z "$_best" ] || [ "$_c" -nt "$_best" ]; then _best="$_c"; fi
    done
    printf '%s' "$_best"
}
connect_once() { # connect_once <fifo> — returns when the connection ends
    if command -v socat >/dev/null 2>&1; then
        socat -u "UNIX-CONNECT:$sock2" "OPEN:$1,creat,append" >/dev/null 2>&1
    else
        python3 - "$sock2" "$1" >/dev/null 2>&1 <<'PY'
import socket, sys
MAX_EVENT_LINE = 65536
sock, fifo = sys.argv[1], sys.argv[2]
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.connect(sock)
with open(fifo, "a", buffering=1) as out:
    buf = b""
    while True:
        data = s.recv(4096)
        if not data:
            break
        buf += data
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            out.write(line[:MAX_EVENT_LINE].decode("utf-8", "replace") + "\n")
        if len(buf) > MAX_EVENT_LINE:
            buf = buf[-MAX_EVENT_LINE:]
PY
    fi
}
evread() { # evread <fifo path> — follow the event socket into <fifo>; reconnects if Hyprland restarts
    # Without socat and python3 there is nothing that could read the socket: report that through the fifo, so the main
    # loop falls back to polling instead of blocking forever on a fifo that never gets a writer.
    if ! command -v socat >/dev/null 2>&1 && ! command -v python3 >/dev/null 2>&1; then
        printf 'event-fallback\n' > "$1" 2>/dev/null
        return 0
    fi
    # A stale socket path (Hyprland restarted) used to be retried twice a second forever, a fork storm.
    # Now: exponential backoff 1 -> 30 s; after 5 failures re-resolve the newest socket; after 10 give up to polling.
    fails=0; delay=1
    while :; do
        t=$(date +%s)
        connect_once "$1"
        if [ $(( $(date +%s) - t )) -ge 10 ]; then
            fails=0; delay=1
        else
            fails=$((fails + 1))
        fi
        if [ "$fails" -ge 5 ]; then
            new=$(resolve_sock2)
            if [ -n "$new" ] && [ "$new" != "$sock2" ]; then
                sock2="$new"; fails=0; delay=1
            elif [ "$fails" -ge 10 ]; then
                printf 'event-fallback\n' > "$1" 2>/dev/null
                return 0
            fi
        fi
        sleep "$delay"
        if [ "$fails" -gt 0 ]; then delay=$((delay * 2)); [ "$delay" -gt 30 ] && delay=30; fi
    done
}
event_fallback=0
# Only listen when something can read the socket: with neither socat nor python3 the read below would block forever
# and the polling fallback at the end would never be reached.
if [ -n "$sock2" ] && { command -v socat >/dev/null 2>&1 || command -v python3 >/dev/null 2>&1; }; then
    fifo="$run/macshell-wall-events.fifo"
    rm -f "$fifo"
    mkfifo "$fifo" 2>/dev/null || fifo=""
    if [ -n "$fifo" ]; then
        evread "$fifo" &
        evpid=$!
        exec 3<>"$fifo"      # read+write, so a reconnect of the listener never looks like end of file
        while state_ok; do
            line=""
            read -r line <&3
            case "$line" in
                # 3<&-: the players started from here must not inherit this fifo, or every mpvpaper keeps it open.
                # Only a monitor event can change the monitor list, and only then is the wallpaper state re-read.
                monitor*) state_ok || break; reconcile 3<&- ;;
                event-fallback) event_fallback=1; break ;;
            esac
        done
        # stop the reader AND the socat/python3 it started: killing the wrapper alone left them orphaned
        pkill -TERM -P "$evpid" 2>/dev/null
        kill -TERM "$evpid" 2>/dev/null
        exec 3<&-
        rm -f "$fifo"
        [ "$event_fallback" = 1 ] || exit 0
    fi
fi
# no event socket (or neither socat nor python3): fall back to polling, slower than before because it is only
# the fallback. MACSHELL_WALLSUP_POLL_S shortens the interval (tests); only a positive number is accepted.
poll=${MACSHELL_WALLSUP_POLL_S:-5}
case $poll in '' | .* | *. | *[!0-9.]* | *.*.*) poll=5 ;; esac
case $poll in *[1-9]*) ;; *) poll=5 ;; esac
while state_ok; do
    sleep "$poll"
    reconcile
done
