#!/bin/bash
# Measures the shell's anonymous memory in a private stack (item 240: one live qs ended up with 4.5 GiB of anon memory,
# almost all of it in zram swap). Quickshell links jemalloc; with background_thread off (jemalloc's default) a freed page
# is only handed back while its arena keeps allocating, so an arena whose thread goes quiet after a burst (image decode,
# reload, screenshot) keeps it, and zram swaps it out.
# Private stack like reload-exit.sh: mutter --headless --no-x11 -> nested Hyprland (3 outputs), own runtime dir, dbus
# and env -i, Xwayland off, copies of Leon's settings. A small preload samples jemalloc (mallctl) and /proc/self/status.
# The shell gets the MALLOC_CONF the start script in install.sh sets (background_thread:true): without it the gate fails.
# Each session starts the shell, settles, runs one MODE, settles, then purges every arena once ("purged" sample):
# anon memory that disappears there was free memory jemalloc kept, the rest is live.
#   idle      nothing (same duration as reload)
#   capture   MG_N rounds of Mission Control open/close and Control Center open/close over a busy window on every output
#   soak      MG_SOAK s (300) of nothing but the busy windows (the Dock's glass streams them)
#   reload    MG_N hot reloads (a changed QML file, what a deploy does)
#   actions   MG_N rounds of: full screenshot, Quick Look of a 6000x4000 JPEG, capture thumbnail, wallpaper switch and back
#   pwchurn   MG_N*60 short pw-play streams on a private PipeWire (null sink, WirePlumber without hardware): every
#             stream adds and removes a node and its links, as Discord, a browser tab or a game starting audio do
# Usage: gpu-job --shared tests/e2e/mem-growth.sh [MacShell dir]   (exit 0 = pass, 1 = fail, 77 = skipped)
#   MG_QS     qs binary (default: qs in PATH)    MG_PLAN  modes (default "reload")   MG_REPS sessions per mode (3)
#   MG_N      reloads / action rounds (10)       MG_ENV   extra env for qs, e.g. "MALLOC_CONF=narenas:2" ("MALLOC_CONF=" = jemalloc defaults)
#   MG_TEST_KILL=1  kills qs before the liveness check (proves a dead shell fails the run)
#   MG_KEEP   directory that keeps logs + samples (default: deleted)
#   MG_MAXFREE_MB  pass/fail gate: the median "free but kept" anon (after - purged) must stay below this (default 32;
#                  measured 40-160 with jemalloc's defaults, 0 with background_thread:true)
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" != --inner ]; then
    SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
    [ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
    QS=$(command -v "${MG_QS:-qs}") || { echo "missing: qs"; exit 77; }
    for t in cc mutter Hyprland hyprctl dbus-run-session setsid grim python3; do command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }; done
    ldd "$QS" | grep -q libjemalloc || { echo "qs is not linked against jemalloc"; exit 77; }
    START_MC=$(sed -n 's/^export MALLOC_CONF="\${MALLOC_CONF:-\(.*\)}"$/\1/p' "$H/../../install.sh" | head -n 1)
    W=$(mktemp -d "$HOME/.cache/mge.XXXXXX"); R=$(mktemp -d /tmp/mge.XXXXXX); PG=""
    cleanup() {
        [ -n "$PG" ] && kill -TERM -- "-$PG" 2> /dev/null && sleep 1 && kill -KILL -- "-$PG" 2> /dev/null
        [ -n "$MG_KEEP" ] && mkdir -p "$MG_KEEP" && cp -a "$W/log" "$MG_KEEP/"
        [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
        return 0
    }
    trap cleanup EXIT
    chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus" "$W/svc" "$W/home/.config/quickshell" "$W/home/Pictures/Screenshots"
    CG=$(cut -d: -f3- /proc/self/cgroup)
    for s in awww awww-daemon brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run notify-send; do
        printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"
    done
    printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
    for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
    printf '#include <sys/prctl.h>\n__attribute__((constructor)) static void nodump(void) { prctl(PR_SET_DUMPABLE, 0); }\n' > "$W/nodump.c"
    cc -shared -fPIC -o "$W/nodump.so" "$W/nodump.c"
    # jemalloc sampler: every 2 s one line of mallctl stats + RssAnon/VmSwap; "$MG_JESTATS.purge" -> purge all arenas once
    cat > "$W/jestat.c" << 'EOF'
#include <dlfcn.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
typedef int (*mallctl_t)(const char*, void*, size_t*, void*, size_t);
static mallctl_t mc;
static size_t get(const char* n) { size_t v = 0, s = sizeof v; return mc(n, &v, &s, NULL, 0) ? 0 : v; }
static long procv(const char* key) {
	FILE* f = fopen("/proc/self/status", "r"); char l[256]; long v = -1; size_t k = strlen(key);
	while (f && fgets(l, sizeof l, f)) if (!strncmp(l, key, k)) { v = atol(l + k); break; }
	if (f) fclose(f); return v;
}
static void* loop(void* a) {
	const char* out = a; char purge[4096]; snprintf(purge, sizeof purge, "%s.purge", out);
	for (;;) {
		int purged = 0;
		if (access(purge, F_OK) == 0) { mc("arena.4096.purge", NULL, NULL, NULL, 0); unlink(purge); purged = 1; }
		uint64_t e = 1; size_t es = sizeof e; mc("epoch", &e, &es, &e, es);
		unsigned na = 0; size_t ns = sizeof na; mc("arenas.narenas", &na, &ns, NULL, 0);
		int big = 0; char n[96];
		for (unsigned i = 0; i < na; i++) { snprintf(n, sizeof n, "stats.arenas.%u.resident", i); if (get(n) > (64u << 20)) big++; }
		FILE* f = fopen(out, "a");
		if (f) {
			fprintf(f, "%ld alloc=%zu active=%zu resident=%zu dirty=%zu muzzy=%zu bg=%zu narenas=%u big=%d anon=%ld swap=%ld threads=%ld%s\n",
			        (long)time(NULL), get("stats.allocated") >> 10, get("stats.active") >> 10, get("stats.resident") >> 10,
			        get("stats.arenas.4096.pdirty") * 4, get("stats.arenas.4096.pmuzzy") * 4, get("stats.background_thread.num_threads"),
			        na, big, procv("RssAnon:"), procv("VmSwap:"), procv("Threads:"), purged ? " PURGED" : "");
			fclose(f);
		}
		sleep(2);
	}
	return NULL;
}
__attribute__((constructor)) static void init(void) {
	const char* out = getenv("MG_JESTATS");
	if (!out || !(mc = (mallctl_t)dlsym(RTLD_DEFAULT, "mallctl"))) return;
	unsetenv("MG_JESTATS");
	pthread_t t; pthread_create(&t, NULL, loop, strdup(out)); pthread_detach(t);
}
EOF
    cc -O2 -shared -fPIC -o "$W/jestat.so" "$W/jestat.c" -ldl -lpthread
    printf '#!/bin/sh\nLD_PRELOAD="%s %s" exec "%s" "$@"\n' "$W/nodump.so" "$W/jestat.so" "$QS" > "$W/stubs/qs"
    chmod +x "$W/stubs/"*
    cp -a "$SRC" "$W/home/.config/quickshell/MacShell"
    [ -d "$SRC/../shared" ] && cp -a "$SRC/../shared" "$W/home/.config/quickshell/shared"
    for d in macbar macdock macshell macwidgets; do [ -d "$HOME/.config/$d" ] && cp -a "$HOME/.config/$d" "$W/home/.config/"; done
    # test pictures: a 6000x4000 photo for Quick Look, a 2560x1440 PNG for the capture thumbnail, two 1920x1080 wallpapers
    python3 - "$W/home/Pictures" << 'EOF'
import sys, random
from PIL import Image, ImageDraw
d = sys.argv[1]; random.seed(240)
for name, size in (("photo.jpg", (6000, 4000)), ("shot.png", (2560, 1440)), ("wall-a.jpg", (1920, 1080)), ("wall-b.jpg", (1920, 1080))):
    im = Image.new("RGB", size); dr = ImageDraw.Draw(im)
    for _ in range(400):
        x, y = random.randrange(size[0]), random.randrange(size[1])
        dr.rectangle((x, y, x + random.randrange(40, 600), y + random.randrange(40, 600)), fill=tuple(random.randrange(256) for _ in range(3)))
    im.save(f"{d}/{name}", quality=92)
import wave
with wave.open(f"{d}/blip.wav", "wb") as w:
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000); w.writeframes(bytes(4 * 9600))
EOF
    # private PipeWire for pwchurn: one null sink, so streams get linked like on a real desktop; no hardware is opened
    mkdir -p "$W/home/.config/pipewire/pipewire.conf.d"
    cat > "$W/home/.config/pipewire/pipewire.conf.d/mg.conf" << 'EOF'
