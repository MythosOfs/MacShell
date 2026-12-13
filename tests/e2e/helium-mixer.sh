#!/bin/bash
# Helium Tab Mixer in the sound popover on a private stack: mutter --headless --no-x11 -> nested Hyprland (one 2560x1440
# output), own runtime dir, dbus, env -i and its own PipeWire daemon (no session manager, so no device is ever opened)
# with fake streams "Helium" and "Spotify". The real contrib/helium-tab-mixer/helium-audio-bridge.py is fed mock tabs the
# way the extension would; clicks come from vptr.c (zwlr_virtual_pointer_v1 into this compositor, never uinput).
# States: offline (no bridge), 0 tabs, 1 tab, 5 tabs (scrolls), long title, muted, no favicon, hover, mute click, collapse.
# Screenshots of the popover go to $HELIUM_MIXER_KEEP (default: kept only on failure in the printed dir).
# Usage: gpu-job --shared tests/e2e/helium-mixer.sh [MacShell dir]   (exit 0 = pass, 77 = skipped)
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; F="$L/result.txt"; S="$W/shots"; mkdir -p "$S"
fails=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1" >> "$F"; else echo "FAIL $1 (got $2, want $3)" >> "$F"; fails=$((fails + 1)); fi; }
# audio: a PipeWire of our own with a sink and two app streams that linger after pw-cli exits
pipewire > "$L/pipewire.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/pipewire-0" ] && break; sleep 0.1; done
node() { pw-cli create-node adapter "{ factory.name=support.null-audio-sink object.linger=true audio.position=[FL FR] $1 }" > /dev/null; }
node 'node.name=e2e-speakers node.description="Studio Speakers" media.class=Audio/Sink'
node 'node.name=helium media.class=Stream/Output/Audio application.name=Helium application.process.binary=helium'
node 'node.name=spotify media.class=Stream/Output/Audio application.name=Spotify application.process.binary=spotify'
mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
hyprctl output create headless DP-1 > /dev/null; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
wtype -s 3600000 -k F24 &
qs -c MacShell > "$L/qs.log" 2>&1 &
for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
sleep 5
mkfifo "$W/vp"; "$W/vptr" 2560 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
click() { echo "move $1 $2" >&7; sleep 0.1; echo click >&7; sleep 0.6; }
point() { echo "move $1 $2" >&7; sleep 0.5; }
POP="2116,34 340x600"       # the sound popover under the volume icon (bar excluded: its clock ticks)
shot() { sleep "${2:-0.2}"; grim -g "$POP" "$S/$1.png"; }
# the bridge as Helium would start it; tabs.py writes one native-messaging frame per line read from the fifo
bridge_up() {
  mkfifo "$W/tabs"
  python3 -I "$W/tabs.py" "$W/tabs" "$W/bridge.py" > "$L/bridge-out.log" 2> "$L/bridge.log" &
  exec 8> "$W/tabs"
  for _ in $(seq 50); do [ -S "$R/macshell-helium-audio.sock" ] && break; sleep 0.1; done
}
tabs() { echo "$1" >&8; sleep 0.4; }
differs() { python3 -I -c '
import sys, PIL.Image as I
a, b = (I.open(f).convert("L") for f in sys.argv[1:3])
print(int(sum(1 for x, y in zip(a.getdata(), b.getdata()) if abs(x - y) > 24) > 20))' "$S/$1.png" "$S/$2.png"; }
XV=${HELIUM_MIXER_VOL:-2291}

# offline: Helium plays, no bridge -> a plain app row
point 1200 700; click "$XV" 12; shot offline 1.2
# the bridge comes up with no tab listed (the browser's tabs are silent) -> still a plain row
bridge_up; tabs '[]'; sleep 3.6; shot zero
expect "offline and 0 tabs look the same (no chevron, no clutter)" "$(differs offline zero)" 0
tabs "$(cat "$W/one.json")"; shot one-collapsed 0.6
expect "1 tab: the Helium row gets its chevron" "$(differs zero one-collapsed)" 1
python3 -I "$W/find.py" "$S/one-collapsed.png" "$S/zero.png" > "$W/pill.txt"; read -r PX PY < "$W/pill.txt"
echo "chevron at $PX,$PY (popover crop coords)" >> "$F"
AX=$((2116 + PX)); AY=$((34 + PY))
click "$AX" "$AY"; point 1200 700; shot one-expanded 0.8
expect "clicking the chevron unfolds the tab list" "$(differs one-collapsed one-expanded)" 1
tabs "$(cat "$W/five.json")"; shot five-expanded 1.0
click "$AX" "$AY"; point 1200 700; shot five-collapsed 0.8
expect "clicking again folds it away" "$(differs five-collapsed five-expanded)" 1
click "$AX" "$AY"; point 1200 700; shot five-expanded2 0.8
# hover a tab row, then its mute button; click it: the bridge must forward set_muted for that tab
point $((AX - 150)) $((AY + 57)); shot hover-row 0.4
point $((AX - 233)) $((AY + 79)); shot hover-mute 0.4
click $((AX - 233)) $((AY + 79)); sleep 0.5
expect "mute button sends set_muted for the first tab" "$(grep -ao '"set_muted","tabId":101' "$L/bridge-out.log" | wc -l)" 1
# a slider drag sends a throttled set_volume
echo "move $((AX - 160)) $((AY + 79))" >&7; sleep 0.1; echo press >&7; sleep 0.1
for dx in 10 20 30 40 50 60; do echo "move $((AX - 160 + dx)) $((AY + 79))" >&7; sleep 0.02; done
echo release >&7; sleep 0.5
n=$(grep -ao '"set_volume","tabId":101' "$L/bridge-out.log" | wc -l)
expect "slider drag sends set_volume, throttled ($n frames for 7 moves)" "$([ "$n" -ge 1 ] && [ "$n" -le 4 ] && echo 1 || echo 0)" 1
# the browser goes away: the bridge exits, the list folds back into a plain row
exec 8>&-; sleep 1.5; point 1200 700; shot gone 0.6
expect "bridge gone: back to the plain row" "$(differs gone zero)" 0
expect "socket removed when the browser exits" "$([ -e "$R/macshell-helium-audio.sock" ] && echo 1 || echo 0)" 0
expect "no QML errors about the mixer" "$(grep -cE 'MacBar.qml:[0-9]+.*(TypeError|ReferenceError|Cannot)' "$L/qs.log" || true)" 0
# orderly teardown (a nested Hyprland killed with its clients still attached may segfault, which gpu-job quarantines)
exec 7>&-; pkill -TERM -x qs; pkill -TERM -x wtype; sleep 1
hyprctl dispatch 'hl.dsp.exit()' > /dev/null 2>&1 || hyprctl dispatch exit > /dev/null 2>&1
for _ in $(seq 50); do pgrep -x Hyprland > /dev/null || break; sleep 0.1; done
pkill -TERM -x mutter; pkill -TERM -x pipewire; sleep 0.5
exit $((fails > 0))
fi

SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
BRIDGE="$H/../../contrib/helium-tab-mixer/helium-audio-bridge.py"
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim pipewire pw-cli dbus-run-session setsid gcc wayland-scanner pkg-config; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/hme.XXXXXX"); R=$(mktemp -d /tmp/hme.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -TERM -- "-$PG" 2> /dev/null && sleep 1 && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$HELIUM_MIXER_KEEP" ] && mkdir -p "$HELIUM_MIXER_KEEP" && cp -a "$W/shots/." "$W/log" "$HELIUM_MIXER_KEEP/" 2> /dev/null
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in nmcli bluetoothctl; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
chmod +x "$W/stubs/"*
sed -n '/^cat > "\$W\/vp.xml"/,/^EOF$/p' "$H/bar-focus.sh" | sed '1d;$d' > "$W/vp.xml"
wayland-scanner client-header "$W/vp.xml" "$W/vp.h" && wayland-scanner private-code "$W/vp.xml" "$W/vp.c"
# shellcheck disable=SC2046 # pkg-config prints separate flags
gcc -O2 -I"$W" -o "$W/vptr" "$H/vptr.c" "$W/vp.c" $(pkg-config --cflags --libs wayland-client)
cp "$BRIDGE" "$W/bridge.py"
# feeds the bridge: every line on the fifo is a tab list, sent as one native-messaging frame; EOF = the browser quit
cat > "$W/tabs.py" << 'EOF'
import json, struct, subprocess, sys
b = subprocess.Popen([sys.executable, "-I", sys.argv[2]], stdin=subprocess.PIPE)
for line in open(sys.argv[1]):
    data = json.dumps({"type": "tabs", "tabs": json.loads(line)}).encode()
    b.stdin.write(struct.pack("<I", len(data)) + data); b.stdin.flush()
