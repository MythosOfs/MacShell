#!/usr/bin/env bash
# MacShell installer / updater
#
#   git clone https://github.com/0-ss/MacShell && cd MacShell
#   ./install.sh            (installs exactly what is in the clone)
#   ./install.sh --gui      (same, in the graphical installer)
#
# What it does
#   1. checks every tool, library, QML module, font and service MacShell / MacLock need and installs the missing ones
#      (pacman, dnf or apt; packages the main repositories lack come from the AUR / the Fedora COPR, and on Arch it can
#      even set up an AUR helper for you). It also enables the bluetooth service, which Bluetooth needs.
#      In a Hyprland session on Arch it offers to open the graphical installer (MacInstaller) instead of installing in the terminal.
#   2. downloads the latest release (or the latest commit of the main branch)
#   3. installs the shell to   ~/.config/quickshell/MacShell        (start it with:  qs -c MacShell)
#      the lock screen to      ~/.config/quickshell/MacLock         (lock with:  sh ~/.config/quickshell/MacLock/lock-via-ipc.sh)
#      (MacShell and MacLock are two separate Quickshell configs; neither is placed inside the other)
#      the helper tree to      ~/.config/hypr-macshell              (scripts/ = Game Mode, video wallpapers, AirDrop, lock helper;
#                                                                   plus the standalone Hyprland session config, hypridle / hyprlock files;
#                                                                   your own custom/ folder is never overwritten)
#      app launchers to        ~/.local/share/applications          (Finder, Photos, Clock ... entries for macshell-*.desktop)
#      mac-preview + mac-text  ~/.local/share/macshell/bin          (image viewer and text editor, built from apps/; links in ~/.local/bin)
#      icons to                ~/.local/share/icons/hicolor/scalable/apps
#      the Apple emoji font rule to ~/.config/fontconfig/conf.d
#      sounds to               ~/.local/share/sounds/macshell       (shipped ones, plus the rest synthesized by macshell-make-sounds.py)
#      the update tool to      ~/.local/share/macshell/bin/macshell-update  (+ ~/.local/bin/macshell-update)
#      the start script to     ~/.local/share/macshell/bin/macshell-start   (+ ~/.local/bin/macshell-start)
#   4. installs ~/.config/hypr/macshell.lua with the autostart and keybinds, then loads it from hyprland.lua
#      (Hyprland 0.55+), or adds an exec-once line to hyprland.conf. It never writes to a config Hyprland is not using.
#   5. optionally sets up automatic updates (a daily systemd user timer)
#
# Updates
#   Run ./install.sh and pick from the menu: 1) install shell, 2) check for updates (asks whether to install one),
#   3) uninstall shell, 4) bind help (opens the Hyprland keybind section of the README).
#   An update installs the dependencies the new version needs, updates MacShell and MacLock together and keeps your
#   settings. Use --local to install exactly what is in a clone, or --check to only look.
#   (macshell-update still exists for the daily timer and for scripts; "macshell-update rollback" restores both.)
#
# Login screen
#   ./install.sh --luciole          opt-in: builds Luciole + patches from source (needs git, meson, ninja, a C++ compiler and
#   Luciole's libraries), then sets it as the file manager with Finder-style config, folder default, "Show in Folder" and
#   Open/Save dialogs (contrib/luciole). --remove-luciole puts everything back and deletes the build; --luciole-status shows it.
#   ./install.sh --login-screen     (or switch on "Login screen" in the graphical installer) replaces your display manager with
#   greetd and shows MacLock's lock screen as the login screen. Nothing changes until you reboot; --remove-login-screen undoes it.
#   See MacGreeter/README.md.
#
# Your settings (~/.config/macbar, macdock, macshell, macwidgets, ...) are never touched.
# Before replacing an existing install, the old one is saved to ~/.local/share/macshell/backups/ (last 3 kept).
#
# Options
#   -y, --yes             do not ask questions (answer yes)
#       --no-deps         skip the dependency check
#       --deps-only       only check / install dependencies, then stop
#       --no-services     do not enable system services (bluetooth, NetworkManager, power profiles, PipeWire)
#       --doctor          check the whole setup (environment, QML modules, services, wallpaper, shaders, Hyprland, the last
#                         start log) and explain problems
#       --deps            same as --deps-only
#       --deps-plan       print what the dependency step would install, as one line of JSON (used by the shell's Installer)
#       --no-start        do not offer to start MacShell at the end
#       --no-verify       start MacShell without waiting to see whether it stays up
#       --low-power       settings for older computers (no live window capture, no magnification, plain blur)
#       --no-autostart    do not touch the Hyprland config
#       --set-default-apps  open images in mac-preview and text files in mac-text (xdg-mime defaults; never done without this option)
#       --no-rules        do not add the Liquid Glass layer rules to the Hyprland config
#       --no-float        do not make all windows float by default (saved, so updates keep it)
#       --terminal-glass  Liquid Glass look for the terminal (kitty), no blur: see-through kitty, rounded edge, hairline, faint rim
#                         (saved, so updates keep it; --no-terminal-glass removes it again)
#       --glass-plugin    on top of the terminal glass: a small Hyprland plugin (built here against your Hyprland, needs cmake + g++)
#                         refracts the window edge like the Dock, still without blur. Never loaded for another Hyprland build
#                         (it would crash the session): then the plain terminal glass stays. Takes effect at the next login.
#                         --no-glass-plugin removes it again (saved, so updates keep it)
#       --channel CH      release (default: latest release, else the main branch) or main (always the newest commit)
#       --ref REF         install a specific tag / commit instead of the latest
#       --from-dir DIR    install from a local folder instead of downloading
#       --update          quiet update mode (used by macshell-update)
#       --uninstall       remove MacShell (settings are kept)
#       --no-lock         do not install MacLock
#       --login-screen    use MacLock as the login screen (greetd + MacGreeter; Arch only, asks for sudo, needs MacShell installed)
#       --remove-login-screen   put the previous display manager back and remove the login screen
#       --login-status    print the login screen's state as one line of JSON (used by the graphical installer)
#       --login-sync      refresh the wallpaper / picture / settings the login screen shows (no sudo)
#       --gui             use the graphical installer (MacInstaller): installs what it needs to run, then opens it
#       --no-gui          never offer the graphical installer
#       --check           only check whether a newer version exists (exit 0 = up to date, 10 = update available)
#       --local           install the local copy as it is, do not look for a newer version on GitHub
#       --auto-update     install a daily systemd user timer that updates MacShell + MacLock by itself
#       --no-auto-update  remove that timer
#   -h, --help
#
# Environment variables for the shell itself (icon theme, Qt platform, software rendering, ...) go in
#   ~/.config/macshell/env   (the installer creates it with comments; macshell-start reads it)
#
# Environment: MACSHELL_FROM_DIR (install from this folder instead of downloading: the graphical installer sets it),
#              MACSHELL_REPO (default 0-ss/MacShell), MACSHELL_BRANCH (default main), MACSHELL_CHANNEL, MACSHELL_DEST,
#              MACLOCK_DEST, GITHUB_TOKEN, MACSHELL_QMLCACHEGEN (path of Qt's qmlcachegen; empty = do not precompile)

set -euo pipefail

REPO="${MACSHELL_REPO:-0-ss/MacShell}"
BRANCH="${MACSHELL_BRANCH:-main}"
NAME="MacShell"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
DEST="${MACSHELL_DEST:-$CONFIG_HOME/quickshell/$NAME}"
LOCK_NAME="MacLock"
LOCK_DEST="${MACLOCK_DEST:-$CONFIG_HOME/quickshell/$LOCK_NAME}"
STATE_DIR="$DATA_HOME/macshell"
GUI_NAME="MacInstaller"
GUI_DEST="$STATE_DIR/$GUI_NAME"
GREETER_NAME="MacGreeter"                    # the login screen (a copy of MacLock's look + greetd); the source lives here, the system copy below
GREETER_DEST="$STATE_DIR/$GREETER_NAME"
GREETER_SYS="/usr/local/share/macshell-greeter"
GREETER_VAR="/var/lib/macshell-greeter"
LOGIN_ACTION=""   # setup | remove | status | sync
LUCIOLE_ACTION="" # install | remove | status (opt-in file manager, contrib/luciole)
BIN_DIR="$STATE_DIR/bin"
BACKUP_DIR="$STATE_DIR/backups"
HYPR_MAC_DIR="$CONFIG_HOME/hypr-macshell"
SCRIPTS_DIR="$HYPR_MAC_DIR/scripts"
APPS_DIR="$DATA_HOME/applications"
ICONS_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
FONTCONF_DIR="$CONFIG_HOME/fontconfig/conf.d"
SOUNDS_DIR="$DATA_HOME/sounds/macshell"
LINK_DIR="$HOME/.local/bin"
HYPR_DIR="$CONFIG_HOME/hypr"
KITTY_DIR="$CONFIG_HOME/kitty"
KGLASS_BEGIN="# >>> MacShell terminal glass (added by install.sh) >>>"
KGLASS_END="# <<< MacShell terminal glass <<<"
MARK_BEGIN="-- >>> MacShell (added by install.sh) >>>"
MARK_END="-- <<< MacShell <<<"
MACLUA_BEGIN="-- >>> MacShell module (added by install.sh) >>>"
MACLUA_END="-- <<< MacShell module <<<"
CONF_BEGIN="# >>> MacShell (added by install.sh) >>>"
CONF_END="# <<< MacShell <<<"

ENV_DIR="$CONFIG_HOME/macshell"
DOCTOR=0
GUI=""            # yes | no | "" (ask)
GUI_ASKED=0
GUI_SKIPPED_DEPS=0
DEPS_PLAN=0
NO_START=0
NO_VERIFY=0
LOW_POWER=0
MODE_FLAG=0       # a mode option was given (no menu)
ASSUME_YES=0
SKIP_DEPS=0
DEPS_ONLY=0
SKIP_SERVICES=0
SKIP_AUTOSTART=0
SKIP_RULES=0
SET_DEFAULT_APPS=0
SKIP_FLOAT=""
TERM_GLASS=""
GLASS_PLUGIN=""
SKIP_LOCK=0
CHECK_ONLY=0
LOCAL_ONLY=0
AUTO_UPDATE=""
BACKUP_TS=""
UPDATE_MODE=0
UPDATE_IN_PROGRESS=0   # 1 once an update has taken its backup and started writing (EXIT trap rolls back)
UPDATE_OK=0            # 1 only after the update finished and verified; anything else rolls back
UNINSTALL=0
REF=""
FROM_DIR=""
CHANNEL="${MACSHELL_CHANNEL:-}"
RESOLVED_ID=""
RESOLVED_TYPE=""
RESOLVED_VER=""     # the version number of RESOLVED_ID (e.g. 0.3.8), when known

# ───────────────────────── output helpers ─────────────────────────
if [ -t 1 ]; then B=$'\033[1m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; D=$'\033[2m'; N=$'\033[0m'; else B=""; G=""; Y=""; R=""; D=""; N=""; fi
say()  { printf '%s\n' "$*"; }
step() { printf '%s==>%s %s%s%s\n' "$G" "$N" "$B" "$*" "$N"; }
ok()   { printf '  %s✓%s %s\n' "$G" "$N" "$*"; }
warn() { printf '  %s!%s %s\n' "$Y" "$N" "$*" >&2; }
die()  { printf '%serror:%s %s\n' "$R" "$N" "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }
# sed -i that edits through a symlink (dotfile managers link hyprland.lua) instead of replacing it with a plain file
sedi() { sed -i --follow-symlinks "$@" 2>/dev/null || sed -i "$@"; }
# drop_block <file> <begin> <end>: deletes our block. If its end line is gone, nothing is changed: everything after the
# begin line would be deleted, the user's own lines too.
drop_block() {
    if ! B="$2" E="$3" awk '!o && index($0, ENVIRON["B"]) { o = 1; next } o && index($0, ENVIRON["E"]) { o = 0 } END { exit o }' "$1"; then
        warn "$1: the MacShell block has no end line, nothing changed. Delete the block by hand, it starts with: $2"
        return 1
    fi
    sedi "\|$2|,\|$3|d" "$1"
}
# "does this text match": a here-string, not a pipe. With pipefail, `cmd | grep -q` reports failure whenever grep quits
# early and cmd is killed by SIGPIPE, which made the installer claim that installed fonts were missing.
text_has() { grep -Eqi -- "$2" <<<"$1"; }
same_version() { [ "${1#v}" = "${2#v}" ]; }
# version helpers (0.3.7, v1.2, 1.0.0-rc1 ...)
is_ver() { [[ "${1:-}" =~ ^v?[0-9]+(\.[0-9]+)*([-+][0-9A-Za-z.+-]+)?$ ]]; }
ver_ge() { # ver_ge A B: is A the same as, or newer than, B?
    # The numeric core is compared component by component and a pre-release is older than its release: "sort -V"
    # sorts 1.0.0-rc1 AFTER 1.0.0, so the rc -> final upgrade was never offered (BUG-132).
    local a b ca cb pa pb x y xn yn
    a=$(norm_ver "$1"); b=$(norm_ver "$2")
    ca=${a%%[-+]*}; cb=${b%%[-+]*}
    case "$a" in
        *-*) pa=${a#*-}; pa=${pa%%+*} ;;             # pre-release; "+build" behind it is metadata
        *) pa="" ;;
    esac
    case "$b" in
        *-*) pb=${b#*-}; pb=${pb%%+*} ;;
        *) pb="" ;;
    esac
    while [ -n "$ca" ] || [ -n "$cb" ]; do
        x=${ca%%.*}; [ "$x" = "$ca" ] && ca="" || ca=${ca#*.}
        y=${cb%%.*}; [ "$y" = "$cb" ] && cb="" || cb=${cb#*.}
        case "$x" in ''|*[!0-9]*) x=0 ;; esac
        case "$y" in ''|*[!0-9]*) y=0 ;; esac
        [ "$((10#$x))" -gt "$((10#$y))" ] && return 0
        [ "$((10#$x))" -lt "$((10#$y))" ] && return 1
    done
    [ -z "$pa" ] && return 0                                # equal core, or a release against a pre-release
    [ -z "$pb" ] && return 1
    while :; do
        # more pre-release identifiers win: 1.0.0-alpha.1 is newer than 1.0.0-alpha
        [ -z "$pa" ] && [ -z "$pb" ] && return 0
        [ -z "$pa" ] && return 1
        [ -z "$pb" ] && return 0
        x=${pa%%.*}; [ "$x" = "$pa" ] && pa="" || pa=${pa#*.}
        y=${pb%%.*}; [ "$y" = "$pb" ] && pb="" || pb=${pb#*.}
        [ "$x" = "$y" ] && continue
        xn=1; yn=1
        case "$x" in ''|*[!0-9]*) xn=0 ;; esac             # numbers sort before words (semver)
        case "$y" in ''|*[!0-9]*) yn=0 ;; esac
        if [ "$xn" = 1 ] && [ "$yn" = 1 ]; then
            [ "$((10#$x))" -gt "$((10#$y))" ] && return 0
            return 1
        fi
        [ "$xn" = 1 ] && return 1
        [ "$yn" = 1 ] && return 0
        [ "$x" \< "$y" ] && return 1
        return 0
    done
}
norm_ver() { printf '%s' "${1:-}" | sed 's/^[vV]//' | tr -d '[:space:]'; }

# confirm "question" [default y|n]
confirm() {
    local def="${2:-y}" ans="" hint="[Y/n]"
    [ "$def" = n ] && hint="[y/N]"
    [ "$ASSUME_YES" = 1 ] && return 0
    if [ -r /dev/tty ] && [ -w /dev/tty ]; then
        printf '%s %s ' "$1" "$hint" >/dev/tty
        read -r ans </dev/tty || ans=""
    else
        ans=""
    fi
    case "${ans:-$def}" in [Yy]*) return 0 ;; *) return 1 ;; esac
}

usage() { sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; }

# ───────────────────────── arguments ─────────────────────────
while [ $# -gt 0 ]; do
    case "$1" in
        -y|--yes) ASSUME_YES=1 ;;
        --no-deps) SKIP_DEPS=1 ;;
        --deps-only|--deps) DEPS_ONLY=1; MODE_FLAG=1 ;;
        --deps-plan) DEPS_PLAN=1; SKIP_DEPS=1; ASSUME_YES=1; MODE_FLAG=1 ;;
        --no-start) NO_START=1 ;;
        --no-verify) NO_VERIFY=1 ;;
        --no-services) SKIP_SERVICES=1 ;;
        --doctor) DOCTOR=1; MODE_FLAG=1 ;;
        --low-power) LOW_POWER=1 ;;
        --no-autostart) SKIP_AUTOSTART=1 ;;
        --no-rules) SKIP_RULES=1 ;;
        --set-default-apps) SET_DEFAULT_APPS=1 ;;
        --no-lock) SKIP_LOCK=1 ;;
        --login-screen) LOGIN_ACTION=setup; SKIP_DEPS=1; MODE_FLAG=1 ;;
        --remove-login-screen) LOGIN_ACTION=remove; SKIP_DEPS=1; MODE_FLAG=1 ;;
        --login-status) LOGIN_ACTION=status; SKIP_DEPS=1; ASSUME_YES=1; MODE_FLAG=1 ;;
        --login-sync) LOGIN_ACTION=sync; SKIP_DEPS=1; ASSUME_YES=1; MODE_FLAG=1 ;;
        --luciole) LUCIOLE_ACTION=install; SKIP_DEPS=1; MODE_FLAG=1 ;;
        --remove-luciole) LUCIOLE_ACTION=remove; SKIP_DEPS=1; MODE_FLAG=1 ;;
        --luciole-status) LUCIOLE_ACTION=status; SKIP_DEPS=1; MODE_FLAG=1 ;;
        --gui) GUI=yes; MODE_FLAG=1 ;;
        --no-gui) GUI=no ;;
        --check) CHECK_ONLY=1; SKIP_DEPS=1; MODE_FLAG=1 ;;
        --local) LOCAL_ONLY=1; MODE_FLAG=1 ;;
        --auto-update) AUTO_UPDATE=yes ;;
        --no-auto-update) AUTO_UPDATE=no ;;
        --update) UPDATE_MODE=1; SKIP_AUTOSTART=1; SKIP_SERVICES=1; ASSUME_YES=1; MODE_FLAG=1 ;;
        --uninstall) UNINSTALL=1; MODE_FLAG=1 ;;
        --channel) CHANNEL="${2:-}"; shift ;;
        --ref) REF="${2:-}"; MODE_FLAG=1; shift ;;
        --from-dir) FROM_DIR="${2:-}"; MODE_FLAG=1; shift ;;
        --resolved-id) RESOLVED_ID="${2:-}"; shift ;;
        --resolved-type) RESOLVED_TYPE="${2:-}"; shift ;;
        -h|--help) usage; exit 0 ;;
        --no-float) SKIP_FLOAT=1 ;;
        --terminal-glass) TERM_GLASS=1 ;;
        --no-terminal-glass) TERM_GLASS=0 ;;
        --glass-plugin) GLASS_PLUGIN=1; TERM_GLASS=1 ;;
        --no-glass-plugin) GLASS_PLUGIN=0 ;;
        *) die "unknown option: $1 (try --help)" ;;
    esac
    shift
done

# set by the macshell-installer launcher: install from the clone it was started from (if that folder still exists)
if [ -z "$FROM_DIR" ] && [ -n "${MACSHELL_FROM_DIR:-}" ] && [ -d "$MACSHELL_FROM_DIR" ]; then FROM_DIR="$MACSHELL_FROM_DIR"; fi

state_get() { [ -f "$STATE_DIR/state.env" ] && sed -n "s/^$1=//p" "$STATE_DIR/state.env" | head -n1 || true; }
[ -n "$CHANNEL" ] || CHANNEL="$(state_get channel_pref)"
[ -n "$CHANNEL" ] || CHANNEL="release"
case "$CHANNEL" in release|main) ;; *) die "--channel must be 'release' or 'main'" ;; esac
# floating windows: an explicit --no-float wins, otherwise keep what was saved by a previous install
if [ -z "$SKIP_FLOAT" ]; then
    [ "$(state_get float)" = off ] && SKIP_FLOAT=1 || SKIP_FLOAT=0
fi
# terminal glass is opt-in: only an explicit --terminal-glass (now or in an earlier install) turns it on
GLASS_ASKED=$TERM_GLASS
if [ -z "$TERM_GLASS" ]; then
    [ "$(state_get terminal_glass)" = on ] && TERM_GLASS=1 || TERM_GLASS=0
fi
# the plugin is opt-in on top of the terminal glass (kitty has to be see-through for it)
if [ -z "$GLASS_PLUGIN" ]; then
    [ "$(state_get glass_plugin)" = on ] && GLASS_PLUGIN=1 || GLASS_PLUGIN=0
fi
[ "$TERM_GLASS" = 1 ] || GLASS_PLUGIN=0

[ "$(id -u)" -eq 0 ] && warn "running as root: MacShell is installed per user, run this as your normal user instead."

# ───────────────────────── automatic updates (systemd user timer) ─────────────────────────
UNIT_DIR="$CONFIG_HOME/systemd/user"

remove_auto_update() {
    have systemctl && systemctl --user disable --now macshell-update.timer >/dev/null 2>&1 || true
    rm -f "$UNIT_DIR/macshell-update.timer" "$UNIT_DIR/macshell-update.service"
    have systemctl && systemctl --user daemon-reload >/dev/null 2>&1 || true
    [ "${1:-}" = quiet ] || ok "automatic updates removed"
}

setup_auto_update() {
    if ! have systemctl || ! systemctl --user show-environment >/dev/null 2>&1; then
        warn "systemd user session not available: automatic updates were not set up (run 'macshell-update update' by hand)"
        return 0
    fi
    mkdir -p "$UNIT_DIR"
    local upd="\"$BIN_DIR/macshell-update\" update --yes --notify"
    [ -x "$BIN_DIR/macshell-update" ] || upd="\"$BIN_DIR/macshell-install\" --update"
    cat > "$UNIT_DIR/macshell-update.service" <<UNIT
[Unit]
Description=Update MacShell and MacLock from GitHub
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=$upd
UNIT
    cat > "$UNIT_DIR/macshell-update.timer" <<UNIT
[Unit]
Description=Check for MacShell updates daily

[Timer]
OnCalendar=daily
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
UNIT
    systemctl --user daemon-reload
    if systemctl --user enable --now macshell-update.timer >/dev/null 2>&1; then
        ok "automatic updates on (daily): systemctl --user list-timers macshell-update.timer"
    else
        warn "could not enable macshell-update.timer"
    fi
}

# ───────────────────────── uninstall ─────────────────────────
remove_hypr_blocks() {
    local f="$HYPR_DIR/hyprland.lua"
    [ -f "$f" ] && grep -qF -- "$MARK_BEGIN" "$f" && { drop_block "$f" "$MARK_BEGIN" "$MARK_END" && ok "removed the MacShell block from $f"; }
    f="$HYPR_DIR/macshell.lua"
    if [ -f "$f" ] && grep -qF -- "$MACLUA_BEGIN" "$f"; then
        if [ -f "$f.macshell-backup" ]; then mv -f "$f.macshell-backup" "$f"; else rm -f "$f"; fi
        ok "removed the generated MacShell module from $f"
    fi
    f="$HYPR_DIR/hyprland.conf"
    [ -f "$f" ] && grep -qF -- "$CONF_BEGIN" "$f" && { drop_block "$f" "$CONF_BEGIN" "$CONF_END" && ok "removed the MacShell block from $f"; }
    return 0
}

# the glow rim and its no_glow window rule are 0.57 features; an older Hyprland stops at the unknown key
glass_capable() {
    local min
    GLASS_HYPR=$(hyprland_version); min="${GLASS_HYPR#*.}"; min="${min%%.*}"
    [ "${GLASS_HYPR%%.*}" = 0 ] && [ "$min" -ge 57 ] 2>/dev/null || [ "${GLASS_HYPR%%.*}" -ge 1 ] 2>/dev/null
}

# kitty only has to be see-through for the glass: a small snippet, included at the end of kitty.conf so it wins
terminal_glass_kitty() {
    local conf="$KITTY_DIR/kitty.conf" snip="$KITTY_DIR/macshell-glass.conf"
    if [ "$TERM_GLASS" = 1 ]; then
        mkdir -p "$KITTY_DIR"
        cat > "$snip" <<'KITTY_GLASS'
# MacShell terminal glass, written by install.sh. Turn it off with: macshell-install --no-terminal-glass
# No blur: the wallpaper shines through the window, Hyprland draws the glass edge (see macshell.lua).
background_opacity 0.7
KITTY_GLASS
        if ! grep -qF -- "$KGLASS_BEGIN" "$conf" 2>/dev/null; then
            # the begin line notes what the removal has to undo, so the file comes back byte for byte
            local note=""
            if [ ! -e "$conf" ]; then note=" new file"
            elif [ -n "$(tail -c1 "$conf")" ]; then note=" newline added"; echo >> "$conf"; fi
            printf '%s%s\ninclude macshell-glass.conf\n%s\n' "$KGLASS_BEGIN" "$note" "$KGLASS_END" >> "$conf"
        fi
        ok "terminal glass for kitty -> $snip (new kitty windows pick it up)"
    else
        if [ -f "$conf" ] && grep -qF -- "$KGLASS_BEGIN" "$conf"; then
            local mark last
            mark=$(grep -F -- "$KGLASS_BEGIN" "$conf" | head -n 1); last=$(tail -n 1 "$conf")
            drop_block "$conf" "$KGLASS_BEGIN" "$KGLASS_END" || return 0
            case "$mark" in
                *" newline added") [ "$last" = "$KGLASS_END" ] && truncate -s -1 "$conf" ;;   # nothing was added after the block
                *" new file") [ -s "$conf" ] || rm -f "$conf" ;;
            esac
            ok "removed the terminal glass from $conf"
        fi
        rm -f "$snip"
    fi
    return 0
}

