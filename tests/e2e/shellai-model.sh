#!/bin/bash
# System Settings → Menu Bar → Spotlight → Model pop-up (Item 394) on a private stack: mutter --headless --no-x11 -> nested
# Hyprland (one 2560x1440 output), own runtime dir, dbus and env -i. Fixture: small fake GGUFs under ~/models, two of them with
# the same file name in different folders. Shots: the closed row, the open pop-up, Custom path… with its field, and the stored
# aiModel after each pick. Clicks and scrolls come from vptr.c. Screenshots go to $SHELLAI_MODEL_KEEP.
# Usage: gpu-job --shared tests/e2e/shellai-model.sh [repo dir]   (exit 0 = pass, 77 = skipped)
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
wtype -s 3600000 -k F24 &
qs -c MacShell > "$L/qs.log" 2>&1 &
for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
sleep 6
mkfifo "$W/vp"; "$W/vptr" 2560 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"
click() { echo "move $1 $2" >&7; sleep 0.1; echo click >&7; sleep 0.8; }
point() { echo "move $1 $2" >&7; sleep 0.3; }
scroll() { for _ in $(seq "$1"); do echo "scrollpx 120" >&7; sleep 0.05; done; sleep 0.8; }
full() { sleep "${2:-0.4}"; grim "$S/$1.png"; }
stored() { python3 -I "$W/assets/shell-ai.py" config | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["aiModel"] or "AUTO")'; }

qs -c MacShell ipc call settings pane menubar > /dev/null; sleep 2.0
point 1280 800; scroll "${SHELLAI_SCROLL:-40}"
full model-row-closed 0.8
# scrolled to the end of the pane, the Model pop-up sits here (the menu puts the current item on the button, rows 26 px)
PX=${SHELLAI_ROW_X:-1560}; PY=${SHELLAI_ROW_Y:-650}
click "$PX" "$PY"; full model-dropdown-open 0.6
wtype -k Escape; sleep 0.6; full model-dropdown-escaped 0.2
# pick the second Qwen3VL (vision-compare): the items are Auto, then the models smallest first, then Custom path…
click "$PX" "$PY"; sleep 0.4
click "$PX" $((PY + 26 * 5)); sleep 0.6
expect "a found model stores its exact path" "$(stored)" "$HOME/models/vision-compare/qwen3vl-4b/Qwen3VL-4B-Instruct-Q4_K_M.gguf"
full model-row-picked 0.3
# Custom path… (last item): the field appears under the row; typing a path stores it
click "$PX" "$PY"; sleep 0.4
click "$PX" $((PY + 26 * 2)); sleep 0.6
full model-custom-path 0.4
expect "Custom path… alone keeps the stored model" "$(stored)" "$HOME/models/vision-compare/qwen3vl-4b/Qwen3VL-4B-Instruct-Q4_K_M.gguf"
click $((PX - 150)) $((PY + 50)); sleep 0.3
wtype -M ctrl -k a -m ctrl; wtype -d 8 "~/llm/my-model.gguf"; wtype -k Return; sleep 0.8
expect "the typed custom path is stored" "$(stored)" "~/llm/my-model.gguf"
full model-custom-typed 0.3
# back to Auto (first item; the menu puts the current item on the button, so Auto sits 7 rows above it)
click "$PX" "$PY"; sleep 0.4
click "$PX" $((PY - 26 * 7)); sleep 0.6
expect "Auto stores an empty path" "$(stored)" "AUTO"
full model-row-auto 0.3
expect "no QML errors in the shell" "$(grep -cE '(SettingsWindow|SPopUp|MacBar|SpotlightContent)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot)' "$L/qs.log" || true)" 0
exit $((fails > 0))
fi

REPO=$(cd "${1:-$H/../..}" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim dbus-run-session setsid gcc wayland-scanner pkg-config; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/aimodel.XXXXXX"); R=$(mktemp -d /tmp/aimodel.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    [ -n "$SHELLAI_MODEL_KEEP" ] && mkdir -p "$SHELLAI_MODEL_KEEP" && cp -a "$W/shots/." "$SHELLAI_MODEL_KEEP/" && cp -a "$W/log" "$SHELLAI_MODEL_KEEP/log" 2> /dev/null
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
sed -n '/^cat > "\$W\/vp.xml"/,/^EOF$/p' "$H/bar-focus.sh" | sed '1d;$d' > "$W/vp.xml"
wayland-scanner client-header "$W/vp.xml" "$W/vp.h" && wayland-scanner private-code "$W/vp.xml" "$W/vp.c"
gcc -O2 -I"$W" -o "$W/vptr" "$H/vptr.c" "$W/vp.c" $(pkg-config --cflags --libs wayland-client)
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar" "$Hm/.local/share"
[ -d "$HOME/.local/share/fonts" ] && ln -s "$HOME/.local/share/fonts" "$Hm/.local/share/fonts"
cp -a "$REPO/MacShell" "$C/quickshell/MacShell"; [ -d "$REPO/shared" ] && cp -a "$REPO/shared" "$C/quickshell/shared"; cp -a "$REPO/MacShell/assets" "$W/assets"
echo '{"widgets": []}' > "$C/macwidgets/settings.json"
echo '{"aiEnabled": true, "aiModel": ""}' > "$C/macbar/spotlight-content.json"
# fake models (sizes give the order shell-ai.py lists them in: smallest first); a projector and a split shard stay hidden
n=1
for p in vision-compare/lfm3-vl-2b/LFM3-VL-2B-Q4_K_M vision-compare/qwen35-2b/Qwen3.5-2B-Q4_K_M \
         macshell-vision/Qwen2.5-VL-3B-Instruct-Q4_K_M macshell-vision/Qwen3VL-4B-Instruct-Q4_K_M \
         vision-compare/qwen3vl-4b/Qwen3VL-4B-Instruct-Q4_K_M vision-compare/qwen35-4b/Qwen3.5-4B-Q4_K_M \
         macshell-vision/mmproj-Qwen3VL-4B-Instruct-Q8_0 big/Big-00001-of-00002; do
    mkdir -p "$Hm/models/${p%/*}"; head -c $((n * 1024)) /dev/zero > "$Hm/models/$p.gguf"; n=$((n + 1))
done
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
  SHELLAI_SCROLL="${SHELLAI_SCROLL:-}" SHELLAI_ROW_X="${SHELLAI_ROW_X:-}" SHELLAI_ROW_Y="${SHELLAI_ROW_Y:-}" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$C" XDG_DATA_HOME="$Hm/.local/share" XDG_CACHE_HOME="$Hm/.cache" \
  XDG_STATE_HOME="$Hm/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/shellai-model.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""      # SIGKILL teardown of the whole nested stack
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
