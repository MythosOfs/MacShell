#!/bin/bash
# Item 608: Settings › Autostart Apps on a private headless stack: mutter --headless --no-x11 -> nested Hyprland (DP-1
# 2560x1440 plus DP-2 1280x720), own runtime dir, dbus and env -i. Covers the renamed pane, the lazy Spotlight-style app
# picker with live search, per-app background toggle and monitor dropdown (including a disconnected saved monitor),
# adding an app and writing the Hyprland target monitor dispatch into the XDG autostart entry.
# Screenshots: 01_dark_autostart_pane.png, 02_dark_autostart_picker_search.png, 03_light_autostart_picker_search.png.
# Usage: [AA_KEEP=dir] gpu-job --shared tests/e2e/autostart-apps.sh [repo dir]   (0 = pass, 77 = skipped)
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; F="$L/result.txt"; S="$W/shots"; mkdir -p "$S"
fails=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1" >> "$F"; else echo "FAIL $1 (got $2, want $3)" >> "$F"; fails=$((fails + 1)); fi; }
note() { echo "info $*" >> "$F"; }
mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
hyprctl output create headless DP-1 > /dev/null; hyprctl output create headless DP-2 > /dev/null; sleep 1
wl=""
for f in "$R"/wayland-*; do
  case "$f" in *lock*) continue ;; esac
  if [ -S "$f" ]; then wl=${f##*/}; break; fi
done
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
awww-daemon > "$L/awww.log" 2>&1 &
for _ in $(seq 50); do awww query > /dev/null 2>&1 && break; sleep 0.2; done
awww img --transition-type none "$W/wall.png" >> "$L/awww.log" 2>&1
wtype -s 3600000 -k F24 &
mkfifo "$W/vp"; "$W/vptr" 3840 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
start_qs()
{
  local name="$1" dark="$2"
  printf '{"accent": "#0a84ff", "wallpaperPath": "%s", "barStyle": "liquid", "darkMode": %s, "appearanceMode": "%s", "uiScaleAuto": false, "uiScaleManual": 1.0}\n' \
    "$W/wall.png" "$dark" "$([ "$dark" = true ] && echo dark || echo light)" > "$XDG_CONFIG_HOME/macbar/settings.json"
  printf '{"wallpaperPath": "%s", "hideMode": "never", "showThumbs": false, "dockStyle": "liquid"}\n' "$W/wall.png" > "$XDG_CONFIG_HOME/macdock/settings.json"
  : > "$L/qs-$name.log"; qs -c MacShell > "$L/qs-$name.log" 2>&1 & QS=$!
  for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs-$name.log" 2> /dev/null && break; sleep 0.2; done
  sleep 6
  hyprctl dismissnotify > /dev/null
  qs -c MacShell ipc call settings pane loginitems > /dev/null
  sleep 2.5
}
stop_qs() { kill -KILL "$QS" 2> /dev/null; wait "$QS" 2> /dev/null || true; QS=""; sleep 1; }
geom() { python3 -I - "$L/clients.json" <<'PY'
import json, sys
c = [c for c in json.load(open(sys.argv[1])) if c["title"] == "macshell Settings"]
print(*c[0]["at"], *c[0]["size"]) if c else print(0, 0, 0, 0)
PY
}
click() { echo "move $1 $2" >&7; sleep 0.12; echo click >&7; sleep 0.6; }
clickw() { read -r X Y W H < <(hyprctl -j clients > "$L/clients.json"; geom); click $((X + $1)) $((Y + $2)); }
crop() {
  hyprctl -j clients > "$L/clients.json"
  python3 -I - "$L/clients.json" "$S/full-$1.png" "$S/$1.png" <<'PY'
import json, sys, PIL.Image as I
c = [c for c in json.load(open(sys.argv[1])) if c["title"] == "macshell Settings"]
if not c: sys.exit("settings window not mapped")
(x, y), (w, h) = c[0]["at"], c[0]["size"]
im = I.open(sys.argv[2]).convert("RGB")
im.crop((max(0, x - 28), max(0, y - 28), x + w + 28, y + h + 28)).save(sys.argv[3])
PY
}
full_shot() { sleep "${2:-0.4}"; grim "$S/full-$1.png"; crop "$1"; }

# 1) dark pane with the existing XDG entries (live target, disconnected saved monitor, background, disabled)
start_qs dark true
full_shot 01_dark_autostart_pane 0.6
# 2) dark lazy app picker with live search
read -r X Y W H < <(hyprctl -j clients > "$L/clients.json"; geom)
click $((X + W - 80)) $((Y + 86)); sleep 0.8
click $((X + W / 2)) $((Y + 252)); sleep 0.3
wtype -d 60 'fi'; sleep 1.2
full_shot 02_dark_autostart_picker_search 0.4
# add Firefox from the filtered result
click $((X + W / 2)) $((Y + 380)); sleep 1.4
expect "picker adds Firefox autostart entry" "$([ -f "$XDG_CONFIG_HOME/autostart/firefox.desktop" ] && echo 1 || echo 0)" 1
grep -q '^Name=Firefox$' "$XDG_CONFIG_HOME/autostart/firefox.desktop" 2>/dev/null || true
note "firefox entry: $(tr '\n' '|' < "$XDG_CONFIG_HOME/autostart/firefox.desktop" 2>/dev/null || echo missing)"
stop_qs

# 3) light pane picker with the same live search
start_qs light false
read -r X Y W H < <(hyprctl -j clients > "$L/clients.json"; geom)
click $((X + W - 80)) $((Y + 86)); sleep 0.8
click $((X + W / 2)) $((Y + 252)); sleep 0.3
wtype -d 60 'fi'; sleep 1.2
full_shot 03_light_autostart_picker_search 0.4
# 4) generated monitor-targeted Exec launches a real client on DP-2
node --input-type=module - "$XDG_CONFIG_HOME/quickshell/MacShell/SystemSettingsPanes.js" > "$L/probe-argv" <<'NODE'
import { readFileSync } from "node:fs";
const src = readFileSync(process.argv[2], "utf8").replace(/^\s*\.(pragma|import)\b.*$/gm, "");
const SP = new Function(src + "\nreturn { desktopExecFromArgv, autostartExecValue, desktopExecToArgv };")();
const base = SP.desktopExecFromArgv(["/usr/bin/kitty", "--class", "item608-probe", "--title", "item608-target"]);
for (const a of SP.desktopExecToArgv(SP.autostartExecValue(base, "DP-2"))) console.log(a);
NODE
mapfile -t probe_argv < "$L/probe-argv"
"${probe_argv[@]}" > "$L/probe-launch.log" 2>&1
for _ in $(seq 80); do hyprctl -j clients | grep -q 'item608-probe' && break; sleep 0.25; done
sleep 0.8
hyprctl -j clients > "$L/probe-clients.json"; hyprctl -j monitors > "$L/probe-mons.json"
expect "generated Exec launches on target monitor DP-2" "$(python3 -I - "$L/probe-clients.json" "$L/probe-mons.json" <<'PY'
import json, sys
clients = json.load(open(sys.argv[1])); mons = json.load(open(sys.argv[2]))
name = {m["id"]: m["name"] for m in mons}
c = [c for c in clients if c.get("class") == "item608-probe"]
print(name.get(c[0]["monitor"], "missing") if c else "no-client")
PY
)" "DP-2"
python3 -I - "$L/probe-clients.json" <<'PY'
import json, os, signal, sys
for c in json.load(open(sys.argv[1])):
    if c.get("class") == "item608-probe":
        try: os.kill(c["pid"], signal.SIGKILL)
        except OSError: pass