# the glass plugin: source + build script go to ~/.local/share/macshell/glass-plugin, built against the installed Hyprland.
# Nothing is loaded here (a live session is never touched): the autostart runs  macshell-glass-plugin load  at the next login.
GLASS_PLUGIN_HOME="$STATE_DIR/glass-plugin"
install_glass_plugin() { # install_glass_plugin <source root>
    local src="$1/contrib/hypr-terminal-glass" tool="$BIN_DIR/macshell-glass-plugin"
    if [ ! -f "$src/CMakeLists.txt" ]; then warn "no contrib/hypr-terminal-glass in the source: glass plugin skipped (blur-free terminal glass stays)"; return 0; fi
    mkdir -p "$GLASS_PLUGIN_HOME/src" "$BIN_DIR" "$LINK_DIR"
    cp -Rf "$src/CMakeLists.txt" "$src/src" "$GLASS_PLUGIN_HOME/src/"
    cp -f "$src/macshell-glass-plugin" "$tool.new" && chmod +x "$tool.new" && mv -f "$tool.new" "$tool" && ln -sf "$tool" "$LINK_DIR/macshell-glass-plugin"
    ok "glass plugin tool -> $LINK_DIR/macshell-glass-plugin"
    if MACSHELL_GLASS_HOME="$GLASS_PLUGIN_HOME" "$tool" check >/dev/null 2>&1; then
        ok "glass plugin is built for this Hyprland"
    elif MACSHELL_GLASS_HOME="$GLASS_PLUGIN_HOME" "$tool" build >/dev/null 2>&1; then
        ok "glass plugin built against this Hyprland (loads at the next login)"
    else
        warn "glass plugin could not be built (needs cmake, g++ and the Hyprland headers; details: macshell-glass-plugin status): the blur-free terminal glass stays, the plugin retries at the next login"
    fi
    return 0
}
remove_glass_plugin() {
    [ -d "$GLASS_PLUGIN_HOME" ] || [ -e "$LINK_DIR/macshell-glass-plugin" ] || return 0
    rm -rf "$GLASS_PLUGIN_HOME"; rm -f "$LINK_DIR/macshell-glass-plugin" "$BIN_DIR/macshell-glass-plugin"
    ok "removed the glass plugin (a session that already loaded it keeps it until the next login)"
}

remove_sleep_lock_hook() { # take MacLock out of ~/.config/hypr/hypridle.conf again (BUG-211)
    # Without this, uninstalling left  before_sleep_cmd = sh "…/MacLock/lock-via-ipc.sh"  and  inhibit_sleep = 3  in
    # hypridle.conf pointing at the removed MacLock: every suspend was delayed 5 s and the session stayed unlocked.
    local f="$HYPR_DIR/hypridle.conf"
    [ -f "$f" ] || return 0
    grep -q 'MacLock/lock-via-ipc' "$f" 2>/dev/null || return 0
    if have python3; then
        if python3 - "$f" <<'PY'
import os
import re
import sys

path = sys.argv[1]
ours = "MacLock/lock-via-ipc"
HOOK = re.compile(r"^(\s*before_sleep_cmd\s*=\s*)(.*?)(\s+#.*)?$")


def split_commands(value):
    """Split a hook on ';' and ',' but never inside quotes: sh "a; b" stays one command."""
    parts, current, quote = [], "", ""
    for char in value:
        if quote:
            current += char
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
            current += char
        elif char in ";,":
            parts.append(current)
            current = ""
        else:
            current += char
    parts.append(current)
    return parts


with open(path, "r", encoding="utf-8") as handle:
    lines = handle.read().splitlines()
kept = []
changed = False
for line in lines:
    stripped = line.strip()
    match = HOOK.match(line) if "before_sleep_cmd" in line else None
    # the hook enable-sleep-lock.sh extended: drop our command, keep the user's own hook
    if match and ours in match.group(2):
        head, value, suffix = match.group(1), match.group(2), match.group(3) or ""
        rest = [part.strip() for part in split_commands(value)]
        rest = [part for part in rest if part and ours not in part]
        changed = True
        if not rest:
            continue
        separator = "; " if ";" in value else ", "
        line = head + separator.join(rest) + suffix
    # inhibit_sleep = 3 only exists here to wait for our lock before suspending
    elif stripped.startswith("inhibit_sleep") and "=" in stripped:
        value = stripped.split("=", 1)[1].split("#", 1)[0].strip()
        if value == "3":
            changed = True
            continue
    kept.append(line)
if not changed:
    raise SystemExit(0)
tmp = path + ".macshell-new"
with open(tmp, "w", encoding="utf-8") as handle:
    handle.write("\n".join(kept) + "\n")
if os.path.exists(path):
    os.chmod(tmp, os.stat(path).st_mode & 0o7777)
os.replace(tmp, path)
PY
        then ok "removed MacLock's sleep hook from $f (suspend works as before)"
        else warn "could not edit $f: remove the MacLock before_sleep_cmd hook and inhibit_sleep = 3 by hand"
        fi
    else
        warn "python3 is missing: remove the MacLock before_sleep_cmd hook and inhibit_sleep = 3 from $f by hand"
    fi
    return 0
}

do_uninstall() {
    step "Uninstalling MacShell"
    if [ -d "$DEST" ]; then
        ts=$(date +%Y%m%d-%H%M%S); mkdir -p "$BACKUP_DIR/$ts"
        mv "$DEST" "$BACKUP_DIR/$ts/$NAME"; ok "moved $DEST to $BACKUP_DIR/$ts/"
    else
        warn "$DEST does not exist"
    fi
    if [ -d "$LOCK_DEST" ]; then
        ts=${ts:-$(date +%Y%m%d-%H%M%S)}; mkdir -p "$BACKUP_DIR/$ts"
        mv "$LOCK_DEST" "$BACKUP_DIR/$ts/$LOCK_NAME"; ok "moved $LOCK_DEST to $BACKUP_DIR/$ts/"
    fi
    remove_auto_update quiet
    # the watcher for the VPN exceptions of Steam games (assets/steam-vpn.py writes this unit)
    if [ -f "$UNIT_DIR/macshell-steam-vpn.service" ]; then
        systemctl --user disable --now macshell-steam-vpn.service >/dev/null 2>&1 || true
        rm -f "$UNIT_DIR/macshell-steam-vpn.service"
    fi
    remove_hypr_blocks
    remove_sleep_lock_hook
    TERM_GLASS=0 terminal_glass_kitty
    remove_glass_plugin
    if [ -f "$GREETER_SYS/shell.qml" ]; then
        warn "the login screen is still set up: run  macshell-install --remove-login-screen  first if you want your old login screen back"
    fi
    rm -rf "$GREETER_DEST"; rm -f "$LINK_DIR/macshell-greeter-sync" "$BIN_DIR/macshell-greeter-sync"
    rm -rf "$STATE_DIR/MacPreview" "$STATE_DIR/MacText" "$STATE_DIR/mac-apps.stamp"
    rm -f "$LINK_DIR/mac-preview" "$LINK_DIR/mac-text" "$BIN_DIR/mac-preview" "$BIN_DIR/mac-text" "$APPS_DIR/macshell-preview.desktop" "$APPS_DIR/macshell-text.desktop" "$ICONS_DIR/macshell-preview.svg" "$ICONS_DIR/macshell-text.svg"
    rm -rf "$GUI_DEST"; rm -f "$LINK_DIR/macshell-installer" "$BIN_DIR/macshell-installer" "$APPS_DIR/macshell-installer.desktop"
    rm -f "$LINK_DIR/mac-app-installer" "$APPS_DIR/macshell-app-installer.desktop"
    rm -f "$LINK_DIR/macshell-update" "$LINK_DIR/macshell-start" "$BIN_DIR/macshell-update" "$BIN_DIR/macshell-start" "$STATE_DIR/state.env"
    ok "removed the update and start tools"
    say "Your settings were kept (~/.config/macbar, macdock, macshell, macwidgets). The helper tree stays in $HYPR_MAC_DIR (remove it by hand if you like)."
    say "If you added them yourself, remove the MacShell autostart and the MacLock lock keybind from your Hyprland config."
    exit 0
}
[ "$UNINSTALL" = 1 ] && do_uninstall

# ───────────────────────── dependencies ─────────────────────────
# command:arch-package:what-for   (a check by command name; package names are Arch names, translated per distro below)
REQUIRED=(
    "qs:quickshell:the shell runtime (needs the Hyprland, Screencopy, PipeWire, UPower, Mpris and Notifications modules)"
    "hyprctl:hyprland:the compositor (0.55+ with a Lua config)"
    "curl:curl:weather, update checks, downloads"
    "tar:tar:unpacking downloads"
    "xdg-open:xdg-utils:opening files and links"
)
OPTIONAL=(
    "pw-play:pipewire:UI sound effects"
    "wpctl:wireplumber:audio device routing"
    "pactl:pipewire-pulse:volume and audio devices (PulseAudio compatibility)"
    "qsb:qt6-shadertools:recompiling the Liquid Glass shader (precompiled .qsb files are shipped)"
    "wl-copy:wl-clipboard:clipboard"
    "cliphist:cliphist:clipboard history"
    "grim:grim:screenshots"
    "slurp:slurp:screenshot region picker"
    "wf-recorder:wf-recorder:screen recording"
    "hyprpicker:hyprpicker:color picker"
    "nmcli:networkmanager:Wi-Fi in Control Center"
    "bluetoothctl:bluez-utils:Bluetooth (also needs the bluetooth service, enabled below)"
    "rfkill:util-linux:Bluetooth / Airplane Mode (unblocking the adapter)"
    "brightnessctl:brightnessctl:display brightness"
    "playerctl:playerctl:media keys (play / pause / next / previous)"
    "powerprofilesctl:power-profiles-daemon:power profiles / Game Mode"
    "inotifywait:inotify-tools:live wallpaper watching, Trash watching"
    "hyprsunset:hyprsunset:Night Shift"
    "notify-send:libnotify:notifications from scripts, update notices"
    "awww:awww:setting the wallpaper"
    "mpvpaper:mpvpaper:animated (video) wallpapers"
    "ffmpeg:ffmpeg:video wallpaper thumbnails, animated album artwork and previews"
    "python3:python:AirDrop, sound generation, system monitor, animated album artwork and audio controls"
    "zenity:zenity:file pickers (image widgets, Settings folders)"
    "magick:imagemagick:profile picture conversion"
    "fastfetch:fastfetch:About This Linux"
    "rsync:rsync:faster, safer file sync in the installer"
    "jq:jq:wallpaper helpers (reading the dock / shell settings)"
    "kitty:kitty:the default terminal"
    "hypridle:hypridle:lock on idle (optional)"
    "cmake:cmake:building mac-preview and mac-text"
    "g++:gcc:building mac-preview and mac-text"
    "wtype:wtype:menu bar keyboard shortcuts in browsers and apps"
)
# libraries / fonts / packages without a command to test: arch-package:what-for   (a|b = first one the repositories have)
LIBS=(
    "qt6-declarative:Qt Quick (QML)"
    "qt6-wayland:Qt Wayland support"
    "qt6-svg:SVG app icons"
    "qt6-base:Qt headers (building mac-preview and mac-text)"
    "qt6-shadertools:shader tools"
    "qt6-multimedia-ffmpeg|qt6-multimedia:QtMultimedia (video wallpapers; MacShell and MacLock fail to load without it)"
    "upower:battery and power status (Quickshell UPower)"
    "inter-font|ttf-inter:the Inter font"
    "noto-fonts:fallback fonts"
    "noto-fonts-emoji:emoji font"
    "papirus-icon-theme:an icon theme for app icons"
    "mesa:OpenGL drivers (Qt Quick draws with OpenGL; needed on every GPU)"
    "xdg-desktop-portal-hyprland:screen sharing and screenshots through portals"
    "polkit:privilege prompts"
)
LIBS_LOCK=(
    "hyprlock:the PAM stack MacLock checks passwords with (/etc/pam.d/hyprlock)"
)

# Debian/Ubuntu ship Qt split into many packages: the QML modules and plugins MacShell imports
APT_QT_PKGS=(
    qt6-wayland qt6-svg-plugins
    qml6-module-qtquick qml6-module-qtquick-controls qml6-module-qtquick-layouts
    qml6-module-qtquick-effects qml6-module-qtquick-window qml6-module-qtquick-templates
    qml6-module-qtqml qml6-module-qtqml-workerscript qml6-module-qtcore qml6-module-qtmultimedia
)

PM=""            # pacman | dnf | apt
SUDO=""
CAN_INSTALL=1
detect_pm() {
    if have pacman; then PM=pacman
    elif have dnf; then PM=dnf
    elif have apt-get; then PM=apt
    fi
    SUDO=""
    if [ "$(id -u)" -ne 0 ]; then
        if have sudo; then SUDO="sudo"; elif have doas; then SUDO="doas"; fi
        # unattended updates (systemd timer) cannot type a password: only install when sudo works without one
        if [ "$UPDATE_MODE" = 1 ]; then
            if [ "$SUDO" = sudo ] && sudo -n true >/dev/null 2>&1; then SUDO="sudo -n"; else CAN_INSTALL=0; fi
        fi
    fi
}

# arch package name(s) -> package name(s) for this distro, alternatives separated by "|" ("" = unknown, skipped)
pkg_for() {
    local p="$1"
    case "$PM" in
        pacman) printf '%s' "$p" ;;
        dnf) case "$p" in
                pipewire) echo pipewire-utils ;; pipewire-pulse) echo pipewire-pulseaudio ;;
                qt6-shadertools) echo qt6-qtshadertools ;; qt6-declarative) echo qt6-qtdeclarative ;;
                "qt6-multimedia-ffmpeg|qt6-multimedia") echo qt6-qtmultimedia ;;
                qt6-wayland) echo qt6-qtwayland ;; qt6-svg) echo qt6-qtsvg ;; qt6-base) echo qt6-qtbase-devel ;; gcc) echo gcc-c++ ;; networkmanager) echo NetworkManager ;;
                bluez-utils) echo bluez ;; "inter-font|ttf-inter") echo rsms-inter-fonts ;;
                noto-fonts) echo google-noto-sans-fonts ;; noto-fonts-emoji) echo "google-noto-color-emoji-fonts|google-noto-emoji-fonts" ;;
                imagemagick) echo ImageMagick ;; python) echo python3 ;; awww|mpvpaper|cliphist) echo "$p" ;; *) printf '%s' "${p%%|*}" ;;
             esac ;;
        apt) case "$p" in
                pipewire) echo pipewire-bin ;; pipewire-pulse) echo pipewire-pulse ;; qt6-shadertools) echo qt6-shader-baker ;;
                "qt6-multimedia-ffmpeg|qt6-multimedia") echo qml6-module-qtmultimedia ;;
                networkmanager) echo network-manager ;; bluez-utils) echo bluez ;; libnotify) echo libnotify-bin ;;
                "inter-font|ttf-inter") echo fonts-inter ;; noto-fonts) echo fonts-noto-core ;;
                noto-fonts-emoji) echo fonts-noto-color-emoji ;; python) echo python3 ;; qt6-base) echo qt6-base-dev ;; gcc) echo g++ ;; qt6-declarative|qt6-wayland|qt6-svg) echo "" ;;
                *) printf '%s' "${p%%|*}" ;;
             esac ;;
    esac
}
pkg_installed() { # distro package name
    case "$PM" in
        pacman) pacman -Qq "$1" >/dev/null 2>&1 ;;
        dnf) rpm -q "$1" >/dev/null 2>&1 ;;
        apt) dpkg -s "$1" >/dev/null 2>&1 ;;
        *) return 1 ;;
    esac
}
pkg_available() { # in the distro's repositories?
    case "$PM" in
        pacman) pacman -Si "$1" >/dev/null 2>&1 ;;
        dnf) dnf -q info "$1" >/dev/null 2>&1 ;;
        apt) apt-cache show "$1" >/dev/null 2>&1 ;;
        *) return 1 ;;
    esac
}
# first alternative of "a|b" that is installed / available (empty if none)
first_installed() { local a; IFS='|' read -ra alts <<<"$1"; for a in "${alts[@]}"; do pkg_installed "$a" && { printf '%s' "$a"; return 0; }; done; return 1; }
first_available() { local a; IFS='|' read -ra alts <<<"$1"; for a in "${alts[@]}"; do pkg_available "$a" && { printf '%s' "$a"; return 0; }; done; return 1; }

APT_UPDATED=0
install_packages() { # install_packages <distro package names...>
    [ "$#" -gt 0 ] || return 0
    if [ "$CAN_INSTALL" != 1 ]; then
        warn "cannot ask for a password in an unattended update; install these yourself: $*"; return 1
    fi
    if [ -z "$SUDO" ] && [ "$(id -u)" -ne 0 ]; then
        warn "no sudo/doas found: install these yourself: $*"; return 1
    fi
    case "$PM" in
        pacman) $SUDO pacman -S --needed --noconfirm "$@" ;;
        dnf)    $SUDO dnf install -y "$@" ;;
        apt)
            # package lists on a fresh system are often empty or stale: refresh them once
            if [ "$APT_UPDATED" != 1 ]; then $SUDO apt-get update || true; APT_UPDATED=1; fi
            $SUDO apt-get install -y "$@" ;;
    esac
}

# Arch: which packages you already have would installing "$@" upgrade as well? (a partial upgrade, which Arch does not
# support: it is the usual reason a package installs fine and the shell then fails with a library error)
pacman_upgrades() {
    [ "$PM" = pacman ] || return 0
    local out n
    out=$(pacman -S --needed --print --print-format '%n' "$@" 2>/dev/null) || return 0
    while IFS= read -r n; do
        if [ -n "$n" ] && pacman -Qq "$n" >/dev/null 2>&1; then printf '%s\n' "$n"; fi
    done <<<"$out"
    return 0
}
offer_full_upgrade() { # offer_full_upgrade <packages about to be installed>
    [ "$PM" = pacman ] || return 0
    local upg; upg=$(pacman_upgrades "$@")
    [ -n "$upg" ] || return 0
    warn "installing these would also upgrade packages you already have ($(printf '%s' "$upg" | tr '\n' ' ')): Arch does not support partial upgrades"
    if [ "$ASSUME_YES" != 1 ] && [ "$UPDATE_MODE" != 1 ] && confirm "Run a full system upgrade first (pacman -Syu)?" y; then
        $SUDO pacman -Syu || warn "the system upgrade did not finish: continuing anyway"
    else
        say "  Continuing without a full upgrade. If a package then fails to install or the shell fails to start, run: sudo pacman -Syu"
    fi
    return 0
}

# On Arch: build yay-bin from the AUR so packages that are not in the official repositories (awww, mpvpaper, sometimes
# quickshell) can be installed too.
AUR_HELPER=""
find_aur_helper() { AUR_HELPER=""; if have yay; then AUR_HELPER=yay; elif have paru; then AUR_HELPER=paru; fi; }
bootstrap_aur_helper() {
    [ "$PM" = pacman ] && [ "$(id -u)" -ne 0 ] && [ "$CAN_INSTALL" = 1 ] || return 1
    [ "$UPDATE_MODE" = 1 ] && return 1          # never build an AUR helper unattended
    confirm "No AUR helper found. Install yay (built from the AUR) to get packages that are not in the official repositories?" y || return 1
    install_packages git base-devel || return 1
    local tmp; tmp=$(mktemp -d)
    if git clone --depth 1 https://aur.archlinux.org/yay-bin.git "$tmp/yay-bin" >/dev/null 2>&1 \
       && (cd "$tmp/yay-bin" && makepkg -si --noconfirm); then
        rm -rf "$tmp"; ok "yay installed"; find_aur_helper; return 0
    fi
    rm -rf "$tmp"; warn "could not build yay"; return 1
}

# quickshell (and a few others) are not in every repository: try an AUR helper / the Fedora COPR
MANUAL_LIST=()
install_extra_sources() {
    local missing=("$@") p
    [ "${#missing[@]}" -gt 0 ] || return 0
    case "$PM" in
        pacman)
            find_aur_helper
            [ -n "$AUR_HELPER" ] || bootstrap_aur_helper || true
            if [ -n "$AUR_HELPER" ] && [ "$CAN_INSTALL" = 1 ]; then
                for p in "${missing[@]}"; do
                    say "  $p is not in the official repositories: trying the AUR ($AUR_HELPER)"
                    "$AUR_HELPER" -S --needed --noconfirm "$p" || { warn "could not install $p from the AUR"; MANUAL_LIST+=("$p"); }
                done
            else
                warn "not in the official repositories: ${missing[*]} (install an AUR helper such as yay, then: yay -S ${missing[*]})"
                MANUAL_LIST+=("${missing[@]}")
            fi ;;
        dnf)
            if [ "$CAN_INSTALL" = 1 ] && grep -qx quickshell <<< "$(printf '%s\n' "${missing[@]}")"; then
                say "  quickshell: enabling the errornospam/quickshell COPR"
                $SUDO dnf copr enable -y errornospam/quickshell && $SUDO dnf install -y quickshell || { warn "could not install quickshell"; MANUAL_LIST+=(quickshell); }
                missing=("${missing[@]/quickshell}")
            fi
            for p in "${missing[@]}"; do [ -n "$p" ] && MANUAL_LIST+=("$p"); done
            grep -qx hyprland <<< "$(printf '%s\n' "${missing[@]}")" && warn "hyprland is not in your repositories: see https://wiki.hyprland.org"
            ;;
        apt)
            warn "not in the enabled Debian/Ubuntu repositories: ${missing[*]}"
            if grep -qs '^ID=debian' /etc/os-release; then
                say "  On Debian 13 (trixie) Hyprland and Quickshell are in trixie-backports. Enable it, then install them:"
                say "      echo 'deb http://deb.debian.org/debian trixie-backports main' | sudo tee /etc/apt/sources.list.d/backports.list"
                say "      sudo apt update && sudo apt install -t trixie-backports hyprland quickshell"
                say "  Details: docs/DEBIAN.md"
            else
                say "  Build them from source: https://quickshell.org and https://wiki.hyprland.org"
            fi
            MANUAL_LIST+=("${missing[@]}") ;;
    esac
}

# Video wallpapers need mpvpaper (+ ffmpeg for thumbnails). check_deps already tries to install it; this makes sure it
# is not silently skipped, and says exactly what to run when the package manager cannot provide it.
ensure_mpvpaper() {
    have mpvpaper && return 0
    [ -n "$PM" ] || { warn "mpvpaper is missing: video wallpapers need it"; return 0; }
    local failed=0 m
    for m in "${MANUAL_LIST[@]:-}"; do [ "$m" = mpvpaper ] && failed=1; done
    if [ "$failed" = 0 ] && [ "$CAN_INSTALL" = 1 ] && confirm "Install mpvpaper now (needed for video wallpapers)?" y; then
        if pick=$(first_available mpvpaper); then install_packages "$pick" || true
        else install_extra_sources mpvpaper; fi
    fi
    if have mpvpaper; then ok "mpvpaper installed"; return 0; fi
    case "$PM" in
        pacman) warn "mpvpaper is not installed: video wallpapers will not work. Run:  yay -S mpvpaper   (or paru -S mpvpaper)" ;;
        dnf)    warn "mpvpaper is not installed: video wallpapers will not work. It is not in the Fedora repositories: build it from https://github.com/GhostNaN/mpvpaper" ;;
        *)      warn "mpvpaper is not installed: video wallpapers will not work. Install it with your package manager or build it from https://github.com/GhostNaN/mpvpaper" ;;
    esac
}

# A command can be installed without being in PATH (qsb lives in /usr/lib/qt6/bin): ask find_qsb, not PATH
have_cmd() { if [ "$1" = qsb ]; then find_qsb >/dev/null 2>&1; else have "$1"; fi; }

# Fonts: is the Inter family known to fontconfig? (pipe-free: see text_has)
has_inter_font() {
    have fc-list || return 1
    local out; out=$(fc-list : family 2>/dev/null) || true
    grep -Eqi -- '(^|,)[[:space:]]*Inter([[:space:]]+(Variable|Display|Tight))*[[:space:]]*(,|$)' <<<"$out"
}

