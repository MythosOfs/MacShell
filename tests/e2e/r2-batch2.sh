#!/bin/bash
# R2 batch 2 (Item 381) on a private stack: mutter --headless --no-x11 -> nested Hyprland (one 2560x1440 output), own runtime dir,
# dbus and env -i.
#   Capture toolbar: Options menu with Timer, Microphone (stub pactl sources) and Include System Audio.
#   Wallpaper per Space: "Show on all Spaces" off, workspace 2 has its own picture; switching fades awww to it and back;
#   the shell's RSS over 60 workspace switches; the Settings › Wallpaper Spaces row.
#   Lock Screen: "Show large clock" and the live clock preview in Settings (scope both, then never), MacLock preview at never.
# Clicks and scrolls come from vptr.c (zwlr_virtual_pointer_v1 into this compositor). Screenshots go to $R2B2_KEEP.
# Usage: [R2B2_PULSE=$XDG_RUNTIME_DIR/pulse/native] gpu-job --shared tests/e2e/r2-batch2.sh [repo dir]   (exit 0 = pass, 77 = skipped)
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
hyprctl output create headless DP-1 > /dev/null; sleep 1
wl=$(cd "$R" && ls wayland-* 2> /dev/null | grep -v lock | head -1)
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
awww-daemon > "$L/awww.log" 2>&1 &
for _ in $(seq 50); do awww query > /dev/null 2>&1 && break; sleep 0.2; done
awww img --transition-type none "$W/wall1.png" >> "$L/awww.log" 2>&1
wtype -s 3600000 -k F24 &
startqs() {
  qs -c MacShell > "$L/qs-$1.log" 2>&1 & QS=$!
  for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs-$1.log" 2> /dev/null && break; sleep 0.2; done
  sleep 6
}
startqs 1
mkfifo "$W/vp"; "$W/vptr" 2560 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
click() { echo "move $1 $2" >&7; sleep 0.1; echo click >&7; sleep 0.6; }
point() { echo "move $1 $2" >&7; sleep 0.3; }
scroll() { for _ in $(seq "$1"); do echo "scrollpx 120" >&7; sleep 0.05; done; sleep 0.6; }
full() { sleep "${2:-0.4}"; grim "$S/$1.png"; }
ws() { hyprctl eval "hl.dispatch(hl.dsp.focus({ workspace = \"$1\" }))" > /dev/null; }
shown() { awww query 2> /dev/null | grep -o 'wall[0-9]\.png' | head -1; }
rss() { awk '/^VmRSS/ { print int($2 / 1024) }' "/proc/$QS/status"; }
closeprefs() { hyprctl eval 'hl.dispatch(hl.dsp.window.close({ window = "title:^(macshell Settings)$" }))' > /dev/null 2>&1; sleep 0.8; }
point 2500 700