context.objects = [ { factory = adapter args = { factory.name = support.null-audio-sink node.name = mg-sink
    node.description = "MG Sink" media.class = Audio/Sink audio.position = [ FL FR ] } } ]
EOF
    cat > "$W/bus.conf" << EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth><servicedir>$W/svc</servicedir>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF
    set +e
    setsid -w env -i HOME="$W/home" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
      MG_PLAN="${MG_PLAN:-reload}" MG_REPS="${MG_REPS:-3}" MG_N="${MG_N:-10}" MG_ENV="MALLOC_CONF=$START_MC $MG_ENV" MG_TEST_KILL="$MG_TEST_KILL" \
      XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$W/home/.config" XDG_DATA_HOME="$W/home/.local/share" \
      XDG_CACHE_HOME="$W/home/.cache" XDG_STATE_HOME="$W/home/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
      dbus-run-session --config-file="$W/bus.conf" -- "$H/$(basename "$0")" --inner "$W" > "$W/log/scope.log" 2>&1 &
    PG=$!
    wait $PG; rc=$?
    kill -TERM -- "-$PG" 2> /dev/null; PG=""
    [ -s "$W/log/marks.txt" ] || { tail -20 "$W/log/scope.log"; exit 1; }
    # per mode: median over sessions of start / after / purged anon (RssAnon + VmSwap) and of je allocated
    python3 - "$W/log/marks.txt" "${MG_MAXFREE_MB:-32}" > "$W/log/result.txt" << 'EOF'