# QML modules the shell imports. A missing one makes Quickshell refuse to load the whole config, which shows up as
# "MacShell is crashing on launch". module-folder:arch-package(s)
QML_MODULES=(
    "QtMultimedia:qt6-multimedia-ffmpeg|qt6-multimedia"
    "QtQuick/Effects:qt6-declarative"
    "QtQuick/Controls:qt6-declarative"
    "QtQuick/Shapes:qt6-declarative"
    "Quickshell/Io:quickshell"
    "Quickshell/Wayland:quickshell"
    "Quickshell/Hyprland:quickshell"
    "Quickshell/Services/UPower:quickshell"
    "Quickshell/Services/Mpris:quickshell"
    "Quickshell/Services/Pipewire:quickshell"
    "Quickshell/Services/Notifications:quickshell"
    "Quickshell/Services/SystemTray:quickshell"
)
QML_DIRS=()
qml_dirs() {
    [ "${#QML_DIRS[@]}" -eq 0 ] || return 0
    local q out d
    for q in qtpaths6 qtpaths-qt6 qmake6 qmake-qt6; do
        have "$q" || continue
        case "$q" in
            qtpaths*) out=$("$q" --query QT_INSTALL_QML 2>/dev/null || true) ;;
            *)        out=$("$q" -query QT_INSTALL_QML 2>/dev/null || true) ;;
        esac
        if [ -n "$out" ] && [ -d "$out" ]; then QML_DIRS+=("$out"); fi
    done
    for d in /usr/lib/qt6/qml /usr/lib64/qt6/qml /usr/lib/qt/qml /usr/lib/*/qt6/qml /usr/local/lib/qt6/qml /usr/local/lib64/qt6/qml; do
        if [ -d "$d" ]; then QML_DIRS+=("$d"); fi
    done
    local IFS=:
    for d in ${QML_IMPORT_PATH:-} ${QML2_IMPORT_PATH:-}; do
        if [ -n "$d" ] && [ -d "$d" ]; then QML_DIRS+=("$d"); fi
    done
    return 0
}
qml_module_present() { # qml_module_present QtQuick/Effects
    local d; qml_dirs
    for d in "${QML_DIRS[@]}"; do [ -d "$d/$1" ] && return 0; done
    return 1
}
missing_qml_modules() { # prints "module:package" for every module that is not there
    local entry mod
    for entry in "${QML_MODULES[@]}"; do
        mod="${entry%%:*}"
        qml_module_present "$mod" || printf '%s\n' "$entry"
    done
    return 0
}
describe_missing_qml() { # describe_missing_qml <module:package>
    local mod="${1%%:*}" pkg="${1#*:}" dp
    if [ "$pkg" = quickshell ]; then
        printf '%s (your Quickshell build lacks it: install the complete quickshell package, not a trimmed build)' "$mod"
    else
        dp=$(pkg_for "$pkg" 2>/dev/null || true); dp="${dp:-$pkg}"
        printf '%s (install %s)' "$mod" "${dp%%|*}"
    fi
}

# What the dependency step would do, as one JSON line (the shell's Installer app reads it). Nothing is installed.
json_arr() { local out="" a; for a in "$@"; do [ -n "$a" ] || continue; out="$out${out:+,}\"$a\""; done; printf '[%s]' "$out"; }
run_deps_plan() {
    detect_pm
    if [ "$PM" != pacman ]; then
        printf '{"pacman":false,"have":[],"repo":[],"aur":[],"skipped":[],"upgrades":[]}\n'; return 0
    fi
    local have_l=() want=() repo_l=() aur_l=() upg_l=() entry cmd pkg why p pick seen=" " n
    local libs=("${LIBS[@]}")
    [ "$SKIP_LOCK" = 1 ] || libs+=("${LIBS_LOCK[@]}")
    for entry in "${REQUIRED[@]}" "${OPTIONAL[@]}"; do
        IFS=: read -r cmd pkg why <<<"$entry"
        if have_cmd "$cmd"; then have_l+=("${pkg%%|*}"); else want+=("$pkg"); fi
    done
    for entry in "${libs[@]}"; do
        IFS=: read -r pkg why <<<"$entry"
        if first_installed "$pkg" >/dev/null; then have_l+=("${pkg%%|*}"); else want+=("$pkg"); fi
    done
    for p in "${want[@]:-}"; do
        [ -n "$p" ] || continue
        case "$seen" in *" $p "*) continue ;; esac; seen="$seen$p "
        if pick=$(first_available "$p"); then repo_l+=("$pick"); else aur_l+=("${p%%|*}"); fi
    done
    if [ "${#repo_l[@]}" -gt 0 ]; then
        while IFS= read -r n; do [ -n "$n" ] && upg_l+=("$n"); done < <(pacman_upgrades "${repo_l[@]}")
    fi
    printf '{"pacman":true,"have":%s,"repo":%s,"aur":%s,"skipped":[],"upgrades":%s}\n' \
        "$(json_arr "${have_l[@]:-}")" "$(json_arr "${repo_l[@]:-}")" "$(json_arr "${aur_l[@]:-}")" "$(json_arr "${upg_l[@]:-}")"
}

check_deps() {
    step "Checking dependencies"
    detect_pm
    [ -n "$PM" ] || warn "no supported package manager (pacman, dnf, apt) found: dependencies can only be listed, not installed"
    local to_install=() entry cmd pkg why p dp
    local libs=("${LIBS[@]}")
    [ "$SKIP_LOCK" = 1 ] || libs+=("${LIBS_LOCK[@]}")

    for entry in "${REQUIRED[@]}"; do
        IFS=: read -r cmd pkg why <<<"$entry"
        if have_cmd "$cmd"; then ok "$cmd"; else warn "missing: $cmd  ($why)"; to_install+=("$pkg"); fi
    done
    for entry in "${OPTIONAL[@]}"; do
        IFS=: read -r cmd pkg why <<<"$entry"
        if have_cmd "$cmd"; then ok "$cmd"; else say "  ${D}- not found: $cmd  ($why)${N}"; to_install+=("$pkg"); fi
    done
    for entry in "${libs[@]}"; do
        IFS=: read -r pkg why <<<"$entry"
        dp=$(pkg_for "$pkg")
        [ -n "$dp" ] || continue
        if [ -n "$PM" ] && first_installed "$dp" >/dev/null; then ok "${pkg%%|*}"; else say "  ${D}- not found: ${pkg%%|*}  ($why)${N}"; to_install+=("$pkg"); fi
    done

    # translate to this distro's names, drop duplicates / unknown ones, split into "repo" and "needs another source"
    local repo=() extra=() seen=" " pick
    for p in "${to_install[@]}"; do
        dp=$(pkg_for "$p"); [ -n "$dp" ] || continue
        case "$seen" in *" $dp "*) continue ;; esac; seen="$seen$dp "
        [ -n "$PM" ] && first_installed "$dp" >/dev/null && continue
        if [ -n "$PM" ] && pick=$(first_available "$dp"); then repo+=("$pick"); else extra+=("${dp%%|*}"); fi
    done

    if [ "$PM" = apt ]; then
        for p in "${APT_QT_PKGS[@]}" python3-venv; do
            pkg_installed "$p" && continue
            pkg_available "$p" && repo+=("$p")
        done
    fi

    if [ "${#repo[@]}" -eq 0 ] && [ "${#extra[@]}" -eq 0 ]; then
        ok "all dependencies are installed"
    elif [ -z "$PM" ]; then
        say "  Install the missing tools by hand (see the list above)."
    else
        say ""
        say "  Missing packages (${PM}): ${repo[*]:-none}${extra:+  | other sources: ${extra[*]}}"
        if [ "$CAN_INSTALL" != 1 ]; then
            warn "a newer MacShell may need: ${repo[*]:-} ${extra[*]:-}. Run the installer in a terminal to install them: bash install.sh --deps-only"
        elif confirm "Install them now?" y; then
            if [ "${#repo[@]}" -gt 0 ]; then
                offer_full_upgrade "${repo[@]}"
                install_packages "${repo[@]}" || {
                    warn "the package manager failed on the whole list, retrying one by one"
                    for p in "${repo[@]}"; do install_packages "$p" >/dev/null 2>&1 || { warn "could not install $p"; MANUAL_LIST+=("$p"); }; done
                }
            fi
            if [ "${#extra[@]}" -gt 0 ]; then install_extra_sources "${extra[@]}"; fi
            # a font that was just installed is not known to fontconfig until the cache is rebuilt
            have fc-cache && fc-cache -f >/dev/null 2>&1 || true
        else
            say "  Skipped. Install them later with your package manager, then run the installer again."
        fi
    fi

    if ! has_inter_font; then
        warn "the Inter font was not found (the shell falls back to another font)"
    fi
    if [ "${#MANUAL_LIST[@]}" -gt 0 ]; then
        warn "still missing, install by hand: ${MANUAL_LIST[*]}"
    fi
    check_hyprland_version
    ensure_mpvpaper

    # the QML modules the shell imports: one missing module stops the whole shell from loading
    local miss m shown=0
    miss=$(missing_qml_modules)
    if [ -n "$miss" ]; then
        while IFS= read -r m; do
            [ -n "$m" ] || continue
            warn "QML module not found: $(describe_missing_qml "$m")"; shown=1
        done <<<"$miss"
        [ "$shown" = 1 ] && say "  ${D}(MacShell cannot load without these. If it starts fine anyway, your Qt keeps its modules somewhere unusual: ignore this.)${N}"
    else
        ok "QML modules (QtMultimedia, Quickshell services, ...) found"
    fi

    # whatever is still missing among the required tools
    for entry in "${REQUIRED[@]}"; do
        IFS=: read -r cmd pkg why <<<"$entry"
        if ! have "$cmd"; then
            [ "$UPDATE_MODE" = 1 ] && continue
            confirm "Required tool '$cmd' is still missing. Continue anyway?" n || die "install '$cmd' and run the installer again"
            break
        fi
    done
    return 0
}

hyprland_version() {
    local v=""
    if have hyprctl; then v=$(hyprctl version 2>/dev/null | grep -oE 'v?[0-9]+\.[0-9]+(\.[0-9]+)?' | head -n1 || true); fi
    [ -n "$v" ] || { have Hyprland && v=$(Hyprland --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+(\.[0-9]+)?' | head -n1 || true); }
    printf '%s' "${v#v}"
}

# MacShell needs Hyprland 0.55+ (Lua config). Only a warning: the version can be unreadable outside a session.
check_hyprland_version() {
    local v maj min
    v=$(hyprland_version)
    [ -n "$v" ] || return 0
    maj="${v%%.*}"; min="${v#*.}"; min="${min%%.*}"
    if [ "$maj" -eq 0 ] 2>/dev/null && [ "$min" -lt 55 ] 2>/dev/null; then
        warn "Hyprland $v found: MacShell needs 0.55 or newer (Lua config). Window actions, Alt+Tab focus and the Settings window need it."
    else
        ok "Hyprland $v"
    fi
}

# Services a fresh Arch install does not start by itself: bluetoothd (Bluetooth), NetworkManager (Wi-Fi),
# power-profiles-daemon (power profiles / Game Mode) and the PipeWire user services (volume, sound).
unit_exists() { systemctl cat "$1" >/dev/null 2>&1; }
unit_on() { systemctl is-enabled --quiet "$1" 2>/dev/null || systemctl is-active --quiet "$1" 2>/dev/null; }
enable_services() {
    [ "$SKIP_SERVICES" = 1 ] && return 0
    have systemctl || return 0
    systemctl show-environment >/dev/null 2>&1 || return 0          # not running under systemd (container, chroot)
    local s="" entry unit why todo=()
    [ "$(id -u)" -ne 0 ] && s="${SUDO:-sudo}"
    if have bluetoothctl && unit_exists bluetooth.service && ! systemctl is-active --quiet bluetooth.service 2>/dev/null; then
        todo+=("bluetooth.service|Bluetooth does nothing without it")
    fi
    if have powerprofilesctl && unit_exists power-profiles-daemon.service && ! unit_on power-profiles-daemon.service \
       && ! unit_on tlp.service && ! unit_on auto-cpufreq.service; then
        todo+=("power-profiles-daemon.service|power profiles and Game Mode need it")
    fi
    if have nmcli && unit_exists NetworkManager.service && ! unit_on NetworkManager.service \
       && ! unit_on systemd-networkd.service && ! unit_on iwd.service && ! unit_on connman.service && ! unit_on dhcpcd.service; then
        todo+=("NetworkManager.service|Wi-Fi in Control Center needs it, and nothing else manages your network")
    fi
    if [ "${#todo[@]}" -gt 0 ]; then
        step "System services"
        for entry in "${todo[@]}"; do
            IFS='|' read -r unit why <<<"$entry"
            if confirm "Enable and start $unit ($why)?" y; then
                if $s systemctl enable --now "$unit"; then ok "$unit enabled and started"; else warn "could not enable $unit: run  sudo systemctl enable --now ${unit%.service}"; fi
            fi
        done
    fi
    # PipeWire (user services): normally socket-activated; start them when nothing does
    if systemctl --user show-environment >/dev/null 2>&1; then
        local pw=() u
        for u in pipewire.service pipewire-pulse.service wireplumber.service; do
            systemctl --user cat "$u" >/dev/null 2>&1 || continue
            systemctl --user is-active --quiet "$u" 2>/dev/null && continue
            systemctl --user is-enabled --quiet "$u" 2>/dev/null && continue
            pw+=("$u")
        done
        if [ "${#pw[@]}" -gt 0 ] && confirm "Enable the audio services (${pw[*]}); volume and sound need them?" y; then
            systemctl --user enable --now "${pw[@]}" >/dev/null 2>&1 && ok "audio services enabled" || warn "could not enable ${pw[*]}"
        fi
    fi
    return 0
}

# ───────────────────────── environment, folders, shaders ─────────────────────────
write_env_template() {
    mkdir -p "$ENV_DIR"
    [ -f "$ENV_DIR/env" ] && return 0
    cat > "$ENV_DIR/env" <<'ENVF'
# MacShell environment. macshell-start reads this file before it starts the shell.
# One "export NAME=value" per line; remove the # to use a line.

# Icon theme for the Dock and Spotlight. Left empty, the start script picks your GTK icon theme, else Papirus,
# WhiteSur, Tela, Adwaita or breeze, whichever is installed.
#export QS_ICON_THEME=Papirus-Dark

# Qt theming through qt6ct (only if you installed and configured it; it then also decides the icon theme)
#export QT_QPA_PLATFORMTHEME=qt6ct

# Older graphics (old Intel / AMD, some laptops): if the shell is slow or draws wrongly, try these one at a time
#export QSG_RHI_BACKEND=opengl        # use OpenGL, not Vulkan
#export QSG_RENDER_LOOP=basic         # simpler render loop
#export QT_QUICK_BACKEND=software     # last resort: software drawing (no Liquid Glass)

# jemalloc RAM tuning (macshell-start already sets this default to return freed pages and disable THP)
#export MALLOC_CONF=background_thread:true,thp:never,metadata_thp:disabled,dirty_decay_ms:1000,muzzy_decay_ms:0,narenas:2,tcache_max:4096
ENVF
    ok "environment file -> $ENV_DIR/env"
}

ensure_dirs() {
    mkdir -p "$HOME/Pictures/Wallpapers" "$HOME/Pictures/Screenshots" 2>/dev/null || true
}

find_qsb() {
    local q
    for q in qsb qsb6 qsb-qt6 /usr/lib/qt6/bin/qsb /usr/lib64/qt6/bin/qsb /usr/lib/qt/bin/qsb; do
        if have "$q"; then printf '%s' "$q"; return 0; fi
    done
    return 1
}
# compile every shader that has no .qsb next to it (they normally ship precompiled)
build_shaders() { # build_shaders <installed-dir>
    local d="$1" q f n=0
    q=$(find_qsb) || { return 0; }
    for f in "$d"/*.frag "$d"/*.vert; do
        [ -f "$f" ] || continue
        [ -f "$f.qsb" ] && continue
        if "$q" --qt6 -o "$f.qsb" "$f" >/dev/null 2>&1; then n=$((n+1)); else warn "could not compile $(basename "$f")"; rm -f "$f.qsb"; fi
    done
    [ "$n" -gt 0 ] && ok "$n shader(s) compiled with qsb" || true
    return 0
}

# ───────────── optional native accelerators ─────────────
# The build scripts themselves (scripts/build-vec-accel.sh, scripts/build-libtranscribe.sh) are owned by
# Audit B; the installer only calls them. Both libraries are optional accelerators, so a missing compiler
# or a failed build must never abort the installation.
build_optional_helper() { # build_optional_helper <script> <label>
    local s="$1" label="$2"
    [ -f "$s" ] && [ -x "$s" ] || return 0
    if "$s" >/dev/null 2>&1; then ok "$label built"; else warn "$label could not be built (optional, install continues)"; fi
    return 0
}
build_optional_helpers() { # build_optional_helpers <source-root>
    local root="$1"
    # --no-deps / updates leave these out: they need the source tree and a compiler
    [ "$SKIP_DEPS" = 1 ] && return 0
    build_optional_helper "$root/scripts/build-vec-accel.sh" "CPU vector helper (libvec_accel)"
    build_optional_helper "$root/scripts/build-libtranscribe.sh" "native transcription library (libtranscribe)"
    build_optional_helper "$root/scripts/build-preview-helper.sh" "native Quick Look preview helper (macshell-preview)"
    build_optional_helper "$root/scripts/build-spotlight-walk.sh" "native Spotlight walk helper (libspotlight_walk)"
    return 0
}

# settings for older computers: no live window capture or magnification, plain blur
json_merge() { # json_merge <file> <json-object>
    local f="$1" obj="$2"
    mkdir -p "$(dirname "$f")"
    if [ ! -s "$f" ]; then printf '%s\n' "$obj" > "$f"; return 0; fi
    if have python3; then
        python3 - "$f" "$obj" <<'PY'
import json, os, shutil, sys
f, add = os.path.realpath(sys.argv[1]), json.loads(sys.argv[2])
try:
    with open(f, encoding="utf-8") as h: cur = json.load(h)
    cur.update(add)
except (OSError, ValueError, AttributeError) as e:
    sys.exit(f"  ! {f} is not readable as settings and was not changed: {e}")
tmp = f + ".macshell-tmp"
with open(tmp, "w", encoding="utf-8") as h: json.dump(cur, h, indent=2)
shutil.copymode(f, tmp)
os.replace(tmp, f)
PY
        return $?
    fi
    return 1
}
apply_low_power() {
    step "Low-power settings (older computers)"
    local ok1=0 ok2=0
    json_merge "$CONFIG_HOME/macdock/settings.json" '{"windowCapture": false, "showThumbs": false, "magnificationEnabled": false, "dockStyle": "blur"}' && ok1=1
    json_merge "$CONFIG_HOME/macbar/settings.json" '{"barStyle": "blur", "glassRealtime": false}' && ok2=1
    if [ "$ok1" = 1 ] && [ "$ok2" = 1 ]; then
        ok "live window capture, magnification and Liquid Glass are off"
        say "  Restart MacShell (log out and in) so it reads them. Turn things back on in Settings."
    else
        warn "could not edit the settings files (python3 missing?). In Settings turn off: Dock Behavior > Live window capture, Magnification, and set the Menu Bar style to Normal Blur."
    fi
}

# ───────────────────────── is it running? what did it log? ─────────────────────────
shell_running() { pgrep -u "$(id -u)" -f "(^|/)(qs|quickshell)( .*)? (-c|--config) $NAME( |\$)" >/dev/null 2>&1; }
start_log() { printf '%s' "${XDG_STATE_HOME:-$HOME/.local/state}/macshell/$NAME.log"; }

multimedia_hint() {
    [ -n "$PM" ] || detect_pm
    case "$PM" in
        pacman) printf 'sudo pacman -S qt6-multimedia-ffmpeg   (then run  bash install.sh  again)' ;;
        dnf)    printf 'sudo dnf install qt6-qtmultimedia' ;;
        apt)    printf 'sudo apt install qml6-module-qtmultimedia' ;;
        *)      printf 'install the Qt 6 Multimedia QML module with your package manager' ;;
    esac
}

# Turn the lines of a Quickshell log into advice: says what it recognised, always returns 0.
diagnose_log() { # diagnose_log <log text>
    local t="$1" found=0 mod
    while IFS= read -r mod; do
        [ -n "$mod" ] || continue
        found=1
        case "$mod" in
            QtMultimedia*) say "    -> QtMultimedia is not installed: $(multimedia_hint)" ;;
            *) say "    -> the QML module \"$mod\" is not installed (a Qt or Quickshell package is missing)" ;;
        esac
    done < <(sed -n 's/.*module "\([^"]*\)" is not installed.*/\1/p' <<<"$t" | sort -u)
    if text_has "$t" 'failed to create (the )?(rhi|opengl|egl|vulkan)|could not (initialize|create) (the )?(opengl|egl|rhi|graphics)|rhi.*(fail|error)|eglcreate|libegl|libgl\.so|no (opengl|gpu)|glx'; then
        found=1
        say "    -> a graphics problem. Try these one at a time in ~/.config/macshell/env (remove the #):"
        say "         export QSG_RHI_BACKEND=opengl   then   export QSG_RENDER_LOOP=basic   then   export QT_QUICK_BACKEND=software"
        say "       and check that mesa and your GPU's driver are installed."
    fi
    if text_has "$t" 'org\.freedesktop\.notifications|notification.*(already|owned|in use)'; then
        found=1; say "    -> another notification daemon (dunst / mako / swaync) is running: stop it (bash install.sh offers to)"
    fi
    if text_has "$t" 'could not connect to display|failed to create wl_display|no wayland|wayland.*(no|not).*(compositor|display|socket)'; then
        found=1; say "    -> MacShell needs a running Hyprland (Wayland) session: start it from inside Hyprland"
    fi
    if text_has "$t" 'undefined symbol|cannot open shared object|error while loading shared libraries|version .* not found'; then
        found=1; say "    -> a library mismatch, usually after a partial system upgrade: run  sudo pacman -Syu  (and rebuild quickshell if it comes from the AUR)"
    fi
    if text_has "$t" 'segmentation fault|sigsegv|sigabrt|core dumped|has crashed|crash report'; then
        found=1; say "    -> Quickshell crashed. A crash report may be in ~/.cache/quickshell/crashes: include it and the log when you report this"
    fi
    if text_has "$t" 'syntaxerror|referenceerror|[a-z0-9_]+ is not a type|type [a-z0-9_]+ unavailable|unexpected token|parse error'; then
        found=1; say "    -> a QML file did not load: run  bash install.sh  again (it replaces the shell files), or  macshell-update rollback"
    fi
    [ "$found" = 1 ] || say "    -> no known cause in the log: run  qs -c $NAME  in a terminal to watch it start, and report what it prints"
    return 0
}

# Start MacShell and watch it for a few seconds. Quickshell refusing to load the config (a missing module, a bad graphics
# driver) used to be invisible here: the installer printed "started" and the shell was already dead.
# Log lines that mean a reloaded QML did not load (missing module, broken type, ReferenceError): while an update
# runs, the OLD qs process is still up, so "something runs" is not proof that the new files are fine (BUG-108).
reload_failed() { # reload_failed <log text>
    text_has "$1" 'failed to load configuration|error loading qml|referenceerror|[a-z0-9_.-]+ is not installed|is not a type|type [a-z0-9_]+ unavailable|unexpected token|parse error|syntaxerror'
}

# Size of the start log, or nothing when it does not exist yet.
log_bytes() { # log_bytes <path>
    [ -f "$1" ] || { printf '0'; return 0; }
    wc -c <"$1" 2>/dev/null | tr -d ' \n'
}

# Where the log stood before the files were replaced. The running Quickshell reloads (and may log a load error) as soon
# as the new files land, so this has to be taken BEFORE sync_files/touch - otherwise the error is already behind the
# offset and the update counts as verified even though it broke (BUG-108).
VERIFY_LOG_BASE=""
verify_log_mark() {
    VERIFY_LOG_BASE=$(log_bytes "$(start_log)")
}

start_and_verify() {
    have qs || return 1
    local log before=0 _ up=0 gone=0 t="" bad=0 size=0 step
    # Poll interval of the wait below; only a positive number is accepted, everything else keeps the 0.5 s default.
    step=${MACSHELL_VERIFY_STEP_S:-0.5}
    case $step in '' | .* | *. | *[!0-9.]* | *.*.*) step=0.5 ;; esac
    case $step in *[1-9]*) ;; *) step=0.5 ;; esac
    log=$(start_log); mkdir -p "$(dirname "$log")" 2>/dev/null || true
    if [ -n "$VERIFY_LOG_BASE" ]; then before="$VERIFY_LOG_BASE"; else before=$(log_bytes "$log"); fi
    VERIFY_LOG_BASE=""
    # macshell-start rotates the log at 1 MiB: after that everything in the new file is new (a stale offset would
    # hide the reload errors instead)
    size=$(log_bytes "$log")
    [ "$size" -ge "$before" ] || before=0
    if have setsid; then setsid nohup sh "$LINK_DIR/macshell-start" >/dev/null 2>&1 &
    else nohup sh "$LINK_DIR/macshell-start" >/dev/null 2>&1 &
    fi
    if [ "$NO_VERIFY" = 1 ]; then ok "started"; return 0; fi
    say "  starting MacShell (waiting a few seconds to see that it stays up) ..."
    for _ in $(seq 1 50); do
        sleep "$step"
        size=$(log_bytes "$log")
        [ "$size" -ge "$before" ] || before=0
        # What the reload wrote since we started decides first: a qs that is still running the previous generation
        # would otherwise be counted as "verified", and the rollback would never fire.
        t=$(tail -c +$((before + 1)) "$log" 2>/dev/null || true)
        if reload_failed "$t"; then bad=1; break; fi
        if shell_running; then up=$((up + 1)); gone=0; else up=0; gone=$((gone + 1)); fi
        [ "$up" -ge 12 ] && break                      # alive for 6 seconds in a row
        # the start script gave up (it stops after repeated quick crashes) and nothing is running
        if [ "$gone" -ge 6 ] && ! pgrep -u "$(id -u)" -f 'sh .*macshell-start' >/dev/null 2>&1; then break; fi
    done
    if [ "$bad" = 0 ] && [ "$up" -ge 12 ]; then ok "MacShell is running"; return 0; fi
    if [ "$bad" = 1 ]; then
        warn "MacShell did not load the new files: the log shows a load error (an older instance may still be running)"
        t=$(tail -c +$((before + 1)) "$log" 2>/dev/null | tail -n 40 || true)
    else
        warn "MacShell did not stay up. What it logged ($log):"
    fi
    if [ -n "$t" ]; then printf '%s\n' "$t" | tail -n 15 | sed 's/^/      /'; fi
    diagnose_log "$t"
    say "  After fixing it:  sh $LINK_DIR/macshell-start      (or:  bash install.sh --doctor)"
    return 1
}

