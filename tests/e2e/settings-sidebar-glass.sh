#!/bin/bash
# Settings sidebar glass (Item 396) on a private stack: mutter --headless --no-x11 -> nested Hyprland (one 2560x1440 output), own
# runtime dir, dbus and env -i. Opens System Settings over a structured, colourful wallpaper (dark mode) and a bright one (light
# mode, and dark mode as the legibility worst case) and crops each shot to the window. Liquid Glass is on (dockStyle liquid).
# Checks: the sidebar column is frosted (the wallpaper's sharp lines do not survive in it), the sidebar text keeps >= 4.5:1
# against the glass behind it, no QML errors. Screenshots go to $SBG_KEEP with the prefix $SBG_PREFIX (default "settings-sidebar").
# Usage: [SBG_KEEP=dir] [SBG_PREFIX=name] gpu-job --shared tests/e2e/settings-sidebar-glass.sh [repo dir]   (0 = pass, 77 = skipped)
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
wtype -s 3600000 -k F24 &
# one shot: wallpaper $1, dark mode $2 (true/false), name $3
shot() {
  awww img --transition-type none "$W/$1.png" >> "$L/awww.log" 2>&1
  printf '{"wallpaperPath": "%s", "hideMode": "never", "showThumbs": false, "dockStyle": "liquid"}\n' "$W/$1.png" > "$XDG_CONFIG_HOME/macdock/settings.json"
  printf '{"accent": "#0a84ff", "wallpaperPath": "%s", "barStyle": "liquid", "darkMode": %s, "appearanceMode": "%s"}\n' \
    "$W/$1.png" "$2" "$([ "$2" = true ] && echo dark || echo light)" > "$XDG_CONFIG_HOME/macbar/settings.json"
  qs -c MacShell > "$L/qs-$3.log" 2>&1 & QS=$!
  for _ in $(seq 200); do grep -q "Configuration Loaded" "$L/qs-$3.log" 2> /dev/null && break; sleep 0.2; done
  sleep 6
  qs -c MacShell ipc call settings pane appearance > /dev/null; sleep 3
  hyprctl -j clients > "$L/clients-$3.json"
  grim "$S/full-$3.png"
  python3 -I - "$L/clients-$3.json" "$S/full-$3.png" "$S/$3.png" "$W/$1.png" >> "$F" << 'PY'
import json, sys, PIL.Image as I
c = [c for c in json.load(open(sys.argv[1])) if c["title"] == "macshell Settings"]
name = sys.argv[3].rsplit("/", 1)[-1]
if not c:
    print("FAIL settings window not mapped (%s)" % name); sys.exit()
(x, y), (w, h) = c[0]["at"], c[0]["size"]
im = I.open(sys.argv[2]).convert("RGB")
im.crop((x - 40, y - 40, x + w + 40, y + h + 40)).save(sys.argv[3])
# frost: the wallpaper's sharp lines must not survive in the sidebar column (a strip left of the floating card): mean step
# between vertically adjacent pixels, against the same strip of the bare wallpaper
def edge(img, box):
    g = img.convert("L").crop(box); p = g.load()
    return sum(abs(p[i, j + 1] - p[i, j]) for i in range(g.width) for j in range(g.height - 1)) / (g.width * (g.height - 1))
box = (x + 2, y + 120, x + 7, y + h - 40)
e_win, e_wall = edge(im, box), edge(I.open(sys.argv[4]), box)
print("info %s: window %dx%d at %d,%d; sidebar strip edge energy %.2f vs wallpaper %.2f" % (name, w, h, x, y, e_win, e_wall))
print(("ok   " if e_win < 0.15 * e_wall else "FAIL ") + "sidebar column is frosted, not the bare wallpaper (%s)" % name)
# legibility: the rows' text colour against the card's own background (its left padding, the selected blue row skipped)
def lum(c):
    f = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(c[0] / 255) + 0.7152 * f(c[1] / 255) + 0.0722 * f(c[2] / 255)
t = lum((245, 245, 247) if "dark" in name else (29, 29, 31))
cr = [(max(lum(q), t) + 0.05) / (min(lum(q), t) + 0.05)
      for j in range(y + 160, y + h - 20, 2) for i in range(x + 12, x + 20)
      for q in [im.getpixel((i, j))] if q[2] - q[0] < 100]
print("info %s: sidebar text contrast worst %.2f median %.2f" % (name, min(cr), sorted(cr)[len(cr) // 2]))
print(("ok   " if min(cr) >= 4.5 else "FAIL ") + "sidebar text >= 4.5:1 everywhere (%s)" % name)
PY
  kill -KILL "$QS"; sleep 0.8
}
shot wall-dark true dark
shot wall-light false light
shot wall-light true dark-on-light
expect "no QML errors in the shell" "$(cat "$L"/qs-*.log | grep -cE '(SettingsWindow|GGlass|GlassCtx|MacDock|shell)\.qml:[0-9]+.*(TypeError|ReferenceError|Cannot|Error)' || true)" 0
exit $((fails > 0))
fi

REPO=$(cd "${1:-$H/../..}" && pwd)
[ -n "$GPU_JOB_SUPERVISOR" ] || { echo "run through gpu-job"; exit 77; }
for t in mutter Hyprland hyprctl qs wtype grim awww awww-daemon dbus-run-session setsid; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
python3 -I -c 'import PIL' 2> /dev/null || { echo "missing: python3 PIL"; exit 77; }
CG=$(cut -d: -f3- /proc/self/cgroup)
W=$(mktemp -d "$HOME/.cache/sbg.XXXXXX"); R=$(mktemp -d /tmp/sbg.XXXXXX); PG=""
cleanup() {
    [ -n "$PG" ] && kill -KILL -- "-$PG" 2> /dev/null
    if [ -n "$SBG_KEEP" ]; then
        mkdir -p "$SBG_KEEP"
        for f in "$W"/shots/*.png; do [ -e "$f" ] && cp "$f" "$SBG_KEEP/${SBG_PREFIX:-settings-sidebar}-$(basename "$f")"; done
        cp -a "$W/log" "$SBG_KEEP/log-${SBG_PREFIX:-settings-sidebar}" 2> /dev/null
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
Hm="$W/home"; C="$Hm/.config"
mkdir -p "$C/quickshell" "$C/macwidgets" "$C/macbar" "$C/macdock" "$Hm/.local/share"
[ -d "$HOME/.local/share/fonts" ] && ln -s "$HOME/.local/share/fonts" "$Hm/.local/share/fonts"
cp -a "$REPO/MacShell" "$C/quickshell/MacShell"
[ -d "$REPO/shared" ] && cp -a "$REPO/shared" "$C/quickshell/shared"
# structured wallpapers: diagonal colour bands, a checkerboard and big discs, so frost / refraction / rim are visible
python3 -I - "$W/wall-dark.png" "$W/wall-light.png" << 'PY'
import sys, math, PIL.Image as I, PIL.ImageDraw as D
w, h = 2560, 1440
def make(path, dark):
    im = I.new("RGB", (w, h)); px = im.load()
    pal = [(20, 30, 90), (120, 20, 110), (10, 110, 120), (200, 80, 20), (30, 140, 50)] if dark else \
          [(255, 240, 200), (200, 235, 255), (255, 210, 230), (220, 255, 210), (250, 250, 250)]
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            c = pal[int((x + y) / 110) % len(pal)]
            if ((x // 80) + (y // 80)) % 2 and 800 < x < 1800:
                c = tuple(min(255, int(v * (1.35 if dark else 0.82))) for v in c)
            for dx in (0, 1):
                for dy in (0, 1):
                    px[x + dx, y + dy] = c
    d = D.Draw(im)
    for i, (cx, cy, r) in enumerate(((900, 500, 180), (1050, 1000, 140), (1650, 380, 120), (1500, 1100, 200))):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 200, 0) if dark else (30, 30, 40))
        d.ellipse((cx - r // 2, cy - r // 2, cx + r // 2, cy + r // 2), fill=(240, 240, 255) if dark else (220, 30, 60))
    for k in range(0, h, 60):
        d.line((0, k, w, k + 300), fill=(255, 255, 255) if dark else (0, 0, 0), width=3)
    im.save(path)
make(sys.argv[1], True); make(sys.argv[2], False)
PY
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
  dbus-run-session --config-file="$W/bus.conf" -- "$H/settings-sidebar-glass.sh" --inner "$W" > "$W/log/scope.log" 2>&1 &
PG=$!
wait $PG; rc=$?
kill -KILL -- "-$PG" 2> /dev/null; PG=""      # SIGKILL teardown of the whole nested stack
grep -q '^FAIL' "$W/log/result.txt" 2> /dev/null && rc=1
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
