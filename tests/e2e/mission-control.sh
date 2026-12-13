#!/bin/bash
# Black-box Mission Control regression on a private stack: mutter --headless --no-x11 -> nested Hyprland with 3 outputs,
# own runtime dir, dbus and env -i; drives MacShell only through `qs ipc` and keys, records every output and checks the
# open/close morph frame by frame (mc_frames.py). Leaves the user's session untouched.
# Usage: gpu-job tests/e2e/mission-control.sh [MacShell dir]   (exit 0 = pass, 77 = skipped; artifacts in $MC_E2E_KEEP if set)
# Profiles (MC_E2E_PROFILES, default both): leon = Leon's monitors (hyprctl monitors -j) + Liquid Glass bar/dock + wallpaper,
# odd = negative and vertical monitor offsets, scale 1.25 on one output, default settings.
# MC_E2E_ONLY=lat: only the preview-latency scene (keypress -> every preview shown, vs. the end of the open morph).
set -e
H=$(cd "$(dirname "$0")" && pwd); SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
# the stack must stay in the cgroup gpu-job guards (and kills on a GPU fault), so no systemd scope of its own
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs kitty wtype grim wf-recorder ffmpeg ffprobe awww-daemon awww dbus-run-session setsid; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -c 'import numpy, PIL' 2> /dev/null || { echo "missing: python3 numpy/PIL"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
x11() { ls -A /tmp/.X11-unix 2> /dev/null || true; }
X0=$(x11)
# the runtime dir stays short: Hyprland's socket path must fit in 108 bytes
W=$(mktemp -d "$HOME/.cache/mce.XXXXXX"); R=$(mktemp -d /tmp/mce.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -TERM -- "-$PG" 2> /dev/null && sleep 1 && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$MC_E2E_KEEP" ] && mkdir -p "$MC_E2E_KEEP" && cp -a "$W/." "$MC_E2E_KEEP/"
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
mkdir -p "$W/stubs"; chmod 700 "$R"
# no hardware, network, logind or systemd side effects; pgrep/pkill only see this stack
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
chmod +x "$W/stubs/"*

profile() {     # $1 name -> writes $P/hypr.lua and the profile's settings
    local P="$W/$1"
    mkdir -p "$P/log" "$P/bus" "$P/svc" "$P/home/.config/quickshell" "$P/home/.config/macbar" "$P/home/.config/macdock"
    cp -a "$SRC" "$P/home/.config/quickshell/MacShell"
    [ -d "$SRC/../shared" ] && cp -a "$SRC/../shared" "$P/home/.config/quickshell/shared"
    if [ "$1" = leon ]; then
        cat > "$P/hypr.lua" << 'EOF'
MCE_GAPS_IN, MCE_GAPS_OUT = 7, 16
hl.monitor({ output = "DP-1", mode = "2560x1440@170", position = "0x0",    scale = 1 })
hl.monitor({ output = "DP-2", mode = "2560x1440@360", position = "2560x0", scale = 1 })
hl.monitor({ output = "DP-3", mode = "2560x1440@144", position = "5120x0", scale = 1 })
EOF
        # a real-sized photo-like JPEG: its decode is part of what the open has to wait for
        python3 -c 'import numpy as n,PIL.Image as I,sys; r=n.random.default_rng(1); a=(n.linspace(0,255,1920)[None,:,None]*n.ones((1080,1,3))*[.3,.5,.9]+r.integers(0,60,(1080,1920,3))).clip(0,255).astype("uint8"); I.fromarray(a).save(sys.argv[1],quality=92)' "$P/wall.jpg"
        printf '{"barStyle":"liquid","barGlass":true,"wallpaperPath":"%s","glassRealtime":false}\n' "$P/wall.jpg" > "$P/home/.config/macbar/settings.json"
        printf '{"dockStyle":"liquid","windowCapture":false,"glassLive":true,"hideMode":"smart","wallpaperPath":"%s"}\n' "$P/wall.jpg" > "$P/home/.config/macdock/settings.json"
    else
        cat > "$P/hypr.lua" << 'EOF'
MCE_GAPS_IN, MCE_GAPS_OUT = 5, 20
hl.monitor({ output = "DP-1", mode = "1920x1080@60", position = "0x0",       scale = 1 })
hl.monitor({ output = "DP-2", mode = "2400x1350@60", position = "-1920x360", scale = 1.25 })
hl.monitor({ output = "DP-3", mode = "1920x1080@60", position = "320x-1080", scale = 1 })
EOF
    fi
    cat "$H/mission-control-hypr.lua" >> "$P/hypr.lua"
    cat > "$P/bus.conf" << EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$P/bus</listen><auth>EXTERNAL</auth><servicedir>$P/svc</servicedir>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF
}

rc=0
for prof in ${MC_E2E_PROFILES:-leon odd}; do
    profile "$prof"; P="$W/$prof"
    for d in "$R"/*; do [ -e "$d" ] && rm -r "$d"; done
    set +e
    # own session: the whole stack is one process group the trap can end, inside gpu-job's cgroup
    setsid -w env -i HOME="$P/home" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
      MC_E2E_ONLY="${MC_E2E_ONLY:-}" XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$P/home/.config" XDG_DATA_HOME="$P/home/.local/share" \
      XDG_CACHE_HOME="$P/home/.cache" XDG_STATE_HOME="$P/home/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
      dbus-run-session --config-file="$P/bus.conf" -- "$H/mission-control-inner.sh" "$P" "$prof" > "$P/log/scope.log" 2>&1 &
    PG=$!
    wait $PG; prc=$?
    kill -TERM -- "-$PG" 2> /dev/null; PG=""
    set -e
    # nothing of this stack may have served X11 (Xwayland is off; a socket from someone else's job is not ours)
    for s in $(x11); do
        grep -qx "$s" <<< "$X0" && continue
        ss -xlpn 2> /dev/null | grep -F "/tmp/.X11-unix/$s" | grep -o 'pid=[0-9]*' | cut -d= -f2 | while read -r p; do
            grep -qF "$CG" "/proc/$p/cgroup" 2> /dev/null && echo "FAIL X11 socket $s from pid $p of this stack" >> "$P/log/result.txt"
        done
    done
    if ls "$P"/rec-*.mkv > /dev/null 2>&1; then python3 -B "$H/mc_frames.py" "$P" >> "$P/log/result.txt" 2>&1 || prc=1; fi
    grep -q '^FAIL' "$P/log/result.txt" 2> /dev/null && prc=1
    echo "== $prof (rc $prc)"; cat "$P/log/result.txt" 2> /dev/null || tail -20 "$P/log/scope.log"
    [ "$prc" = 0 ] || rc=1
done
exit $rc