# Notification daemons own the one notification service on the bus; a second bar overlaps the menu bar.
stop_conflicts() {
    local d unit_on
    for d in dunst mako swaync; do
        pgrep -x "$d" >/dev/null 2>&1 || continue
        if confirm "$d is running and owns the notification service (MacShell shows notifications itself). Stop and disable it?" y; then
            unit_on=0
            if have systemctl && { systemctl --user is-enabled --quiet "$d.service" 2>/dev/null || systemctl --user is-active --quiet "$d.service" 2>/dev/null; }; then unit_on=1; fi
            if [ "$unit_on" = 1 ]; then systemctl --user disable --now "$d.service" >/dev/null 2>&1 || true; fi
            pkill -x "$d" >/dev/null 2>&1 || true
            sleep 0.3
            if pgrep -x "$d" >/dev/null 2>&1; then warn "$d is still running: stop it by hand (systemctl --user disable --now $d)"
            else ok "$d stopped"; fi
            [ "$unit_on" = 1 ] || say "  $d was not started by systemd: remove it from your Hyprland autostart as well"
        else
            warn "$d keeps the notification service: MacShell cannot show notifications until it is stopped (systemctl --user disable --now $d)"
        fi
    done
    for d in waybar hyprpanel; do
        pgrep -x "$d" >/dev/null 2>&1 || continue
        warn "$d is running: MacShell has its own menu bar, they overlap. Remove $d from your Hyprland autostart."
        if confirm "Quit $d for this session now?" n; then pkill -x "$d" >/dev/null 2>&1 || true; fi
    done
    return 0
}

# does this Hyprland config start MacShell? (directly, or through the generated macshell.lua module)
autostart_present() { # autostart_present <config file>
    local f="$1" m="$HYPR_DIR/macshell.lua" pat="macshell-start|(qs|quickshell)[[:space:]]+(-c|--config)[[:space:]]+$NAME"
    grep -Eq "$pat" "$f" 2>/dev/null && return 0
    if grep -Eq "require[[:space:]]*\\(?[[:space:]]*[\"']macshell[\"']" "$f" 2>/dev/null && [ -f "$m" ] && grep -Eq "$pat" "$m" 2>/dev/null; then
        return 0
    fi
    return 1
}

# ───────────────────────── doctor ─────────────────────────
detect_icon_theme() {
    local t="" f c
    for f in "$CONFIG_HOME/gtk-3.0/settings.ini" "$CONFIG_HOME/gtk-4.0/settings.ini"; do
        [ -n "$t" ] && break
        [ -f "$f" ] && t=$(sed -n 's/^gtk-icon-theme-name *= *//p' "$f" | head -n1 || true)
    done
    has_theme() { [ -f "/usr/share/icons/$1/index.theme" ] || [ -f "$HOME/.local/share/icons/$1/index.theme" ] || [ -f "$HOME/.icons/$1/index.theme" ]; }
    if [ -n "$t" ] && has_theme "$t"; then printf '%s' "$t"; return 0; fi
    for c in Papirus-Dark Papirus WhiteSur-dark WhiteSur Tela Adwaita breeze Numix; do
        has_theme "$c" && { printf '%s' "$c"; return 0; }
    done
    return 1
}

