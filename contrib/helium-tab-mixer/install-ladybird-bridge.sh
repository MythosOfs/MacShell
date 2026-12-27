#!/bin/bash
# Stages and installs the MacShell Tab Mixer loopback WebSocket bridge and unpacked extension for Ladybird (2026.51.1+).
#   install-ladybird-bridge.sh [--dry-run] [--prefix DIR] [--config-dir DIR] [--port PORT] [--token-file FILE]
#                              [--stage-only] [--write-systemd] [--systemd-dir DIR] [--uninstall]
#   --prefix        where bridge scripts and staged extension/ live (default ${XDG_DATA_HOME:-~/.local/share}/macshell/ladybird-tab-mixer)
#   --config-dir    where the 0600 shared token lives (default ${XDG_CONFIG_HOME:-~/.config}/macshell/ladybird-tab-mixer)
#   --port          loopback WebSocket port on 127.0.0.1 (default 47321)
#   --token-file    override token file path (default <config-dir>/token)
#   --stage-only    only stage extension/ and config; do not install systemd unit
#   --write-systemd write macshell-ladybird-audio.service into --systemd-dir (does NOT enable/start it)
#   --systemd-dir   override systemd user unit directory (default ${XDG_CONFIG_HOME:-~/.config}/systemd/user)
#   --dry-run       print what would be written, change nothing
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
prefix="${XDG_DATA_HOME:-$HOME/.local/share}/macshell/ladybird-tab-mixer"
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/macshell/ladybird-tab-mixer"
systemd_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
port=47321
token_file=""
dry=0
stage_only=0
write_systemd=0
uninstall=0

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) dry=1 ;;
        --stage-only) stage_only=1 ;;
        --write-systemd) write_systemd=1 ;;
        --uninstall) uninstall=1 ;;
        --prefix) [ $# -ge 2 ] || { echo "missing value for $1" >&2; exit 2; }; prefix="$2"; shift ;;
        --config-dir) [ $# -ge 2 ] || { echo "missing value for $1" >&2; exit 2; }; config_dir="$2"; shift ;;
        --port) [ $# -ge 2 ] || { echo "missing value for $1" >&2; exit 2; }; port="$2"; shift ;;
        --token-file) [ $# -ge 2 ] || { echo "missing value for $1" >&2; exit 2; }; token_file="$2"; shift ;;
        --systemd-dir) [ $# -ge 2 ] || { echo "missing value for $1" >&2; exit 2; }; systemd_dir="$2"; shift ;;
        -h|--help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

if ! [[ "$port" =~ ^[0-9]+$ ]] || [ "$port" -lt 1 ] || [ "$port" -gt 65535 ]; then
    echo "invalid port: $port" >&2
    exit 2
fi

prefix=$(realpath -m -- "$prefix")
config_dir=$(realpath -m -- "$config_dir")
systemd_dir=$(realpath -m -- "$systemd_dir")
if [ -n "$token_file" ] && [ -L "$token_file" ]; then
    echo "token file is a symlink: $token_file" >&2
    exit 2
fi
if [ -z "$token_file" ]; then
    token_file="$config_dir/token"
else
    token_file=$(realpath -m -- "$token_file")
fi

ext_dir="$prefix/extension"
unit_path="$systemd_dir/macshell-ladybird-audio.service"
run() { if [ "$dry" = 1 ]; then printf 'would run:'; printf ' %q' "$@"; echo; else "$@"; fi; }

if [ "$uninstall" = 1 ]; then
    for f in \
        "$prefix/helium-audio-bridge.py" \
        "$prefix/ladybird-audio-bridge.py" \
        "$ext_dir/manifest.json" \
        "$ext_dir/background.js" \
        "$ext_dir/content.js" \
        "$ext_dir/page-hook.js" \
        "$ext_dir/ladybird-config.js" \
        "$unit_path"
    do
        if [ -e "$f" ] || [ -L "$f" ]; then run rm -- "$f"; fi
    done
    [ -d "$ext_dir" ] && run rmdir --ignore-fail-on-non-empty -- "$ext_dir"
    echo "uninstalled (token at $token_file kept; remove manually if desired)"
    exit 0
fi

tmp_tok=""
tmp_cfg=""
tmp_unit=""
cleanup_tmp() {
    [ -z "$tmp_tok" ] || rm -f -- "$tmp_tok"
    [ -z "$tmp_cfg" ] || rm -f -- "$tmp_cfg"
    [ -z "$tmp_unit" ] || rm -f -- "$tmp_unit"
}
trap cleanup_tmp EXIT
if [ -L "$token_file" ]; then
    echo "token file is a symlink: $token_file" >&2
    exit 2
fi
if [ -e "$token_file" ]; then
    [ -f "$token_file" ] || { echo "token file is not a regular file: $token_file" >&2; exit 2; }
fi

token_dir=$(dirname -- "$token_file")
run mkdir -p -- "$prefix" "$ext_dir" "$token_dir"
run install -m 755 -- "$HERE/helium-audio-bridge.py" "$prefix/helium-audio-bridge.py"
run install -m 755 -- "$HERE/ladybird-audio-bridge.py" "$prefix/ladybird-audio-bridge.py"
run install -m 644 -- "$HERE/ladybird/manifest.json" "$ext_dir/manifest.json"
run install -m 644 -- "$HERE/ladybird/background.js" "$ext_dir/background.js"
run install -m 644 -- "$HERE/extension/content.js" "$ext_dir/content.js"
run install -m 644 -- "$HERE/extension/page-hook.js" "$ext_dir/page-hook.js"

if [ "$dry" = 1 ]; then
    if [ -f "$token_file" ]; then
        echo "would reuse existing token: $token_file"
    else
        echo "would create 0600 token: $token_file"
    fi
    echo "would write 0600 config: $ext_dir/ladybird-config.js (port=$port)"
else
    if [ ! -s "$token_file" ]; then
        tmp_tok=$(mktemp "$token_dir/.token.XXXXXX")
        python3 -B -I -c 'import secrets; print(secrets.token_hex(32))' > "$tmp_tok"
        chmod 600 "$tmp_tok"
        mv -f -- "$tmp_tok" "$token_file"
    else
        chmod 600 "$token_file"
    fi
    tmp_cfg=$(mktemp "$ext_dir/.ladybird-config.XXXXXX")
    python3 -B -I -c 'import json, pathlib, sys
port = int(sys.argv[1])
token = pathlib.Path(sys.argv[2]).read_text(encoding="utf-8").strip()
print("globalThis.MACSHELL_LADYBIRD_CONFIG = " + json.dumps({"port": port, "token": token}) + ";")' "$port" "$token_file" > "$tmp_cfg"
    chmod 600 "$tmp_cfg"
    mv -f -- "$tmp_cfg" "$ext_dir/ladybird-config.js"
fi

if [ "$stage_only" = 0 ] && [ "$write_systemd" = 1 ]; then
    run mkdir -p -- "$systemd_dir"
    unit="[Unit]
Description=MacShell Tab Mixer bridge (Ladybird loopback WebSocket)
After=graphical-session.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 -B -I \"$prefix/ladybird-audio-bridge.py\" --port $port --token-file \"$token_file\"
Restart=on-failure
RestartSec=2

[Install]
WantedBy=default.target
"
    if [ "$dry" = 1 ]; then
        echo "would write $unit_path:"
        printf '%s' "$unit"
    else
        tmp_unit=$(mktemp "$systemd_dir/.macshell-ladybird-audio.XXXXXX")
        printf '%s' "$unit" > "$tmp_unit"
        chmod 644 "$tmp_unit"
        mv -f -- "$tmp_unit" "$unit_path"
    fi
fi

echo "staged extension: $ext_dir"
echo "bridge script:    $prefix/ladybird-audio-bridge.py (ws://127.0.0.1:$port/ws)"
echo "token file:       $token_file"
echo "launch ladybird:  ladybird --load-extension $ext_dir"