# 1) capture toolbar → Options menu
full dbg-cap-base 0.2
qs -c MacShell ipc call capture toolbar > /dev/null; sleep 1.0; full dbg-cap-open 0.2
read -r OX OY <<< "$(python3 -I -c '
import sys, PIL.Image as I, PIL.ImageChops as C
a, b = (I.open(f).convert("L") for f in sys.argv[1:3])
box = (600, 900, 1960, 1440)
d = C.difference(a.crop(box), b.crop(box)).point(lambda v: 255 if v > 30 else 0); x0, y0, x1, y1 = d.getbbox()
print(box[0] + x1 - 12 - 30 - 8 - 45, box[1] + (y0 + y1) // 2)' "$S/dbg-cap-base.png" "$S/dbg-cap-open.png")"
echo "options at $OX,$OY" >> "$L/steps.txt"
click "$OX" "$OY"; sleep 0.8
full capture-options-menu 0.3
expect "pactl sources were read for the menu" "$(grep -c 'json list sources' "$W/pactl.calls" 2> /dev/null || echo 0)" 1
qs -c MacShell ipc call capture toolbar > /dev/null; sleep 0.6

# 2) wallpaper per Space
expect "workspace 1 shows the all-Spaces picture" "$(shown)" wall1.png
ws 2; sleep 2.0
expect "workspace 2 fades to its own picture" "$(shown)" wall2.png
full wallpaper-space-2 0.2
ws 3; sleep 2.0
expect "workspace 3 (no own picture) shows the all-Spaces picture" "$(shown)" wall1.png
ws 2; sleep 0.05; ws 3; sleep 0.05; ws 2; sleep 2.0
expect "after a quick flick the picture of the Space it stops on" "$(shown)" wall2.png
for _ in $(seq 10); do ws 1; sleep 0.35; ws 2; sleep 0.35; done; sleep 2
r0=$(rss)
for _ in $(seq 30); do ws 1; sleep 0.35; ws 2; sleep 0.35; done; sleep 3
r1=$(rss)
note "qs RSS over 60 workspace switches: ${r0} MiB -> ${r1} MiB"
expect "no RSS growth beyond 40 MiB over 60 switches" "$([ $((r1 - r0)) -lt 40 ] && echo 1 || echo 0)" 1
ws 1; sleep 1.5
qs -c MacShell ipc call settings pane wallpaper > /dev/null; full settings-wallpaper-spaces 2.0
closeprefs

# 3) lock screen clock: scope both (large clock preview), then never
qs -c MacShell ipc call settings pane lockscreen > /dev/null; sleep 2.0
point 1280 800; scroll 25
full settings-lock-clock-both 0.6
closeprefs
kill -KILL "$QS"; sleep 0.5
python3 -I -c 'import json,sys; p=sys.argv[1]; o=json.load(open(p)); o["lockClockScope"]="never"; json.dump(o, open(p,"w"))' "$XDG_CONFIG_HOME/macbar/settings.json"
startqs 2
qs -c MacShell ipc call settings pane lockscreen > /dev/null; sleep 2.0
point 1280 800; scroll 25
full settings-lock-clock-never 0.6
closeprefs
MACLOCK_PREVIEW=1 MACLOCK_CLOCK='{"s":"never"}' qs -c MacLock > "$L/maclock-never.log" 2>&1 & LK=$!
sleep 4; full maclock-scope-never 0.2; kill -KILL "$LK" 2> /dev/null; sleep 0.5
MACLOCK_PREVIEW=1 MACLOCK_CLOCK='{"s":"both"}' qs -c MacLock > "$L/maclock-both.log" 2>&1 & LK=$!
sleep 4; full maclock-scope-both 0.2; kill -KILL "$LK" 2> /dev/null
# 4) opt-in (R2B2_PULSE=<pulse socket>): a real wf-recorder run with a microphone + system audio mix on the real PipeWire.
#    The "microphone" is the monitor of a test null sink, so nothing real is recorded; every module is removed again.
if [ -n "$R2B2_PULSE" ]; then
  export PULSE_SERVER="unix:$R2B2_PULSE"
  tm=$(/usr/bin/pactl load-module module-null-sink sink_name=macshell_e2e_mic)
  RP="/usr/local/bin:/usr/bin:/bin"
  PATH="$RP" sh "$HOME/.config/quickshell/MacShell/assets/record.sh" "$W/rec.mp4" DP-1 macshell_e2e_mic.monitor 1 & RC=$!
  sleep 1; expect "the mix exists while recording" "$(/usr/bin/pactl list short modules | grep -c macbar_rec_mix)" 3
  sleep 2.5; kill -INT "$RC"; wait "$RC"
  PATH="$RP" sh "$HOME/.config/quickshell/MacShell/assets/record.sh" --cleanup
  expect "the recording has an audio stream" "$(ffprobe -v error -select_streams a -show_entries stream=codec_type -of csv=p=0 "$W/rec.mp4" | head -1)" audio
  note "recording: $(ffprobe -v error -show_entries format=duration -of csv=p=0 "$W/rec.mp4") s, $(stat -c %s "$W/rec.mp4") bytes"
  expect "no mix module left after --cleanup" "$(/usr/bin/pactl list short modules | grep -c macbar_rec_mix)" 0
  /usr/bin/pactl unload-module "$tm"
  cp "$R/macbar-recorder.log" "$L/recorder.log" 2> /dev/null
fi
expect "no QML errors in the shell" "$(cat "$L"/qs-*.log | grep -cE '(CaptureSuite|MacBar|SettingsWindow|shell)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot)' || true)" 0
expect "no QML errors in MacLock" "$(cat "$L"/maclock-*.log | grep -cE 'LockScreen\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot)' || true)" 0
exit $((fails > 0))
fi

REPO=$(cd "${1:-$H/../..}" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim awww awww-daemon dbus-run-session setsid gcc wayland-scanner pkg-config; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/r2b2.XXXXXX"); R=$(mktemp -d /tmp/r2b2.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$R2B2_KEEP" ] && mkdir -p "$R2B2_KEEP" && cp -a "$W/shots/." "$R2B2_KEEP/" && cp -a "$W/log" "$R2B2_KEEP/log" 2> /dev/null
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber wf-recorder; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in nmcli bluetoothctl; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
# pactl: two microphones and an output monitor (the menu must hide the monitor); every call is logged
cat > "$W/stubs/pactl" << EOF
#!/bin/sh
echo "\$*" >> "$W/pactl.calls"
case "\$*" in
*"json list sources"*) printf '%s\n' '[{"name":"alsa_output.pci.analog-stereo.monitor","description":"Monitor of Built-in Audio","properties":{"device.class":"monitor"}},{"name":"alsa_input.usb-Blue_Yeti","description":"Yeti Stereo Microphone","properties":{"device.class":"sound"}},{"name":"alsa_input.pci.analog-stereo","description":"Built-in Microphone","properties":{"device.class":"sound"}}]' ;;
esac
exit 0
EOF
chmod +x "$W/stubs/"*
sed -n '/^cat > "\$W\/vp.xml"/,/^EOF$/p' "$H/bar-focus.sh" | sed '1d;$d' > "$W/vp.xml"
wayland-scanner client-header "$W/vp.xml" "$W/vp.h" && wayland-scanner private-code "$W/vp.xml" "$W/vp.c"
gcc -O2 -I"$W" -o "$W/vptr" "$H/vptr.c" "$W/vp.c" $(pkg-config --cflags --libs wayland-client)
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar" "$C/macdock" "$Hm/.local/share"
# the clock fonts (Nunito, Noto Serif Display) the lock screen and its previews load by path
[ -d "$HOME/.local/share/fonts" ] && ln -s "$HOME/.local/share/fonts" "$Hm/.local/share/fonts"
cp -a "$REPO/MacShell" "$C/quickshell/MacShell"; cp -a "$REPO/MacLock" "$C/quickshell/MacLock"; [ -d "$REPO/shared" ] && cp -a "$REPO/shared" "$C/quickshell/shared"
python3 -I -c '
import sys, PIL.Image as I
w, h = 2560, 1440
for f, c in ((sys.argv[1], (40, 90, 160)), (sys.argv[2], (190, 90, 60))):
    im = I.new("RGB", (w, h)); im.putdata([(int(c[0] + 50 * y / h), int(c[1] + 60 * x / w), int(c[2] - 40 * y / h)) for y in range(h) for x in range(w)]); im.save(f)
' "$W/wall1.png" "$W/wall2.png"
echo '{"widgets": []}' > "$C/macwidgets/settings.json"
printf '{"wallpaperPath": "%s", "hideMode": "never", "showThumbs": false}\n' "$W/wall1.png" > "$C/macdock/settings.json"
printf '{"accent": "#0a84ff", "wallpaperPath": "%s", "wpRestorePath": "%s", "wallpaperAllSpaces": false, "wallpaperSpaces": {"2": "%s"}, "recordMicSource": "alsa_input.usb-Blue_Yeti", "recordSystemAudio": true, "lockClockScope": "both", "lockClockFont": "rounded", "lockClockMaterial": "glass"}\n' \
    "$W/wall1.png" "$W/wall1.png" "$W/wall2.png" > "$C/macbar/settings.json"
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
setsid -w env -i HOME="$Hm" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" R2B2_PULSE="${R2B2_PULSE:-}" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/r2-batch2.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""      # SIGKILL teardown of the whole nested stack
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