run_doctor() {
    step "MacShell doctor"
    local bad=0 t u miss m log tail_txt
    detect_pm
    d_ok()  { ok "$*"; }
    d_bad() { warn "$*"; bad=$((bad+1)); }

    # install
    if [ -f "$DEST/shell.qml" ]; then d_ok "MacShell is installed ($DEST, $(state_get installed | cut -c1-12))"; else d_bad "MacShell is not installed in $DEST: run  bash install.sh"; fi
    [ -f "$LOCK_DEST/shell.qml" ] && d_ok "MacLock is installed" || say "  ${D}- MacLock is not installed${N}"
    if [ -f "$GREETER_SYS/shell.qml" ]; then
        if systemctl is-enabled --quiet greetd.service 2>/dev/null; then d_ok "login screen: installed and greetd is enabled"; else d_bad "login screen: installed, but greetd is not enabled (run  macshell-install --login-screen  again)"; fi
        [ -f "$GREETER_VAR/users/$(id -un)/profile.json" ] && d_ok "login screen: your wallpaper and picture are synced" || d_bad "login screen: nothing is synced for you yet (run  macshell-install --login-sync)"
    else
        say "  ${D}- the login screen is not installed (optional: macshell-install --login-screen)${N}"
    fi
    [ -x "$LINK_DIR/macshell-start" ] && d_ok "start script: $LINK_DIR/macshell-start" || d_bad "macshell-start is missing: run  bash install.sh  again"
    for dir in "$DEST" ${LOCK_DEST:+"$LOCK_DEST"}; do
        [ -d "$dir" ] || continue
        if [ -f "$dir/shared/I18n.js" ] && [ -f "$dir/shared/GlassSlab.qml" ]; then d_ok "shared module present in $(basename "$dir")/shared"
        else d_bad "shared module missing or broken in $dir/shared (stale symlink?): run  bash install.sh"; fi
    done
    for tool in macshell-start macshell-update macshell-install; do
        [ -L "$LINK_DIR/$tool" ] || continue
        if [ ! -e "$LINK_DIR/$tool" ]; then
            d_bad "stale symlink: $LINK_DIR/$tool -> $(readlink "$LINK_DIR/$tool"): run  bash install.sh"
        elif [ -e "$BIN_DIR/$tool" ]; then
            local got want
            got=$(readlink -f "$LINK_DIR/$tool" 2>/dev/null || true)
            want=$(readlink -f "$BIN_DIR/$tool" 2>/dev/null || true)
            [ "$got" = "$want" ] || d_bad "stale symlink: $LINK_DIR/$tool -> $(readlink "$LINK_DIR/$tool") (expected $BIN_DIR/$tool): run  bash install.sh"
        fi
    done
    case ":$PATH:" in *":$LINK_DIR:"*) d_ok "$LINK_DIR is in PATH" ;; *) d_bad "$LINK_DIR is not in your PATH (add it to ~/.profile or your shell config, or run the tools with their full path)" ;; esac

    # session
    have qs && d_ok "quickshell: $(qs --version 2>/dev/null | head -n1)" || d_bad "quickshell (qs) is not installed"
    check_hyprland_version
    if [ "$(state_get glass_plugin)" = on ]; then
        if ! glass_capable; then
            say "  ${D}- the terminal glass plugin needs Hyprland 0.57+: the blur-free variant stays${N}"
        elif [ ! -x "$BIN_DIR/macshell-glass-plugin" ]; then d_bad "glass plugin is on but its tool is missing: run  macshell-install --glass-plugin"
        elif MACSHELL_GLASS_HOME="$GLASS_PLUGIN_HOME" "$BIN_DIR/macshell-glass-plugin" check >/dev/null 2>&1; then
            d_ok "glass plugin is built for this Hyprland"
            if have hyprctl && hyprctl version >/dev/null 2>&1; then
                local loaded_plugins
                loaded_plugins=$(hyprctl plugin list 2>/dev/null || true)
                if grep -q '^Plugin termglass ' <<<"$loaded_plugins"; then d_ok "glass plugin is loaded"
                else d_bad "glass plugin is built but not loaded in this session (newer Hyprland?): run  macshell-glass-plugin load  or log in again (the blur-free glass stays until then)"; fi
            fi
        else
            d_bad "glass plugin does not match this Hyprland build: it stays unloaded (blur-free terminal glass) until rebuilt, the next login or  macshell-glass-plugin build  does that"
            [ ! -s "$GLASS_PLUGIN_HOME/last-failure" ] || warn "last glass plugin build failed: $(cat "$GLASS_PLUGIN_HOME/last-failure")"
        fi
    fi
    if [ -f "$HYPR_DIR/hyprland.lua" ]; then
        if autostart_present "$HYPR_DIR/hyprland.lua"; then d_ok "autostart is in hyprland.lua"
        else d_bad "hyprland.lua does not start MacShell: run  bash install.sh  to add the autostart"; fi
        if [ -f "$HYPR_DIR/hyprland.conf" ] && grep -q 'exec-once.*\(macshell\|MacShell\)' "$HYPR_DIR/hyprland.conf"; then
            warn "hyprland.conf also has a MacShell line, but Hyprland reads hyprland.lua and ignores it"; fi
    elif [ -f "$HYPR_DIR/hyprland.conf" ]; then
        if autostart_present "$HYPR_DIR/hyprland.conf"; then d_ok "autostart is in hyprland.conf"
        else d_bad "hyprland.conf does not start MacShell: run  bash install.sh  to add the autostart"; fi
    else
        d_bad "no Hyprland config found in $HYPR_DIR"
    fi
    if shell_running; then
        d_ok "MacShell is running"
    else
        say "  ${D}- MacShell is not running right now${N}"
        log=$(start_log)
        if [ -s "$log" ]; then
            tail_txt=$(tail -n 80 "$log" 2>/dev/null || true)
            if text_has "$tail_txt" 'error|failed|crash|not installed|segmentation|abort|cannot open'; then
                d_bad "the last start of MacShell logged errors ($log):"
                printf '%s\n' "$tail_txt" | tail -n 12 | sed 's/^/      /'
                diagnose_log "$tail_txt"
            fi
        fi
    fi
    if [ -s "${XDG_STATE_HOME:-$HOME/.local/state}/macshell/auto-env" ]; then
        say "  ${D}- MacShell runs with fallback graphics settings it chose after crashing ($(tr '\n' ' ' < "${XDG_STATE_HOME:-$HOME/.local/state}/macshell/auto-env")): delete ${XDG_STATE_HOME:-~/.local/state}/macshell/auto-env to go back to the defaults${N}"
    fi

    # environment
    if [ -n "${QS_ICON_THEME:-}" ]; then d_ok "icon theme (QS_ICON_THEME): $QS_ICON_THEME"
    elif [ -n "${QT_QPA_PLATFORMTHEME:-}" ]; then d_ok "icon theme comes from the Qt platform theme ($QT_QPA_PLATFORMTHEME)"
    elif t=$(detect_icon_theme); then d_ok "icon theme: $t (macshell-start sets QS_ICON_THEME for the shell)"
    else d_bad "no icon theme found: Dock icons will be blank. Install one (sudo pacman -S papirus-icon-theme)"; fi
    [ -f "$ENV_DIR/env" ] && d_ok "your environment file: $ENV_DIR/env" || say "  ${D}- no $ENV_DIR/env yet (the installer creates it)${N}"
    if has_inter_font; then d_ok "Inter font"; else d_bad "Inter font missing (sudo pacman -S inter-font)"; fi

    # graphics
    if ls /dev/dri/renderD* >/dev/null 2>&1; then d_ok "GPU render node found"; else d_bad "no /dev/dri/renderD*: Quickshell needs OpenGL (install mesa and your GPU driver)"; fi
    if have lspci; then lspci 2>/dev/null | grep -iE 'vga|3d|display' | head -n2 | sed 's/^/    GPU: /' || true; fi
    for dir in "$DEST" ${LOCK_DEST:+"$LOCK_DEST"}; do
        [ -d "$dir" ] || continue
        missing_sh=""
        for f in "$dir"/*.frag "$dir"/*.vert; do
            [ -f "$f" ] || continue
            [ -f "$f.qsb" ] || missing_sh="$missing_sh $(basename "$f")"
        done
        if [ -z "$missing_sh" ]; then d_ok "shaders are built ($(basename "$dir"))"
        else d_bad "compiled shaders missing in $(basename "$dir"):$missing_sh — install qt6-shadertools and run bash install.sh"; fi
    done
    miss=$(missing_qml_modules)
    if [ -z "$miss" ]; then
        d_ok "QML modules (QtMultimedia, Quickshell services, ...) found"
    else
        while IFS= read -r m; do
            if [ -n "$m" ]; then d_bad "QML module not found: $(describe_missing_qml "$m")"; fi
        done <<<"$miss"
    fi

    # services
    if have systemctl && systemctl show-environment >/dev/null 2>&1; then
        have bluetoothctl && { systemctl is-active --quiet bluetooth.service 2>/dev/null && d_ok "bluetooth service is running" || d_bad "bluetooth service is not running: sudo systemctl enable --now bluetooth"; }
        have nmcli && { systemctl is-active --quiet NetworkManager.service 2>/dev/null && d_ok "NetworkManager is running" || d_bad "NetworkManager is not running (Wi-Fi in Control Center): sudo systemctl enable --now NetworkManager"; }
        have powerprofilesctl && { systemctl is-active --quiet power-profiles-daemon.service 2>/dev/null && d_ok "power-profiles-daemon is running" || say "  ${D}- power-profiles-daemon is not running (power profiles / Game Mode)${N}"; }
        if systemctl --user show-environment >/dev/null 2>&1; then
            for u in pipewire wireplumber; do
                systemctl --user is-active --quiet "$u.service" 2>/dev/null && d_ok "$u is running" || d_bad "$u is not running: systemctl --user enable --now $u"
            done
        fi
    fi
    [ -e /etc/pam.d/hyprlock ] && d_ok "/etc/pam.d/hyprlock (MacLock passwords)" || d_bad "/etc/pam.d/hyprlock is missing: install hyprlock"

    # helper scripts
    for u in macshell-setwall.sh macshell-gaming.sh macshell-wallpause.sh macshell-wallpaper.sh; do
        if [ -x "$SCRIPTS_DIR/$u" ]; then d_ok "helper: $u"; else d_bad "helper script missing: $SCRIPTS_DIR/$u (video wallpapers / Game Mode need it): run  bash install.sh"; fi
    done
    if [ -f "$LOCK_DEST/shell.qml" ]; then
        if [ -x "$LOCK_DEST/lock-via-ipc.sh" ]; then d_ok "lock helper: lock-via-ipc.sh"; else d_bad "$LOCK_DEST/lock-via-ipc.sh is missing or not executable: run  bash install.sh"; fi
        if [ -x "$SCRIPTS_DIR/maclock.sh" ]; then d_ok "helper: maclock.sh"; else d_bad "helper script missing: $SCRIPTS_DIR/maclock.sh (older hypridle / keybind setups call it): run  bash install.sh"; fi
    fi
    have mpvpaper && d_ok "mpvpaper is installed" || say "  ${D}- mpvpaper is not installed (animated wallpapers)${N}"
    have jq || d_bad "jq is missing (the wallpaper helpers read settings with it)"

    # wallpaper
    if have awww; then
        d_ok "awww is installed"
        if awww query >/dev/null 2>&1; then d_ok "awww daemon is running"; else say "  ${D}- awww daemon is not running (macshell-start / the shell start it)${N}"; fi
        if grep -q '"wpRestorePath"' "$CONFIG_HOME/macbar/settings.json" 2>/dev/null; then d_ok "the shell remembers your wallpaper and puts it back at login"
        else say "  ${D}- pick a wallpaper once in the wallpaper picker: the shell then restores it after every reboot${N}"; fi
    else
        d_bad "awww is not installed: the wallpaper picker cannot set the real wallpaper"
    fi

    # conflicts
    for u in waybar hyprpanel ags dunst mako swaync nwg-dock-hyprland; do
        if pgrep -x "$u" >/dev/null 2>&1; then d_bad "$u is running and overlaps with MacShell (stop it: bash install.sh offers to, or  systemctl --user disable --now $u;  dunst / mako / swaync also own the notification service)"; fi
    done

    # version
    if have curl; then
        local inst latest
        inst=$(installed_version); inst="${inst:-$(state_get installed)}"
        if ! try_resolve; then say "  ${D}- could not reach GitHub ($REPO) to look for updates${N}"
        else
            latest="${RESOLVED_VER:-$RESOLVED_ID}"
            if is_current; then d_ok "up to date (${inst:0:12})"
            else warn "an update is available (${inst:0:12} -> ${latest:0:12}): run  bash install.sh"; fi
        fi
    fi
    echo
    if [ "$bad" -eq 0 ]; then printf '%sEverything looks good.%s\n' "$G" "$N"; return 0
    else printf '%s%s problem(s) found%s (see the lines marked !).\n' "$Y" "$bad" "$N"; return 1; fi
}

# ───────────────────────── menu (every interactive run) ─────────────────────────
BIND_HELP_URL="https://github.com/0-ss/MacShell#hyprland-configuration-lua"
maybe_menu() {
    [ "$MODE_FLAG" = 1 ] || [ "$ASSUME_YES" = 1 ] && return 0
    [ -r /dev/tty ] && [ -w /dev/tty ] || return 0
    local inst ans latest
    inst=$(installed_version); inst="${inst:-$(state_get installed)}"
    say ""
    if [ -f "$STATE_DIR/state.env" ] && [ -d "$DEST" ]; then say "${B}MacShell${N} (installed: ${inst:-unknown})"; else say "${B}MacShell${N} (not installed yet)"; fi
    {
        printf '\n  1) Install shell\n'
        printf '  2) Check for updates\n'
        printf '  3) Uninstall shell\n'
        printf '  4) Bind help\n'
        printf '  5) Check this setup (doctor)\n'
        printf '  6) Graphical installer\n'
        printf '  7) Login screen (set up / remove)\n'
        printf '  q) Quit\n\n'
        printf 'Choose [1]: '
    } >/dev/tty
    read -r ans </dev/tty || ans=""
    case "${ans:-1}" in
        1) return 0 ;;
        2)
            have curl || die "curl is required to check for updates"
            step "Checking for updates"
            if ! try_resolve; then warn "could not reach GitHub (repo $REPO), check your connection"; exit 1; fi
            latest="${RESOLVED_VER:-$RESOLVED_ID}"
            if [ ! -f "$STATE_DIR/state.env" ] || [ ! -d "$DEST" ]; then
                say "  MacShell is not installed (latest: ${latest:0:12})"
                confirm "Install it now?" y && return 0
                exit 0
            fi
            inst=$(installed_version); inst="${inst:-$(state_get installed)}"
            if is_current; then ok "up to date (${inst:0:12})"; exit 0; fi
            say "  installed: ${inst:0:12}"
            say "  latest:    ${latest:0:12}"
            confirm "An update is available. Install it now?" y && return 0
            exit 0
            ;;
        3)
            confirm "Remove MacShell and MacLock (your settings are kept)?" n && do_uninstall
            exit 0
            ;;
        4)
            say "  Opening: $BIND_HELP_URL"
            if have xdg-open; then nohup xdg-open "$BIND_HELP_URL" >/dev/null 2>&1 & fi
            exit 0
            ;;
        5) run_doctor; exit $? ;;
        6) GUI=yes; return 0 ;;
        7)
            if [ -f "$GREETER_SYS/shell.qml" ]; then
                if confirm "The login screen is set up. Remove it and bring the old one back?" n; then login_remove; else login_setup; fi
            else
                login_setup
            fi
            exit 0
            ;;
        *) exit 0 ;;
    esac
}

# ───────────────────────── GitHub helpers ─────────────────────────
CURL=(curl -fsSL --retry 3 --retry-delay 2 --retry-connrefused)
gh_api() { # gh_api <accept> <url>; the token stays out of argv via a 0600 header file
    local accept="$1" url="$2" hdr rc
    if [ -n "${GITHUB_TOKEN:-}" ]; then
        hdr=$(mktemp "${XDG_RUNTIME_DIR:-${TMPDIR:-/tmp}}/macshell-gh.XXXXXX") || return 1
        chmod 600 "$hdr" 2>/dev/null || true
        printf 'Authorization: Bearer %s\n' "$GITHUB_TOKEN" > "$hdr"
        "${CURL[@]}" --max-time 20 -H "@$hdr" -H "Accept: $accept" "$url"
        rc=$?
        rm -f -- "$hdr"
        return "$rc"
    fi
    "${CURL[@]}" --max-time 20 -H "Accept: $accept" "$url"
}
# The version number also lives in AboutApp.qml ("MacShell 0.3.8") and the VERSION file is easy to forget: take the highest.
qml_ver() { # qml_ver <AboutApp.qml>
    [ -f "$1" ] || return 0
    grep -oE 'MacShell [0-9]+(\.[0-9]+)+' "$1" 2>/dev/null | head -n1 | cut -d' ' -f2 || true
}
max_ver() { # max_ver <version>...: the highest valid one
    local best="" v
    for v in "$@"; do
        is_ver "$v" || continue
        v="${v#v}"
        if [ -z "$best" ] || ! ver_ge "$best" "$v"; then best="$v"; fi
    done
    printf '%s' "$best"
}
dir_version() { # dir_version <shell folder>
    local v=""
    if [ -f "$1/VERSION" ]; then v=$(tr -d ' \t\r\n' < "$1/VERSION" | cut -c1-40); fi
    max_ver "$v" "$(qml_ver "$1/AboutApp.qml")"
}
# The newest release tag. The redirect of github.com/<repo>/releases/latest is asked first: it has no API rate limit (the
# unauthenticated API allows 60 requests an hour per IP, which is what made the update check fail), the API is the fallback.
latest_release() {
    local url="" tag=""
    url=$("${CURL[@]}" --max-time 20 -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest" 2>/dev/null || true)
    case "$url" in
        */releases/tag/*) tag="${url##*/releases/tag/}"; tag="${tag%%[?#]*}" ;;
    esac
    if ! is_ver "$tag"; then
        tag=$(gh_api application/vnd.github+json "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null \
            | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n1 || true)
    fi
    if is_ver "$tag"; then printf '%s' "$tag"; fi
    return 0
}
# the VERSION file on the main branch of the repository
remote_version() {
    local p v="" found=()
    for p in MacShell/VERSION VERSION; do
        v=$("${CURL[@]}" --max-time 20 "https://raw.githubusercontent.com/$REPO/$BRANCH/$p" 2>/dev/null | head -n1 | tr -d ' \t\r\n' || true)
        found+=("$v")
    done
    for p in MacShell/AboutApp.qml AboutApp.qml; do
        v=$("${CURL[@]}" --max-time 20 "https://raw.githubusercontent.com/$REPO/$BRANCH/$p" 2>/dev/null \
            | grep -oE 'MacShell [0-9]+(\.[0-9]+)+' | head -n1 | cut -d' ' -f2 || true)
        found+=("$v")
    done
    max_ver "${found[@]}"
    return 0
}
branch_sha() {
    local s
    s=$(gh_api application/vnd.github.sha "https://api.github.com/repos/$REPO/commits/$BRANCH" 2>/dev/null | head -c 40 || true)
    # the unauthenticated API allows 60 requests an hour: git does not count against that
    if ! [[ "$s" =~ ^[0-9a-f]{40}$ ]] && have git; then
        s=$(git ls-remote "https://github.com/$REPO.git" "refs/heads/$BRANCH" 2>/dev/null | cut -c1-40 | head -n1 || true)
    fi
    if [[ "$s" =~ ^[0-9a-f]{40}$ ]]; then printf '%s' "$s"; fi
    return 0
}
# Find what the newest version is (sets RESOLVED_ID / RESOLVED_TYPE / RESOLVED_VER). Returns 1 when GitHub cannot be reached.
try_resolve() {
    [ -z "$RESOLVED_ID" ] || return 0
    local rel="" sha="" ver=""
    if [ -n "$REF" ]; then
        RESOLVED_ID="$REF"
        if [[ "$REF" =~ ^[0-9a-f]{7,40}$ ]]; then RESOLVED_TYPE="commit"; else RESOLVED_TYPE="release"; fi
        if is_ver "$REF"; then RESOLVED_VER="${REF#v}"; fi
        return 0
    fi
    if [ "$CHANNEL" = release ]; then
        rel=$(latest_release)
        if [ -n "$rel" ]; then RESOLVED_ID="$rel"; RESOLVED_TYPE="release"; RESOLVED_VER="${rel#v}"; return 0; fi
    fi
    # no release (yet): the newest commit of the branch, with the version number from its VERSION file
    sha=$(branch_sha); ver=$(remote_version)
    if [ -n "$sha" ]; then RESOLVED_ID="$sha"; RESOLVED_TYPE="branch"; RESOLVED_VER="$ver"; return 0; fi
    if [ -n "$ver" ]; then RESOLVED_ID="$BRANCH"; RESOLVED_TYPE="branch"; RESOLVED_VER="$ver"; return 0; fi
    return 1
}
resolve_version() {
    try_resolve || die "could not reach GitHub (repo $REPO). Check your connection, or use --from-dir with a local copy."
}
# the version that is installed now (the VERSION file of the installed shell, else what the state file remembers)
installed_version() {
    local v=""
    v=$(dir_version "$DEST")
    is_ver "$v" || v=$(state_get installed_version)
    is_ver "$v" || v=$(state_get installed)
    if is_ver "$v"; then printf '%s' "${v#v}"; fi
    return 0
}
# is what is installed as new as RESOLVED_ID? (call try_resolve first)
is_current() {
    local inst iver
    inst=$(state_get installed); iver=$(installed_version)
    if [[ "$inst" =~ ^[0-9a-f]{40}$ ]] && [[ "$RESOLVED_ID" =~ ^[0-9a-f]{40}$ ]]; then [ "$inst" = "$RESOLVED_ID" ]; return; fi
    if [ -n "$inst" ] && same_version "$inst" "$RESOLVED_ID"; then return 0; fi
    if is_ver "$RESOLVED_VER" && [ -n "$iver" ]; then ver_ge "$iver" "$RESOLVED_VER"; return; fi
    return 1
}

# --check: compare the installed version with GitHub, change nothing
run_check() {
    step "Checking for updates"
    have curl || die "curl is required"
    resolve_version
    local inst; inst=$(installed_version); [ -n "$inst" ] || inst=$(state_get installed); inst="${inst:-none}"
    local latest="${RESOLVED_VER:-$RESOLVED_ID}"
    if is_current; then
        ok "up to date (${inst:0:12})"; exit 0
    fi
    say "  installed: ${inst:0:12}"
    say "  latest:    ${latest:0:12} ($RESOLVED_TYPE)"
    say "  Update available. Run ./install.sh, or: macshell-install --update"
    exit 10
}

# the folder of one component. A component is a folder called <name> that holds shell.qml (e.g. MacShell/, MacLock/),
# found anywhere near the top of the source. For MacShell only, a shell.qml that sits in the repository root
# (and is not inside the MacLock folder) is accepted too.
find_component_root() { # find_component_root <source-root> <name> [allow-root-fallback]
    local src="$1" name="$2" f
    f=$(find "$src" -maxdepth 3 -type f -name shell.qml -path "*/$name/shell.qml" -not -path '*/.git/*' 2>/dev/null \
        | awk '{ print length($0) " " $0 }' | sort -n | head -n1 | cut -d' ' -f2-)
    if [ -z "$f" ] && [ "${3:-}" = fallback ]; then
        f=$(find "$src" -maxdepth 3 -type f -name shell.qml -not -path '*/.git/*' -not -path "*/$LOCK_NAME/*" -not -path "*/$GREETER_NAME/*" -not -path "*/$GUI_NAME/*" 2>/dev/null \
            | awk '{ print length($0) " " $0 }' | sort -n | head -n1 | cut -d' ' -f2-)
    fi
    [ -n "$f" ] && dirname "$f"
}

# ───────────────────────── get the files ─────────────────────────
TMP=""
PRECOMPILE_TMP=""
# Single EXIT trap: it runs for every way out, including `die` and a failed command inside a function. Under plain
# `set -e` (no `set -E`) an ERR trap does not fire inside functions, so the rollback must live here instead.
cleanup() {
    local rc=$?
    if [ "${UPDATE_IN_PROGRESS:-0}" = 1 ] && [ "${UPDATE_OK:-0}" != 1 ]; then
        warn "the update failed: rolling back to the previous version"
        update_rollback
        update_notify "The MacShell update failed and was rolled back (backup: $BACKUP_DIR/$BACKUP_TS)."
    fi
    resume_shell
    [ -n "$TMP" ] && rm -rf "$TMP"
    [ -n "$PRECOMPILE_TMP" ] && rm -rf "$PRECOMPILE_TMP"
    return "$rc"
}
trap cleanup EXIT
make_login_tmp() { TMP=$(mktemp -d "${TMPDIR:-/tmp}/macshell-login.XXXXXX") || die "cannot create a temporary folder"; }

fetch_source() {
    if [ -n "$FROM_DIR" ]; then
        [ -d "$FROM_DIR" ] || die "--from-dir: $FROM_DIR is not a folder"
        SRC_ROOT=$(cd "$FROM_DIR" && pwd)
        [ -n "$RESOLVED_ID" ] || { RESOLVED_ID="local"; RESOLVED_TYPE="local"; }
        return 0
    fi
    local here="${BASH_SOURCE[0]:-}"
    if [ -z "$REF" ] && [ -n "$here" ] && [ -f "$here" ]; then
        local d; d=$(cd "$(dirname "$here")" && pwd)
        if [ -f "$d/shell.qml" ] || [ -f "$d/MacShell/shell.qml" ] || [ -f "$d/MacLock/shell.qml" ]; then
            SRC_ROOT="$d"
            if git -C "$d" rev-parse --short HEAD >/dev/null 2>&1; then
                RESOLVED_ID=$(git -C "$d" rev-parse HEAD); RESOLVED_TYPE="commit"
            else
                RESOLVED_ID="local"; RESOLVED_TYPE="local"
            fi
            # a clone: is GitHub ahead of it? then install the newer version instead (unless --local / uncommitted edits)
            if [ "$LOCAL_ONLY" != 1 ] && [ "$UPDATE_MODE" != 1 ] && [ "$RESOLVED_TYPE" = commit ] && have curl \
               && [ -z "$(git -C "$d" status --porcelain 2>/dev/null)" ]; then
                local remote; remote=$(branch_sha)
                if [ -n "$remote" ] && [ "$remote" != "$RESOLVED_ID" ]; then
                    step "A newer version is on GitHub (${RESOLVED_ID:0:7} -> ${remote:0:7}): installing that"
                    RESOLVED_ID=""; RESOLVED_TYPE=""
                    local here_skip=1
                fi
            fi
            if [ -z "${here_skip:-}" ]; then
                step "Installing from the local copy in $d"
                return 0
            fi
        fi
    fi
    resolve_version
    step "Downloading $REPO ($RESOLVED_TYPE: $RESOLVED_ID)"
    TMP=$(mktemp -d)
    mkdir -p "$TMP/src"
    "${CURL[@]}" --max-time 180 "https://github.com/$REPO/archive/$RESOLVED_ID.tar.gz" | tar -xz --strip-components=1 -C "$TMP/src" \
        || die "download failed (https://github.com/$REPO/archive/$RESOLVED_ID.tar.gz)"
    SRC_ROOT="$TMP/src"
    ok "downloaded"
}

backup_current() { # backup_current <dest> <name>
    local dest="$1" name="$2" stage final
    [ -d "$dest" ] && [ -n "$(ls -A "$dest" 2>/dev/null)" ] || return 0
    [ -n "$BACKUP_TS" ] || BACKUP_TS=$(date +%Y%m%d-%H%M%S)
    mkdir -p "$BACKUP_DIR/$BACKUP_TS"
    final="$BACKUP_DIR/$BACKUP_TS/$name"
    stage=$(mktemp -d "$BACKUP_DIR/$BACKUP_TS/.$name.XXXXXX") || return 1
    if ! cp -a "$dest/." "$stage/"; then
        rm -rf -- "$stage"
        warn "could not back up $name to $BACKUP_DIR/$BACKUP_TS/"
        return 1
    fi
    rm -rf -- "$final"
    if ! mv -T -- "$stage" "$final"; then
        rm -rf -- "$stage"
        warn "could not save the backup of $name"
        return 1
    fi
    ok "previous $name saved to $BACKUP_DIR/$BACKUP_TS/"
    # keep the three newest
    ls -1dt "$BACKUP_DIR"/*/ 2>/dev/null | tail -n +4 | while read -r old; do rm -rf "$old"; done
}

backup_file() { # backup_file <name> <path>... — remember single installed files (the bin tools) for this run's rollback
    local name="$1" f; shift
    [ -n "$BACKUP_TS" ] || BACKUP_TS=$(date +%Y%m%d-%H%M%S)
    for f in "$@"; do
        [ -f "$f" ] || continue
        mkdir -p "$BACKUP_DIR/$BACKUP_TS/$name"
        cp -a "$f" "$BACKUP_DIR/$BACKUP_TS/$name/" 2>/dev/null || true
    done
}

restore_file() { # restore_file <name> <dir> — put the backed-up single files back into <dir>
    local name="$1" dir="$2" d f
    [ -n "$BACKUP_TS" ] && [ -d "$BACKUP_DIR/$BACKUP_TS/$name" ] || return 1
    d="$BACKUP_DIR/$BACKUP_TS/$name"
    mkdir -p "$dir"
    for f in "$d"/*; do
        [ -f "$f" ] || continue
        cp -a "$f" "$dir/$(basename -- "$f")" || return 1
    done
    return 0
}

restore_component() { # restore_component <dest> <name> — revert one component to this run's backup
    local dest="$1" name="$2"
    local src="$BACKUP_DIR/$BACKUP_TS/$name"
    [ -n "$BACKUP_TS" ] && [ -d "$src" ] || return 1
    dest=$(dir_path "$dest")
    mkdir -p "$(dirname "$dest")"
    # stage the backup next to the live folder so a failed copy never touches the running config
    local stage; stage=$(mktemp -d "$dest.restore.XXXXXX") || return 1
    if ! cp -a "$src"/. "$stage"/; then rm -rf "$stage"; return 1; fi
    if [ -d "$dest" ] && have rsync; then
        # restore a live folder in place (--ignore-times keeps same-size/same-mtime files from surviving the rollback;
        # keeping the root inode preserves a running Quickshell's file watches for the next update)
        if ! rsync -a --delete --delay-updates --ignore-times "$stage"/ "$dest"/; then
            rm -rf "$stage" "$dest/.~tmp~"; return 1
        fi
        rm -rf "$stage"
    else
        swap_tree "$stage" "$dest" || { rm -rf "$stage"; return 1; }
    fi
    ok "previous $name restored"
}

update_notify() { # update_notify <message> — desktop notice even when the updater runs unattended
    command -v notify-send >/dev/null 2>&1 && notify-send -u critical "MacShell" "$*" >/dev/null 2>&1 || true
}

update_rollback() { # revert every component this run backed up (no-op when nothing was installed yet)
    [ -n "$BACKUP_TS" ] || return 0
    pause_shell "$DEST" "$NAME"
    restore_component "$DEST" "$NAME" || true
    [ -d "$DEST" ] && touch "$DEST/shell.qml" 2>/dev/null || true
    if [ -n "${LOCK_ROOT:-}" ]; then
        pause_shell "$LOCK_DEST" "$LOCK_NAME"
        restore_component "$LOCK_DEST" "$LOCK_NAME" || true
    fi
    [ -n "${GREETER_ROOT:-}" ] && { restore_component "$GREETER_DEST" "$GREETER_NAME" || true; }
    # The same run also replaced the helper tree and the bin tools (macshell-start/update); leaving those new
    # kept the installation in a mixed state after a rollback (BUG-212).
    [ -n "${HYPR_MAC_DIR:-}" ] && { restore_component "$HYPR_MAC_DIR" hypr-macshell || true; }
    restore_file bin "$BIN_DIR" || true
    restore_file hyprlua "$HYPR_DIR" || true            # an older shell does not know the events newer keybinds send
    # otherwise the version that did not start counts as installed and the next check says "up to date"
    [ -z "$STATE_BEFORE" ] || printf '%s\n' "$STATE_BEFORE" > "$STATE_DIR/state.env"
    resume_shell    # last: the old shell needs its old helpers back when it reloads
    return 0
}

# repository files that are not part of a Quickshell config (MacLock is excluded so it never ends up inside MacShell)
EXCLUDES=(.git .github install.sh macshell-update macshell-start hypr-macshell README.md README LICENSE LICENSE.md docs compat screenshots scripts sounds shared "$LOCK_NAME" "$GUI_NAME" "$GREETER_NAME")
LOCK_EXCLUDES=(.git .github shared)

# the destination is emptied of files the source does not have (rsync --delete): refuse folders that are obviously not a
# shell's own config folder (a mistyped MACSHELL_DEST=$HOME would otherwise be wiped)
safe_dest() { # safe_dest <path> <variable name> [allowed parent] — prints the canonical path, returns 1 when unsafe
    local raw="${1:-}" name="${2:-destination}" allowed="${3:-}" p home cfg data base protected
    if [ -z "$raw" ]; then warn "$name is empty"; return 1; fi
    if [[ "$raw" == *".."* ]] && [[ "$raw" =~ (^|/)\.\.(/|$) ]]; then
        warn "$name=$raw contains '..'; refusing to install there"; return 1
    fi
    if [ -L "$raw" ]; then warn "$name=$raw is a symlink; refusing to install there"; return 1; fi
    if ! command -v realpath >/dev/null 2>&1; then warn "realpath is required to validate $name"; return 1; fi
    p=$(realpath -m -- "$raw" 2>/dev/null) || { warn "$name=$raw cannot be resolved"; return 1; }
    p="${p%/}"; [ -n "$p" ] || p="/"
    home=$(realpath -m -- "${HOME:-/}" 2>/dev/null || printf '%s' "${HOME:-/}")
    cfg=$(realpath -m -- "${CONFIG_HOME:-${HOME:-}/.config}" 2>/dev/null || printf '%s' "${CONFIG_HOME:-}")
    data=$(realpath -m -- "${DATA_HOME:-${HOME:-}/.local/share}" 2>/dev/null || printf '%s' "${DATA_HOME:-}")
    home="${home%/}"; [ -n "$home" ] || home="/"
    cfg="${cfg%/}"; [ -n "$cfg" ] || cfg="/"
    data="${data%/}"; [ -n "$data" ] || data="/"
    if [ -z "$allowed" ]; then
        case "$name" in
            GUI_DEST|GREETER_DEST) allowed="$data/macshell" ;;
            *) allowed="$cfg/quickshell" ;;
        esac
    fi
    base=$(realpath -m -- "$allowed" 2>/dev/null) || { warn "$name=$raw has an invalid target parent"; return 1; }
    base="${base%/}"; [ -n "$base" ] || base="/"
    for protected in / /usr /etc /var /opt /bin /sbin /lib /lib64 /boot /home /root /tmp /dev /proc /sys /run \
        "$home" "$cfg" "$data" "$home/.local" "$cfg/quickshell"; do
        [ -n "$protected" ] || continue
        if [ "$protected" = "/" ]; then
            [ "$p" = "/" ] && { warn "$name=$raw is not a safe place to install into (pick a folder of its own, e.g. $CONFIG_HOME/quickshell/$NAME)"; return 1; }
            continue
        fi
        if [ "$p" = "$protected" ] || [[ "$protected" == "$p"/* ]]; then
            warn "$name=$raw is not a safe place to install into (pick a folder of its own, e.g. $CONFIG_HOME/quickshell/$NAME)"
            return 1
        fi
    done
    if [ "$base" = "/" ]; then
        [ "$p" != "/" ] || { warn "$name=$raw is not a safe place to install into"; return 1; }
    elif [ "$p" = "$base" ] || [[ "$p" != "$base"/* ]]; then
        warn "$name=$raw is not a dedicated folder inside $base; refusing to install there"
        return 1
    fi
    printf '%s\n' "$p"
    return 0
}

# dir_path <folder>: the path without trailing slashes, so "<dir>/" and "<dir>" behave the same. With a trailing
# slash the staging folder below was created INSIDE the target and the swap could not move the folder at all.
dir_path() {
    local p="${1:-}"
    while [ "${#p}" -gt 1 ] && [ "${p%/}" != "$p" ]; do p="${p%/}"; done
    printf '%s' "$p"
}

# ── pause a running shell (the same text is in install.sh and MacShell/macshell-update; tests/test_macshell_update.py compares it) ──
# Quickshell reloads as soon as ONE watched file changes. Halfway through a copy that is a mix of two versions: a QML type the
# update adds "is not a type" yet, and the logged error rolls a good update back. So the shells running from <dest> are paused
# while its files change; afterwards they see all changes at once and reload once, with everything in place.
PAUSED_PIDS=()
PAUSED_DIRS=()
PAUSE_GUARDS=()
# Wakes the shells when this script can no longer do it: it is gone, or neither it nor a child of it has used the CPU, read or
# written anything for <idle> seconds. A slow copy goes on for as long as it moves; 10 minutes are the end in any case.
# shellcheck disable=SC2016 # the guard expands its own variables
PAUSE_GUARD='
owner=$1 idle=$2 quiet=0 last=; shift 2
activity() { cat "/proc/$1/stat" "/proc/$1/io"; local c; for c in $(pgrep -P "$1"); do [ "$c" = $$ ] || activity "$c"; done; }
while [ "$SECONDS" -lt 600 ] && [ "$quiet" -lt "$idle" ] && grep -q "^State:.[^ZX]" "/proc/$owner/status"; do
    now=$(activity "$owner"); quiet=$((quiet + 1))
    [ "$now" = "$last" ] || quiet=0
    last=$now; sleep 1
done 2>/dev/null
kill -CONT "$@"'
pause_shell() { # pause_shell <dest> <config name>
    local p e conf new=() unit guard
    for p in $(pgrep -u "$(id -u)" -f "(^|/)(qs|quickshell)( .*)? (-c|--config) $2( |\$)" 2>/dev/null || true); do
        # only shells that read this folder: another HOME or XDG_CONFIG_HOME is another installation
        e=$(tr '\0' '\n' 2>/dev/null < "/proc/$p/environ") || continue
        conf=$(sed -n 's/^XDG_CONFIG_HOME=//p' <<<"$e")
        [ -n "$conf" ] || conf="$(sed -n 's/^HOME=//p' <<<"$e")/.config"
        if [ "$conf/quickshell/$2" -ef "$1" ]; then new+=("$p"); fi
    done
    [ "${#new[@]}" -gt 0 ] || return 0
    # The guard is a unit of its own: whatever kills the whole cgroup of this script (systemctl stop, a closed terminal, the OOM
    # killer) must not take it along. Without a systemd user session (or before 254) a session of its own has to do: that
    # survives the end of the process group, not that of the cgroup.
    unit="macshell-pause-$$-$RANDOM.service"
    guard=(bash -c "$PAUSE_GUARD" _ $$ "${MACSHELL_PAUSE_IDLE_S:-60}" "${new[@]}")
    if timeout 5 systemd-run --user --quiet --collect --expand-environment=no --unit="$unit" "${guard[@]}" >/dev/null 2>&1 </dev/null; then
        PAUSE_GUARDS+=("$unit")
    else
        setsid "${guard[@]}" >/dev/null 2>&1 </dev/null &
        PAUSE_GUARDS+=("$!")
    fi
    PAUSED_PIDS+=("${new[@]}")
    PAUSED_DIRS+=("$1")
    kill -STOP "${new[@]}" 2>/dev/null || true
}
resume_shell() { # resumes everything pause_shell stopped and makes it look at its files
    local d g _
    [ "${#PAUSED_PIDS[@]}" -gt 0 ] || return 0
    for g in "${PAUSE_GUARDS[@]}"; do
        case "$g" in
            *.service) timeout 5 systemctl --user stop "$g" ;;
            *) kill "$g"; wait "$g" ;;
        esac 2>/dev/null || true
    done
    kill -CONT "${PAUSED_PIDS[@]}" 2>/dev/null || true
    # Quickshell only notes a replaced file as deleted and reloads on the next event of the folder. All folder events of the
    # copy arrive together with the files, so it needs one more, after it has read those. Once reloaded it ignores the rest.
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        sleep 0.2
        for d in "${PAUSED_DIRS[@]}"; do { : > "$d/.reload" && rm -f "$d/.reload"; } 2>/dev/null || true; done
    done
    PAUSED_PIDS=(); PAUSED_DIRS=(); PAUSE_GUARDS=()
}
# ── end of the shared text ──

# swap_tree <staged folder> <dest folder>: replace <dest> with <staged> in one rename. Both live in the same parent,
# so the rename is atomic and a running Quickshell never reloads a missing or half-filled folder.
swap_tree() {
    local stage dest old
    stage=$(dir_path "$1"); dest=$(dir_path "$2")
    old="$dest.macshell-old.$$"
    # No previous tree: a single rename creates the destination atomically.
    if [ ! -e "$dest" ]; then
        if mv -T "$stage" "$dest"; then return 0; fi
        warn "could not activate $dest"
        return 1
    fi
    # renaming two existing trees over each other with renameat2(RENAME_EXCHANGE) leaves no moment where the
    # destination is missing; the old tree ends up in $stage and is removed afterwards.
    if mv --exchange -T -- "$stage" "$dest" 2>/dev/null; then
        rm -rf "$stage"
        return 0
    fi
    # Fallback for coreutils without --exchange: keep the old tree next to the destination between the two renames.
    rm -rf "$old"
    if ! mv -T "$dest" "$old"; then warn "could not move $dest aside"; return 1; fi
    if ! mv -T "$stage" "$dest"; then
        [ -e "$old" ] && mv -T "$old" "$dest"
        warn "could not activate $dest"
        return 1
    fi
    rm -rf "$old"
    return 0
}

sync_files() { # sync_files <source-folder> <dest> <exclude>...
    local qml_root="$1" e dest stage
    dest=$(dir_path "$2")
    shift 2
    local excludes=("$@")
    mkdir -p "$(dirname "$dest")"
    # Build the complete tree next to the live folder first, so a failed copy never touches the installed config.
    stage=$(mktemp -d "$dest.new.XXXXXX") || return 1
    local args=() targs=()
    for e in "${excludes[@]}"; do args+=("--exclude=/$e"); targs+=("--exclude=./$e"); done
    args+=("--exclude=__pycache__" "--exclude=*.pyc" "--exclude=*.bak*")
    targs+=("--exclude=__pycache__" "--exclude=*.pyc" "--exclude=*.bak*")
    if have rsync; then
        if ! rsync -a "${args[@]}" "$qml_root"/ "$stage"/; then
            rm -rf "$stage"; warn "could not copy $qml_root"; return 1
        fi
        if [ -d "$dest" ]; then
            # Update a live directory in place (rsync --delay-updates swaps files, not the watched root folder):
            # replacing the root inode made a running Quickshell miss the reload and stay on the old version.
            # --ignore-times: "same size, same second" would keep an old mtime, and Qt then rejects the bytecode stamped for it.
            if ! rsync -a --delete --ignore-times --delay-updates "${args[@]}" "$stage"/ "$dest"/; then
                rm -rf "$stage" "$dest/.~tmp~"; warn "could not copy $qml_root"; return 1
            fi
            rm -rf "$stage"
            return 0
        fi
    else
        if ! tar -C "$qml_root" "${targs[@]}" -cf - . | tar -C "$stage" -xf -; then
            rm -rf "$stage"; warn "could not copy $qml_root"; return 1
        fi
        # shared/ is excluded above and synced separately: carry the live copy into the staged tree, or the swap would
        # leave the config without shared/ until sync_shared runs (the reload would hit a broken config, BUG-044)
        if [ -d "$dest/shared" ] && [ ! -e "$stage/shared" ]; then
            cp -a "$dest/shared" "$stage/shared" || { rm -rf "$stage"; return 1; }
        fi
    fi
    swap_tree "$stage" "$dest" || { rm -rf "$stage"; return 1; }
}

# the shared QML/JS/shader module lives once at <repo>/shared and is copied next to each config, so every
# config's `import "shared"` resolves at runtime (MacShell/MacLock under ~/.config/quickshell, MacInstaller
# under ~/.local/share/macshell). The deployed copies are build output, never edited in the repository.
sync_shared() { # sync_shared <component-root> <dest-config-dir>
    local root="$1" dest s stage
    dest=$(dir_path "$2")
    s="$(cd "$(dirname "$root")" && pwd)/shared"
    if [ -d "$s" ]; then
        mkdir -p "$(dirname "$dest")"
        stage=$(mktemp -d "$(dirname "$dest")/.shared.new.XXXXXX") || return 1
        if have rsync; then
            # --delay-updates: the staged shared/ appears in one go, then updates the live folder in place so a running
            # Quickshell keeps its file watches on shared/ as well.
            if ! rsync -a --delay-updates "$s"/ "$stage"/; then rm -rf "$stage"; return 1; fi
        else
            # no rsync: staged copy + one rename, never "rm -rf shared" next to a running shell (BUG-213)
            if ! cp -a "$s"/. "$stage"/; then rm -rf "$stage"; return 1; fi
        fi
        if [ -d "$dest/shared" ] && have rsync; then
            if ! rsync -a --delete --ignore-times --delay-updates "$stage"/ "$dest/shared"/; then
                rm -rf "$stage" "$dest/shared/.~tmp~"; return 1
            fi
            rm -rf "$stage"
        else
            swap_tree "$stage" "$dest/shared" || { rm -rf "$stage"; return 1; }
        fi
    else
        warn "shared/ not found next to $(basename "$root"): the config will not load"
    fi
    return 0
}

find_qmlcachegen() { # Qt keeps it outside PATH; the Qt 6 folders come first because a bare "qmlcachegen" may be Qt 5's
    local q
    if [ -n "${MACSHELL_QMLCACHEGEN+set}" ]; then
        [ -n "$MACSHELL_QMLCACHEGEN" ] && have "$MACSHELL_QMLCACHEGEN" && printf '%s' "$MACSHELL_QMLCACHEGEN"
        return
    fi
    for q in /usr/lib/qt6/qmlcachegen /usr/lib/qt6/libexec/qmlcachegen /usr/lib64/qt6/libexec/qmlcachegen /usr/libexec/qt6/qmlcachegen qmlcachegen6 qmlcachegen; do
        if have "$q"; then printf '%s' "$q"; return 0; fi
    done
    return 1
}

# precompile_qml <component-root>: copies the component and its shared/ to $PRECOMPILE_TMP/{$NAME,shared} and puts Qt's
# bytecode (X.qmlc / X.jsc) next to every X.qml / X.js there, so the first start after an update need not compile
# them. The source tree is never written to. Returns 1 when there is nothing better to install than the plain source.
precompile_qml() {
    local root="$1" tool shared out
    tool=$(find_qmlcachegen) || { say "  qmlcachegen was not found: installing without precompiled QML (the first start takes a little longer)"; return 1; }
    have python3 || { say "  python3 was not found: installing without precompiled QML"; return 1; }
    PRECOMPILE_TMP=$(mktemp -d "${TMPDIR:-/tmp}/macshell-qml.XXXXXX") || { PRECOMPILE_TMP=""; return 1; }
    sync_files "$root" "$PRECOMPILE_TMP/$NAME" "${EXCLUDES[@]}" || { warn "could not stage the files: installing without precompiled QML"; return 1; }
    shared="$(cd "$(dirname "$root")" && pwd)/shared"
    if [ -d "$shared" ]; then
        { mkdir "$PRECOMPILE_TMP/shared" && cp -a "$shared"/. "$PRECOMPILE_TMP/shared"/; } || { warn "could not stage shared/: installing without precompiled QML"; return 1; }
    fi
    out=$(python3 -I - "$tool" "$PRECOMPILE_TMP" <<'PY'
# Header of a .qmlc/.jsc (Qt 6, QV4::CompiledData::Unit), every number little-endian on every CPU:
#   0-7 magic "qv4cdata" | 8-11 format version | 12-15 Qt version | 16-23 int64: mtime of the source in ms since 1970
# Qt ignores the bytecode when 16-23 differs from the source file's mtime, but skips that check when the field is 0, and
# qmlcachegen always writes 0: unstamped bytecode would keep running after its source was edited.
import os, shutil, struct, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

tool, root = sys.argv[1], Path(sys.argv[2])
deadline = time.monotonic() + 60
for old in [*root.rglob("*.qmlc"), *root.rglob("*.jsc")]:
    old.unlink()
# the installer touches the main shell.qml at the very end, which would outdate its bytecode anyway
files = [f for ext in ("*.qml", "*.js") for f in root.rglob(ext)
         if f.is_file() and not f.is_symlink() and f.name != "shell.qml"]

def build(src):
    out = src.with_name(src.name + "c")
    try:
        subprocess.run([tool, "--only-bytecode", "-o", str(out), str(src)], check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=max(0.1, deadline - time.monotonic()))
        data = bytearray(out.read_bytes())
        if data[:8] != b"qv4cdata" or len(data) < 24 or struct.unpack_from("<q", data, 16)[0] != 0:
            raise ValueError("unknown bytecode header")
        # whole seconds survive every way of copying (tar drops the fraction); 0 would switch Qt's check off
        sec = int(src.stat().st_mtime)
        if sec <= 0:
            sec = int(time.time())
        os.utime(src, (sec, sec))
        struct.pack_into("<q", data, 16, sec * 1000)
        out.write_bytes(data)
        shutil.copymode(src, out)
        return True
    except (OSError, ValueError, subprocess.SubprocessError):
        out.unlink(missing_ok=True)
        return False

with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
    done = list(pool.map(build, files))
print(sum(done), len(done))
PY
    ) || { warn "precompiling failed: installing without precompiled QML"; return 1; }
    if [ "${out% *}" = "${out#* }" ]; then ok "${out% *} QML/JS files precompiled"
    else warn "${out% *} of ${out#* } QML/JS files precompiled; the others are compiled at the first start"; fi
    return 0
}

# the start script used by the autostart line: waits for the compositor, never starts a second copy,
# restarts the shell when it crashes (and gives up when it dies right away over and over)
write_start_script() {
    mkdir -p "$BIN_DIR" "$LINK_DIR"
    cat > "$BIN_DIR/.macshell-start.new" <<'START'
#!/bin/sh
# macshell-start: starts MacShell for the Hyprland session (the autostart line runs this).
#   macshell-start [ConfigName]      default: MacShell
# Your own environment variables go in ~/.config/macshell/env   (for example: export QS_ICON_THEME=Papirus)
# Everything the shell prints is kept in ~/.local/state/macshell/<ConfigName>.log
NAME="${1:-MacShell}"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/macshell"
LOG="$STATE/$NAME.log"
AUTO="$STATE/auto-env"
PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"; export PATH

mkdir -p "$STATE" 2>/dev/null
# keep the log small
if [ -f "$LOG" ] && [ "$(wc -c < "$LOG" 2>/dev/null | tr -d ' ')" -gt 1048576 ] 2>/dev/null; then mv -f "$LOG" "$LOG.old" 2>/dev/null; fi
log() { printf '%s macshell-start: %s\n' "$(date '+%F %T')" "$*" >> "$LOG" 2>/dev/null; }

command -v qs >/dev/null 2>&1 || { echo "macshell-start: qs (quickshell) not found in PATH" >&2; log "qs (quickshell) not found in PATH"; exit 1; }

# wait (up to 20 s) until the Wayland socket exists
i=0
while [ "$i" -lt 100 ]; do
    if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/$WAYLAND_DISPLAY" ]; then break; fi
    i=$((i + 1)); sleep 0.2
done

# already running on this compositor (same Wayland socket)? then there is nothing to do. Shells on another socket, such
# as test instances with their own runtime dir, do not count. Without /proc or WAYLAND_DISPLAY any copy counts.
sock() { case "$2" in /*) printf '%s' "$2" ;; *) printf '%s/%s' "${1:-/run/user/$(id -u)}" "$2" ;; esac; }
me=$(sock "${XDG_RUNTIME_DIR:-}" "${WAYLAND_DISPLAY:-}")
for p in $(pgrep -u "$(id -u)" -f "(^|/)(qs|quickshell)( .*)? (-c|--config) $NAME( |\$)" 2>/dev/null); do
    if [ -z "${WAYLAND_DISPLAY:-}" ] || [ ! -r /proc/self/environ ]; then exit 0; fi
    e=$(tr '\0' '\n' < "/proc/$p/environ" 2>/dev/null) || { [ -d "/proc/$p" ] && exit 0; continue; }   # unreadable counts, gone does not
    [ "$(sock "$(printf '%s\n' "$e" | sed -n 's/^XDG_RUNTIME_DIR=//p')" "$(printf '%s\n' "$e" | sed -n 's/^WAYLAND_DISPLAY=//p')")" = "$me" ] && exit 0
done

# keep the login screen's copy of your wallpaper, picture and settings current (only when the login screen is installed)
if [ -d /var/lib/macshell-greeter/users ] && command -v macshell-greeter-sync >/dev/null 2>&1; then
    ( sleep 8; macshell-greeter-sync --quiet ) >/dev/null 2>&1 &
fi

# ── environment: the variables Qt and Quickshell need, whatever started this script ──
export XDG_SESSION_TYPE="${XDG_SESSION_TYPE:-wayland}"
export XDG_CURRENT_DESKTOP="${XDG_CURRENT_DESKTOP:-Hyprland}"
export XDG_SESSION_DESKTOP="${XDG_SESSION_DESKTOP:-Hyprland}"
export QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-wayland}"
# name the system time zone (Europe/Berlin) so tzset()/QDateTime stop stat()ing /etc/localtime ~46x/s. It has to be the
# IANA name: every app started from the shell inherits TZ, and ICU (Steam, Chromium, Node) cannot read ":/etc/localtime"
# (time zone "Etc/Unknown"), so an inherited one is replaced as well. No name found: TZ stays unset, which all of them read.
# A user-set TZ (environment, auto-env or ~/.config/macshell/env loaded below) always wins.
case "${TZ:-:/etc/localtime}" in :/etc/localtime)
    TZ=$(readlink -f /etc/localtime 2>/dev/null | sed -n 's#^.*/zoneinfo/##p')
    [ -n "$TZ" ] || TZ=$(cat /etc/timezone 2>/dev/null)
    if [ -n "$TZ" ] && [ -f "/usr/share/zoneinfo/$TZ" ]; then export TZ; else unset TZ; fi ;;
esac
# Quickshell's allocator (jemalloc) hands freed memory back to the system only while the same arena keeps allocating, so
# after a reload or an image burst it keeps 40-160 MiB it no longer uses; a background thread returns it within seconds,
# and disabling THP avoids 2 MiB page-promotion bloat on THP=always kernels. Two arenas and small thread caches keep the ~40
# mostly idle threads (Mesa, Qt, PipeWire) from hoarding pages of their own (-60 MiB)
export MALLOC_CONF="${MALLOC_CONF:-background_thread:true,thp:never,metadata_thp:disabled,dirty_decay_ms:1000,muzzy_decay_ms:0,narenas:2,tcache_max:4096}"
# graphics settings this script picked by itself after crashes (lowest priority), then your own settings, which win
if [ -f "$AUTO" ]; then set -a; . "$AUTO"; set +a; fi
if [ -f "$CONF/macshell/env" ]; then set -a; . "$CONF/macshell/env"; set +a; fi
# icon theme: yours (QS_ICON_THEME or qt6ct), else the GTK one, else the first well-known theme that is installed
if [ -z "${QS_ICON_THEME:-}" ] && [ -z "${QT_QPA_PLATFORMTHEME:-}" ]; then
    has_theme() { [ -f "/usr/share/icons/$1/index.theme" ] || [ -f "$HOME/.local/share/icons/$1/index.theme" ] || [ -f "$HOME/.icons/$1/index.theme" ]; }
    t=""
    for f in "$CONF/gtk-3.0/settings.ini" "$CONF/gtk-4.0/settings.ini"; do
        [ -n "$t" ] && break
        [ -f "$f" ] && t=$(sed -n 's/^gtk-icon-theme-name *= *//p' "$f" | head -n1)
    done
    if [ -z "$t" ] || ! has_theme "$t"; then
        t=""
        for c in Papirus-Dark Papirus WhiteSur-dark WhiteSur Tela Adwaita breeze Numix; do
            if has_theme "$c"; then t="$c"; break; fi
        done
    fi
    [ -n "$t" ] && export QS_ICON_THEME="$t"
fi
# portals and services started later by D-Bus / systemd need to know the session too
if command -v dbus-update-activation-environment >/dev/null 2>&1; then
    dbus-update-activation-environment --systemd WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE XDG_SESSION_DESKTOP >/dev/null 2>&1
fi

# ── wallpaper: awww forgets it at every reboot. If awww was used before (and no other wallpaper tool runs), bring it back
# now; the shell also re-applies the wallpaper you picked, a few seconds later.
if command -v awww-daemon >/dev/null 2>&1 && [ -n "$(ls -A "${XDG_CACHE_HOME:-$HOME/.cache}/awww" 2>/dev/null)" ] \
   && ! pgrep -x hyprpaper >/dev/null 2>&1 && ! pgrep -x swaybg >/dev/null 2>&1 && ! pgrep -x mpvpaper >/dev/null 2>&1; then
    (
        awww query >/dev/null 2>&1 || setsid awww-daemon >/dev/null 2>&1 &
        n=0; while [ "$n" -lt 20 ]; do awww query >/dev/null 2>&1 && break; n=$((n + 1)); sleep 0.25; done
        awww restore >/dev/null 2>&1
    ) &
fi

# ── run the shell; restart it when it crashes. After repeated failed starts, try simpler graphics settings (only the
# ones you have not set yourself): OpenGL, then the basic render loop, then software drawing (no Liquid Glass).
# A setting that gets the shell running is remembered in $AUTO (delete that file to go back to the defaults).
applied=""; soft=0
rung() { # rung <number of quick crashes so far>
    [ "$1" -ge 2 ] || return 0
    if [ -z "${QSG_RHI_BACKEND:-}" ]; then export QSG_RHI_BACKEND=opengl; applied="$applied QSG_RHI_BACKEND=opengl"; fi
    [ "$1" -ge 3 ] || return 0
    if [ -z "${QSG_RENDER_LOOP:-}" ]; then export QSG_RENDER_LOOP=basic; applied="$applied QSG_RENDER_LOOP=basic"; fi
    [ "$1" -ge 4 ] || return 0
    if [ -z "${QT_QUICK_BACKEND:-}" ]; then export QT_QUICK_BACKEND=software; soft=1; fi
}
# centiseconds since boot (/proc/uptime): monotonic and sub-second, unlike date +%s, whose truncated seconds can
# credit up to a second extra
cs() { read -r u _ < /proc/uptime; echo $(( ${u%.*} * 100 + 1${u#*.} - 100 )); }
fast=0
while :; do
    rung "$fast"
    log "starting ${MACSHELL_QS:-qs} -c $NAME (attempt $((fast + 1)))${applied:+, fallback settings:$applied}$([ "$soft" = 1 ] && printf ' QT_QUICK_BACKEND=software')"
    start=$(cs)
    # The detailed log writes one line per .desktop file whenever anything changes next to an XDG data dir ($HOME included)
    "${MACSHELL_QS:-qs}" --no-detailed-logs -c "$NAME" >>"$LOG" 2>&1 &
    pid=$!
    # Did the shell start? The watcher only notes what hyprctl answered while qs runs, in $seen:
    #   ipc        hyprctl answered once
    #   up <time>  a reply listed a mac* layer (menu bar, dock, ...) of this pid; <time> = $(cs) when that reply arrived
    # Once qs has ended, the launcher stops the watcher and decides: started = qs ended 5 s or more after "up". Only if
    # hyprctl never answered (no Hyprland IPC to ask: then a shell that crashes after hours would count as a failed
    # start), qs ending 5 s or more after its start counts instead.
    seen="$STATE/.seen-$NAME"; : > "$seen"
    ( while kill -0 "$pid" 2>/dev/null; do
        if layers=$(hyprctl layers 2>/dev/null); then
            if printf '%s\n' "$layers" | grep -q "namespace: mac[^,]*, pid: $pid\$"; then echo "up $(cs)" >> "$seen"; break; fi
            grep -qx ipc "$seen" || echo ipc >> "$seen"
        fi
        sleep 1
      done ) &
    watch=$!
    if [ -n "$applied" ] && [ "$soft" = 0 ] && [ ! -s "$AUTO" ]; then
        keep="$applied"
        ( sleep 10; if kill -0 "$pid" 2>/dev/null; then for kv in $keep; do printf '%s\n' "$kv"; done > "$AUTO"; log "remembered:$keep"; fi ) &
    fi
    wait "$pid"
    rc=$?
    now=$(cs)
    kill "$watch" 2>/dev/null; wait "$watch" 2>/dev/null  # a note written meanwhile is still timed before $now
    case "$rc" in 0|130|143) exit 0 ;; esac          # quit on purpose (qs kill / Ctrl+C / SIGTERM)
    up=$(sed -n 's/^up //p' "$seen")
    started=0
    # 501 ticks: both ends are truncated to the centisecond, so 500 can be up to one tick short of 5 s
    if [ -n "$up" ]; then [ $((now - up)) -ge 501 ] && started=1
    elif ! grep -qx ipc "$seen" && [ $((now - start)) -ge 501 ]; then started=1
    fi
    log "qs exited with code $rc after $(((now - start) / 100)) s$([ "$started" = 1 ] || printf ', before the shell was ready')"
    if [ "$started" = 1 ]; then fast=0; else fast=$((fast + 1)); fi
    # MACSHELL_QS (set in the env file, e.g. by contrib/quickshell-capture-fix) is another qs binary: when it keeps
    # failing at start, go back to the packaged qs before trying simpler graphics settings
    if [ "$fast" -ge 2 ] && [ -n "${MACSHELL_QS:-}" ]; then log "$MACSHELL_QS keeps failing, using the packaged qs"; MACSHELL_QS=""; fast=0; fi
    # The packaged qs fails too and was built for another Qt (a Qt update without a rebuilt quickshell package):
    # MACSHELL_QS_MANAGE (contrib/quickshell-capture-fix) builds Quickshell for the installed Qt, once. Takes minutes.
    if [ "$fast" -ge 2 ] && [ -z "${MACSHELL_QS:-}" ] && [ -n "${MACSHELL_QS_MANAGE:-}" ] && ! qs --private-check-compat >/dev/null 2>&1; then
        log "the packaged qs was built for another Qt, building Quickshell for the installed one"
        if MACSHELL_QS=$("$MACSHELL_QS_MANAGE" recover 2>>"$LOG"); then log "built $MACSHELL_QS"; else log "that build failed"; MACSHELL_QS=""; fi
        MACSHELL_QS_MANAGE=""; fast=0
    fi
    if [ "$fast" -ge 6 ]; then
        msg="MacShell keeps crashing right after it starts. See $LOG   (or run:  qs -c $NAME   and  bash install.sh --doctor)"
        echo "macshell-start: $msg" >&2
        log "giving up: $msg"
        command -v notify-send >/dev/null 2>&1 && notify-send -u critical "MacShell" "$msg"
        exit 1
    fi
    sleep 1
done
START
    chmod +x "$BIN_DIR/.macshell-start.new" && mv -f "$BIN_DIR/.macshell-start.new" "$BIN_DIR/macshell-start"
    ln -sf "$BIN_DIR/macshell-start" "$LINK_DIR/macshell-start"
}

# ───────────── compatibility: Qt older than 6.9, missing "Inter Variable" font ─────────────
qt_version() {
    local v="" t
    for t in qtpaths6 qtpaths-qt6 qmake6 qmake-qt6; do
        have "$t" || continue
        if [[ "$t" = qtpaths* ]]; then v=$("$t" --qt-version 2>/dev/null); else v=$("$t" -query QT_VERSION 2>/dev/null); fi
        [ -n "$v" ] && { echo "$v"; return 0; }
    done
    if have pkg-config; then v=$(pkg-config --modversion Qt6Core 2>/dev/null); [ -n "$v" ] && { echo "$v"; return 0; }; fi
    [ -n "$PM" ] || detect_pm
    case "$PM" in
        apt)    v=$(dpkg-query -W -f='${Version}' libqt6core6t64 2>/dev/null || dpkg-query -W -f='${Version}' libqt6core6 2>/dev/null) ;;
        pacman) v=$(pacman -Q qt6-base 2>/dev/null | awk '{print $2}') ;;
        dnf)    v=$(rpm -q --qf '%{VERSION}' qt6-qtbase 2>/dev/null) ;;
    esac
    printf '%s' "$v" | grep -oE '^[0-9]+\.[0-9]+(\.[0-9]+)?' || true
}
version_lt() { [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n1)" = "$1" ]; }

apply_compat() { # apply_compat <source-root> <installed dirs...>
    local root="$1" qv d shim; shift
    qv=$(qt_version)
    shim="$root/compat/qt-6.8/RectangularShadow.qml"
    # RectangularShadow only exists in Qt >= 6.9. Unknown version -> install the shim, it is harmless on newer Qt.
    if [ -f "$shim" ] && { [ -z "$qv" ] || version_lt "$qv" 6.9.0; }; then
        for d in "$@"; do [ -d "$d" ] && cp -f "$shim" "$d/RectangularShadow.qml"; done
        ok "Qt ${qv:-unknown} < 6.9: installed the RectangularShadow compatibility shim"
    fi
    # MacShell asks for the "Inter Variable" font; many distros only ship static "Inter" (or none) -> alias it
    if has_inter_font && ! grep -qiw 'Inter Variable' <<< "$(fc-list -f '%{family}\n' : family 2>/dev/null)"; then
        d="${XDG_CONFIG_HOME:-$HOME/.config}/fontconfig/conf.d"
        mkdir -p "$d"
        [ -e "$d/60-macshell-inter.conf" ] && return 0
        cat > "$d/60-macshell-inter.conf" <<'FCEOF'
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<fontconfig>
  <alias binding="same">
    <family>Inter Variable</family>
    <prefer><family>Inter</family></prefer>
  </alias>
</fontconfig>
FCEOF
        ok "font: 'Inter Variable' now falls back to the installed 'Inter'"
    fi
}

# Find the helper tree (a folder called hypr-macshell near the top of the source).
find_hypr_root() { # find_hypr_root <source-root>
    local d
    d=$(find "$1" -maxdepth 3 -type d -name hypr-macshell -not -path '*/.git/*' 2>/dev/null \
        | awk '{ print length($0) " " $0 }' | sort -n | head -n1 | cut -d' ' -f2-)
    [ -n "$d" ] && printf '%s' "$d"
}

# Copy the helper tree into ~/.config/hypr-macshell. Files that ship with MacShell are updated; the user's own
# custom/ folder is only filled in where files are missing, and extra files the user added are never deleted.
install_hypr_tree() { # install_hypr_tree <hypr-macshell source folder>
    local src="$1" f n
    [ -d "$src/scripts" ] || return 1
    backup_current "$HYPR_MAC_DIR" hypr-macshell
    mkdir -p "$HYPR_MAC_DIR"
    if have rsync; then
        rsync -a --exclude=/custom/ "$src"/ "$HYPR_MAC_DIR"/
        [ -d "$src/custom" ] && rsync -a --ignore-existing "$src/custom"/ "$HYPR_MAC_DIR/custom"/
    else
        tar -C "$src" --exclude=./custom -cf - . | tar -C "$HYPR_MAC_DIR" -xf -
        if [ -d "$src/custom" ]; then
            (cd "$src/custom" && find . -type f) | while IFS= read -r f; do
                [ -e "$HYPR_MAC_DIR/custom/$f" ] || { mkdir -p "$(dirname "$HYPR_MAC_DIR/custom/$f")"; cp -p "$src/custom/$f" "$HYPR_MAC_DIR/custom/$f"; }
            done
        fi
    fi
    # the files ship with a __HOME__ placeholder for absolute paths
    for f in hypridle.conf hyprlock/colors.conf; do
        [ -f "$HYPR_MAC_DIR/$f" ] && sed -i "s|__HOME__|$HOME|g" "$HYPR_MAC_DIR/$f"
    done
    # hypridle.conf: written when missing and updated while it is still the one we wrote, but a file you (or
    # enable-sleep-lock.sh) changed is never overwritten
    if [ -f "$HYPR_MAC_DIR/hypridle.conf" ]; then install_managed "$HYPR_MAC_DIR/hypridle.conf" "$HYPR_DIR/hypridle.conf"; fi
    find "$HYPR_MAC_DIR" -type f \( -name '*.sh' -o -name '*.py' \) -exec chmod +x {} + 2>/dev/null || true
    n=$(find "$HYPR_MAC_DIR/scripts" -maxdepth 1 -type f \( -name 'macshell-*.sh' -o -name 'macshell-*.py' \) | wc -l)
    ok "$n helper script(s) -> $SCRIPTS_DIR"
    ok "session config, hypridle / hyprlock files -> $HYPR_MAC_DIR"
    # app launchers (Finder, Photos, Clock, ...)
    n=0
    if [ -d "$src/applications" ]; then
        mkdir -p "$APPS_DIR"
        for f in "$src"/applications/*.desktop; do [ -f "$f" ] && { cp -f "$f" "$APPS_DIR/"; n=$((n+1)); }; done
        [ "$n" -gt 0 ] && { ok "$n app launcher(s) -> $APPS_DIR"; have update-desktop-database && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true; }
    fi
    # icons
    n=0
    if [ -d "$src/icons" ]; then
        mkdir -p "$ICONS_DIR"
        for f in "$src"/icons/*.svg; do [ -f "$f" ] && { cp -f "$f" "$ICONS_DIR/"; n=$((n+1)); }; done
        [ "$n" -gt 0 ] && { ok "$n icon(s) -> $ICONS_DIR"; have gtk-update-icon-cache && gtk-update-icon-cache -q -t "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true; }
    fi
    # Apple emoji font preference
    if [ -f "$src/75-apple-emoji.conf" ]; then
        mkdir -p "$FONTCONF_DIR"; cp -f "$src/75-apple-emoji.conf" "$FONTCONF_DIR/"
        have fc-cache && fc-cache -f >/dev/null 2>&1 || true
        ok "emoji font rule -> $FONTCONF_DIR"
    fi
    return 0
}

# install_managed <source> <dest>: install a file, but never overwrite a copy that was changed after we wrote it
install_managed() {
    local src="$1" dst="$2" key sum cur rec
    mkdir -p "$STATE_DIR/managed" "$(dirname "$dst")"
    key=$(printf '%s' "$dst" | tr '/' '_')
    sum=$(sha256sum "$src" | cut -d' ' -f1)
    if [ ! -e "$dst" ]; then
        cp -f "$src" "$dst"; printf '%s\n' "$sum" > "$STATE_DIR/managed/$key"; return 0
    fi
    cur=$(sha256sum "$dst" | cut -d' ' -f1)
    if [ "$cur" = "$sum" ]; then printf '%s\n' "$sum" > "$STATE_DIR/managed/$key"; return 0; fi
    rec=""; [ -f "$STATE_DIR/managed/$key" ] && rec=$(cat "$STATE_DIR/managed/$key")
    if [ -n "$rec" ] && [ "$cur" = "$rec" ]; then
        cp -f "$src" "$dst"; printf '%s\n' "$sum" > "$STATE_DIR/managed/$key"; return 0
    fi
    say "  ${D}- $dst has your own changes: left as it is (MacShell's version: $src)${N}"
    return 0
}

# MacLock is locked through lock-via-ipc.sh; maclock.sh is the older name that hypridle setups and keybinds still call
ensure_maclock_shim() {
    [ -n "${LOCK_ROOT:-}" ] || return 0
    local f="$SCRIPTS_DIR/maclock.sh"
    [ -e "$f" ] && return 0
    mkdir -p "$SCRIPTS_DIR"
    cat > "$f" <<SHIM
#!/bin/sh
# maclock.sh: lock the screen now (kept so older hypridle / keybind setups keep working).
exec sh "$LOCK_DEST/lock-via-ipc.sh" "\$@"
SHIM
    chmod +x "$f"
    ok "lock helper -> $f"
}

# a zip download (instead of a git clone / release tarball) loses the executable bit
fix_modes() { # fix_modes <installed folder>
    [ -d "$1" ] || return 0
    find "$1" -type f \( -name '*.sh' -o -name '*.py' -o -name macshell-update -o -name mac-earbuds-ctl -o -name mac-discord-ctl \) -exec chmod +x {} + 2>/dev/null || true
    return 0
}

install_extras() {
    local root="$1" f n hroot
    # helper tree: scripts (Game Mode, video wallpapers, AirDrop, lock), session config, launchers, icons
    hroot=$(find_hypr_root "$root" || true)
    if [ -n "$hroot" ] && install_hypr_tree "$hroot"; then
        :
    else
        # older layout: loose macshell-*.sh / macshell-*.py files somewhere in the source
        n=0
        while IFS= read -r f; do
            mkdir -p "$SCRIPTS_DIR"
            cp -f "$f" "$SCRIPTS_DIR/$(basename "$f")"; chmod +x "$SCRIPTS_DIR/$(basename "$f")"; n=$((n+1))
        done < <(find "$root" -type f \( -name 'macshell-*.sh' -o -name 'macshell-*.py' \) -not -path '*/.git/*' 2>/dev/null)
        if [ "$n" -gt 0 ]; then ok "$n helper script(s) -> $SCRIPTS_DIR"; else warn "no helper scripts (macshell-*.sh) and no hypr-macshell/ folder in the source: Game Mode and video wallpapers will not work (the repository is missing hypr-macshell/)"; fi
    fi
    ensure_maclock_shim
    # sounds
    n=0
    while IFS= read -r f; do
        mkdir -p "$SOUNDS_DIR"; cp -f "$f" "$SOUNDS_DIR/"; n=$((n+1))
    done < <(find "$root" -type f -name '*.wav' -path '*sounds*' -not -path '*/.git/*' 2>/dev/null)
    [ "$n" -gt 0 ] && ok "$n sound(s) -> $SOUNDS_DIR"
    # synthesize the UI sounds that are still missing (existing files are never replaced)
    if [ -f "$SCRIPTS_DIR/macshell-make-sounds.py" ] && have python3; then
        python3 "$SCRIPTS_DIR/macshell-make-sounds.py" "$SOUNDS_DIR" >/dev/null 2>&1 && ok "UI sounds ready in $SOUNDS_DIR" || warn "could not generate the UI sounds"
    elif [ "$n" -eq 0 ]; then
        warn "no UI sounds installed (the repo ships none and python3 / macshell-make-sounds.py is missing)"
    fi
    # the update tool
    f=$(find "$root" -maxdepth 3 -type f -name macshell-update -not -path '*/.git/*' 2>/dev/null | head -n1 || true)
    # remember what we are about to replace, so a failed update can put the tools back (BUG-212)
    backup_file bin "$BIN_DIR/macshell-update" "$BIN_DIR/macshell-start" "$BIN_DIR/macshell-install"
    if [ -n "$f" ]; then
        mkdir -p "$BIN_DIR" "$LINK_DIR"
        cp -f "$f" "$BIN_DIR/.macshell-update.new" && chmod +x "$BIN_DIR/.macshell-update.new" && mv -f "$BIN_DIR/.macshell-update.new" "$BIN_DIR/macshell-update"
        ln -sf "$BIN_DIR/macshell-update" "$LINK_DIR/macshell-update"
        ok "update tool -> $BIN_DIR/macshell-update"
    else
        say "  ${D}- no macshell-update tool in the source: use  macshell-install  (it checks GitHub and updates)${N}"
    fi
    write_start_script
    ok "start script -> $BIN_DIR/macshell-start"
    if [ "$GLASS_PLUGIN" = 1 ] && glass_capable; then install_glass_plugin "$root"; else remove_glass_plugin; fi
    if [ "$SKIP_AUTOSTART" != 1 ] || [ "$UPDATE_MODE" = 1 ]; then write_macshell_lua
    elif [ -n "$GLASS_ASKED" ]; then warn "--no-autostart leaves the Hyprland and kitty config alone: the terminal glass setting is saved and the next update applies it"; fi
    # a copy of this installer: run  macshell-install  any time to update, check dependencies or run the doctor
    local self="$root/install.sh"
    [ -f "$self" ] || self="${BASH_SOURCE[0]:-}"
    if [ -n "$self" ] && [ -f "$self" ]; then
        cp -f "$self" "$BIN_DIR/.macshell-install.new" && chmod +x "$BIN_DIR/.macshell-install.new" \
            && mv -f "$BIN_DIR/.macshell-install.new" "$BIN_DIR/macshell-install" && ln -sf "$BIN_DIR/macshell-install" "$LINK_DIR/macshell-install"
        ok "installer -> $LINK_DIR/macshell-install"
    fi
}

setup_python_deps() {
    [ "$SKIP_DEPS" = 1 ] && return 0
    have python3 || return 0
    local venv="$STATE_DIR/lyrics-venv"
    if [ -x "$venv/bin/python" ] && "$venv/bin/python" -c 'import syncedlyrics' >/dev/null 2>&1; then return 0; fi
    if python3 -c 'import syncedlyrics' >/dev/null 2>&1; then return 0; fi
    # An unattended update must not pull an unpinned package from the network: the provider is optional and the
    # built-in lyrics backends keep working. Only a normal install offers it.
    if [ "$UPDATE_MODE" = 1 ]; then
        say "  optional synced-lyrics provider not installed; skipping its unpinned pip install during update"
        return 0
    fi
    step "Installing optional synchronized lyrics providers"
    if python3 -m venv "$venv" && "$venv/bin/python" -m pip --disable-pip-version-check install --timeout 10 --retries 1 syncedlyrics; then
        ok "syncedlyrics installed in $venv"
    else
        warn "could not install syncedlyrics. The built-in lyrics providers are available."
    fi
}

STATE_BEFORE=""
write_state() {
    mkdir -p "$STATE_DIR"
    STATE_BEFORE=$(cat "$STATE_DIR/state.env" 2>/dev/null || true)      # a rollback puts it back
    local iv="" tmp="$STATE_DIR/.state.env.$$"
    iv=$(dir_version "$DEST")
    is_ver "$iv" || iv="$RESOLVED_VER"
    if ! {
        echo "repo=$REPO"
        echo "branch=$BRANCH"
        echo "channel=$RESOLVED_TYPE"
        echo "channel_pref=$CHANNEL"
        echo "installed=$RESOLVED_ID"
        echo "installed_version=${iv#v}"
        echo "installed_at=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        echo "dest=$DEST"
        echo "lock_dest=$LOCK_DEST"
        echo "lock_installed=$([ -n "${LOCK_ROOT:-}" ] && echo yes || echo no)"
        echo "float=$([ "$SKIP_FLOAT" = 1 ] && echo off || echo on)"
        echo "terminal_glass=$([ "$TERM_GLASS" = 1 ] && echo on || echo off)"
        echo "glass_plugin=$([ "$GLASS_PLUGIN" = 1 ] && echo on || echo off)"
    } > "$tmp"; then
        rm -f -- "$tmp"; return 1
    fi
    chmod 600 "$tmp" 2>/dev/null || true
    if ! mv -f -- "$tmp" "$STATE_DIR/state.env"; then rm -f -- "$tmp"; return 1; fi
}

# ───────────────────────── Hyprland autostart ─────────────────────────
# Hyprland 0.55+ reads hyprland.lua and ignores hyprland.conf when both exist, so the autostart goes where Hyprland
# actually looks. (The old installer always wrote "exec-once" into hyprland.conf, which a Lua session never reads.)
START_CMD() { printf 'sh %s' "$LINK_DIR/macshell-start"; }

# the blur-free terminal glass (variant A), as Lua: shared by the plain block and the plugin's fallback branch
glass_lua_blur_free() {
    cat <<'TERMGLASS_LUA'
-- Liquid Glass look for the terminal that needs no background capture: Hyprland's own setting for it stays as the user has it.
-- kitty is see-through (macshell-glass.conf), the glass comes from the window edge: Dock corner radius, a dark
-- hairline outside and a faint light inner rim. Layer rules and every other window are not touched.
-- Disable with: macshell-install --no-terminal-glass
hl.config({ decoration = {
    glow = { enabled = true, range = 2, render_power = 1,
        color = { colors = { "rgba(ffffff12)", "rgba(ffffff08)", "rgba(ffffff08)", "rgba(ffffff18)" }, angle = 90 } },
} })
-- the terminal gets the Dock's corner radius and a hairline instead of the coloured border (light when active, dark otherwise); only the terminal glows
hl.window_rule({ name = "macshell-glass-kitty", match = { class = "^(kitty)$" }, rounding = 18, border_size = 1,
    border_color = "rgba(ffffff59) rgba(00000033)" })
hl.window_rule({ name = "macshell-glass-noglow", match = { class = "negative:^(kitty)$" }, no_glow = true })
TERMGLASS_LUA
}

write_macshell_lua() {
    mkdir -p "$HYPR_DIR"
    local f="$HYPR_DIR/macshell.lua"
    if [ -f "$f" ] && ! grep -qF -- "$MACLUA_BEGIN" "$f" && [ ! -e "$f.macshell-backup" ]; then
        cp -p "$f" "$f.macshell-backup"
        ok "saved the existing $f to $f.macshell-backup"
    fi
    backup_file hyprlua "$f"
    # the module that ships with the shell (MacShell/macshell.lua) is the one that matches this version of the shell: use it.
    # The copy below is only the fallback for a source tree that does not contain it.
    local shipped="${QML_ROOT:-}/macshell.lua"
    if [ -n "${QML_ROOT:-}" ] && [ -f "$shipped" ] && grep -qF -- "$MACLUA_BEGIN" "$shipped" && grep -qF -- "$MACLUA_END" "$shipped"; then
        awk -v marker="$MACLUA_END" '$0 == marker { exit } { print }' "$shipped" > "$f"
    else
        {
            printf '%s\n' "$MACLUA_BEGIN"
            cat <<'MACSHELL_LUA'
-- autostart (remove other bars / docks / notification daemons first).
-- install.sh adds this for you; macshell-start waits for the compositor and restarts the shell if it crashes.
hl.on("hyprland.start", function()
    hl.exec_cmd("awww-daemon")
    -- Install/update Hypridle's before_sleep_cmd hook (lid close is covered when it suspends).
    hl.exec_cmd("sh ~/.config/quickshell/MacLock/enable-sleep-lock.sh")
    hl.exec_cmd("sh ~/.local/bin/macshell-start")
end)
-- The Settings window floats and centres itself when it opens, so it needs no window rule.

-- keybinds (the name after -c is the config folder name, case-sensitive)
local qs = "qs -c MacShell ipc call "
-- The shell listens for these events on Hyprland's own socket: no `qs` process has to start first, so a panel opens about 20 ms sooner.
local function act(a) return hl.dsp.event("macshell " .. a) end

hl.bind("SUPER + Z",          act("settings toggle"))
hl.bind("SUPER + V",          act("spotlight clipboard"))
hl.bind("SUPER + period",     act("spotlight emoji"))
hl.bind("SUPER + Space",      act("spotlight toggle"))
hl.bind("SUPER + X",          hl.dsp.exec_cmd("bash ~/.config/quickshell/MacShell/assets/quicklook-clipboard.sh"))  -- Quick Look: the copied file, path or picture
-- Talk to Shell AI: press, speak, press again (or Return) to send. Not bound by default; take a free key:
-- hl.bind("SUPER + A",       act("spotlight voice"))
-- Hold to talk needs a key without modifiers, so that the release always arrives:
-- hl.bind("F9",              act("spotlight voiceStart"))
-- hl.bind("F9",              act("spotlight voiceStop"), { release = true })
hl.bind("ALT + TAB",          act("switcher next"))
hl.bind("CTRL + ALT + W",     act("wallpapers toggle"))
hl.bind("SUPER + ALT + W",    act("writingtools toggle"))
hl.bind("PRINT",              act("screenshot region"))
hl.bind("SUPER + Up",         act("missioncontrol toggle"))
hl.bind("SUPER + Down",       act("expose toggle"))
hl.bind("SUPER + D",          act("desktop toggle"))

-- Hardware keys (laptop buttons too): volume, mute, brightness, media. MacShell handles them itself and shows its
-- on-screen display. If the shell is not running, wpctl / brightnessctl do the work instead.
-- "locked" keeps the keys working on the lock screen. Any earlier bind on the same key is dropped first, so a key never fires twice.
local function hw(action, fallback)
    return "sh -c '" .. qs .. "hardware " .. action .. " >/dev/null 2>&1 || " .. fallback .. "'"
end
local hwkeys = {
    { "XF86AudioRaiseVolume",  hw("volumeUp",       "wpctl set-volume -l 1 @DEFAULT_AUDIO_SINK@ 5%+"),   true  },
    { "XF86AudioLowerVolume",  hw("volumeDown",     "wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%-"),        true  },
    { "XF86AudioMute",         hw("mute",           "wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle"),       false },
    { "XF86AudioMicMute",      hw("micMute",        "wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle"),     false },
    { "XF86MonBrightnessUp",   hw("brightnessUp",   "brightnessctl -q set 5%+"),                         true  },
    { "XF86MonBrightnessDown", hw("brightnessDown", "brightnessctl -q -n1 set 5%-"),                     true  },
    { "XF86KbdBrightnessUp",   hw("kbdBrightnessUp",   "brightnessctl -q -d \"*kbd_backlight*\" set 10%+"), true  },
    { "XF86KbdBrightnessDown", hw("kbdBrightnessDown", "brightnessctl -q -d \"*kbd_backlight*\" set 10%-"), true  },
    { "XF86AudioPlay",         "playerctl play-pause",                                                   false },
    { "XF86AudioPause",        "playerctl pause",                                                        false },
    { "XF86AudioNext",         "playerctl next",                                                         false },
    { "XF86AudioPrev",         "playerctl previous",                                                     false },
}
for _, k in ipairs(hwkeys) do
    pcall(hl.unbind, k[1])
    hl.bind(k[1], hl.dsp.exec_cmd(k[2]), { locked = true, repeating = k[3] })
end
-- Caps Lock OSD: a non-consuming bind on release (the key still toggles Caps Lock as usual); the shell then reads the new state.
-- ignore_mods: on release the Lock modifier is already part of the mod mask, an exact-mods bind would never match.
hl.bind("Caps_Lock", hl.dsp.exec_cmd(hw("capsLock", "true")), { locked = true, release = true, non_consuming = true, ignore_mods = true })

-- MacLock (lock screen)
hl.bind("SUPER + L",          hl.dsp.exec_cmd("sh ~/.config/quickshell/MacLock/lock-via-ipc.sh"))

MACSHELL_LUA
        } > "$f"
    fi
    local glass="$TERM_GLASS"
    if [ "$glass" = 1 ] && ! glass_capable; then
        warn "terminal glass needs Hyprland 0.57 or newer (found ${GLASS_HYPR:-none}): left out for now, an update after the Hyprland upgrade adds it"
        glass=0
    fi
    {
        if [ "$SKIP_FLOAT" != 1 ]; then
            cat <<'FLOAT_LUA'
-- Floating windows by default (macOS-like overlapping windows).
-- Disable with: bash install.sh --no-float
hl.window_rule({ name = "macshell-float-all", match = {}, float = true })
FLOAT_LUA
        fi
        cat <<'WINLOOK_LUA'
-- macOS window look: every window gets the Dock's and the terminal glass's corner radius (18). The active window stands
-- out by a deeper, softer shadow and a fine light edge; inactive windows keep a faint shadow and an almost invisible edge.
hl.config({
    general = { border_size = 1, col = { active_border = "rgba(ffffff8c)", inactive_border = "rgba(ffffff14)" } },
    decoration = { rounding = 18, rounding_power = 2,
        shadow = { enabled = true, range = 36, render_power = 3, offset = "0 12",
            color = "rgba(0000008c)", color_inactive = "rgba(00000026)" } },
})
-- mac-preview and mac-text (matched by title): tiled like a terminal, also when everything else floats; Dock radius
hl.window_rule({ name = "macshell-preview", match = { title = "^Preview$" }, float = false, rounding = 18 })
hl.window_rule({ name = "macshell-text", match = { title = "^.* \u{2014} MacText$" }, float = false, rounding = 18 })
WINLOOK_LUA
        if [ "$glass" = 1 ] && [ "$GLASS_PLUGIN" = 1 ]; then
            cat <<'GLASSPLUGIN_HEAD'
-- Liquid Glass look for the terminal (kitty) and Luciole: the termglass plugin refracts the window edge like the Dock, still without
-- Hyprland's blur. macshell-glass-plugin loads it at the start, only for the Hyprland build it was made for; until then, and whenever it
-- is not loaded (new Hyprland build, build failed), the blur-free variant in the else branch applies: rim, rounding and hairline only.
-- Disable with: macshell-install --no-glass-plugin
GLASSPLUGIN_HEAD
            printf 'hl.on("hyprland.start", function() hl.exec_cmd("bash %s/macshell-glass-plugin load") end)\n' "$LINK_DIR"
            cat <<'GLASSPLUGIN_ON'
if hl.plugin and hl.plugin.termglass ~= nil then
    hl.config({ plugin = { termglass = { classes = "^(kitty|dev\\.noctalia\\.luciole)$" } } })
    hl.window_rule({ name = "macshell-glass-kitty", match = { class = "^(kitty|dev\\.noctalia\\.luciole)$" }, rounding = 18, border_size = 1,
        border_color = "rgba(ffffff59) rgba(00000033)" })
else
GLASSPLUGIN_ON
            glass_lua_blur_free | sed 's/^/    /'
            printf 'end\n'
        elif [ "$glass" = 1 ]; then
            glass_lua_blur_free
        fi
        printf '%s\n' "$MACLUA_END"
    } >> "$f"
    ok "MacShell autostart and keybinds -> $f"
    TERM_GLASS=$glass terminal_glass_kitty
}

# a refreshed block is appended after an empty line: drop the empty lines left at the end first, or every run adds one
trim_blank_tail() {
    local f="$1" tmp; tmp=$(mktemp) || return 0
    awk 'NF { for (i = 0; i < b; i++) print ""; b = 0; print; next } { b++ }' "$f" > "$tmp" && cat "$tmp" > "$f"
    rm -f "$tmp"; return 0
}

lua_block() { # lua_block <with-rules 0|1>
    printf '%s\n' "$MARK_BEGIN"
    printf '%s\n' '-- Load the generated MacShell autostart and keybind module.'
    printf '%s\n' 'require("macshell")'
    if [ "${1:-0}" = 1 ]; then
        printf '%s\n' '-- Blur behind the shell surfaces, for the "Normal Blur" Dock / menu style. Liquid Glass draws its own opaque glass over it:'
        printf '%s\n' '-- with Dock and menu bar on Liquid Glass, drop "blur = true, ignore_alpha = ..." from macdock / macspot (invisible GPU work).'
        printf '%s\n' 'hl.layer_rule({ name = "macdock",  match = { namespace = "macdock"  }, blur = true, ignore_alpha = 0.2,  no_anim = true })'
        printf '%s\n' 'hl.layer_rule({ name = "macspot",  match = { namespace = "macspot"  }, blur = true, ignore_alpha = 0.05, no_anim = true })'
        printf '%s\n' 'hl.layer_rule({ name = "macbarbg", match = { namespace = "macbarbg" }, blur = true, ignore_alpha = 0.05, no_anim = true })'
        printf '%s\n' 'hl.layer_rule({ name = "macbar",   match = { namespace = "macbar"   }, no_anim = true })'
        printf '%s\n' 'hl.layer_rule({ name = "macshot",  match = { namespace = "macshot"  }, no_anim = true })'
        printf '%s\n' 'hl.layer_rule({ name = "macmc",    match = { namespace = "macmc"    }, no_anim = true })'
        printf '%s\n' 'hl.layer_rule({ name = "macsnap",  match = { namespace = "macsnap"  }, no_anim = true })'
    fi
    printf '%s\n' "$MARK_END"
}

add_autostart() {
    [ "$SKIP_AUTOSTART" = 1 ] && return 0
    step "Hyprland autostart"
    local conf="$HYPR_DIR/hyprland.conf" lua="$HYPR_DIR/hyprland.lua" rules=0
    if [ -f "$lua" ]; then
        if grep -qF -- "$MARK_BEGIN" "$lua"; then
            # refresh our own block (keeps the start command current), keeps everything else as it is
            local had_rules=0; grep -q 'hl.layer_rule({ name = "macdock"' "$lua" && had_rules=1
            drop_block "$lua" "$MARK_BEGIN" "$MARK_END" || return 0
            trim_blank_tail "$lua"
            { echo; lua_block "$had_rules"; } >> "$lua"
            ok "autostart block in $lua refreshed"
        elif grep -Eq "macshell-start|(qs|quickshell)[[:space:]]+(-c|--config)[[:space:]]+$NAME" "$lua"; then
            if ! grep -qF 'require("macshell")' "$lua" && ! grep -qF 'macshell.lua' "$lua"; then
                cp -f "$lua" "$lua.macshell-backup"
                { echo; lua_block 0; } >> "$lua"
                ok "added the MacShell module loader to $lua (backup: $lua.macshell-backup)"
                have hyprctl && [ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ] && hyprctl reload >/dev/null 2>&1 && ok "Hyprland config reloaded"
            else
                ok "$lua already loads the MacShell module"
            fi
        else
            if [ "$SKIP_RULES" != 1 ] && ! grep -q 'namespace *= *"macdock"' "$lua" \
               && confirm "Also add the Liquid Glass layer rules (blur behind the Dock and menus)?" y; then rules=1; fi
            cp -f "$lua" "$lua.macshell-backup"
            { echo; lua_block "$rules"; } >> "$lua"
            ok "added the autostart to $lua (backup: $lua.macshell-backup)"
            have hyprctl && [ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ] && hyprctl reload >/dev/null 2>&1 && ok "Hyprland config reloaded"
        fi
    elif [ -f "$conf" ]; then
        if grep -qF -- "$CONF_BEGIN" "$conf"; then
            drop_block "$conf" "$CONF_BEGIN" "$CONF_END" || return 0
            trim_blank_tail "$conf"
            { echo; printf '%s\nexec-once = %s\n%s\n' "$CONF_BEGIN" "$(START_CMD)" "$CONF_END"; } >> "$conf"
            ok "autostart line in $conf refreshed"
        elif grep -Eq "macshell-start|(qs|quickshell)[[:space:]]+(-c|--config)[[:space:]]+$NAME" "$conf"; then
            ok "$conf already starts MacShell"
        else
            cp -f "$conf" "$conf.macshell-backup"
            { echo; printf '%s\nexec-once = %s\n%s\n' "$CONF_BEGIN" "$(START_CMD)" "$CONF_END"; } >> "$conf"
            ok "added the autostart to $conf (backup: $conf.macshell-backup)"
            say "  Glass blur needs layer rules, see the README (Hyprland configuration)."
        fi
    else
        say "  No Hyprland config found in $HYPR_DIR. Start MacShell from your autostart with:"
        say '      Lua:   require("macshell")'
        say "      conf:  exec-once = $(START_CMD)"
    fi
    stop_conflicts
    return 0
}

show_lock_hint() {
    local lua="$HYPR_DIR/hyprland.lua"
    say "  Lock screen:         bind a key to  sh $LOCK_DEST/lock-via-ipc.sh"
    if [ -f "$lua" ] || [ ! -f "$HYPR_DIR/hyprland.conf" ]; then
        say "      hl.bind(\"SUPER + L\", hl.dsp.exec_cmd(\"sh ~/.config/quickshell/$LOCK_NAME/lock-via-ipc.sh\"))"
    else
        say "      bind = SUPER, L, exec, sh ~/.config/quickshell/$LOCK_NAME/lock-via-ipc.sh"
    fi
    [ -e /etc/pam.d/hyprlock ] || warn "/etc/pam.d/hyprlock not found: MacLock checks passwords with that PAM stack (install hyprlock, or add the file)"
}


# ───────────────────────── graphical installer (MacInstaller) ─────────────────────────
# MacInstaller is a Quickshell window that drives this script. It needs quickshell and a running Hyprland session.
gui_possible() {
    have qs || return 1
    [ -n "${WAYLAND_DISPLAY:-}" ] && [ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ] || return 1
    [ "$UPDATE_MODE" != 1 ] && [ "$CHECK_ONLY" != 1 ] || return 1
    return 0
}

# ask once whether to use it (interactive runs on Arch only: the window's dependency page reads the pacman plan)
maybe_offer_gui() {
    [ -z "$GUI" ] && [ "$GUI_ASKED" != 1 ] || return 0
    [ "$ASSUME_YES" != 1 ] && [ "$MODE_FLAG" != 1 ] || return 0
    [ -r /dev/tty ] && [ -w /dev/tty ] || return 0
    gui_possible || return 0
    detect_pm; [ "$PM" = pacman ] || return 0
    GUI_ASKED=1
    if confirm "Use the graphical installer (MacInstaller) instead of the terminal?" y; then GUI=yes; else GUI=no; fi
    return 0
}

# copy MacInstaller out of the (temporary) source into a permanent place, plus the launcher and a desktop entry
install_gui_files() {
    [ -n "${GUI_ROOT:-}" ] || return 1
    GUI_DEST=$(safe_dest "$GUI_DEST" GUI_DEST "$DATA_HOME/macshell") || return 1
    sync_files "$GUI_ROOT" "$GUI_DEST" .git shared || return 1
    sync_shared "$GUI_ROOT" "$GUI_DEST" || warn "could not install shared/ for the graphical installer"
    mkdir -p "$BIN_DIR" "$LINK_DIR" "$APPS_DIR"
    # the GUI calls the installer through this copy (it must outlive a curl | bash download)
    local self="$SRC_ROOT/install.sh"
    [ -f "$self" ] || self="${BASH_SOURCE[0]:-}"
    if [ -n "$self" ] && [ -f "$self" ]; then
        cp -f "$self" "$BIN_DIR/.macshell-install.new" && chmod +x "$BIN_DIR/.macshell-install.new" \
            && mv -f "$BIN_DIR/.macshell-install.new" "$BIN_DIR/macshell-install" && ln -sf "$BIN_DIR/macshell-install" "$LINK_DIR/macshell-install"
    else
        warn "could not find install.sh to copy: the graphical installer cannot call it"; return 1
    fi
    # install from the clone the user ran this from (a temporary download folder is gone after the run: skip it then)
    local GUI_FROM_LINE=""
    if [ -z "${TMP:-}" ] || [ "${SRC_ROOT#"$TMP"/}" = "$SRC_ROOT" ]; then
        GUI_FROM_LINE="export MACSHELL_FROM_DIR=\"$SRC_ROOT\"
"
    fi
    cat > "$BIN_DIR/macshell-installer" <<LAUNCH
#!/bin/sh
# macshell-installer: opens the MacShell graphical installer (it runs $BIN_DIR/macshell-install)
export MACSHELL_INSTALL_SH="$BIN_DIR/macshell-install"
${GUI_FROM_LINE}exec qs -p "$GUI_DEST" "\$@"
LAUNCH
    chmod +x "$BIN_DIR/macshell-installer"; ln -sf "$BIN_DIR/macshell-installer" "$LINK_DIR/macshell-installer"
    cat > "$APPS_DIR/macshell-installer.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=MacShell Installer
Comment=Install, update or repair MacShell
Exec=sh $LINK_DIR/macshell-installer
Icon=system-software-install
Terminal=false
Categories=System;Settings;
DESK
    # the window for .flatpakref, .flatpak and .AppImage files lives in the same folder
    chmod +x "$GUI_DEST/mac-app-installer.sh"; ln -sf "$GUI_DEST/mac-app-installer.sh" "$LINK_DIR/mac-app-installer"
    [ -f "$SRC_ROOT/applications/macshell-app-installer.desktop" ] && cp -f "$SRC_ROOT/applications/macshell-app-installer.desktop" "$APPS_DIR/"
    have update-desktop-database && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
    ok "graphical installer -> $GUI_DEST  (open it any time with: macshell-installer)"
    return 0
}

# mac-preview (image viewer) + mac-text (text editor): native Qt programs, built here from apps/ into $BIN_DIR, plus desktop entries and icons.
# An unchanged source is not built again. Without build tools whatever is installed stays.
install_mac_apps() { # install_mac_apps <source root>
    local src="$1" stamp="$STATE_DIR/mac-apps.stamp" hash work f
    [ -f "$src/apps/CMakeLists.txt" ] || { warn "no apps/ in the source: mac-preview and mac-text skipped"; return 0; }
    mkdir -p "$BIN_DIR" "$LINK_DIR" "$APPS_DIR" "$ICONS_DIR"
    hash=$(cd "$src" && find apps shared/fonts shared/lang -type f | LC_ALL=C sort | while IFS= read -r f; do cksum "$f"; done | cksum)
    if [ "$(cat "$stamp" 2>/dev/null)" != "$hash" ] || ! "$BIN_DIR/mac-preview" --help >/dev/null 2>&1 || ! "$BIN_DIR/mac-text" --help >/dev/null 2>&1; then
        say "building mac-preview and mac-text ..."
        mkdir -p "${XDG_CACHE_HOME:-$HOME/.cache}"
        work=$(mktemp -d "${XDG_CACHE_HOME:-$HOME/.cache}/macshell-apps.XXXXXX") || return 1
        if cmake -S "$src/apps" -B "$work" >"$work/log" 2>&1 && cmake --build "$work" --parallel >>"$work/log" 2>&1; then
            for f in mac-preview mac-text; do
                install -m 755 "$work/$f" "$BIN_DIR/.$f.new" && mv -f "$BIN_DIR/.$f.new" "$BIN_DIR/$f" && ln -sf "$BIN_DIR/$f" "$LINK_DIR/$f" || { rm -rf "$work"; warn "could not install $f"; return 1; }
            done
            printf '%s\n' "$hash" > "$stamp"
            rm -rf "$work" "${STATE_DIR:?}/MacPreview" "${STATE_DIR:?}/MacText"  # the two folders are the former Quickshell versions
        else
            tail -n 5 "$work/log" 2>/dev/null | sed 's/^/      /'
            rm -rf "$work"
            warn "mac-preview and mac-text could not be built (needs cmake, a C++ compiler and the Qt 6 base headers): nothing changed for them"
            return 0
        fi
    fi
    ok "image viewer and text editor -> $BIN_DIR  (open with: mac-preview [file], mac-text [file])"
    for f in macshell-preview macshell-text; do
        [ -f "$src/applications/$f.desktop" ] && cp -f "$src/applications/$f.desktop" "$APPS_DIR/"
        [ -f "$src/icons/$f.svg" ] && cp -f "$src/icons/$f.svg" "$ICONS_DIR/"
    done
    have update-desktop-database && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
    have gtk-update-icon-cache && gtk-update-icon-cache -q -t "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true
    return 0
}

# opt-in (--set-default-apps): the MIME types listed in the desktop entries open in mac-preview / mac-text / mac-app-installer.
# The default is never touched otherwise: it replaces the browser / editor that handles these types today.
set_default_apps() {
    have xdg-mime || { warn "xdg-mime is missing: default apps not set"; return 0; }
    local d m n=0
    for d in macshell-preview macshell-text macshell-app-installer; do
        [ -f "$APPS_DIR/$d.desktop" ] || continue
        for m in $(sed -n 's/^MimeType=//p' "$APPS_DIR/$d.desktop" | tr ';' ' '); do
            xdg-mime default "$d.desktop" "$m" && n=$((n+1))
        done
    done
    ok "$n file type(s) now open in mac-preview / mac-text / mac-app-installer (undo: xdg-mime default <app>.desktop <type>)"
    say "  WebP, AVIF, HEIC and JPEG XL images need the optional packages: qt6-imageformats kimageformats"
    return 0
}

launch_gui() {
    install_gui_files || return 1
    local log pid; log="${XDG_STATE_HOME:-$HOME/.local/state}/macshell/$GUI_NAME.log"
    mkdir -p "$(dirname "$log")" 2>/dev/null || true
    step "Opening the graphical installer"
    if have setsid; then setsid nohup sh "$BIN_DIR/macshell-installer" >"$log" 2>&1 &
    else nohup sh "$BIN_DIR/macshell-installer" >"$log" 2>&1 &
    fi
    pid=$!
    sleep 3
    if ! kill -0 "$pid" 2>/dev/null; then
        warn "the graphical installer closed right away (log: $log)"; tail -n 5 "$log" 2>/dev/null | sed 's/^/      /'
        return 1
    fi
    ok "MacInstaller is open: finish the installation in its window"
    say "  Reopen it later with:  macshell-installer     (log: $log)"
    return 0
}

# ───────────────────────── login screen (MacGreeter + greetd) ─────────────────────────
# MacLock's lock screen as the login screen: greetd starts a tiny Hyprland that shows it (see MacGreeter/README.md).
# The files go to /usr/local/share/macshell-greeter, because the greeter account cannot read your home folder.
greeter_source() { # the MacGreeter folder: the installed copy, else one next to this script or in the clone it was started from
    local d
    for d in "$GREETER_DEST" "${MACSHELL_FROM_DIR:+$MACSHELL_FROM_DIR/$GREETER_NAME}" "$(dirname "${BASH_SOURCE[0]:-$0}")/$GREETER_NAME"; do
        [ -n "$d" ] && [ -f "$d/shell.qml" ] && { printf '%s' "$d"; return 0; }
    done
    return 1
}

login_status() { # one line of JSON (the graphical installer reads it)
    local inst=false en=false prev="" syn=false
    [ -f "$GREETER_SYS/shell.qml" ] && [ -x /usr/local/bin/macshell-greeter ] && inst=true
    systemctl is-enabled --quiet greetd.service 2>/dev/null && en=true
    [ -f "$GREETER_VAR/previous-dm" ] && prev=$(head -n1 "$GREETER_VAR/previous-dm" 2>/dev/null)
    [ -f "$GREETER_VAR/users/$(id -un)/profile.json" ] && syn=true
    printf '{"installed":%s,"enabled":%s,"synced":%s,"previous":"%s"}\n' "$inst" "$en" "$syn" "$prev"
}

login_sync() {
    local f="$BIN_DIR/macshell-greeter-sync" src
    if [ ! -x "$f" ]; then src=$(greeter_source) && f="$src/macshell-greeter-sync"; fi
    [ -f "$f" ] || die "macshell-greeter-sync was not found: install MacShell first"
    sh "$f"
}

login_setup() {
    step "Setting up the MacShell login screen"
    [ "$(id -u)" -ne 0 ] || die "run this as your normal user (it asks for sudo itself): the login screen shows YOUR wallpaper, name and picture"
    detect_pm
    [ "$PM" = pacman ] || die "the login screen setup supports Arch Linux (pacman) only"
    [ -n "$SUDO" ] || die "sudo is needed to set up the login screen (install sudo or run this from a root-capable account)"
    [ -f "$LOCK_DEST/LockScreen.qml" ] || die "MacLock is not installed in $LOCK_DEST: install MacShell (with MacLock) first"
    local src stage
    src=$(greeter_source) || die "$GREETER_NAME was not found: install MacShell from a source that contains the $GREETER_NAME folder"
    have qs || die "quickshell (qs) is not installed"
    have Hyprland || die "Hyprland is not installed"
    have jq || warn "jq is not installed: it will be installed with greetd"
    make_login_tmp   # removed by cleanup (EXIT)
    stage="$TMP"
    mkdir -p "$stage/sys"
    # the login screen = your MacLock (the same LockScreen.qml, shaders, fonts) + the greeter's own files
    cp -a "$LOCK_DEST"/. "$stage/sys/"
    local f
    for f in shell.qml lock-via-ipc.sh enable-sleep-lock.sh build-shaders.sh hyprland.lua README.md spotify-canvas.py genius-lyrics.py .gitkeep; do rm -rf "${stage:?}/sys/$f"; done
    cp -a "$src"/. "$stage/sys/"
    mv "$stage/sys/macshell-greeter" "$stage/macshell-greeter"
    mv "$stage/sys/macshell-greeter-apply" "$stage/apply.sh"
    rm -f "$stage/sys/macshell-greeter-sync" "$stage/sys/README.md"
    chmod +x "$stage/apply.sh" "$stage/macshell-greeter" "$stage"/sys/*.sh 2>/dev/null || true
    say "  This installs greetd and replaces your current login screen at the next boot (sudo will ask for your password)."
    say "  If the login screen does not appear: press Ctrl+Alt+F2, log in, and run  macshell-install --remove-login-screen"
    if [ "$ASSUME_YES" != 1 ] && ! confirm "Continue?" y; then say "  nothing was changed"; return 0; fi
    $SUDO sh "$stage/apply.sh" install "$stage" || die "the login screen setup failed (nothing is switched on unless greetd was enabled above)"
    # the data it shows, for your account
    sh "$src/macshell-greeter-sync" || warn "could not copy your wallpaper and picture for the login screen: run  macshell-install --login-sync"
    ok "login screen installed: reboot to see it"
    say "  Preview it now:       MACGREETER_PREVIEW=1 qs -p $GREETER_SYS      (Ctrl+Shift+Q closes it)"
    say "  Undo it any time:     macshell-install --remove-login-screen"
}

login_remove() {
    step "Removing the MacShell login screen"
    [ "$(id -u)" -ne 0 ] || die "run this as your normal user (it asks for sudo itself)"
    detect_pm
    [ -n "$SUDO" ] || die "sudo is needed to remove the login screen"
    [ -f "$GREETER_SYS/shell.qml" ] || [ -f "$GREETER_VAR/previous-dm" ] || { say "  the login screen is not installed"; return 0; }
    local src tmp
    make_login_tmp
    tmp="$TMP/apply.sh"
    if src=$(greeter_source) && [ -f "$src/macshell-greeter-apply" ]; then cp "$src/macshell-greeter-apply" "$tmp"
    elif [ -f /usr/local/bin/macshell-greeter-apply ]; then cp /usr/local/bin/macshell-greeter-apply "$tmp"
    else die "macshell-greeter-apply was not found: install MacShell again, then remove the login screen"; fi
    $SUDO sh "$tmp" remove || die "removing the login screen failed"
    ok "the login screen was removed: the previous one is back at the next boot"
}

# opt-in: Luciole (https://github.com/noctalia-dev/luciole) as the folder handler, styled like the Finder (contrib/luciole)
luciole_run() {
    local tool; tool="$(cd "$(dirname "$0")" && pwd)/contrib/luciole/macshell-luciole"
    [ -x "$tool" ] || die "contrib/luciole/macshell-luciole was not found: run this from a MacShell clone"
    bash "$tool" "$1"
}

# ───────────────────────── main ─────────────────────────
# Test hook: stop after all functions (and the EXIT-trap wiring) are defined so tests can exercise the update
# rollback without installing anything. Harmless in normal runs; works both when sourced and when executed.
if [ "${MACSHELL_INSTALL_LIB_ONLY:-0}" = 1 ]; then
    return 0 2>/dev/null || exit 0
fi
[ "$DEPS_PLAN" = 1 ] && { run_deps_plan; exit 0; }
case "$LOGIN_ACTION" in
    setup)  login_setup; exit 0 ;;
    remove) login_remove; exit 0 ;;
    status) login_status; exit 0 ;;
    sync)   login_sync; exit 0 ;;
esac
[ -n "$LUCIOLE_ACTION" ] && { luciole_run "$LUCIOLE_ACTION"; exit 0; }
[ "$DOCTOR" = 1 ] && { run_doctor; exit $?; }
[ "$CHECK_ONLY" = 1 ] && run_check
maybe_menu
[ "$GUI" = yes ] || maybe_offer_gui
# the window has its own dependency page: when it can open now, leave the dependencies to it
if [ "$GUI" = yes ] && [ "$DEPS_ONLY" != 1 ] && [ "$SKIP_DEPS" != 1 ] && gui_possible; then SKIP_DEPS=1; GUI_SKIPPED_DEPS=1; fi
[ "$SKIP_DEPS" = 1 ] || check_deps
[ "$DEPS_ONLY" = 1 ] || maybe_offer_gui     # quickshell may have just been installed above
if [ "$GUI" = yes ] && ! gui_possible; then
    warn "the graphical installer needs quickshell and a running Hyprland session: continuing in the terminal"
    GUI=no
fi
if [ "$DEPS_ONLY" = 1 ]; then enable_services; write_env_template; ensure_dirs; ok "dependencies done"; exit 0; fi
SRC_ROOT=""
fetch_source

QML_ROOT=$(find_component_root "$SRC_ROOT" "$NAME" fallback || true)
[ -n "$QML_ROOT" ] || die "shell.qml not found in the source: is this the MacShell repository?"
# a release download is not a git clone: take its version from the VERSION file (so "update available" compares against
# the real release, not against "local")
if [ "$RESOLVED_ID" = local ]; then
    ver=$(dir_version "$QML_ROOT")
    if [ -n "$ver" ]; then RESOLVED_ID="$ver"; RESOLVED_TYPE="release"; RESOLVED_VER="$ver"; fi
fi
GUI_ROOT=$(find_component_root "$SRC_ROOT" "$GUI_NAME" || true)
if [ "$GUI" = yes ]; then
    if [ -z "$GUI_ROOT" ]; then warn "$GUI_NAME was not found in the source: continuing in the terminal"; GUI=no
    elif launch_gui; then exit 0
    else warn "continuing in the terminal"; GUI=no; fi
    # the dependency check was left to the window: do it now
    if [ "$GUI_SKIPPED_DEPS" = 1 ]; then SKIP_DEPS=0; check_deps; fi
fi
DEST=$(safe_dest "$DEST" MACSHELL_DEST "$CONFIG_HOME/quickshell")
LOCK_DEST=$(safe_dest "$LOCK_DEST" MACLOCK_DEST "$CONFIG_HOME/quickshell")
[ "$DEST" != "$LOCK_DEST" ] || die "MACSHELL_DEST and MACLOCK_DEST are the same folder: MacShell and MacLock are two separate configs"
LOCK_ROOT=""
GREETER_ROOT=""
if [ "$SKIP_LOCK" != 1 ]; then
    LOCK_ROOT=$(find_component_root "$SRC_ROOT" "$LOCK_NAME" || true)
    [ -n "$LOCK_ROOT" ] || warn "MacLock was not found in the source: only MacShell will be installed"
fi

# From here on a failure must not leave a half-updated mix: the EXIT trap rolls every touched component back
# until the update sets UPDATE_OK=1.
if [ "$UPDATE_MODE" = 1 ]; then UPDATE_IN_PROGRESS=1; UPDATE_OK=0; fi
# Take the log offset before a single file is replaced: the running shell reloads and logs its errors as soon as the
# new files land (BUG-108).
verify_log_mark
step "Installing MacShell to $DEST"
SHELL_SRC="$QML_ROOT"
if precompile_qml "$QML_ROOT"; then SHELL_SRC="$PRECOMPILE_TMP/$NAME"; fi
backup_current "$DEST" "$NAME"
if [ -n "$LOCK_ROOT" ]; then
    step "Installing MacLock to $LOCK_DEST"
    backup_current "$LOCK_DEST" "$LOCK_NAME"
    pause_shell "$LOCK_DEST" "$LOCK_NAME"
    sync_files "$LOCK_ROOT" "$LOCK_DEST" "${LOCK_EXCLUDES[@]}"
    sync_shared "$LOCK_ROOT" "$LOCK_DEST" || warn "could not install shared/ for MacLock"
    fix_modes "$LOCK_DEST"
    apply_compat "$SRC_ROOT" "$LOCK_DEST"
    touch "$LOCK_DEST/shell.qml"
    resume_shell
    ok "MacLock files copied"
    GREETER_ROOT=$(find_component_root "$SRC_ROOT" "$GREETER_NAME" || true)
    if [ -n "$GREETER_ROOT" ]; then
        GREETER_DEST=$(safe_dest "$GREETER_DEST" GREETER_DEST "$DATA_HOME/macshell")
        backup_current "$GREETER_DEST" "$GREETER_NAME"
        backup_file bin "$BIN_DIR/macshell-greeter-sync"
        sync_files "$GREETER_ROOT" "$GREETER_DEST" .git
        fix_modes "$GREETER_DEST"
        chmod +x "$GREETER_DEST"/macshell-greeter* 2>/dev/null || true
        mkdir -p "$BIN_DIR" "$LINK_DIR"
        cp -f "$GREETER_DEST/macshell-greeter-sync" "$BIN_DIR/macshell-greeter-sync" && chmod +x "$BIN_DIR/macshell-greeter-sync" \
            && ln -sf "$BIN_DIR/macshell-greeter-sync" "$LINK_DIR/macshell-greeter-sync"
        ok "login screen files ($GREETER_NAME) -> $GREETER_DEST   (set it up with: macshell-install --login-screen)"
    fi
fi
install_extras "$SRC_ROOT"
if [ -n "$GUI_ROOT" ]; then install_gui_files || true; fi
install_mac_apps "$SRC_ROOT" || true
[ "$SET_DEFAULT_APPS" = 1 ] && set_default_apps
setup_python_deps
build_optional_helpers "$SRC_ROOT"
write_env_template
ensure_dirs
# The shell itself comes last: it reloads right away and then finds its new helpers in place.
# everything that changes a file below $DEST belongs between pause_shell and resume_shell
pause_shell "$DEST" "$NAME"
sync_files "$SHELL_SRC" "$DEST" "${EXCLUDES[@]}"
sync_shared "$SHELL_SRC" "$DEST" || warn "could not install shared/ for MacShell"
fix_modes "$DEST"
apply_compat "$SRC_ROOT" "$DEST"
build_shaders "$DEST"
touch "$DEST/shell.qml"
resume_shell
ok "MacShell files copied"
write_state

if [ "$UPDATE_MODE" = 1 ]; then
    # the autostart block may need a newer start command: refresh it only if we wrote it
    if [ -f "$HYPR_DIR/hyprland.lua" ] && grep -qF -- "$MARK_BEGIN" "$HYPR_DIR/hyprland.lua"; then SKIP_AUTOSTART=0; add_autostart >/dev/null 2>&1 || true; fi
    # An update must prove it still starts. If it does not, roll all touched components back to this run's backup
    # instead of leaving a half-updated MacShell/MacLock/Greeter mix behind.
    if have qs && [ "$NO_START" != 1 ] && [ -n "${WAYLAND_DISPLAY:-}" ]; then
        if ! start_and_verify; then
            # cleanup (EXIT) performs the rollback and the notice.
            die "the updated shell did not start: update rolled back (backup: $BACKUP_DIR/$BACKUP_TS)"
        fi
    fi
    UPDATE_OK=1
    ok "updated to $RESOLVED_ID"
    exit 0
fi

enable_services
add_autostart
[ "$LOW_POWER" = 1 ] && apply_low_power
case "$AUTO_UPDATE" in
    yes) setup_auto_update ;;
    no)  remove_auto_update ;;
    *)   if [ "$ASSUME_YES" != 1 ] && confirm "Check for updates automatically every day and install them?" n; then setup_auto_update; fi ;;
esac

echo
printf '%sMacShell %s is installed%s.%s\n' "$G" "${RESOLVED_ID:0:12}" "${LOCK_ROOT:+ (with MacLock)}" "$N"
say "  Start it:            sh $LINK_DIR/macshell-start      (or: qs -c $NAME)"
[ -n "$LOCK_ROOT" ] && show_lock_hint
if [ -f "$GREETER_SYS/shell.qml" ]; then
    say "  Login screen:        run  macshell-install --login-screen  to bring it up to this version"
elif [ -n "${GREETER_ROOT:-}" ]; then
    say "  Login screen:        macshell-install --login-screen   (use MacLock as your login screen)"
fi
say "  Update / repair:     macshell-install      (or run ./install.sh again: it looks for news on GitHub)"
say "  Graphical installer: macshell-installer"
say "  Find problems:       macshell-install --doctor"
say "  Roll back:           macshell-update rollback"
case ":$PATH:" in *":$LINK_DIR:"*) ;; *) say "  Note: add $LINK_DIR to your PATH to use 'macshell-update' from a terminal." ;; esac
if ! have qs; then
    warn "qs (quickshell) is not installed: install it, then start MacShell with:  sh $LINK_DIR/macshell-start"
elif shell_running; then
    say "  MacShell is running and reloads by itself."
elif [ "$NO_START" = 1 ]; then
    :
elif [ -n "${WAYLAND_DISPLAY:-}" ]; then
    if confirm "Start MacShell now?" y; then start_and_verify || true; fi
else
    say "  Not inside a Wayland session: log in to Hyprland and MacShell starts by itself."
fi
