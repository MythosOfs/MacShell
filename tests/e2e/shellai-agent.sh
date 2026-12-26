#!/bin/bash
# Shell AI conversation on a private stack: mutter --headless --no-x11 -> nested Hyprland (one 2560x1440 output), own runtime
# dir, dbus and env -i. The model is a stub speaking the client protocol of assets/shell-ai.py; the apps it opens are fixture
# .desktop files that only leave a mark. Checks: Spotlight grows once a question is sent and shrinks on Ctrl+N, "öffne Image
# viewer" starts the image viewer, Return / Shift+Return / Escape, no QML warnings, no redraws at rest.
# Screenshots go to $SHELLAI_AGENT_KEEP.
# Usage: gpu-job --shared tests/e2e/shellai-agent.sh [dark|light]   (exit 0 = pass, 77 = skipped)
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = --inner ]; then
W="$2"; LOOK="$3"; R="$XDG_RUNTIME_DIR"; L="$W/log"; F="$L/result.txt"; S="$W/shots"; mkdir -p "$S"
fails=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1" >> "$F"; else echo "FAIL $1 (got $2, want $3)" >> "$F"; fails=$((fails + 1)); fi; }
mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
hyprctl output create headless DP-1 > /dev/null; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
awww-daemon > "$L/awww.log" 2>&1 &
for _ in $(seq 50); do awww query > /dev/null 2>&1 && break; sleep 0.2; done
awww img --transition-type none "$W/wall.jpg" >> "$L/awww.log" 2>&1
wtype -s 3600000 -k F24 &      # one long-lived virtual keyboard keeps the keymap stable for the short wtype runs
qs -c MacShell > "$L/qs.log" 2>&1 &
QS=$!
for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
sleep 6; hyprctl dismissnotify > /dev/null
shot() { sleep "${2:-0.5}"; grim "$S/$LOOK-$1.png"; }
key() { wtype -k "$1"; sleep "${2:-0.3}"; }
typ() { wtype -d 12 "$1"; sleep 0.3; }
spot() { qs -c MacShell ipc call spotlight "${1:-toggle}" > /dev/null; sleep 1.5; }
ops() { grep -c "\"op\": *\"ask\"" "$L/client.jsonl" 2> /dev/null || true; }
opened() { cat "$W/opened" 2> /dev/null || true; }
# width class of what covers the wallpaper: compares with the empty desktop
size() { python3 -I "$W/size.py" "$S/$LOOK-empty.png" "$S/$LOOK-$1.png"; }

shot empty 0.2
spot ask; shot 1-compact 0.5
typ "Was kann diese Shell alles?"; shot 2-compact-typed 0.6
key Return 0
for i in 1 2 3 4 5 6; do grim -t ppm "$S/$LOOK-grow-$i.ppm"; done
shot 3-streaming 0.6
sleep 3.5; shot 4-answer 0.2
expect "the question reached the model once" "$(ops)" 1
typ "öffne Image viewer"; key Return 1.0
expect "öffne Image viewer starts the image viewer" "$(opened)" "macshell-preview"
expect "and does not ask the model" "$(ops)" 1
typ "mach es dunkel, leiser und hol Blender nach vorn"; key Return 1.5; shot 5-tools 0.3
typ "erste Zeile"; wtype -M shift -k Return -m shift; typ "zweite Zeile"; shot 6-multiline 0.3
expect "Shift+Return does not send" "$(ops)" 2
key Return 1.2
expect "Return sends both lines" "$(grep -c 'erste Zeile\\nzweite Zeile' "$L/client.jsonl" || true)" 1
key Page_Up 0.4; key Page_Up 0.4; shot 7-scrolled 0.3
typ "simuliere einen Fehler"; key Return 1.2; shot 8-error 0.4
typ "denke lange nach"; key Return 0.8; shot 9-thinking 0.2
key Escape 0.5; shot 10-cancelled 0.2
expect "Escape stops the running answer and keeps Spotlight open" "$(size 10-cancelled)" "agent"
wtype -M ctrl -k n -m ctrl; sleep 0.8; shot 11-new-chat 0.2
expect "the conversation is larger than the pill" "$(size 4-answer)" "agent"
expect "before the first question Spotlight is compact" "$(size 1-compact)" "compact"
expect "New Chat shrinks back to the pill" "$(size 11-new-chat)" "compact"
typ "? öffne Texteditor"; key Return 1.0; shot 12-short 0.2
expect "öffne Texteditor starts the text editor" "$(opened | tail -n 1)" "macshell-text"
# at rest: the shell must not burn CPU behind an open conversation
a=$(awk '{print $14+$15}' /proc/$QS/stat); sleep 5; b=$(awk '{print $14+$15}' /proc/$QS/stat)
echo "info CPU ticks in 5 s with the conversation open: $((b - a))" >> "$F"
key Escape 1.0; shot 13-closed 0.2
expect "Escape closes Spotlight" "$(size 13-closed)" "none"
spot ask; shot 14-reopened 0.3
expect "the shortcut leads back to the conversation" "$(size 14-reopened)" "agent"
expect "no QML warnings from the Spotlight files" "$(grep -cE '(Spotlight[A-Za-z]*|MacBarScreen)\.qml|[Bb]inding loop' "$L/qs.log" || true)" 0
grep -E '(Spotlight[A-Za-z]*|MacBarScreen)\.qml|[Bb]inding loop' "$L/qs.log" | sort | uniq -c | head -20 >> "$F" || true
exit $((fails > 0))
fi

