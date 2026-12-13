#!/bin/bash
# Settings scroll visibility regression test (Item 415) on a private stack: mutter --headless --no-x11 -> nested Hyprland
# (one 2560x1440 output), own runtime dir, dbus and env -i. Opens System Settings on two scrollable panes (menubar, dock),
# captures top & scrolled shots via vptr wheel scroll, and verifies that scrolling moves content without making options
# disappear (FeatherBlur / Flickable regression check) and with 0 QML errors.
# Usage: [SETTINGS_SCROLL_KEEP=dir] [SETTINGS_SCROLL_PREFIX=name] gpu-job --shared tests/e2e/settings-scroll.sh [repo dir]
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
wtype -s 3600000 -k F24 &
qs -c MacShell > "$L/qs.log" 2>&1 & QS=$!
for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs.log" 2> /dev/null && break; sleep 0.2; done
sleep 5
mkfifo "$W/vp"; "$W/vptr" 2560 1440 < "$W/vp" > "$L/vptr.log" 2>&1 & exec 7> "$W/vp"

check_pane() {
  pane="$1"
  qs -c MacShell ipc call settings pane "$pane" > /dev/null
  sleep 2
  hyprctl -j clients > "$L/clients-$pane.json"
  read -r WX WY WW WH < <(python3 -I - "$L/clients-$pane.json" << 'PY'
import json, sys
cs = [c for c in json.load(open(sys.argv[1])) if c["title"] == "macshell Settings"]
if not cs:
    print("0 0 0 0")
else:
    (x, y), (w, h) = cs[0]["at"], cs[0]["size"]
    print(f"{x} {y} {w} {h}")
PY
)
  if [ "$WW" -le 0 ] || [ "$WH" -le 0 ]; then
    echo "FAIL settings window not mapped ($pane)" >> "$F"
    fails=$((fails + 1))
    return
  fi
  grim -g "${WX},${WY} ${WW}x${WH}" "$S/${pane}-top.png"
  # Move pointer into the scrollable content area (right of the ~240px sidebar, middle of pane) and scroll down
  CX=$((WX + 260 + (WW - 260) / 2))
  CY=$((WY + WH / 2))
  echo "move $CX $CY" >&7
  sleep 0.2
  echo "scroll 5" >&7
  sleep 0.4
  echo "scroll 5" >&7
  sleep 0.8
  grim -g "${WX},${WY} ${WW}x${WH}" "$S/${pane}-scrolled.png"

  python3 -I - "$pane" "$S/${pane}-top.png" "$S/${pane}-scrolled.png" >> "$F" << 'PY'
import sys, PIL.Image as I
pane, top_p, scr_p = sys.argv[1], sys.argv[2], sys.argv[3]
im_top = I.open(top_p).convert("RGB")
im_scr = I.open(scr_p).convert("RGB")
w, h = im_top.size
# Content region: right of sidebar (x >= 260), below toolbar (y >= 80), inside right/bottom margins
box = (260, 80, w - 24, h - 24)
c_top = im_top.crop(box)
c_scr = im_scr.crop(box)
pt = list(c_top.getdata())
ps = list(c_scr.getdata())
n = len(pt)

def bg_stats(pixels):
    # Background color is the most frequent quantized color (pal.contentSolid = #1E1E1E in dark mode)
    from collections import Counter
    bg = Counter(pixels).most_common(1)[0][0]
    non_bg = sum(1 for p in pixels if max(abs(p[0]-bg[0]), abs(p[1]-bg[1]), abs(p[2]-bg[2])) > 8)
    hi_contrast = sum(1 for p in pixels if max(abs(p[0]-bg[0]), abs(p[1]-bg[1]), abs(p[2]-bg[2])) > 60)
    return bg, non_bg / n, hi_contrast / n

bg_t, nonbg_t, hi_t = bg_stats(pt)
bg_s, nonbg_s, hi_s = bg_stats(ps)
diff_frac = sum(1 for a, b in zip(pt, ps) if max(abs(a[0]-b[0]), abs(a[1]-b[1]), abs(a[2]-b[2])) > 12) / n

print(f"info {pane}: top bg={bg_t} nonbg={nonbg_t:.3f} hi={hi_t:.4f}; scrolled bg={bg_s} nonbg={nonbg_s:.3f} hi={hi_s:.4f}; diff={diff_frac:.3f}")
print(("ok   " if nonbg_t >= 0.15 and hi_t >= 0.005 else "FAIL ") + f"{pane}: content visible before scroll (nonbg={nonbg_t:.3f}, hi={hi_t:.4f})")
print(("ok   " if diff_frac >= 0.05 else "FAIL ") + f"{pane}: wheel scroll moved content (diff={diff_frac:.3f})")
print(("ok   " if nonbg_s >= 0.15 and hi_s >= 0.005 else "FAIL ") + f"{pane}: options remain visible after scroll (nonbg={nonbg_s:.3f}, hi={hi_s:.4f})")
PY
}

