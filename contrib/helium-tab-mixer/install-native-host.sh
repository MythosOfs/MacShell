#!/bin/bash
# Installs the MacShell Tab Mixer native-messaging host for Helium (or another Chromium browser).
#   install-native-host.sh [--dry-run] [--browser-dir DIR] [--prefix DIR] [--extension-id ID] [--uninstall]
#   --browser-dir  browser config dir that gets NativeMessagingHosts/ (default ~/.config/net.imput.helium)
#   --prefix       where the bridge script is copied (default ${XDG_DATA_HOME:-~/.local/share}/macshell/helium-tab-mixer)
#   --extension-id only needed if you changed the "key" in extension/manifest.json (the ID is derived from it)
#   --dry-run      print what would be written, change nothing
# The extension itself is loaded by hand: chrome://extensions -> Developer mode -> Load unpacked -> extension/.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
HOST=dev.macshell.helium_audio
browser_dir="${XDG_CONFIG_HOME:-$HOME/.config}/net.imput.helium"
prefix="${XDG_DATA_HOME:-$HOME/.local/share}/macshell/helium-tab-mixer"
ext_id=""; dry=0; uninstall=0
while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) dry=1 ;;
        --uninstall) uninstall=1 ;;
        --browser-dir) [ $# -ge 2 ] || { echo "missing value for $1" >&2; exit 2; }; browser_dir="$2"; shift ;;
        --prefix) [ $# -ge 2 ] || { echo "missing value for $1" >&2; exit 2; }; prefix="$2"; shift ;;
        --extension-id) [ $# -ge 2 ] || { echo "missing value for $1" >&2; exit 2; }; ext_id="$2"; shift ;;
        -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

if [ -z "$ext_id" ]; then      # Chromium's ID for an extension with a fixed "key": sha256 of the DER key, first 32 hex digits mapped to a-p
    ext_id=$(python3 -I -c 'import base64, hashlib, json, sys
k = json.load(open(sys.argv[1]))["key"]
print("".join(chr(97 + int(c, 16)) for c in hashlib.sha256(base64.b64decode(k)).hexdigest()[:32]))' "$HERE/extension/manifest.json")
fi
[[ "$ext_id" =~ ^[a-p]{32}$ ]] || { echo "invalid extension id: $ext_id" >&2; exit 2; }

prefix=$(realpath -m -- "$prefix")
manifest_dir="$browser_dir/NativeMessagingHosts"
manifest="$manifest_dir/$HOST.json"
bridge="$prefix/helium-audio-bridge.py"
run() { if [ "$dry" = 1 ]; then printf 'would run:'; printf ' %q' "$@"; echo; else "$@"; fi; }

if [ "$uninstall" = 1 ]; then
    for f in "$manifest" "$bridge"; do
        if [ -e "$f" ] || [ -L "$f" ]; then run rm -- "$f"; fi
    done
    echo "uninstalled (the extension is removed in chrome://extensions)"
    exit 0
fi
if [ -e "$manifest" ] && [ ! -f "$manifest" ]; then
    echo "refusing to replace non-regular manifest path: $manifest" >&2
    exit 2
fi
[ -d "$browser_dir" ] || echo "note: $browser_dir does not exist yet (browser never started?); creating it" >&2

json=$(python3 -I -c 'import json, sys
print(json.dumps({"name": sys.argv[1], "description": "MacShell Tab Mixer bridge", "path": sys.argv[2],
                  "type": "stdio", "allowed_origins": ["chrome-extension://%s/" % sys.argv[3]]}, indent=2))' "$HOST" "$bridge" "$ext_id")

run mkdir -p -- "$prefix" "$manifest_dir"
run install -m 755 -- "$HERE/helium-audio-bridge.py" "$bridge"
if [ "$dry" = 1 ]; then
    echo "would write $manifest:"; printf '%s\n' "$json"
else
    tmp=$(mktemp "$manifest_dir/.$HOST.XXXXXX")
    if ! { printf '%s\n' "$json" > "$tmp" && chmod 644 "$tmp" && mv -f -- "$tmp" "$manifest"; }; then
        rm -f -- "$tmp"
        echo "failed to write manifest: $manifest" >&2
        exit 1
    fi
fi
echo "native host: $manifest -> $bridge"
echo "extension id: $ext_id (load $HERE/extension unpacked in chrome://extensions; it connects within a minute)"