import sys, statistics as st, collections
rows = collections.defaultdict(dict)
for line in open(sys.argv[1]):
    mode, sess, label, *kv = line.split()
    rows[(mode, sess)][label] = {k: int(v) for k, v in (x.split("=") for x in kv if "=" in x)}
ok = True
for mode in dict.fromkeys(m for m, _ in rows):
    ss = [v for (m, _), v in rows.items() if m == mode and {"start", "after", "purged"} <= v.keys()]
    if not ss: print(f"{mode}: no complete session"); ok = False; continue
    med = lambda lab, key: st.median(s[lab][key] for s in ss) / 1024
    free = st.median((s["after"]["anon"] + s["after"]["swap"] - s["purged"]["anon"] - s["purged"]["swap"]) / 1024 for s in ss)
    print(f"{mode} (n={len(ss)}): anon MiB start {med('start','anon')+med('start','swap'):.0f} after {med('after','anon')+med('after','swap'):.0f} "
          f"purged {med('purged','anon')+med('purged','swap'):.0f} | je allocated start {med('start','alloc'):.0f} after {med('after','alloc'):.0f} "
          f"| je dirty+muzzy after {med('after','dirty')+med('after','muzzy'):.0f} | free-but-kept {free:.0f}")
    if free > float(sys.argv[2]): print(f"FAIL {mode}: {free:.0f} MiB of freed memory stays in the process (> {sys.argv[2]})"); ok = False
hang = [l for l in open(sys.argv[1]) if " exit " in l and " exit ok " not in l]
for l in hang: print("FAIL", l.strip()); ok = False
print("PASS" if ok else "FAIL")
EOF
    cat "$W/log/result.txt"
    grep -q '^PASS' "$W/log/result.txt"
    exit $?
fi

# ---- inner: runs inside the private env ----
set +e
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; C="$XDG_CONFIG_HOME/quickshell/MacShell"; P="$HOME/Pictures"
mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
cat > "$W/hypr.lua" << 'EOF'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0",    scale = 1 })
hl.monitor({ output = "DP-2", mode = "2560x1440@60", position = "2560x0", scale = 1 })
hl.monitor({ output = "DP-3", mode = "2560x1440@60", position = "5120x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true } })
EOF
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
for n in 1 2 3; do hyprctl output create headless "DP-$n" > /dev/null; done; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
loaded() { grep -c "Configuration Loaded" "$1" 2> /dev/null || true; }
ipc() { qs -c MacShell ipc call "$@" > /dev/null 2>&1; }
# one marks.txt line: mode session label + the sampler's newest values (taken 3 s after the label's moment)
mark() { sleep 3; echo "$1 $2 $3 $(tail -1 "$J" | cut -d' ' -f2-)" >> "$L/marks.txt"; }
# capture/soak: one animated window on every output (tiled, so it lies under the bar and the Dock)
case " $MG_PLAN " in *" capture "*|*" soak "*)
    for n in 1 2 3; do
        hyprctl eval "hl.dispatch(hl.dsp.focus({ monitor = \"DP-$n\" }))" > /dev/null
        kitty --class "mg$n" -o confirm_os_window_close=0 sh -c 'while :; do date +%s.%N; sleep 0.05; done' > /dev/null 2>&1 &
        sleep 1
    done ;;
esac
case " $MG_PLAN " in *" pwchurn "*)
    pipewire > "$L/pipewire.log" 2>&1 &
    for _ in $(seq 100); do [ -S "$R/pipewire-0" ] && break; sleep 0.1; done
    wireplumber --profile policy > "$L/wireplumber.log" 2>&1 &
    sleep 2 ;;
