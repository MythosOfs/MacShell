#!/bin/bash
# Notification AI screenshots on a private stack: mutter --headless -> nested Hyprland -> qs -c MacShell, with a
# fake CPU llama-server so the summary + smart-reply chips render deterministically. Shots land in
# $NOTIF_AI_SHOTS (default /home/leon/.local/state/macshell-shots).
# Usage: tests/e2e/ai-notifications-shots.sh [MacShell dir]   (exit 0 = pass, 77 = skipped)
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; S="$W/shots"; mkdir -p "$L" "$S"
OUT="${NOTIF_AI_SHOTS:-$HOME/.local/state/macshell-shots}"; mkdir -p "$OUT"
mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 start-hyprland -- -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
hyprctl output create headless DP-1 > /dev/null; sleep 1
wl=""; for c in "$R"/wayland-*; do [ -e "$c" ] || continue; case "$c" in *lock*) continue ;; esac; wl=${c##*/}; break; done
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland

# ── deterministic stand-in for llama-server (OpenAI-compatible) ──
cat > "$W/fakellama.py" << 'PY'
#!/usr/bin/env python3
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

SUMMARY = "3 neue Nachrichten: heute Abend, Datei unterwegs, Danke"
REPLIES = "Ja, bis später!\nBin in 10 Minuten da\nPasst, danke dir"

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, body, code=200):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_GET(self):
        self._send({"status": "ok"} if self.path == "/health" else {})
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try: req = json.loads(self.rfile.read(n) or b"{}")
        except Exception: req = {}
        msgs = req.get("messages") or []
        system = " ".join(str(m.get("content", "")) for m in msgs if m.get("role") == "system").lower()
        user = ""
        for m in msgs:
            if m.get("role") == "user":
                user = str(m.get("content", "")).lower()
        # AI3-BUG-013: the task prompt closes the *user* turn (COMMON_SYSTEM is static), so route on both messages.
        text_all = system + "\n" + user
        if "triage_batch" in text_all:
            count = text_all.count("| body:") or 1
            text = "\n".join(f"{i}=normal" for i in range(1, count + 1))
        elif "triage" in text_all:
            text = "urgent"
        elif "replies" in text_all or "draft" in text_all:
            text = REPLIES
        else:
            text = SUMMARY
        self._send({"choices": [{"message": {"role": "assistant", "content": text}}], "usage": {}})

HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), H).serve_forever()
PY
chmod +x "$W/fakellama.py"
printf 'GGUF' > "$W/fakemodel.gguf"
export MACSHELL_LLAMA_SERVER="$W/fakellama.py"
mkdir -p "$XDG_CONFIG_HOME/macbar"
cat > "$XDG_CONFIG_HOME/macbar/spotlight-content.json" << EOF
{"notifAiEnabled": true, "notifAiSummary": true, "notifAiPriority": false, "notifAiReplies": true,
 "notifAiModel": "$W/fakemodel.gguf", "notifAiIdleSec": 120}
EOF

qs -c MacShell > "$L/qs.log" 2>&1 &
for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
sleep 6

notify() {  # app summary body, with an inline-reply action so the toast can show reply chips
    gdbus call --session --dest org.freedesktop.Notifications --object-path /org/freedesktop/Notifications \
        --method org.freedesktop.Notifications.Notify "$1" 0 "discord" "$2" "$3" \
        "['inline-reply', 'Reply']" "{}" 20000 > /dev/null
}
notify Discord "Anna" "Are we still on for tonight?"
sleep 0.4
notify Discord "Ben" "Pushing the file now"
sleep 0.4
notify Discord "Cara" "Thanks, got it!"
sleep 3.5

SP="1900,0 660x1000"
grim -g "$SP" "$OUT/ai-notifications.png"
cp "$L/qs.log" "$OUT/ai-notifications.log" || true

if grep -qE '(MacBar|NotificationPopups|NotifBody|NotifAi)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot|is not a function)' "$L/qs.log"; then
    echo "QML error while showing the AI notification stack:"
    grep -E '(MacBar|NotificationPopups|NotifBody|NotifAi)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot|is not a function)' "$L/qs.log" | head -20
    exit 1
fi
ls -l "$OUT/ai-notifications.png"
exit 0
fi

SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
for t in mutter start-hyprland Hyprland hyprctl qs grim gdbus dbus-run-session setsid; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/notif-ai-shot.XXXXXX"); R=$(mktemp -d /tmp/notif-ai-shot.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber llama-server notify-send; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in nmcli bluetoothctl; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
chmod +x "$W/stubs/"*
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar"
cp -a "$SRC" "$C/quickshell/MacShell"; [ -d "$SRC/../shared" ] && cp -a "$SRC/../shared" "$C/quickshell/shared"
echo '{"widgets":[]}' > "$C/macwidgets/settings.json"
cat > "$W/hypr.lua" << 'EOF'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true } })
EOF
cat > "$W/bus.conf" << EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF
set +e
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  NOTIF_AI_SHOTS="${NOTIF_AI_SHOTS:-$HOME/.local/state/macshell-shots}" \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/ai-notifications-shots.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""
cat "$W/log/scope.log" 2> /dev/null | tail -30
exit $rc
