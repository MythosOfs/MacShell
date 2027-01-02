#!/bin/sh
# Brightness backend for MacBar.qml.
#   brightness.sh get       -> prints "<mode> <percent> [<backlight device>]"   (mode = bl | ddc | none; device only for bl)
#   brightness.sh set <1-100>
# Laptop panels use brightnessctl (sysfs backlight). If there is no backlight device (desktop PCs, external
# monitors) it falls back to ddcutil (DDC/CI, VCP feature 0x10) and sets every display ddcutil can see.
# ddcutil needs the i2c-dev kernel module and access to /dev/i2c-* (user in the "i2c" group, or a udev rule).

run="${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}"
cache="$run/macshell-ddc-displays"

bl_line() {
    command -v brightnessctl >/dev/null 2>&1 || return 0
    brightnessctl -m -c backlight 2>/dev/null | { IFS= read -r l; printf '%s' "$l"; }
}
has_bl() { [ -n "$(bl_line)" ]; }
has_ddc() { command -v ddcutil >/dev/null 2>&1; }

# ddcutil blocks on an unresponsive monitor's I2C bus; cap every call (tests shorten it)
ddc_timeout=${MACSHELL_DDC_TIMEOUT:-4}
case $ddc_timeout in '' | .* | *. | *[!0-9.]* | *.*.*) ddc_timeout=4 ;; esac
case $ddc_timeout in *[1-9]*) ;; *) ddc_timeout=4 ;; esac
ddc() {
    if command -v timeout >/dev/null 2>&1; then timeout "$ddc_timeout" ddcutil "$@"; else ddcutil "$@"; fi
}

ddc_displays() {
    if [ -s "$cache" ]; then cat "$cache"; return; fi
    d=$(ddc detect --brief 2>/dev/null | sed -n 's/^Display \([0-9][0-9]*\).*/\1/p')
    if [ -n "$d" ]; then
        if [ -z "${XDG_RUNTIME_DIR:-}" ]; then mkdir -p "$run" && chmod 700 "$run"; fi
        tmp="$cache.tmp.$$"
        if printf '%s\n' "$d" > "$tmp" 2>/dev/null && mv -f -- "$tmp" "$cache" 2>/dev/null; then
            cat "$cache"
        else
            rm -f -- "$tmp" 2>/dev/null
            printf '%s\n' "$d"
        fi
    fi
}

case "$1" in
get)
    l=$(bl_line)
    if [ -n "$l" ]; then
        dev=${l%%,*}; rest=${l#*,}; rest=${rest#*,}; rest=${rest#*,}; p=${rest%%,*}; p=${p%%%}
        echo "bl ${p:-50} $dev"
    elif has_ddc; then
        n=$(ddc_displays | head -n1)
        [ -z "$n" ] && { echo "none 50"; exit 0; }
        # terse output: "VCP 10 C <current> <max>"
        r=$(ddc --display "$n" getvcp 10 -t --sleep-multiplier .1 2>/dev/null | awk '$1=="VCP" && $3=="C" && $5>0 { printf "%d", $4*100/$5 }')
        [ -z "$r" ] && { rm -f "$cache"; echo "none 50"; exit 0; }
        echo "ddc $r"
    else
        echo "none 50"
    fi
    ;;
set)
    case "$2" in
        -*) v=1 ;;
        *)
            v=$(printf '%s' "$2" | tr -dc '0-9')
            [ -z "$v" ] && exit 1
            v=$(printf '%s' "$v" | sed 's/^0*//')
            [ -z "$v" ] && v=1
            # keep the comparison below from overflowing on absurdly long input
            [ "${#v}" -gt 3 ] && v=$(printf '%s' "$v" | cut -c1-3)
            [ "$v" -lt 1 ] && v=1
            [ "$v" -gt 100 ] && v=100
            ;;
    esac
    if has_bl; then
        brightnessctl -q -c backlight set "${v}%"
    elif has_ddc; then
        displays=$(ddc_displays)
        [ -z "$displays" ] && exit 1
        fail=0
        pids=""
        for n in $displays; do
            ddc --display "$n" setvcp 10 "$v" --noverify --sleep-multiplier .1 >/dev/null 2>&1 &
            pids="$pids $!"
        done
        for pid in $pids; do
            wait "$pid" || fail=1
        done
        if [ "$fail" -ne 0 ]; then rm -f -- "$cache"; exit 1; fi
    else
        exit 1
    fi
    ;;
*) echo "usage: $0 get | set <1-100>" >&2; exit 2 ;;
esac