esac
for mode in $MG_PLAN; do
    for s in $(seq "$MG_REPS"); do
        log="$L/qs-$mode-$s.log"; J="$L/je-$mode-$s.txt"
        env $MG_ENV MG_JESTATS="$J" qs -c MacShell > "$log" 2>&1 &
        QS=$!
        for _ in $(seq 300); do [ "$(loaded "$log")" -ge 1 ] && break; sleep 0.1; done
        sleep 20; mark "$mode" "$s" start
        case $mode in
            reload)
                for i in $(seq "$MG_N"); do
                    printf '\n' >> "$C/MacBar.qml"
                    for _ in $(seq 300); do [ "$(loaded "$log")" -ge $((i + 1)) ] && break; sleep 0.1; done
                    sleep 4
                done ;;
            actions)
                for i in $(seq "$MG_N"); do
                    ipc screenshot screen; sleep 2
                    ipc quicklook open "$P/photo.jpg"; sleep 2; ipc quicklook close; sleep 1
                    ipc capture thumb "$P/shot.png"; sleep 2; ipc capture dismissThumb; sleep 1
                    ipc wallpapers set "$P/wall-$([ $((i % 2)) = 1 ] && echo a || echo b).jpg"; sleep 3
                done ;;
            capture)
                # glass streams captures of the windows under the bar, Dock and popovers; Mission Control captures all of them
                for i in $(seq "$MG_N"); do
                    ipc missioncontrol open; sleep 3; ipc missioncontrol close; sleep 2
                    ipc controlcenter open; sleep 3; ipc controlcenter close; sleep 1
                done ;;
            soak) sleep "${MG_SOAK:-300}" ;;
            idle) sleep $((MG_N * 5)) ;;
            pwchurn)
                for i in $(seq $((MG_N * 30))); do
                    pw-play --volume 0 "$P/blip.wav" & a=$!; pw-play --volume 0 "$P/blip.wav" & b=$!; wait $a $b
                done
                { echo "$mode $s clients:"; pw-cli ls Client 2> /dev/null | grep 'application.name'; } >> "$L/pw.txt" ;;
        esac
        sleep 20; mark "$mode" "$s" after
        touch "$J.purge"; sleep 2; mark "$mode" "$s" purged
        # a qs that died (or never purged) leaves a stale last sample: after == purged would read as "nothing kept"
        [ -n "$MG_TEST_KILL" ] && kill -KILL $QS 2> /dev/null && sleep 1
        dead=""
        kill -0 $QS 2> /dev/null || dead="$dead qs-not-running"
        grep -qi "has crashed" "$log" && dead="$dead crash-in-log"
        [ -e "$J.purge" ] && dead="$dead purge-not-consumed"
        [ "$mode" = reload ] && [ "$(loaded "$log")" -lt $((MG_N + 1)) ] && dead="$dead loads=$(loaded "$log")/$((MG_N + 1))"
        if [ -n "$dead" ]; then
            echo "$mode $s exit invalid:$dead" >> "$L/marks.txt"
            kill -KILL $QS 2> /dev/null; wait $QS 2> /dev/null
            pkill -KILL -f "(^|/)(qs|quickshell)( |\$)" 2> /dev/null
            continue
        fi
        t0=$(date +%s); qs -c MacShell kill > /dev/null 2>&1
        for _ in $(seq 300); do kill -0 $QS 2> /dev/null || break; sleep 0.1; done
        if kill -0 $QS 2> /dev/null; then echo "$mode $s exit hang>30s" >> "$L/marks.txt"; kill -KILL $QS
        else echo "$mode $s exit ok $(($(date +%s) - t0))s" >> "$L/marks.txt"; fi
        wait $QS 2> /dev/null
        pkill -KILL -f "(^|/)(qs|quickshell)( |\$)" 2> /dev/null
        sleep 1
    done
done
kill $(jobs -p) 2> /dev/null
exit 0
