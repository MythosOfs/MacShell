#!/bin/bash
# open-path.sh <path>: opens a file or folder from Spotlight.
#   http(s)://  -> the default browser
#   folder      -> the file manager
#   *.AppImage  -> made executable if needed, then started (extract-and-run when FUSE is missing); outside the
#                  application folders the app installer shows it first ("Install" or "Just Open")
#   *.desktop   -> launched as an application
#   anything else -> the default app (xdg-open), then gio / the containing folder as fallbacks
p="$1"
note() { command -v notify-send >/dev/null 2>&1 && notify-send -a macshell -- "$1" "$2"; }
[ -n "$p" ] || exit 1

# Outside the big desktops (Hyprland too) xdg-open starts the handler itself: without a terminal for Terminal=true, with
# quotes in Exec= taken literally, and with some browser if there is no (installed) handler. It also guesses the type from the
# content alone (notes.md = text/plain). gio does these right, so they go there; xdg-open only gets what both open alike.
xdg_open_fits() {
    local type app dir dirs cmd
    type=$(xdg-mime query filetype "$1" 2>/dev/null)
    app=$(xdg-mime query default "${type%%;*}" 2>/dev/null)
    [ -n "$app" ] || return 1
    if command -v gio >/dev/null 2>&1; then
        type=$(LC_ALL=C gio info -a standard::content-type -- "$1" 2>/dev/null | sed -n 's/^ *standard::content-type: //p')
        [ "$(xdg-mime query default "$type" 2>/dev/null)" = "$app" ] || return 1
    fi
    IFS=: read -ra dirs <<< "${XDG_DATA_HOME:-$HOME/.local/share}:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
    for dir in "${dirs[@]}"; do
        [ -r "$dir/applications/$app" ] || continue
        cmd=$(awk '/^\[/ { main = ($0 == "[Desktop Entry]") }
                   main && (/^Terminal=true/ || /^Exec=.*["\\]/) { bad = 1 }
                   main && /^Exec=/ { sub(/^Exec=/, ""); print $1 }
                   END { exit bad }' "$dir/applications/$app") && command -v "$cmd" >/dev/null 2>&1
        return
    done
    return 1
}
# xdg-open has no "--" (1.2.1 rejects it), so it only ever gets an absolute path or an http(s) URL: neither starts with "-"
open_default() {
    local t="$1" web=0
    case "$t" in
        /*) ;;
        [Hh][Tt][Tt][Pp]://* | [Hh][Tt][Tt][Pp][Ss]://*) web=1 ;;
        *) t="$PWD/$t" ;;
    esac
    if command -v xdg-open >/dev/null 2>&1 && { [ "$web" = 1 ] || xdg_open_fits "$t"; } && xdg-open "$t" >/dev/null 2>&1; then return 0; fi
    if command -v gio >/dev/null 2>&1 && gio open -- "$t" >/dev/null 2>&1; then return 0; fi
    return 1
}

case "$p" in
    [Hh][Tt][Tt][Pp]://* | [Hh][Tt][Tt][Pp][Ss]://*)
        open_default "$p" && exit 0
        note "Can't open" "$p"; exit 1
        ;;
esac
if [ ! -e "$p" ]; then note "Can't open" "$p no longer exists"; exit 1; fi
lower=$(printf '%s' "$p" | tr '[:upper:]' '[:lower:]')

# Executables from Downloads/Desktop/tmp are not trusted: only auto-run AppImages/.desktop launchers
# from known application folders, otherwise ask first. Falls back to refusing when no prompt is available.
trusted_path() {
    local norm root
    norm=$(realpath -m -- "$1" 2>/dev/null) || return 1
    [ -n "$norm" ] || return 1
    for root in "${XDG_DATA_HOME:-$HOME/.local/share}/appimages" "$HOME/Applications" "$HOME/.local/bin" "$HOME/bin" "/opt" "/usr/local"; do
        root=$(realpath -m -- "$root" 2>/dev/null) || continue
        [ -n "$root" ] || continue
        case "$norm" in
            "$root"/*) return 0 ;;
        esac
    done
    return 1
}
confirm_run() {
    if command -v zenity >/dev/null 2>&1; then
        zenity --question --no-markup --title="Run untrusted file?" \
            --text="This file is outside your application folders:\n$1\n\nRun it anyway?" 2>/dev/null
        return $?
    fi
    if command -v kdialog >/dev/null 2>&1; then
        kdialog --warningyesno "This file is outside your application folders:\n$1\n\nRun it anyway?" 2>/dev/null
        return $?
    fi
    return 1
}

if [ -d "$p" ]; then
    bash "$(dirname -- "$0")/open-folder.sh" "$p" || note "Can't open folder" "$p"
    exit 0
fi

case "$lower" in
    *.appimage)
        if ! trusted_path "$p" && command -v mac-app-installer >/dev/null 2>&1; then
            setsid -f mac-app-installer "$p" >/dev/null 2>&1 < /dev/null
            exit 0
        fi
        if ! trusted_path "$p" && ! confirm_run "$p"; then
            note "AppImage blocked" "$p is outside the trusted application folders"; exit 1
        fi
        if [ ! -x "$p" ] && ! chmod u+x -- "$p" 2>/dev/null; then note "Can't run AppImage" "$p is not executable and its permissions could not be changed"; exit 1; fi
        if ! command -v fusermount3 >/dev/null 2>&1 && ! command -v fusermount >/dev/null 2>&1; then export APPIMAGE_EXTRACT_AND_RUN=1; fi
        app="$p"
        case "$app" in /*) ;; *) app="$PWD/$app" ;; esac
        cd -- "$(dirname -- "$app")" 2>/dev/null || exit 1
        setsid -f -- "$app" >/dev/null 2>&1 < /dev/null
        exit 0
        ;;
    *.desktop)
        if ! trusted_path "$p" && ! confirm_run "$p"; then
            note "Launcher blocked" "$p is outside the trusted application folders"; exit 1
        fi
        if command -v gio >/dev/null 2>&1 && gio launch -- "$p" >/dev/null 2>&1; then exit 0; fi
        ;;
esac

if ! open_default "$p"; then
    d=$(dirname -- "$p")
    if open_default "$d"; then note "No app found for this file" "Opened its folder instead"
    else note "Can't open" "$p"; fi
fi