b.stdin.close(); b.wait()
EOF
# the chevron: centre of the changed pixels in the Helium row's name line between two popover captures
cat > "$W/find.py" << 'EOF'
import sys, PIL.Image as I
a, b = (I.open(f).convert("L") for f in sys.argv[1:3])
w, h = a.size; pa, pb = a.load(), b.load()
pts = [(x, y) for y in range(h) for x in range(w) if abs(pa[x, y] - pb[x, y]) > 40]
xs = sorted(p[0] for p in pts); ys = sorted(p[1] for p in pts)
print(xs[len(xs) // 2] if xs else 0, ys[len(ys) // 2] if ys else 0)
EOF
# mock tabs: favicons are small PNG data URLs like the extension sends (letters on coloured squares, nothing fetched)
python3 -I - "$W" << 'EOF'
import base64, io, json, sys
from PIL import Image, ImageDraw
def icon(rgb, letter):
    im = Image.new("RGBA", (32, 32), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    d.rounded_rectangle((1, 1, 30, 30), 8, fill=rgb)
    d.text((16, 16), letter, fill="white", anchor="mm", font_size=20)
    buf = io.BytesIO(); im.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
tab = lambda i, title, domain, vol, muted, ic: dict(id=i, title=title, domain=domain, volume=vol, muted=muted, favIconUrl=ic)
first = tab(101, "Lo-fi Radio – Beats zum Lernen", "radio.example", 100, False, icon((214, 64, 69), "R"))
five = [first,
        tab(102, "Konferenz-Mitschnitt: Warum Web-Audio in jedem Tab eine eigene Lautstärke verdient (Teil 2 von 3)", "talks.example", 65, False, icon((52, 120, 246), "T")),
        tab(103, "Podcast Folge 42 – Hintergrundrauschen", "podcast.example", 40, True, icon((48, 164, 96), "P")),
        tab(104, "Lokale Testseite", "localhost", 100, False, ""),
        tab(105, "Nachrichten im Livestream", "news.example", 80, False, icon((240, 140, 40), "N"))]
open(sys.argv[1] + "/one.json", "w").write(json.dumps([first]))
open(sys.argv[1] + "/five.json", "w").write(json.dumps(five))
EOF
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets"
cp -a "$SRC" "$C/quickshell/MacShell"
[ -d "$SRC/../shared" ] && cp -a "$SRC/../shared" "$C/quickshell/shared"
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
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" HELIUM_MIXER_VOL="${HELIUM_MIXER_VOL:-}" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/helium-mixer.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -TERM -- "-$PG" 2> /dev/null; PG=""
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
