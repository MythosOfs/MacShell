#!/bin/bash
# Item 498 end-to-end check + Liquid Glass screenshots on a private stack, in front of a real photo wallpaper:
#   mutter --headless -> nested Hyprland (one 2560x1440 output) -> awww photo -> qs -c MacShell.
# Also usable as a metrics probe (ITEM498_MODE=metrics): startup time, RSS, idle CPU/context switches, IPC latency.
# Shots go to $ITEM498_SHOTS (default /home/leon/.local/state/macshell-item498-shots).
# Usage: tests/e2e/item498-shots.sh [MacShell dir]   (exit 0 = pass, 77 = skipped)
set -e
H=$(cd "$(dirname "$0")" && pwd)

if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; S="$W/shots"; mkdir -p "$L" "$S"
OUT="${ITEM498_SHOTS:-$HOME/.local/state/macshell-item498-shots}"; mkdir -p "$OUT"
MODE="${ITEM498_MODE:-shots}"
F="$L/result.txt"; : > "$F"
fails=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1" >> "$F"; else echo "FAIL $1 (got $2, want $3)" >> "$F"; fails=$((fails + 1)); fi; }

mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 start-hyprland -- -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
hyprctl output create headless DP-1 > /dev/null; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland

# ── real photo wallpaper, so Liquid Glass has detail to refract (never flat grey) ──
awww-daemon > "$L/awww.log" 2>&1 &
for _ in $(seq 50); do awww query > /dev/null 2>&1 && break; sleep 0.2; done
awww img --transition-type none "$W/wall.jpg" >> "$L/awww.log" 2>&1 || true
wtype -s 3600000 -k F24 &      # one long-lived virtual keyboard keeps the keymap stable for the short wtype runs

startqs() {
    local tag="$1" t0 t1
    t0=$(date +%s%N)
    qs -c MacShell > "$L/qs-$tag.log" 2>&1 & QS=$!
    for _ in $(seq 300); do grep -q "Configuration Loaded" "$L/qs-$tag.log" 2> /dev/null && break; sleep 0.1; done
    t1=$(date +%s%N)
    printf '%s\n' $(( (t1 - t0) / 1000000 )) > "$L/startup-$tag.ms"
    sleep 6
}
startqs 1
sleep 1
SPOT="900,430 780x640"       # Spotlight field + card on the 2560x1440 output
escd() { wtype -k Escape; sleep 0.3; wtype -k Escape; sleep 0.3; wtype -k Escape; sleep 0.6; }
spot_visible() { hyprctl layers 2> /dev/null | grep -q macspot; }
# Open Spotlight and wait until its "macspot" layer is actually mapped before typing. The old fixed sleep raced
# the Escape drain from the previous step, so a late Escape could close the just-opened Spotlight and the shot
# ended up as bare wallpaper. Poll the compositor instead, and re-toggle if the layer never appears.
spot() {
    escd
    for _ in 1 2 3; do
        qs -c MacShell ipc call spotlight toggle > /dev/null
        for _ in $(seq 40); do spot_visible && break; sleep 0.1; done
        sleep 0.6
        spot_visible && { sleep 0.4; return 0; }
    done
    return 0
}
typ() { wtype -d 12 "$1"; }
shot() { sleep "${2:-0.5}"; grim -g "$3" "$OUT/$1.png"; }
full() { sleep "${2:-0.5}"; grim "$OUT/$1.png"; }