LOOK="${1:-dark}"; REPO=$(cd "$H/../.." && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim awww dbus-run-session setsid; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/aiagent.XXXXXX"); R=$(mktemp -d /tmp/aiagent.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$SHELLAI_AGENT_KEEP" ] && mkdir -p "$SHELLAI_AGENT_KEEP" && cp -a "$W/shots/." "$SHELLAI_AGENT_KEEP/" && cp -aT "$W/log" "$SHELLAI_AGENT_KEEP/log-$LOOK" 2> /dev/null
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
Hm="$W/home"; C="$Hm/.config"; A="$Hm/.local/share/applications"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar" "$C/macdock" "$A"
[ -d "$HOME/.local/share/fonts" ] && ln -s "$HOME/.local/share/fonts" "$Hm/.local/share/fonts"
cp -a "$REPO/MacShell" "$C/quickshell/MacShell"; [ -d "$REPO/shared" ] && cp -a "$REPO/shared" "$C/quickshell/shared"
AI="$C/quickshell/MacShell/assets"
mv "$AI/shell-ai.py" "$AI/shell-ai-real.py"
cat > "$AI/shell-ai.py" << EOF2
import json, os, sys, threading, time
if sys.argv[1:] != ["client"]:
    os.execv(sys.executable, [sys.executable, "-S", "-B", "-I", "$AI/shell-ai-real.py", *sys.argv[1:]])
out = lambda **m: print(json.dumps(m, ensure_ascii=False), flush=True)
LONG = """MacShell bringt Menüleiste, Dock, Spotlight und Kontrollzentrum in einem Prozess zusammen. Ich kann davon einiges direkt für dich erledigen:

- Apps öffnen, auch über ihre Aufgabe wie „Bildbetrachter“
- Fenster anordnen, wechseln und schließen
- Lautstärke, Helligkeit, WLAN und Bluetooth stellen
- Timer starten und deine Notizen durchsuchen

Wenn du etwas skripten willst, geht das über die Kommandozeile:

\`\`\`sh
qs -c MacShell ipc call spotlight ask
qs -c MacShell ipc call settings pane spotlight
\`\`\`

Beides lässt sich in Hyprland auf eine Taste legen. **Tipp:** Mit @screen beschreibe ich dir das aktive Fenster, mit @sel erkläre ich den markierten Text."""
cancelled = set()
def answer(m):
    i, q = m["id"], m["q"]
    if "lange" in q: return
    time.sleep(0.5)
    if "Fehler" in q: return out(type="done", id=i, ok=False, answer="Das lokale Modell ist nicht geladen. Wähle eines unter Systemeinstellungen → Spotlight.")
    if "dunkel" in q:
        return out(type="done", id=i, ok=True, answer="Ist dunkel und leiser. Blender ist gerade nicht offen.", actions=[
            {"tool": "set_volume", "args": {"percent": 30}}, {"tool": "set_dnd", "args": {"on": True}}, {"tool": "focus_window", "args": {"query": "Blender"}}])
    text = LONG if "kann" in q else "Beide Zeilen sind angekommen."
    for k in range(0, len(text), 9):
        out(type="delta", id=i, delta=text[k:k + 9]); time.sleep(0.03)
    out(type="done", id=i, ok=True, answer=text)
