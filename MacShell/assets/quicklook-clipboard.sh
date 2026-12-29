#!/bin/bash
# quicklook-clipboard.sh: Quick Look for what was copied last (Super+X); pressed again it closes the preview.
#   copied file (text/uri-list) -> that file, the first one of several
#   copied picture (image/png)  -> a private temporary file
#   copied text                 -> only if its first line is an absolute path or a file:// URL
# Anything else, a missing file and a web address (never fetched) open nothing. The clipboard is only read.
max=$((64 * 1024 * 1024))     # bytes of a copied picture; the runtime dir is RAM
dir="${XDG_RUNTIME_DIR:?}/macshell-quicklook"

shown() { hyprctl layers | grep -q 'namespace: macquicklook,'; }
quicklook() { qs -c MacShell ipc call quicklook "$@" >/dev/null; }
paste() { timeout 5 wl-paste "$@" 2>/dev/null; }
# waits until the window is there (0) or gone (1), so the next key press sees the finished state
settle() { for _ in {1..40}; do shown; [ $? = "$1" ] && return; sleep 0.05; done; }

preview() { quicklook open "$1"; settle 0; exit; }
# a file:// URL or an absolute path: shows it if it exists
preview_path() {
    local p="${1%$'\r'}"
    if [[ $p == file:///* ]]; then
        p="${p#file://}"; p="${p//\\/\\\\}"; printf -v p '%b' "${p//%/\\x}"
    fi
    [[ $p == /* && -e $p ]] && preview "$p"
}

umask 077
mkdir -p "$dir" && exec 9>"$dir/lock" && flock 9 || exit 1     # one key press after the other
if shown; then quicklook close; settle 1; exit; fi
rm -f "$dir"/*.png     # no preview is open, so nobody reads the older ones any more

types=$(paste -l)
if grep -qx 'text/uri-list' <<< "$types"; then
    preview_path "$(paste -n -t text/uri-list | grep -m1 '^file://')"
fi
if grep -qx 'image/png' <<< "$types"; then
    f=$(mktemp "$dir/clipboard-XXXXXX.png") || exit 1     # a new name each time: Qt caches pictures by name
    paste -t image/png | head -c $((max + 1)) > "$f"
    size=$(stat -c %s "$f")
    if [ "$size" -gt 0 ] && [ "$size" -le "$max" ]; then preview "$f"; fi
    rm -f "$f"
    exit
fi
if grep -qE '^(text/plain|UTF8_STRING|STRING|TEXT)' <<< "$types"; then
    preview_path "$(paste -n -t text | head -n1 | head -c 4096)"
fi
exit 0