if [ "$MODE" = metrics ]; then
    # ── idle + latency metrics (no screenshots) ──
    sleep 8
    pid=$QS
    rss_idle=$(awk '/^VmRSS:/{print $2}' /proc/$pid/status)
    c0=$(awk '{print $14+$15}' /proc/$pid/stat)
    cs0=$(awk '/^voluntary_ctxt_switches:/{print $2}' /proc/$pid/status)
    sleep 20
    c1=$(awk '{print $14+$15}' /proc/$pid/stat)
    cs1=$(awk '/^voluntary_ctxt_switches:/{print $2}' /proc/$pid/status)
    hz=$(getconf CLK_TCK)
    cpu_ms=$(( (c1 - c0) * 1000 / hz ))
    wake=$(( cs1 - cs0 ))
    # IPC latency: open + close Spotlight, Control Center and Settings 5x each
    ipc_ms() { local a=$1 b=$2 t0 t1; t0=$(date +%s%N); qs -c MacShell ipc call "$a" "$b" > /dev/null; t1=$(date +%s%N); echo $(( (t1 - t0) / 1000000 )); }
    lat=""
    for _ in 1 2 3 4 5; do lat="$lat $(ipc_ms spotlight toggle)"; sleep 1.1; qs -c MacShell ipc call spotlight toggle > /dev/null 2>&1 || true; sleep 0.6; done
    cc=""; for _ in 1 2 3 4 5; do cc="$cc $(ipc_ms controlcenter open)"; sleep 0.8; qs -c MacShell ipc call controlcenter close > /dev/null 2>&1 || true; sleep 0.6; done
    python3 -I -c '
import json, sys
startup = int(open(sys.argv[1]).read().strip())
print(json.dumps({"startup_ms": startup, "rss_idle_kb": int(sys.argv[2]), "idle_cpu_ms_20s": int(sys.argv[3]),
                  "idle_voluntary_ctxt_switches_20s": int(sys.argv[4]),
                  "spotlight_ipc_ms": [int(x) for x in sys.argv[5].split()],
                  "controlcenter_ipc_ms": [int(x) for x in sys.argv[6].split()]}))' \
        "$L/startup-1.ms" "$rss_idle" "$cpu_ms" "$wake" "$lat" "$cc" > "$OUT/metrics.json"
    cat "$OUT/metrics.json"
    echo "QML errors: $(grep -cE '\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot|is not a function)' "$L/qs-1.log" || true)"
    exit 0
fi

# ── 1) desktop: bar + dock + widgets over the photo ──
full item498-01-liquid-glass-desktop 1.5

# ── 2) Control Center ──
qs -c MacShell ipc call controlcenter open > /dev/null; sleep 1.6
shot item498-02-control-center 0.3 "1560,0 1000x980"
qs -c MacShell ipc call controlcenter close > /dev/null; sleep 0.8

# ── 3) Spotlight: calculator preview ──
spot; typ "45 km in miles"; shot item498-03-spotlight-calc 1.6 "$SPOT"; escd
# ── 4) Spotlight: Raycast action panel (Ctrl+K) ──
spot; typ "settings"; sleep 1.2; wtype -M ctrl -k k; shot item498-04-spotlight-actions 1.2 "$SPOT"; escd
# ── 5) Spotlight: Shell AI ask card (fake local model) ──
spot; typ "? Was ist die Hauptstadt von Frankreich?"; sleep 1.4
expect "spotlight mapped while the Shell AI query is typed" "$(spot_visible && echo yes || echo no)" yes
shot item498-05a-ask-typed 0.2 "$SPOT"
wtype -k Return; sleep 4.0
expect "spotlight mapped for the Shell AI answer shot" "$(spot_visible && echo yes || echo no)" yes
shot item498-05-spotlight-shell-ai 0.8 "$SPOT"; escd

# ── 6) Display profiles / displays settings pane ──
qs -c MacShell ipc call settings pane displays > /dev/null; sleep 3.0
full item498-06-display-profiles 0.5
qs -c MacShell ipc call settings pane spotlight > /dev/null; sleep 2.4
full item498-07-spotlight-settings 0.5
wtype -k Escape; sleep 0.3; wtype -k Escape; sleep 0.8

# ── 7) Notification AI: toasts with local summary + smart replies ──
notify() {
    gdbus call --session --dest org.freedesktop.Notifications --object-path /org/freedesktop/Notifications \
        --method org.freedesktop.Notifications.Notify "$1" 0 "discord" "$2" "$3" \
        "['inline-reply', 'Reply']" "{}" 20000 > /dev/null
}
notify Discord "Anna" "Are we still on for tonight?"
sleep 0.5
notify Discord "Ben" "Pushing the file now"
sleep 0.5
notify Discord "Cara" "Thanks, got it!"
sleep 4
shot item498-08-notification-ai 0.4 "1900,0 660x1000"
qs -c MacShell ipc call notifications clear > /dev/null 2>&1 || true

