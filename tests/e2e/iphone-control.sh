#!/bin/bash
# PC -> iPhone Control (Item 388) on a private stack: mutter --headless --no-x11 -> nested Hyprland (one 2560x1440 output),
# own runtime dir, dbus and env -i. The copied shell gets a stub iphone-hid-ctl.sh that answers from $W/hid-state and logs
# its calls, so no real Bluetooth adapter advertises and no input device is grabbed.
#   Settings › Sharing: Off, preflight hint (need=input), On while pairing (code), On connected (live refresh), and
#   `qs ipc call iphone control` (the Super+Ctrl+I bind) reaching the helper as `capture`.
# Screenshots go to $IPHC_KEEP. Usage: gpu-job --shared tests/e2e/iphone-control.sh [repo dir]   (exit 0 = pass, 77 = skipped)
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; F="$L/result.txt"; S="$W/shots"; mkdir -p "$S"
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
awww img --transition-type none "$W/wall.png" >> "$L/awww.log" 2>&1
startqs() {
  qs -c MacShell > "$L/qs-$1.log" 2>&1 & QS=$!
  for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs-$1.log" 2> /dev/null && break; sleep 0.2; done
  sleep 6
}
mkfifo "$W/vp"; "$W/vptr" 2560 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
point() { echo "move $1 $2" >&7; sleep 0.3; }
scroll() { for _ in $(seq "$1"); do echo "scrollpx 120" >&7; sleep 0.05; done; sleep 0.6; }
full() { sleep "${2:-0.4}"; grim "$S/$1.png"; }
closeprefs() { hyprctl eval 'hl.dispatch(hl.dsp.window.close({ window = "title:^(macshell Settings)$" }))' > /dev/null 2>&1; sleep 0.8; }
sharing() { qs -c MacShell ipc call settings pane sharing > /dev/null; sleep 2.0; point 1280 800; scroll 25; point 2400 1300; }
calls() { cat "$W/hid.calls" 2> /dev/null | grep -c "^$1\$"; }
setbar() { python3 -I -c 'import json,sys; p=sys.argv[1]; o=json.load(open(p)); o["iphoneControl"]=sys.argv[2]=="1"; json.dump(o, open(p,"w"))' "$XDG_CONFIG_HOME/macbar/settings.json" "$1"; }

# 1) off (default): only status checks, never a start
printf 'stopped\n' > "$W/hid-state"
startqs 1
expect "default off: the bridge is not started at login" "$(calls 'start.*')" 0
sharing; full iphone-control-off 0.6
expect "the Sharing pane checks the state" "$([ "$(calls status)" -ge 1 ] && echo yes)" yes
closeprefs

# 2) a missing requirement: the pane shows the hint and the switch is disabled
printf 'need=input\nunavailable\n' > "$W/hid-state"
sharing; full iphone-control-preflight 0.6
closeprefs
kill -KILL "$QS"; sleep 0.5

# 3) on: started at login, pairing code shown; then the iPhone connects and the open pane follows on its own
setbar 1
printf 'link=waiting\ncapture=0\npairing=1\npasskey=482913\nrunning\n' > "$W/hid-state"
: > "$W/hid.calls"
startqs 2
expect "switch on: the bridge starts at login" "$(calls 'start.*')" 1
sharing; full iphone-control-on-pairing 0.6
printf 'link=connected\ncapture=0\npairing=0\nrunning\n' > "$W/hid-state"
sleep 3; full iphone-control-on-connected 0.2
closeprefs
# 4) the Super+Ctrl+I bind's command reaches the helper
qs -c MacShell ipc call iphone control > /dev/null; sleep 1.0
expect "ipc iphone control runs capture" "$(calls capture)" 1
qs -c MacShell ipc call iphone release > /dev/null; sleep 1.0
expect "ipc iphone release runs release" "$(calls release)" 1
expect "no QML errors in the shell" "$(cat "$L"/qs-*.log | grep -cE '(MacBar|SettingsWindow|shell)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot)' || true)" 0
exit $((fails > 0))
fi

REPO=$(cd "${1:-$H/../..}" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs grim awww awww-daemon dbus-run-session setsid gcc wayland-scanner pkg-config; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/iphc.XXXXXX"); R=$(mktemp -d /tmp/iphc.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$IPHC_KEEP" ] && mkdir -p "$IPHC_KEEP" && cp -a "$W/shots/." "$IPHC_KEEP/" && cp -a "$W/log" "$IPHC_KEEP/log" 2> /dev/null
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in nmcli bluetoothctl notify-send; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
chmod +x "$W/stubs/"*
sed -n '/^cat > "\$W\/vp.xml"/,/^EOF$/p' "$H/bar-focus.sh" | sed '1d;$d' > "$W/vp.xml"
wayland-scanner client-header "$W/vp.xml" "$W/vp.h" && wayland-scanner private-code "$W/vp.xml" "$W/vp.c"
gcc -O2 -I"$W" -o "$W/vptr" "$H/vptr.c" "$W/vp.c" $(pkg-config --cflags --libs wayland-client)
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar" "$C/macdock" "$Hm/.local/share"
[ -d "$HOME/.local/share/fonts" ] && ln -s "$HOME/.local/share/fonts" "$Hm/.local/share/fonts"
cp -a "$REPO/MacShell" "$C/quickshell/MacShell"
[ -d "$REPO/shared" ] && cp -a "$REPO/shared" "$C/quickshell/shared"
# the stub helper: logs its arguments, answers with the scripted state (stop always ends in "stopped")
cat > "$C/quickshell/MacShell/assets/iphone-hid-ctl.sh" << EOF
#!/bin/sh
echo "\$*" >> "$W/hid.calls"
case "\$1" in stop) echo stopped ;; *) cat "$W/hid-state" ;; esac
EOF
chmod +x "$C/quickshell/MacShell/assets/iphone-hid-ctl.sh"
python3 -I -c '
import sys, PIL.Image as I
w, h = 2560, 1440; im = I.new("RGB", (w, h))
im.putdata([(int(40 + 60 * y / h), int(70 + 50 * x / w), int(120 + 60 * y / h)) for y in range(h) for x in range(w)])
im.save(sys.argv[1])' "$W/wall.png"
echo '{"widgets": []}' > "$C/macwidgets/settings.json"
printf '{"wallpaperPath": "%s", "hideMode": "never", "showThumbs": false}\n' "$W/wall.png" > "$C/macdock/settings.json"
printf '{"accent": "#0a84ff", "wallpaperPath": "%s", "iphoneMirroringName": "Leon-PC"}\n' "$W/wall.png" > "$C/macbar/settings.json"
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
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/iphone-control.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""      # SIGKILL teardown of the whole nested stack
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
