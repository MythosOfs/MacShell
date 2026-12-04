#!/bin/bash
# Black-box Mission Control regression on a private stack: mutter --headless --no-x11 -> nested Hyprland with 3 outputs,
# own runtime dir, dbus and env -i; drives MacShell only through `qs ipc` and keys. Leaves the user's session untouched.
# Usage: tests/e2e/mission-control.sh [MacShell dir]   (exit 0 = pass; artifacts in $MC_E2E_KEEP if set)
set -e
H=$(cd "$(dirname "$0")" && pwd); SRC=$(cd "${1:-$H/../../MacShell}" && pwd)
for t in mutter Hyprland hyprctl qs kitty wtype grim awww-daemon dbus-run-session systemd-run; do
    command -v "$t" > /dev/null || { echo "missing: $t"; exit 77; }
done
# the runtime dir stays short: Hyprland's socket path must fit in 108 bytes
W=$(mktemp -d "$HOME/.cache/mce.XXXXXX"); R=$(mktemp -d /tmp/mce.XXXXXX); U="mce-$$"
trap 'systemctl --user stop "$U.scope" 2> /dev/null; [ -n "$MC_E2E_KEEP" ] && cp -a "$W/log" "$MC_E2E_KEEP"; rm -rf "$W" "$R"' EXIT
mkdir -p "$W/log" "$W/bus" "$W/svc" "$W/stubs" "$W/home/.config/quickshell"; chmod 700 "$R"
cp -a "$SRC" "$W/home/.config/quickshell/MacShell"
# no hardware, network, logind or systemd side effects; pgrep/pkill only see this stack
for s in brightnessctl curl dbus-update-activation-environment ddcutil loginctl systemctl; do printf '#!/bin/sh\nexit 1\n' > "$W/stubs/$s"; done
printf '#!/bin/sh\nexit 0\n' > "$W/stubs/killall"
for s in pgrep pkill; do printf '#!/bin/sh\nexec /usr/bin/%s --cgroup "$MCE_CGROUP" "$@"\n' "$s" > "$W/stubs/$s"; done
chmod +x "$W/stubs/"*
cat > "$W/bus.conf" << EOF
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$W/bus</listen><auth>EXTERNAL</auth><servicedir>$W/svc</servicedir>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>
EOF
set +e
systemd-run --user --scope -q --unit "$U" -p MemoryMax=6G -- \
  env -i HOME="$W/home" USER="$USER" LANG=C.UTF-8 PATH="$W/stubs:/usr/local/bin:/usr/bin:/bin" \
  XDG_RUNTIME_DIR="$R" XDG_CONFIG_HOME="$W/home/.config" XDG_DATA_HOME="$W/home/.local/share" \
  XDG_CACHE_HOME="$W/home/.cache" XDG_STATE_HOME="$W/home/.local/state" XDG_DATA_DIRS=/usr/local/share:/usr/share \
  MCE_CGROUP="/user.slice/user-$(id -u).slice/user@$(id -u).service/app.slice/$U.scope" \
  dbus-run-session --config-file="$W/bus.conf" -- "$H/mission-control-inner.sh" "$W" "$H/mission-control-hypr.lua" > "$W/log/scope.log" 2>&1
rc=$?
cat "$W/log/result.txt" 2> /dev/null || tail -20 "$W/log/scope.log"
exit $rc
