#!/bin/bash
# Spotlight power-upgrade screenshots on a private stack: mutter --headless --no-x11 -> nested Hyprland
# (one 2560x1440 output), own runtime dir, dbus and env -i, then qs -c MacShell. Drives Spotlight over its IPC
# and wtype, grabs the calculator + preview pane, the Ctrl+K action panel and a quicklink/bang. Shots land in
# $SPOTLIGHT_SHOTS (default /home/leon/.local/state/macshell-shots).
# Usage: tests/e2e/spotlight-raycast-shots.sh [MacShell dir]   (exit 0 = pass, 77 = skipped)
set -e
H=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = --inner ]; then
W="$2"; R="$XDG_RUNTIME_DIR"; L="$W/log"; S="$W/shots"; mkdir -p "$L" "$S"
OUT="${SPOTLIGHT_SHOTS:-$HOME/.local/state/macshell-shots}"; mkdir -p "$OUT"
mutter --headless --no-x11 --wayland-display=wl-host --virtual-monitor 1280x720 > "$L/mutter.log" 2>&1 &
for _ in $(seq 100); do [ -S "$R/wl-host" ] && break; sleep 0.1; done
WAYLAND_DISPLAY=wl-host HYPRLAND_NO_SD_VARS=1 Hyprland -c "$W/hypr.lua" > "$L/hypr.log" 2>&1 &
for _ in $(seq 200); do sig=$(ls "$R/hypr" 2> /dev/null | head -1); [ -n "$sig" ] && [ -S "$R/hypr/$sig/.socket.sock" ] && break; sleep 0.1; done
export HYPRLAND_INSTANCE_SIGNATURE="$sig"
hyprctl output create headless DP-1 > /dev/null; sleep 1
wl=""; for c in "$R"/wayland-*; do [ -e "$c" ] || continue; case "$c" in *lock*) continue ;; esac; wl=${c##*/}; break; done
export WAYLAND_DISPLAY="$wl" XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Hyprland QT_QPA_PLATFORM=wayland
wtype -s 3600000 -k F24 &      # one long-lived virtual keyboard keeps the keymap stable for the short wtype runs
qs -c MacShell > "$L/qs.log" 2>&1 &
for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
sleep 6
SP="900,500 760x600"           # Spotlight field + results + split preview on the 2560x1440 output
shot() { sleep "${2:-0.5}"; grim -g "$SP" "$OUT/spotlight-$1.png"; }
spot() { qs -c MacShell ipc call spotlight toggle > /dev/null; sleep 1.5; }
close() { wtype -k Escape; sleep 0.3; wtype -k Escape; sleep 0.6; }
typ() { wtype -d 12 "$1"; }

# 1) calculator / unit conversion with its preview pane
spot; typ "45 km in miles"; shot calc 1.4
close

# 2) quicklink / bang suggestion
spot; typ "gh quickshell"; shot quicklink 1.2
close

# 3) Raycast-style action panel on the selected app result
spot; typ "settings"; sleep 1.0; wtype -M ctrl -k k; shot actions 1.0
close

# fail loudly if the shell logged a QML error while these views were built
if grep -qE '(SpotlightPanel|MacBar)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot)' "$L/qs.log"; then
    echo "QML error while showing Spotlight:"
    grep -E '(SpotlightPanel|MacBar)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot)' "$L/qs.log" | head -20
    exit 1
fi
ls -l "$OUT"/spotlight-*.png
exit 0
fi

SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
for t in mutter Hyprland hyprctl qs wtype grim dbus-run-session setsid; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/sprs.XXXXXX"); R=$(mktemp -d /tmp/sprs.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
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
  SPOTLIGHT_SHOTS="${SPOTLIGHT_SHOTS:-$HOME/.local/state/macshell-shots}" \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/spotlight-raycast-shots.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""
cat "$W/log/scope.log" 2> /dev/null | tail -30
exit $rc
