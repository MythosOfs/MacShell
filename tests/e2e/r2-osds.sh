#!/bin/bash
# R2 batch 3 (Item 382) on a private stack: mutter --headless --no-x11 -> nested Hyprland, own runtime dir, dbus, PipeWire and env -i.
#   Caps Lock OSD: the real Caps Lock key (mutter RemoteDesktop keycodes into the nested Hyprland's wl_keyboard), through the
#     shipped non-consuming Caps_Lock bind from macshell.lua -> `hardware capsLock` -> OSD; on, then off.
#   Input-source OSD: `hyprctl switchxkblayout all next` with kb_layout "us,de" -> Hyprland's activelayout event -> OSD.
#   Mic-mute OSD: `hardware micMute` against a private PipeWire virtual source; wpctl confirms the mute.
#   Keyboard-backlight OSD: `hardware kbdBrightnessUp` against a stateful brightnessctl stub with one kbd_backlight LED.
#   Stage Manager tile in Control Center: a click switches WindowMgmt's Stage Manager on and off (windowmgmt.json).
# Screenshots go to $R2OSD_KEEP. Usage: gpu-job --shared tests/e2e/r2-osds.sh [MacShell dir]   (exit 0 = pass, 77 = skipped)
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; F="$L/result.txt"; S="$W/shots"; mkdir -p "$S"
fails=0
expect() { if [ "$2" = "$3" ]; then echo "ok   $1" >> "$F"; else echo "FAIL $1 (got $2, want $3)" >> "$F"; fails=$((fails + 1)); fi; }
pipewire > "$L/pipewire.log" 2>&1 &
for _ in $(seq 50); do [ -S "$R/pipewire-0" ] && break; sleep 0.1; done
wireplumber > "$L/wireplumber.log" 2>&1 &
sleep 1
for n in "e2e-mic Audio/Source" "e2e-speaker Audio/Sink"; do
  set -- $n
  pw-cli create-node adapter "{ factory.name=support.null-audio-sink node.name=$1 node.description=$1 media.class=$2 object.linger=true audio.position=[ FL FR ] }" >> "$L/pw-cli.log" 2>&1