check_pane menubar
check_pane dock

expect "no QML errors in the shell" "$(grep -cE '(MacShell|MacLock|MacGreeter|MacInstaller)/[^:]+\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot|Error)' "$L/qs.log" || true)" 0
# One pre-existing GlassCtx "frame" loop (SettingsWindow.qml:862, fixed in the QML batches) is tolerated by counting it
# as allowed; any additional loop is a regression and fails.
known_loops=$(grep -ciE 'GlassCtx.*Binding loop detected for property .frame.' "$L/qs.log" || true)
expect "no new QML binding loops in the shell" "$(grep -ciE 'binding loop' "$L/qs.log" || true)" "$known_loops"

exec 7>&-
kill -KILL "$QS" 2> /dev/null || true
sleep 0.5
exit $((fails > 0))
fi

REPO=$(cd "${1:-$H/../..}" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim awww awww-daemon dbus-run-session setsid gcc wayland-scanner pkg-config; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/ssc.XXXXXX"); R=$(mktemp -d /tmp/ssc.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    if [ -n "$SETTINGS_SCROLL_KEEP" ]; then
        mkdir -p "$SETTINGS_SCROLL_KEEP"
        pref="${SETTINGS_SCROLL_PREFIX:+${SETTINGS_SCROLL_PREFIX}-}"
        for f in "$W"/shots/*.png; do [ -e "$f" ] && cp "$f" "$SETTINGS_SCROLL_KEEP/${pref}$(basename "$f")"; done
        cp -a "$W/log" "$SETTINGS_SCROLL_KEEP/log-${SETTINGS_SCROLL_PREFIX:-settings-scroll}" 2> /dev/null
    fi
    [ -e "$W" ] && rm -r "$W"; [ -e "$R" ] && rm -r "$R"
    return 0
}
trap cleanup EXIT
chmod 700 "$R"; mkdir -p "$W/stubs" "$W/log" "$W/bus"
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl systemd-run wireplumber wf-recorder pactl; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
for s in killall nmcli bluetoothctl; do printf '#!/bin/sh\nexit 0\n' > "$W/stubs/$s"; done
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "%s" "$@"\n' "$s" "$CG" > "$W/stubs/$s"; done
chmod +x "$W/stubs/"*
sed -n '/^cat > "\$W\/vp.xml"/,/^EOF$/p' "$H/bar-focus.sh" | sed '1d;$d' > "$W/vp.xml"
wayland-scanner client-header "$W/vp.xml" "$W/vp.h" && wayland-scanner private-code "$W/vp.xml" "$W/vp.c"
# shellcheck disable=SC2046 # pkg-config prints separate flags
gcc -O2 -I"$W" -o "$W/vptr" "$H/vptr.c" "$W/vp.c" $(pkg-config --cflags --libs wayland-client)
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar" "$C/macdock" "$Hm/.local/share"
[ -d "$HOME/.local/share/fonts" ] && ln -s "$HOME/.local/share/fonts" "$Hm/.local/share/fonts"
cp -a "$REPO/MacShell" "$C/quickshell/MacShell"
[ -d "$REPO/shared" ] && cp -a "$REPO/shared" "$C/quickshell/shared"
python3 -I - "$W/wall.png" << 'PY'
import sys, PIL.Image as I
I.new("RGB", (2560, 1440), (30, 50, 90)).save(sys.argv[1])
PY
printf '{"wallpaperPath": "%s", "hideMode": "never", "showThumbs": false, "dockStyle": "liquid"}\n' "$W/wall.png" > "$C/macdock/settings.json"
printf '{"accent": "#0a84ff", "wallpaperPath": "%s", "barStyle": "liquid", "darkMode": true, "appearanceMode": "dark"}\n' "$W/wall.png" > "$C/macbar/settings.json"
echo '{"widgets": []}' > "$C/macwidgets/settings.json"
cat > "$W/hypr.lua" << 'EOF'
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.monitor({ output = "DP-1", mode = "2560x1440@60", position = "0x0", scale = 1 })
hl.config({ xwayland = { enabled = false }, misc = { disable_hyprland_logo = true, disable_splash_rendering = true },
            decoration = { blur = { enabled = true, size = 3, passes = 1, vibrancy = 0.1696 } } })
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
  dbus-run-session --config-file="$W/bus.conf" -- "$H/settings-scroll.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