# ── 8) Writing Tools popover (primary selection + fake model) ──
printf 'hey can you send me the report by tomorrow thanks' | wl-copy -p
sleep 0.4
qs -c MacShell ipc call writingtools open > /dev/null; sleep 3.0
full item498-09-writing-tools 0.5
qs -c MacShell ipc call writingtools close > /dev/null 2>&1 || true
sleep 0.6

# ── 9) live transcription popover ──
qs -c MacShell ipc call transcribe start > /dev/null; sleep 1.2
qs -c MacShell ipc call transcribe open > /dev/null; sleep 2.0
full item498-10-transcribe 0.5
qs -c MacShell ipc call transcribe stop > /dev/null 2>&1 || true
sleep 0.6

# ── 10) Mission Control over the photo wallpaper ──
qs -c MacShell ipc call missioncontrol open > /dev/null; sleep 1.6
full item498-11-mission-control 0.6
qs -c MacShell ipc call missioncontrol close > /dev/null 2>&1 || true

# ── 11) Spotlight semantic scope ──
spot; typ "~ screenshots"; shot item498-12-spotlight-semantic 1.6 "$SPOT"; escd

cp "$L"/qs-1.log "$OUT/item498-qs.log" || true
expect "no QML errors from the new feature files" \
    "$(grep -cE '(MacBar|Spotlight|SpotlightContent|SpotlightPanel|NotifAi|NotifBody|WritingTools|SettingsWindow|MissionControl)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot|is not a function)' "$L/qs-1.log" || true)" 0
for f in "$OUT"/item498-*.png; do [ -s "$f" ] || expect "screenshot exists: $f" missing ok; done
cat "$F"
ls -l "$OUT"/item498-*.png 2> /dev/null
exit $((fails > 0))
fi

SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
for t in mutter Hyprland hyprctl qs wtype grim awww awww-daemon gdbus wl-copy dbus-run-session setsid; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/i498.XXXXXX"); R=$(mktemp -d /tmp/i498.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$ITEM498_KEEP" ] && { mkdir -p "$ITEM498_KEEP"; cp -a "$W/log" "$ITEM498_KEEP/" 2> /dev/null; cp -a "$W"/wall.jpg "$ITEM498_KEEP/" 2> /dev/null; }
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber llama-server; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in nmcli bluetoothctl; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
chmod +x "$W/stubs/"*

Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar" "$C/macdock"
cp -a "$SRC" "$C/quickshell/MacShell"; [ -d "$SRC/../shared" ] && cp -a "$SRC/../shared" "$C/quickshell/shared"

# A detail-rich photo wallpaper (never flat grey). ITEM498_WALL overrides; otherwise a real photo from ~/Pictures.
WALL="${ITEM498_WALL:-}"
if [ -z "$WALL" ] || [ ! -f "$WALL" ]; then
    for c in "$HOME/Pictures/Wallpapers/fabian-bachli-jQAe44MEIXU-unsplash.jpg" \
             "$HOME/Pictures/Wallpapers/wallhaven-7jj6je.jpg" "$HOME/Pictures/Wallpapers/image.jpg"; do
        [ -f "$c" ] && { WALL="$c"; break; }
    done
fi
if [ -n "$WALL" ] && [ -f "$WALL" ]; then
    magick "$WALL" -resize '2560x1440^' -gravity center -extent 2560x1440 -quality 90 "$W/wall.jpg"
else
    # deterministic, detailed fallback: sky gradient + sun + foliage-like noise, nothing flat
    python3 -I -c '
import sys, random, math
from PIL import Image, ImageDraw, ImageFilter
w, h = 2560, 1440; rnd = random.Random(7)
im = Image.new("RGB", (w, h))
d = ImageDraw.Draw(im)
for y in range(h):
    t = y / h
    d.line([(0, y), (w, y)], fill=(int(20 + 70 * (1 - t)), int(40 + 120 * (1 - t)), int(90 + 140 * (1 - t))))