out(type="ready")
for line in sys.stdin:
    open("$W/log/client.jsonl", "a").write(line)
    m = json.loads(line)
    if m.get("op") == "ask": threading.Thread(target=answer, args=(m,), daemon=True).start()
EOF2
cat > "$W/size.py" << 'EOF2'
# what covers the wallpaper around the middle of the screen: none | compact | agent
import sys
from PIL import Image, ImageChops
a, b = (Image.open(p).convert("L") for p in sys.argv[1:3])
d = ImageChops.difference(a, b).crop((0, 120, 2560, 1300)).point(lambda v: 255 if v > 24 else 0)
# rows / columns that changed over a fair stretch, so single pixels do not count
rows = [y for y in range(0, d.height, 4) if sum(d.crop((640, y, 1920, y + 1)).tobytes()) > 255 * 60]
h = rows[-1] - rows[0] if rows else 0
print("none" if h < 20 else "compact" if h < 340 else "agent", end="")
EOF2
app() { printf '[Desktop Entry]\nType=Application\nName=%s\nGenericName=%s\nExec=sh -c "echo %s >> %s/opened"\nIcon=%s\nMimeType=%s\nCategories=%s\n' "$2" "$3" "$1" "$W" "$4" "$5" "$6" > "$A/$1.desktop"; }
app macshell-preview Preview "Image Viewer" image-viewer "image/png;image/jpeg;application/pdf;" "Graphics;Viewer;"
app macshell-text "Text Edit" "Text Editor" accessories-text-editor "text/plain;" "Utility;TextEditor;"
app loupe "Loupe" "Bildbetrachter" image-viewer "image/png;image/jpeg;" "Graphics;Viewer;"
printf '[Default Applications]\nimage/png=macshell-preview.desktop\nimage/jpeg=macshell-preview.desktop\ntext/plain=macshell-text.desktop\n' > "$C/mimeapps.list"
echo '{"widgets": []}' > "$C/macwidgets/settings.json"
echo '{"aiEnabled": true, "aiModel": ""}' > "$C/macbar/spotlight-content.json"
WALL="${SHELLAI_AGENT_WALL:-$HOME/Pictures/Wallpapers/wallhaven-7jj6je.jpg}"      # a photo, so the glass has detail to refract
if [ -f "$WALL" ]; then magick "$WALL" -resize '2560x1440^' -gravity center -extent 2560x1440 -quality 90 "$W/wall.jpg"
else magick -size 2560x1440 plasma:navy-orange -quality 90 "$W/wall.jpg"; fi
[ "$LOOK" = light ] && D=false || D=true
printf '{"accent": "#0a84ff", "wallpaperPath": "%s", "barStyle": "liquid", "darkMode": %s, "appearanceMode": "%s", "language": "de"}\n' "$W/wall.jpg" "$D" "$LOOK" > "$C/macbar/settings.json"
printf '{"wallpaperPath": "%s"}\n' "$W/wall.jpg" > "$C/macdock/settings.json"
cat > "$W/hypr.lua" << 'EOF2'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true } })
EOF2
cat > "$W/bus.conf" << EOF2
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF2
set +e
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/shellai-agent.sh" --inner "$W" "$LOOK" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""      # SIGKILL teardown of the whole nested stack
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
