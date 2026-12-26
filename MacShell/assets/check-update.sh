#!/bin/sh
# check-update.sh: asks GitHub whether a newer MacShell exists and prints ONE line of JSON. It never downloads or installs.
#   {"status":"available|uptodate|error","latest":"0.4.1","current":"0.4.0","url":"https://github.com/..."}
# Used by Settings (MacBar.qml: checkForUpdates). Repository: MACSHELL_REPO (default 0-ss/MacShell), branch: MACSHELL_BRANCH (main).
STATE="${XDG_DATA_HOME:-$HOME/.local/share}/macshell/state.env"
state_get() { [ -f "$STATE" ] && sed -n "s/^$1=//p" "$STATE" | tr -d '\r' | head -n1; }
REPO="${MACSHELL_REPO:-$(state_get repo)}"; REPO="${REPO:-0-ss/MacShell}"
BRANCH="${MACSHELL_BRANCH:-$(state_get branch)}"; BRANCH="${BRANCH:-main}"
CHANNEL="${MACSHELL_CHANNEL:-$(state_get channel_pref)}"
# Env-provided repo/branch are interpolated into URLs: accept only owner/name and a plain ref.
case "$REPO" in
    *[!A-Za-z0-9._/-]*|*..*|/*|*/|*/*/*) REPO="0-ss/MacShell" ;;
esac
case "$REPO" in */*) : ;; *) REPO="0-ss/MacShell" ;; esac
case "$BRANCH" in
    *[!A-Za-z0-9._/-]*|*..*|/*|*/|*/*) BRANCH="main" ;;
esac
HERE=$(cd "$(dirname "$0")" 2>/dev/null && pwd)
ROOT=$(dirname "$HERE")

is_ver() { printf '%s' "$1" | grep -Eq '^[vV]?[0-9]+(\.[0-9]+)*([-+][0-9A-Za-z.+-]+)?$'; }
strip0() {
    _s="${1#"${1%%[!0]*}"}"
    [ -n "$_s" ] || _s=0
    printf '%s' "$_s"
}
# ver_gt A B: true (0) if semver A is strictly newer than B; pre-release sorts before its release (1.0.0-rc1 < 1.0.0).
ver_gt() {
    _a=${1#[vV]}; _b=${2#[vV]}
    _ca=${_a%%[-+]*}; _cb=${_b%%[-+]*}
    case "$_a" in *-*) _pa=${_a#*-}; _pa=${_pa%%+*} ;; *) _pa="" ;; esac
    case "$_b" in *-*) _pb=${_b#*-}; _pb=${_pb%%+*} ;; *) _pb="" ;; esac
    while [ -n "$_ca" ] || [ -n "$_cb" ]; do
        _x=${_ca%%.*}; if [ "$_x" = "$_ca" ]; then _ca=""; else _ca=${_ca#*.}; fi
        _y=${_cb%%.*}; if [ "$_y" = "$_cb" ]; then _cb=""; else _cb=${_cb#*.}; fi
        case "$_x" in ''|*[!0-9]*) _x=0 ;; esac
        case "$_y" in ''|*[!0-9]*) _y=0 ;; esac
        _x=$(strip0 "$_x"); _y=$(strip0 "$_y")
        [ "$_x" -gt "$_y" ] && return 0
        [ "$_x" -lt "$_y" ] && return 1
    done
    [ -z "$_pa" ] && [ -z "$_pb" ] && return 1
    [ -z "$_pa" ] && return 0
    [ -z "$_pb" ] && return 1
    while :; do
        [ -z "$_pa" ] && [ -z "$_pb" ] && return 1
        [ -z "$_pa" ] && return 1
        [ -z "$_pb" ] && return 0
        _x=${_pa%%.*}; if [ "$_x" = "$_pa" ]; then _pa=""; else _pa=${_pa#*.}; fi
        _y=${_pb%%.*}; if [ "$_y" = "$_pb" ]; then _pb=""; else _pb=${_pb#*.}; fi
        [ "$_x" = "$_y" ] && continue
        _xn=0; _yn=0
        case "$_x" in ''|*[!0-9]*) ;; *) _xn=1 ;; esac
        case "$_y" in ''|*[!0-9]*) ;; *) _yn=1 ;; esac
        if [ "$_xn" = 1 ] && [ "$_yn" = 1 ]; then
            [ "$(strip0 "$_x")" -gt "$(strip0 "$_y")" ] && return 0
            return 1
        fi
        [ "$_xn" = 1 ] && return 1
        [ "$_yn" = 1 ] && return 0
        if LC_ALL=C awk -v a="$_x" -v b="$_y" 'BEGIN { exit (a < b) ? 0 : 1 }'; then return 1; else return 0; fi
    done
}
# the highest valid version among the arguments (the VERSION file is easy to forget: AboutApp.qml also carries "MacShell x.y.z")
max_ver() {
    best=""
    for v in "$@"; do
        is_ver "$v" || continue
        v="${v#[vV]}"
        if [ -z "$best" ] || ver_gt "$v" "$best"; then best="$v"; fi
    done
    printf '%s' "$best"
}
about_ver() { grep -oE 'MacShell [0-9]+(\.[0-9]+)+' | head -n1 | cut -d' ' -f2; }
json_esc() {
    printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | LC_ALL=C tr -d '\000-\037'
}
out() { printf '{"status":"%s","latest":"%s","current":"%s","url":"%s"}\n' "$(json_esc "$1")" "$(json_esc "$2")" "$(json_esc "$3")" "$(json_esc "$4")"; exit 0; }

command -v curl >/dev/null 2>&1 || out error "" "" "https://github.com/$REPO"
CURL="curl -fsSL --retry 2 --retry-delay 1 --connect-timeout 5 --max-time 10"

# installed version: the VERSION file of the running shell, else what the installer remembered
cur=""
v1=""; v2=""
[ -f "$ROOT/VERSION" ] && v1=$(tr -d ' \t\r\n' < "$ROOT/VERSION" | cut -c1-40)
[ -f "$ROOT/AboutApp.qml" ] && v2=$(about_ver < "$ROOT/AboutApp.qml")
cur=$(max_ver "$v1" "$v2")
if ! is_ver "$cur" && [ -f "$STATE" ]; then
    cur=$(sed -n 's/^installed_version=//p' "$STATE" | head -n1 | tr -d ' \t\r')
    is_ver "$cur" || cur=$(sed -n 's/^installed=//p' "$STATE" | head -n1 | tr -d ' \t\r')
fi
is_ver "$cur" || cur=""
cur="${cur#[vV]}"

if [ "$CHANNEL" = main ]; then
    sha_rc=0
    sha=$($CURL -H 'Accept: application/vnd.github+json' "https://api.github.com/repos/$REPO/commits/$BRANCH" 2>/dev/null) || sha_rc=$?
    case "$sha_rc" in 6|7|28) out error "" "${cur:-}" "https://github.com/$REPO" ;; esac
    sha=$(printf '%s\n' "$sha" | sed -n 's/.*"sha"[[:space:]]*:[[:space:]]*"\([0-9a-fA-F]\{40\}\)".*/\1/p' | head -n1 | tr 'A-F' 'a-f')
    if ! printf '%s' "$sha" | grep -Eq '^[0-9a-f]{40}$'; then
        out error "" "${cur:-}" "https://github.com/$REPO"
    fi
    inst_commit=$(state_get installed | tr -d ' \t\r' | tr 'A-F' 'a-f')
    case "$inst_commit" in ""|*[!0-9a-f]*) inst_commit="" ;; esac
    if [ "${#inst_commit}" -lt 7 ] || [ "${#inst_commit}" -gt 40 ]; then inst_commit=""; fi
    latest_short=$(printf '%.7s' "$sha")
    if [ -z "$inst_commit" ]; then
        out available "$latest_short" "" "https://github.com/$REPO/commit/$sha"
    fi
    current_short=$(printf '%.7s' "$inst_commit")
    case "$sha" in
        "${inst_commit}"*) out uptodate "$latest_short" "$current_short" "https://github.com/$REPO/commit/$sha" ;;
    esac
    out available "$latest_short" "$current_short" "https://github.com/$REPO/commit/$sha"
