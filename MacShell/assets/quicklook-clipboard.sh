#!/bin/sh
# quicklook-clipboard.sh: Quick Look for what was copied last (Super+X); pressed again it closes the preview.
#   copied file (text/uri-list) -> that file, the first one of several
#   copied picture (image/png)  -> a private temporary file
#   copied text                 -> only if its first line is an absolute path or a file:// URL
# Anything else, a missing file and a web address (never fetched) open nothing. The clipboard is only read.
max=$((64 * 1024 * 1024))     # bytes of a copied picture; the runtime dir is RAM
dir="${XDG_RUNTIME_DIR:?}/macshell-quicklook"
req="$HOME/.cache/macshell/quicklook-request"
statef="$HOME/.cache/macshell/quicklook-state"
nl='
'

# hand a request to the shell's QuickLook module without spawning the qs CLI
open_req() { printf 'open\t%s\t%s' "$(date +%s%3N)" "$1" > "$req"; printf 1 > "$statef"; }
paste() { timeout 5 wl-paste "$@" 2>/dev/null; }

# a file:// URL or an absolute path: shows it if it exists
preview_path() {
    p="${1%$(printf '\r')}"
    case "$p" in
        file:///*)
            p="${p#file://}"
            p=$(printf '%b' "$(printf '%s' "$p" | sed 's/\\/\\\\/g; s/%/\\x/g')")
            ;;
    esac
    case "$p" in
        /*) [ -e "$p" ] && { open_req "$p"; exit; } ;;
    esac
    return 1
}

umask 077
mkdir -p "$dir" "$HOME/.cache/macshell" || exit 1
exec 9<"$dir" && flock 9 || exit 1     # one key press after the other
st=""
{ IFS= read -r st < "$statef"; } 2>/dev/null
if [ "$st" = 1 ]; then printf 'close\t%s' "$(date +%s%3N)" > "$req"; printf 0 > "$statef"; exit; fi
rm -f "$dir"/*.png     # no preview is open, so nobody reads the older ones any more

types=$(paste -l)
all="$nl$types$nl"
case "$all" in
    *"${nl}text/uri-list${nl}"*)
        uris=$(paste -n -t text/uri-list | head -c 1048576)
        oldIFS=$IFS; IFS=$nl
        for line in $uris; do
            case "$line" in file://*) preview_path "$line" ;; esac
        done
        IFS=$oldIFS
        ;;
esac
case "$all" in
    *"${nl}image/png${nl}"*)
        f=$(mktemp "$dir/clipboard-XXXXXX.png") || exit 1     # a new name each time: Qt caches pictures by name
        paste -t image/png | head -c $((max + 1)) > "$f"
        size=$(stat -c %s "$f")
        if [ "$size" -gt 0 ] && [ "$size" -le "$max" ]; then open_req "$f"; exit; fi
        rm -f "$f"
        exit
        ;;
esac
case "$all" in
    *"${nl}text/plain"*|*"${nl}UTF8_STRING"*|*"${nl}STRING"*|*"${nl}TEXT"*)
        line=$(paste -n -t text | head -c 4096)
        line="${line%%$nl*}"
        preview_path "$line"
        ;;
esac
exit 0
