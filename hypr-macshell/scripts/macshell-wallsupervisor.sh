#!/bin/sh
# Internal supervisor for macshell-setwall.sh. Keeps one mpvpaper per monitor alive for the chosen animated
# wallpaper, follows monitor hotplug, restores the per-monitor pause state after a restart and logs a give-up.
#   macshell-wallsupervisor.sh <src> <play> <state> <mpv-opts> <supfile> <run-dir> <log> [output...]
# Started detached (setsid) by macshell-setwall.sh in its own process group; stop_video kills that group.
src="$1"; play="$2"; state="$3"; opts="$4"; supfile="$5"; run="$6"; log="$7"; shift 7
printf '%s\n' "$$" > "$supfile"
# a fresh supervisor (start_video already stopped the old group) must not trust stale per-output pidfiles
rm -f "$run"/macshell-mpv-*.sup.pid

spawn_out() {
    out="$1"
    (
        fails=0; delay=1
        while [ "$(cat "$state" 2>/dev/null)" = "$src" ]; do
            t=$(date +%s)
            mpvpaper -o "$opts input-ipc-server=$run/macshell-mpv-$out.sock" "$out" "$play" >/dev/null 2>&1 </dev/null &
            mpid=$!
            # re-apply the pause state MacShell set before this (re)start, once the IPC socket answers
            i=0
            while [ "$i" -lt 20 ]; do
                [ -S "$run/macshell-mpv-$out.sock" ] && break
                kill -0 "$mpid" 2>/dev/null || break
                i=$((i + 1)); sleep 0.1
            done
            if [ -S "$run/macshell-mpv-$out.sock" ] && [ "$(cat "$run/macshell-mpv-$out.paused" 2>/dev/null)" = true ]; then
                printf '{"command":["set_property","pause",true]}\n' | timeout 1 nc -U -N "$run/macshell-mpv-$out.sock" >/dev/null 2>&1
            fi
            wait "$mpid"
            [ "$(cat "$state" 2>/dev/null)" = "$src" ] || exit 0
            if [ $(( $(date +%s) - t )) -lt 10 ]; then
                fails=$((fails + 1))
                delay=$((delay * 2)); [ "$delay" -gt 60 ] && delay=60
            else
                fails=0; delay=1
            fi
            if [ "$fails" -ge 5 ]; then
                printf '%s give-up %s after %s rapid restarts\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$out" "$fails" >> "$log"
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
while [ "$(cat "$state" 2>/dev/null)" = "$src" ]; do
    sleep 2
    now=$(hyprctl -j monitors 2>/dev/null | jq -r '.[].name' 2>/dev/null)
    [ -n "$now" ] || continue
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
                    *) pkill -TERM -P "$p" 2>/dev/null; kill -TERM "$p" 2>/dev/null ;;
                esac
                rm -f "$pf" "$run/macshell-mpv-$o.sock" "$run/macshell-mpv-$o.gaveup"
                ;;
        esac
    done
done