done
for _ in $(seq 50); do wpctl get-volume @DEFAULT_AUDIO_SOURCE@ > /dev/null 2>&1 && break; sleep 0.2; done
mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 2560x1440 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
awww-daemon > "$L/awww.log" 2>&1 &
for _ in $(seq 50); do awww query > /dev/null 2>&1 && break; sleep 0.2; done
awww img --transition-type none "$W/wall.png" >> "$L/awww.log" 2>&1
# real key presses: mutter's RemoteDesktop session -> the focused nested Hyprland window -> its wl_keyboard (xkb us,de)
mkfifo "$W/kf"; python3 -I "$W/rdkey.py" < "$W/kf" > "$L/rdkey.log" 2>&1 & exec 8> "$W/kf"
key() { echo "$1" >&8; sleep 0.3; }
qs -c MacShell > "$L/qs.log" 2>&1 &
for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
sleep 6
mkfifo "$W/vp"; "$W/vptr" 2560 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
click() { echo "move $1 $2" >&7; sleep 0.1; echo click >&7; sleep 0.6; }
point() { echo "move $1 $2" >&7; sleep 0.3; }
OSD="2100,20 460x120"
shot() { sleep "${3:-0.45}"; grim -g "$2" "$S/$1.png"; }
full() { sleep "${2:-0.4}"; grim "$S/$1.png"; }
# 1 = the OSD corner differs from the idle capture (the capsule is up)
differs() { python3 -I -c '
import sys, PIL.Image as I, PIL.ImageChops as C
a, b = (I.open(p).convert("L") for p in sys.argv[1:3])
d = C.difference(a, b).point(lambda v: 255 if v > 30 else 0)
print(int(sum(1 for v in d.getdata() if v) > 800))' "$S/$1.png" "$S/$2.png"; }
caps() { hyprctl -j devices | python3 -I -c 'import json,sys; k=[k for k in json.load(sys.stdin)["keyboards"] if k["main"]]; print(int(bool(k and k[0]["capsLock"])))'; }
key 42; key 42          # warm-up: the first key of a fresh RemoteDesktop session only focuses the nested window
hyprctl dismissnotify > /dev/null
point 1280 900
shot osd-idle "$OSD" 0.6

# 1) Caps Lock: the real key, on then off
key 58; shot osd-caps-on "$OSD"
expect "Caps Lock key turns Caps Lock on" "$(caps)" 1
expect "Caps Lock on shows the OSD" "$(differs osd-idle osd-caps-on)" 1
sleep 1.8
key 58; shot osd-caps-off "$OSD"
expect "Caps Lock key turns Caps Lock off again" "$(caps)" 0
expect "Caps Lock off shows the OSD" "$(differs osd-idle osd-caps-off)" 1
sleep 1.8
shot osd-idle-2 "$OSD" 0.1
expect "the OSD fades out again" "$(differs osd-idle osd-idle-2)" 0

# 2) input source: Hyprland switches the layout, the activelayout event brings the OSD
hyprctl switchxkblayout all next > /dev/null; shot osd-input-de "$OSD" 0.6
expect "layout switch shows the OSD" "$(differs osd-idle osd-input-de)" 1
expect "the active layout is German" "$(hyprctl -j devices | python3 -I -c 'import json,sys; print([k for k in json.load(sys.stdin)["keyboards"] if k["main"]][0]["active_keymap"])')" German
sleep 1.8
hyprctl switchxkblayout all next > /dev/null; shot osd-input-us "$OSD" 0.6
expect "switching back shows the OSD" "$(differs osd-idle osd-input-us)" 1
sleep 1.8

# 3) microphone mute key
muted() { wpctl get-volume @DEFAULT_AUDIO_SOURCE@ | grep -c MUTED; }
expect "the virtual microphone starts unmuted" "$(muted)" 0
qs -c MacShell ipc call hardware micMute > /dev/null; shot osd-mic-muted "$OSD"
expect "micMute mutes the default source" "$(muted)" 1
expect "mic mute shows the OSD" "$(differs osd-idle osd-mic-muted)" 1
sleep 1.8
qs -c MacShell ipc call hardware micMute > /dev/null; shot osd-mic-on "$OSD"
expect "micMute again unmutes it" "$(muted)" 0
expect "mic unmute shows the OSD" "$(differs osd-idle osd-mic-on)" 1
sleep 1.8

# 4) keyboard backlight keys (brightnessctl stub with one LED, 30 of 100)
qs -c MacShell ipc call hardware kbdBrightnessUp > /dev/null; sleep 0.8
qs -c MacShell ipc call hardware kbdBrightnessUp > /dev/null; shot osd-kbd "$OSD"
expect "two kbdBrightnessUp steps reach 50 %" "$(cat "$W/kbd-level")" 50
expect "keyboard backlight shows the OSD" "$(differs osd-idle osd-kbd)" 1
sleep 1.8

# 5) Stage Manager tile in Control Center (placed first, top-left of the grid)
stage() { python3 -I -c 'import json,sys
try: print(int(bool(json.load(open(sys.argv[1])).get("stageManager"))))
except Exception: print(0)' "$XDG_CONFIG_HOME/macbar/windowmgmt.json"; }
grim "$S/dbg-cc-base.png"
qs -c MacShell ipc call controlcenter open > /dev/null; sleep 1.2; grim "$S/dbg-cc-open.png"
read -r TX TY <<< "$(python3 -I -c '
import sys, PIL.Image as I, PIL.ImageChops as C
a, b = (I.open(f).convert("L") for f in sys.argv[1:3])
box = (1600, 40, a.width, a.height - 260)
d = C.difference(a.crop(box), b.crop(box)).point(lambda v: 255 if v > 24 else 0); x0, y0, x1, y1 = d.getbbox()
print(box[0] + x0 + 50, box[1] + y0 + 50)' "$S/dbg-cc-base.png" "$S/dbg-cc-open.png")"
echo "stage tile at $TX,$TY" >> "$L/steps.txt"
expect "Stage Manager starts off" "$(stage)" 0
click "$TX" "$TY"; sleep 0.8
expect "a click on the tile turns Stage Manager on" "$(stage)" 1
point 1280 900; full cc-stage-tile-on 0.4
click "$TX" "$TY"; sleep 0.8
expect "a second click turns it off" "$(stage)" 0
point 1280 900; full cc-stage-tile-off 0.4
qs -c MacShell ipc call controlcenter close > /dev/null; sleep 0.6
expect "no QML errors" "$(grep -cE '\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot)' "$L/qs.log" || true)" 0
exit $((fails > 0))      # teardown: the outer script SIGKILLs the whole process group
fi

SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs grim awww awww-daemon dbus-run-session setsid gcc wayland-scanner pkg-config pipewire wireplumber pw-cli wpctl; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL; from gi.repository import Gio' 2> /dev/null || { echo "missing: python3 PIL / gi"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/r2o.XXXXXX"); R=$(mktemp -d /tmp/r2o.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$R2OSD_KEEP" ] && mkdir -p "$R2OSD_KEEP" && cp -a "$W/shots/." "$R2OSD_KEEP/" && cp -a "$W/log" "$R2OSD_KEEP/log" 2> /dev/null
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in nmcli bluetoothctl; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
# one keyboard-backlight LED (level in $W/kbd-level, max 100); the display backlight and everything else stay absent
echo 30 > "$W/kbd-level"
cat > "$W/stubs/brightnessctl" << EOF
#!/bin/sh
f="$W/kbd-level"
case "\$*" in
  "-l -c leds") echo "Device 'e2e::kbd_backlight' of class 'leds':"; echo "	Current brightness: \$(cat "\$f") (\$(cat "\$f")%)"; echo "	Max brightness: 100" ;;
  "-d e2e::kbd_backlight g") cat "\$f" ;;
  "-d e2e::kbd_backlight m") echo 100 ;;
  "-d e2e::kbd_backlight set "*%) v=\${4%\\%}; echo "\$v" > "\$f" ;;
  *) exit 1 ;;
