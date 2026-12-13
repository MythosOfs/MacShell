#!/bin/bash
# Spotlight app content + Shell AI on a private stack: mutter --headless --no-x11 -> nested Hyprland (one 2560x1440
# output), own runtime dir, dbus and env -i. Fixtures: a Helium profile (Bookmarks JSON + a History DB held under an
# EXCLUSIVE lock the way a running Helium holds it), notes under ~/Notes, a kitty window, a stub playerctl, and a mock
# OpenAI endpoint on 127.0.0.1 standing in for the local model (Shell AI with aiEndpoint, no llama-server, no GPU model).
# Keys come from wtype into this compositor. Screenshots go to $SPOTLIGHT_CONTENT_KEEP (default: kept only on failure).
# Usage: gpu-job --shared tests/e2e/spotlight-content.sh [MacShell dir]   (exit 0 = pass, 77 = skipped)
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; F="$L/result.txt"; S="$W/shots"; mkdir -p "$S"
fails=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1" >> "$F"; else echo "FAIL $1 (got $2, want $3)" >> "$F"; fails=$((fails + 1)); fi; }
python3 -I "$W/llm.py" "$W/llm-port" "$L/llm-requests.jsonl" > "$L/llm.log" 2>&1 &
python3 -I "$W/lockdb.py" "$XDG_CONFIG_HOME/net.imput.helium/Default/History" "$W/locked" > "$L/lockdb.log" 2>&1 &
for _ in $(seq 50); do [ -s "$W/llm-port" ] && [ -e "$W/locked" ] && break; sleep 0.1; done
printf '{"aiEnabled": true, "aiEndpoint": "http://127.0.0.1:%s", "contentDirs": ["~/Notes"]}\n' "$(cat "$W/llm-port")" > "$XDG_CONFIG_HOME/macbar/spotlight-content.json"
mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
hyprctl output create headless DP-1 > /dev/null; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
kitty --title "Orchid release checklist" -o confirm_os_window_close=0 sh -c 'sleep 600' > "$L/kitty.log" 2>&1 &
wtype -s 3600000 -k F24 &      # one long-lived virtual keyboard keeps the keymap stable for the short wtype runs
qs -c MacShell > "$L/qs.log" 2>&1 &
for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
sleep 5
SP="900,500 760x560"          # Spotlight field + results + split preview
shot() { sleep "${2:-0.3}"; grim -g "$SP" "$S/$1.png"; grim "$S/$1-full.png"; }
spot() { qs -c MacShell ipc call spotlight toggle > /dev/null; sleep 1.5; }
close() { key Escape 0.3; key Escape 0.6; }        # the first Escape clears the field, the second closes
typ() { wtype -d 12 "$1"; }
key() { wtype -k "$1"; sleep "${2:-0.3}"; }

# 1) app content: bookmark, history (DB locked by "Helium"), window, media, note text for one query
spot; typ "orchid"; shot content 1.6
sleep 1; key Down 0.5; key Down 0.5; key Down 0.5; key Down 0.5; shot content-selected 0.8
n=$(grep -c "spotlight-providers" "$L/qs.log" || true)
expect "no provider errors in the shell log" "$n" 0
python3 -I "$W/assets/spotlight-providers.py" search orchid > "$L/providers.json"
for k in bookmark history window media content; do
  expect "provider '$k' answers with the History DB locked" "$(python3 -I -c 'import json,sys; print(int(any(h["kind"]==sys.argv[2] for h in json.load(open(sys.argv[1])))))' "$L/providers.json" "$k")" 1
done
# 2) Shell AI: the Ask row before Return, then a tool call (volume) and a plain answer
close; spot; typ "? Stell die Lautstärke auf 30 Prozent"; shot ask-idle 1.0
key Return; for _ in $(seq 60); do grep -q set_volume "$L/llm-requests.jsonl" 2> /dev/null && break; sleep 0.1; done; shot ask-volume 1.2
expect "the model was asked with the tool allowlist" "$(grep -c '"set_volume"' "$L/llm-requests.jsonl" | tr -d ' ' | cut -c1)" 1
close; spot; typ "? Was ist die Hauptstadt von Frankreich"; key Return 2.0; shot ask-answer 0.6
close; spot; typ "? lösche alles mit rm -rf"; key Return 2.0; shot ask-refused 0.6
python3 -I "$W/assets/shell-ai.py" ask "lösche alles mit rm -rf" > "$L/refused.json"
expect "the daemon refuses a tool outside the allowlist" "$(python3 -I -c 'import json,sys; r=json.load(open(sys.argv[1])); print(int(r.get("refused")=="run_shell" and not r.get("action")))' "$L/refused.json")" 1
expect "no QML errors from SpotlightContent or the Spotlight hooks" "$(grep -cE '(SpotlightContent|MacBar).qml:[0-9]+.*(TypeError|ReferenceError|Cannot)' "$L/qs.log" || true)" 0
key Escape 0.4
exit $((fails > 0))      # teardown: the outer script SIGKILLs the whole process group
fi

SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim kitty rg dbus-run-session setsid; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/spc.XXXXXX"); R=$(mktemp -d /tmp/spc.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$SPOTLIGHT_CONTENT_KEEP" ] && mkdir -p "$SPOTLIGHT_CONTENT_KEEP" && cp -a "$W/shots/." "$W/log" "$SPOTLIGHT_CONTENT_KEEP/" 2> /dev/null
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber llama-server; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in nmcli bluetoothctl; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
# one MPRIS player for the media provider (playerctl -a metadata --format …)
printf '#!/bin/sh\n[ "$1" = -a ] && printf "spotify\\tPlaying\\tOrchid Theme (Live)\\tThe Gardeners\\tspotify\\n"\nexit 0\n' > "$W/stubs/playerctl"
chmod +x "$W/stubs/"*
Hm="$W/home"; C="$Hm/.config"; P="$C/net.imput.helium/Default"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar" "$P" "$Hm/Notes/projects"
cp -a "$SRC" "$C/quickshell/MacShell"; [ -d "$SRC/../shared" ] && cp -a "$SRC/../shared" "$C/quickshell/shared"; cp -a "$SRC/assets" "$W/assets"
echo '{"widgets":[]}' > "$C/macwidgets/settings.json"
cat > "$P/Bookmarks" << 'EOF'
{"roots": {"bookmark_bar": {"type": "folder", "children": [
  {"type": "url", "name": "Orchid – GitHub", "url": "https://github.com/example/orchid"},
  {"type": "url", "name": "Evil", "url": "javascript:alert(1)"}]},
 "other": {"type": "folder", "children": []}}}
EOF
python3 -I - "$P/History" << 'EOF'
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
c.execute("CREATE TABLE urls(id INTEGER PRIMARY KEY, url TEXT, title TEXT, visit_count INTEGER, typed_count INTEGER, last_visit_time INTEGER, hidden INTEGER DEFAULT 0)")
c.executemany("INSERT INTO urls(url, title, visit_count, typed_count, last_visit_time) VALUES (?, ?, ?, 0, ?)", [
    ("https://orchid.example/docs/shaders", "Orchid Docs · Shader cache", 42, 13300000000000000),
    ("https://news.example/today", "Today", 3, 13300000000000001)])
c.commit()
EOF
printf '# Ideas\n\nShip the Orchid shader cache before the holidays.\n' > "$Hm/Notes/ideas.md"
printf 'Groceries\nmilk\n' > "$Hm/Notes/list.txt"
printf '# Roadmap\n\n- orchid: Vulkan pipeline cache\n' > "$Hm/Notes/projects/roadmap.md"
# History stays locked for the whole run, like a running Chromium/Helium holds it
cat > "$W/lockdb.py" << 'EOF'
import sqlite3, sys, time
c = sqlite3.connect(sys.argv[1], isolation_level=None)
c.execute("PRAGMA locking_mode=EXCLUSIVE"); c.execute("BEGIN EXCLUSIVE"); c.execute("UPDATE urls SET visit_count = visit_count")
open(sys.argv[2], "w").close()
time.sleep(3600)
EOF
# mock local model: OpenAI chat completions; answers with a tool call, plain text or a forbidden tool
cat > "$W/llm.py" << 'EOF'
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"{}")
    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        open(sys.argv[2], "a").write(json.dumps(req) + "\n")
        q = req["messages"][-1]["content"].lower()
        if "lautst" in q:
            msg = {"role": "assistant", "content": "", "tool_calls": [{"type": "function", "function": {"name": "set_volume", "arguments": "{\"percent\": 30}"}}]}
        elif "rm -rf" in q:
            msg = {"role": "assistant", "content": "", "tool_calls": [{"type": "function", "function": {"name": "run_shell", "arguments": "{\"cmd\": \"rm -rf ~\"}"}}]}
        else:
            msg = {"role": "assistant", "content": "Paris ist die Hauptstadt von Frankreich."}
        body = json.dumps({"choices": [{"message": msg}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
s = HTTPServer(("127.0.0.1", 0), H)
open(sys.argv[1], "w").write(str(s.server_address[1]))
s.serve_forever()
EOF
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
  dbus-run-session --config-file="$W/bus.conf" -- "$H/spotlight-content.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""      # SIGKILL teardown of the whole nested stack
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