for i in range(2200):
    x = rnd.randrange(w); y = rnd.randrange(h // 2, h); r = rnd.randrange(8, 90)
    c = (rnd.randrange(20, 100), rnd.randrange(90, 190), rnd.randrange(30, 110))
    d.ellipse([x - r, y - r, x + r, y + r], fill=c)
d.ellipse([w * 0.72 - 170, 170, w * 0.72 + 170, 510], fill=(255, 214, 140))
im = im.filter(ImageFilter.GaussianBlur(1.2))
im.save(sys.argv[1], quality=92)' "$W/wall.jpg"
fi

# fake OpenAI-compatible llama-server for Shell AI / Notification AI / Writing Tools
cat > "$W/fakellama.py" << 'PY'
#!/usr/bin/env python3
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
ANS = {"chat": "Paris ist die Hauptstadt von Frankreich.",
       "summary": "3 neue Nachrichten: heute Abend, Datei unterwegs, Danke",
       "replies": "Ja, bis später!\nBin in 10 Minuten da\nPasst, danke dir",
       "rewrite": "Hey, kannst du mir den Bericht bitte bis morgen schicken? Danke!"}
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, body, code=200):
        raw = json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_GET(self): self._send({"status": "ok"} if self.path == "/health" else {})
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try: req = json.loads(self.rfile.read(n) or b"{}")
        except Exception: req = {}
        msgs = req.get("messages") or []
        system = " ".join(str(m.get("content", "")) for m in msgs if m.get("role") == "system").lower()
        if "summarize a burst" in system: text = ANS["summary"]
        elif "draft" in system or "replies" in system: text = ANS["replies"]
        elif "schreibassistent" in system or "writing" in system: text = ANS["rewrite"]
        else: text = ANS["chat"]
        self._send({"choices": [{"message": {"role": "assistant", "content": text}}], "usage": {}})
HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), H).serve_forever()
PY
chmod +x "$W/fakellama.py"; printf 'GGUF' > "$W/fakemodel.gguf"

cat > "$C/macbar/spotlight-content.json" << EOF
{"aiEnabled": true, "aiModel": "$W/fakemodel.gguf", "aiIdleSec": 120,
 "notifAiEnabled": true, "notifAiSummary": true, "notifAiPriority": false, "notifAiReplies": true,
 "notifAiModel": "$W/fakemodel.gguf", "notifAiIdleSec": 120}
EOF
printf '{"enabled": true, "model": "%s", "idleSec": 120}\n' "$W/fakemodel.gguf" > "$C/macbar/writing-tools.json"
printf '{"wallpaperPath": "%s", "hideMode": "never", "showThumbs": false, "minimizeToAppIcon": false, "minimizeEffect": "instant"}\n' "$W/wall.jpg" > "$C/macdock/settings.json"
cat > "$C/macbar/settings.json" << EOF
{"accent": "#0a84ff", "reduceTransparency": false, "darkMode": true, "wallpaperPath": "$W/wall.jpg",
 "barStyle": "glass", "glassLiquid": true, "spotlightEnabled": true, "ccEnabled": true}
EOF
cat > "$C/macwidgets/settings.json" << 'EOF'
{"widgetDim": "never", "widgets": [
 {"id": "w1", "type": "weather",  "style": "liquid", "size": "medium", "x": 80,  "y": 110},
 {"id": "w2", "type": "clock",    "style": "liquid", "size": "medium", "x": 500, "y": 110},
 {"id": "w3", "type": "calendar", "style": "liquid", "size": "medium", "x": 920, "y": 110}]}
EOF
cat > "$W/hypr.lua" << 'EOF'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true } })
hl.animation({ leaf = "windows", enabled = false })
EOF
cat > "$W/bus.conf" << EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF
set +e
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
  MACSHELL_LLAMA_SERVER="$W/fakellama.py" ITEM498_MODE="${ITEM498_MODE:-shots}" \
  LIBGL_ALWAYS_SOFTWARE="${ITEM498_SOFTWARE:-0}" MESA_LOADER_DRIVER_OVERRIDE="${ITEM498_MESA:-}" \
  ITEM498_WALL="${ITEM498_WALL:-}" ITEM498_SHOTS="${ITEM498_SHOTS:-$HOME/.local/state/macshell-item498-shots}" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/item498-shots.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""
cat "$W/log/scope.log" 2> /dev/null | tail -40
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
exit $rc