esac
EOF
chmod +x "$W/stubs/"*
sed -n '/^cat > "\$W\/vp.xml"/,/^EOF$/p' "$H/bar-focus.sh" | sed '1d;$d' > "$W/vp.xml"
wayland-scanner client-header "$W/vp.xml" "$W/vp.h" && wayland-scanner private-code "$W/vp.xml" "$W/vp.c"
gcc -O2 -I"$W" -o "$W/vptr" "$H/vptr.c" "$W/vp.c" $(pkg-config --cflags --libs wayland-client)
cat > "$W/rdkey.py" << 'EOF'
# mutter RemoteDesktop: one session kept open, one keycode per stdin line (press + release)
import sys
from gi.repository import Gio, GLib
bus = Gio.bus_get_sync(Gio.BusType.SESSION)
def call(path, iface, m, args=None):
    return bus.call_sync("org.gnome.Mutter.RemoteDesktop", path, iface, m, args, None, 0, -1, None)
sp = call("/org/gnome/Mutter/RemoteDesktop", "org.gnome.Mutter.RemoteDesktop", "CreateSession").unpack()[0]
call(sp, "org.gnome.Mutter.RemoteDesktop.Session", "Start")
for line in sys.stdin:
    if line.strip():
        for down in (True, False):
            call(sp, "org.gnome.Mutter.RemoteDesktop.Session", "NotifyKeyboardKeycode", GLib.Variant("(ub)", (int(line), down)))
        print("key", line.strip(), flush=True)
EOF
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macbar" "$C/macdock" "$Hm/.local/bin" "$C/wireplumber/wireplumber.conf.d"
# the private PipeWire never touches real hardware: only the two null nodes created below exist
cat > "$C/wireplumber/wireplumber.conf.d/e2e.conf" << 'EOF'
wireplumber.profiles = { main = { monitor.alsa = disabled, monitor.alsa-midi = disabled, monitor.bluez = disabled, monitor.bluez-midi = disabled,
  monitor.bluez.seat-monitoring = disabled, monitor.libcamera = disabled, monitor.v4l2 = disabled } }
EOF
cp -a "$SRC" "$C/quickshell/MacShell"
[ -d "$SRC/../shared" ] && cp -a "$SRC/../shared" "$C/quickshell/shared"
python3 -I -c '
import sys, PIL.Image as I
w, h = 2560, 1440; im = I.new("RGB", (w, h))
im.putdata([(int(40 + 60 * y / h), int(70 + 50 * x / w), int(120 + 60 * y / h)) for y in range(h) for x in range(w)])
im.save(sys.argv[1])' "$W/wall.png"
printf '{"wallpaperPath": "%s", "hideMode": "never", "showThumbs": false}\n' "$W/wall.png" > "$C/macdock/settings.json"
cat > "$C/macbar/settings.json" << 'EOF'
{"accent": "#0a84ff", "ccControls": ["stagemanager", "wifi", "bluetooth", "focus", "display", "sound"], "ccPos": ["stagemanager:0:0"],
 "ccMigRec": true, "ccMigGame": true}
EOF
# the shipped Caps Lock bind, unchanged, from the macshell.lua under test
{
cat << 'EOF'
hl.monitor({ output = "WAYLAND-1", mode = "2560x1440", position = "0x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, input = { kb_layout = "us,de" }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true } })
EOF
sed -n '/^local qs = /p; /^local function hw(/,/^end$/p; /^hl\.bind("Caps_Lock"/p' "$SRC/macshell.lua"
} > "$W/hypr.lua"
grep -q 'hl.bind("Caps_Lock"' "$W/hypr.lua" || { echo "macshell.lua has no Caps_Lock bind"; exit 1; }
cat > "$W/bus.conf" << EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF
set +e
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/r2-osds.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""      # SIGKILL teardown of the whole nested stack
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