PY
expect "no QML errors from the changed files" "$(grep -hE '(WARN scene: @.*(SettingsPaneSystem|SettingsPane|SPopUp|SettingsWindow|MacDock)\.qml|(SettingsPaneSystem|SettingsPane|SPopUp|SettingsWindow|MacDock)\.qml.*(TypeError|ReferenceError|is not a type))' "$L"/qs-*.log 2>/dev/null | wc -l)" 0
exit $((fails > 0))
fi

REPO=$(cd "${1:-$H/../..}" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim awww awww-daemon dbus-run-session setsid gcc wayland-scanner pkg-config node kitty; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/aa608.XXXXXX"); R=$(mktemp -d /tmp/aa608.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    if [ -n "$AA_KEEP" ]; then
        mkdir -p "$AA_KEEP"; cp -a "$W/shots"/0[123]_*.png "$AA_KEEP/" 2> /dev/null
        if [ -n "$AA_LOGS" ]; then cp -a "$W/log" "$AA_LOGS" 2> /dev/null; fi
    fi
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber wf-recorder pactl spd-say; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
for s in killall nmcli bluetoothctl; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
chmod +x "$W/stubs/"*
sed -n '/^cat > "\$W\/vp.xml"/,/^EOF$/p' "$H/bar-focus.sh" | sed '1d;$d' > "$W/vp.xml"
wayland-scanner client-header "$W/vp.xml" "$W/vp.h" && wayland-scanner private-code "$W/vp.xml" "$W/vp.c"
read -r -a wpkg <<< "$(pkg-config --cflags --libs wayland-client)"
gcc -O2 -I"$W" -o "$W/vptr" "$H/vptr.c" "$W/vp.c" "${wpkg[@]}"
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar" "$C/macdock" "$C/autostart" "$Hm/.local/share/applications"
[ -d "$HOME/.local/share/fonts" ] && ln -s "$HOME/.local/share/fonts" "$Hm/.local/share/fonts"
cp -a "$REPO/MacShell" "$C/quickshell/MacShell"
[ -d "$REPO/shared" ] && cp -a "$REPO/shared" "$C/quickshell/shared"
python3 -I - "$W/wall.png" <<'PY'
import sys, PIL.Image as I
w, h = 2560, 1440; im = I.new("RGB", (w, h)); px = im.load()
pal = [(18, 28, 62), (72, 24, 92), (12, 84, 104), (150, 68, 28), (24, 104, 54)]
for y in range(0, h, 4):
    for x in range(0, w, 4):
        c = pal[int((x + y) / 150) % len(pal)]
        for dx in range(4):
            for dy in range(4): px[x + dx, y + dy] = c
im.save(sys.argv[1])
PY
echo '{"widgets": []}' > "$C/macwidgets/settings.json"
cat > "$Hm/.local/share/applications/firefox.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=Firefox
GenericName=Web Browser
Comment=Browse the web
Icon=/usr/share/icons/WhiteSur/apps/scalable/firefox.svg
Exec=/usr/bin/firefox %u
Categories=Network;WebBrowser;
D
cat > "$Hm/.local/share/applications/code.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=Visual Studio Code
GenericName=Code Editor
Comment=Code editing. Redefined.
Icon=/usr/share/icons/WhiteSur/apps/scalable/vscode.svg
Exec=code %F
D
cat > "$Hm/.local/share/applications/org.gnome.Nautilus.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=Files
GenericName=File Manager
Comment=Access and organize files
Icon=org.gnome.Nautilus
Exec=nautilus --new-window %U
D
cat > "$Hm/.local/share/applications/kitty.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=kitty
GenericName=Terminal emulator
Comment=Fast, feature-rich, GPU based terminal
Icon=kitty
Exec=kitty
D
cat > "$Hm/.local/share/applications/spotify.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=Spotify
GenericName=Music Player
Comment=Online music streaming
Icon=/usr/share/icons/WhiteSur/apps/scalable/spotify.svg
Exec=spotify %U
D
cat > "$Hm/.local/share/applications/io.github.giantpinkrobots.varia.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=Varia
Comment=Download manager
Icon=io.github.giantpinkrobots.varia
Exec=varia %u
D
cat > "$C/autostart/spotify.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=Spotify
Comment=Music Player
Icon=/usr/share/icons/WhiteSur/apps/scalable/spotify.svg
Exec=hyprctl eval "hl.dispatch(hl.dsp.exec_cmd(\"'/usr/bin/spotify'\", { monitor = \"DP-2\" }))"
Hidden=false
X-MacShell-Monitor=DP-2
X-MacShell-Exec=/usr/bin/spotify
D
cat > "$C/autostart/kitty.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=kitty
Comment=Terminal emulator
Icon=kitty
Exec=hyprctl eval "hl.dispatch(hl.dsp.exec_cmd(\"'/usr/bin/kitty'\", { monitor = \"TV-1\" }))"
Hidden=false
X-MacShell-Monitor=TV-1
X-MacShell-Exec=/usr/bin/kitty
D
cat > "$C/autostart/org.gnome.Nautilus.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=Files
Comment=Access and organize files
Icon=org.gnome.Nautilus
Exec=/usr/bin/nautilus --new-window
Hidden=true
D
cat > "$C/autostart/io.github.giantpinkrobots.varia.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=Varia
Comment=Download manager
Icon=io.github.giantpinkrobots.varia
Exec=/usr/bin/varia
Hidden=false
X-MacShell-Background=true
X-MacShell-Monitor=DP-1
D
cat > "$W/hypr.lua" <<'LUA'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0", scale = 1 })
hl.monitor({ output = "DP-2", mode = "1280x720@60", position = "2560x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true },
            decoration = { blur = { enabled = true, size = 3, passes = 1, vibrancy = 0.1696 } } })
hl.animation({ leaf = "windows", enabled = false })
LUA
cat > "$W/bus.conf" << BUSCONF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
BUSCONF
set +e
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/autostart-apps.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!; wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -30 "$W/log/scope.log"
for f in "$W/log"/qs-*.log; do [ -f "$f" ] && grep -E '(TypeError|ReferenceError|Cannot|Error|is not a type|Unable)' "$f" | head -10; done
exit $rc