fi

# newest version: the latest release (the redirect has no API rate limit), else the API, else VERSION on the main branch
latest=""; url="https://github.com/$REPO"
crc=0
final=$($CURL -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest" 2>/dev/null) || crc=$?
# no network/DNS/connect: fail fast instead of four sequential raw.githubusercontent.com timeouts
case "$crc" in 6|7|28) out error "" "$cur" "$url" ;; esac
case "$final" in */releases/tag/*) latest="${final##*/releases/tag/}"; latest="${latest%%[?#]*}" ;; esac
if ! is_ver "$latest"; then
    latest=$($CURL -H 'Accept: application/vnd.github+json' "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null \
        | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n1)
fi
if is_ver "$latest"; then
    url="https://github.com/$REPO/releases/latest"
else
    r1=""; r2=""; r3=""; r4=""
    r1=$($CURL "https://raw.githubusercontent.com/$REPO/$BRANCH/MacShell/VERSION" 2>/dev/null | head -n1 | tr -d ' \t\r\n')
    r2=$($CURL "https://raw.githubusercontent.com/$REPO/$BRANCH/VERSION" 2>/dev/null | head -n1 | tr -d ' \t\r\n')
    r3=$($CURL "https://raw.githubusercontent.com/$REPO/$BRANCH/MacShell/AboutApp.qml" 2>/dev/null | about_ver)
    r4=$($CURL "https://raw.githubusercontent.com/$REPO/$BRANCH/AboutApp.qml" 2>/dev/null | about_ver)
    latest=$(max_ver "$r1" "$r2" "$r3" "$r4")
fi
is_ver "$latest" || out error "" "$cur" "$url"
latest="${latest#[vV]}"

if [ -z "$cur" ]; then out available "$latest" "" "$url"; fi
if [ "$latest" != "$cur" ] && ver_gt "$latest" "$cur"; then out available "$latest" "$cur" "$url"; fi
out uptodate "$latest" "$cur" "$url"
