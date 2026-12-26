#!/bin/sh
# Screen recording for MacBar: wf-recorder on one monitor, optionally with a microphone and/or the system audio.
#   record.sh <file> <monitor> <mic-source> <system-audio 0|1>    ("" monitor = the only one, "" mic = no microphone)
#   record.sh --cleanup                                           remove the PipeWire mix a recording left behind
# Microphone and system audio together go through a temporary null sink both are looped into; wf-recorder records
# its monitor. The mix is removed after every recording (MacBar) and at shell start-up (after a crash).
mix=macbar_rec_mix
run_timeout() {
    _to=$1; shift
    if command -v timeout >/dev/null 2>&1; then timeout -k 1 "$_to" "$@"; else "$@"; fi
}
cleanup() {
    run_timeout 5 pactl list short modules 2>/dev/null | awk -v m="$mix" 'index($0, m) { print $1 }' | while read -r id; do
        run_timeout 5 pactl unload-module "$id" 2>/dev/null
    done
}
if [ "$1" = --cleanup ]; then cleanup; exit 0; fi

f="$1"; out="$2"; mic="$3"; sys="$4"
if [ -n "${XDG_RUNTIME_DIR:-}" ] && [ -d "$XDG_RUNTIME_DIR" ]; then
    run="$XDG_RUNTIME_DIR"
else
    run="${XDG_STATE_HOME:-$HOME/.local/state}/macshell"
    mkdir -p "$run" && [ ! -L "$run" ] && chmod 700 "$run" || exit 1
fi
pf="$run/macbar-recorder.pid"; log="$run/macbar-recorder.log"
[ -n "$f" ] || exit 1
mkdir -p "$(dirname -- "$f")"
# one recorder only: hold an exclusive lock on the pidfile for the whole recording process (R4-BUG-028)
exec 9>>"$pf"
if command -v flock >/dev/null 2>&1 && ! flock -n 9; then exit 0; fi
# a recorder left behind by an earlier crash would record forever: finish it first
if [ -f "$pf" ]; then
    op=$(cat "$pf" 2>/dev/null)
    case "$op" in
        ''|*[!0-9]*) : ;;
        *) if [ "$(cat "/proc/$op/comm" 2>/dev/null)" = wf-recorder ]; then
               kill -INT "$op" 2>/dev/null
               i=0
               while [ "$i" -lt 20 ] && kill -0 "$op" 2>/dev/null; do
                   sleep 0.1; i=$((i + 1))
               done
           fi ;;
    esac
fi
echo $$ > "$pf"
exec 2>"$log" </dev/null
set -- -f "$f" -p preset=veryfast -p crf=20
# with more than one monitor wf-recorder stops to ask which one (and fails with no terminal): record the focused one
[ -n "$out" ] && set -- "$@" -o "$out"
# wf-recorder records at the monitor refresh rate (144 fps on a 144 Hz screen): cap it at 60
if run_timeout 2 wf-recorder --help 2>&1 | grep -q -- "--framerate"; then set -- "$@" -r 60; fi

# ── audio ──
if [ -n "$mic" ] && ! run_timeout 5 pactl list short sources 2>/dev/null | cut -f2 | grep -qxF -- "$mic"; then
    echo "microphone $mic is not connected: recording without it" >&2; mic=""
fi
mon=""
if [ "$sys" = 1 ]; then
    s=$(run_timeout 5 pactl get-default-sink 2>/dev/null)
    if [ -n "$s" ]; then mon="$s.monitor"; else echo "no default output: recording without system audio" >&2; fi
fi
src=""
if [ -n "$mic" ] && [ -n "$mon" ]; then
    cleanup
    if run_timeout 5 pactl load-module module-null-sink sink_name="$mix" sink_properties=device.description=MacShell-Recording >/dev/null \
        && run_timeout 5 pactl load-module module-loopback source="$mic" sink="$mix" latency_msec=30 source_dont_move=true sink_dont_move=true >/dev/null \
        && run_timeout 5 pactl load-module module-loopback source="$mon" sink="$mix" latency_msec=30 source_dont_move=true sink_dont_move=true >/dev/null; then
        src="$mix.monitor"
    else
        cleanup; src="$mic"; echo "could not mix microphone and system audio: recording the microphone only" >&2
    fi
elif [ -n "$mic" ]; then src="$mic"
elif [ -n "$mon" ]; then src="$mon"
fi
[ -n "$src" ] && set -- "$@" --audio="$src"

# --pdeathsig: if the shell dies, the recorder is told to finish (and close the file) instead of running on
if command -v setpriv >/dev/null 2>&1; then exec setpriv --pdeathsig INT wf-recorder "$@"; fi
exec wf-recorder "$@"
