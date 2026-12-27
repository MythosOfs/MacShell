#!/bin/sh
# Prints the facts shown by "About This Linux" as key=value lines (read by AboutApp.qml).
# Everything comes from the running system: DMI (model), /proc, /sys, lspci, df, os-release. Nothing needs root.
# The window waits for this script, so plain text work stays in the shell instead of starting a tr / cat / sed per value.

clean() { case "$1" in *[[:cntrl:]]*) printf %s "$1" | tr -d '\n\t\r' ;; *) printf %s "$1" ;; esac; }
dmi() {
    [ -r "/sys/class/dmi/id/$1" ] || return 0
    v=""
    { while IFS= read -r l || [ -n "$l" ]; do v="$v$l"; done; } 2>/dev/null <"/sys/class/dmi/id/$1"
    clean "$v"
}
junk() { # empty or placeholder text that firmware vendors leave in DMI (takes the lower-case value)
    case "$1" in
        ""|none|"not applicable"|"not specified"|unknown*|*"to be filled"*|*"o.e.m"*|*"system product"*|*"system version"*|*"default string"*|*"type1productconfigid"*|"n/a"|"-") return 0 ;;
    esac
    return 1
}
clean_vendor() { printf %s "$1" | sed -e 's/,\? *\(Inc\|INC\|Corporation\|CORPORATION\|Corp\|CO\.\?, *LTD\|Co\., *Ltd\|Computer\|COMPUTER\)\.\?//g' -e 's/  */ /g' -e 's/^ //; s/ $//'; }

unset NAME VERSION VERSION_ID PRETTY_NAME ID LOGO HOME_URL BUILD_ID
[ -r /etc/os-release ] && . /etc/os-release || { [ -r /usr/lib/os-release ] && . /usr/lib/os-release; }

# ── model ──
vendor=$(dmi sys_vendor); pname=$(dmi product_name); pver=$(dmi product_version)
bvendor=$(dmi board_vendor); bname=$(dmi board_name)
{ read -r lvendor; read -r lpname; read -r lpver; read -r lbvendor; read -r lbname; } <<EOF
$(printf '%s\n' "$vendor" "$pname" "$pver" "$bvendor" "$bname" | tr 'A-Z' 'a-z')
EOF
model=""
if ! junk "$lpname"; then
    model="$pname"
    # Lenovo keeps the marketing name ("ThinkPad X1 Carbon Gen 11") in product_version, and a code (21HM...) in product_name
    case "$lvendor" in *lenovo*) junk "$lpver" || model="$pver" ;; esac
elif ! junk "$lbname"; then
    model="$(clean_vendor "$bvendor") $bname"; junk "$lbvendor" && model="$bname"
fi
vend=""; junk "$lvendor" || vend=$(clean_vendor "$vendor")
[ -n "$vend" ] || { junk "$lbvendor" || vend=$(clean_vendor "$bvendor"); }

kind="Computer"
ct=$(dmi chassis_type)
case "$ct" in
    8|9|10|14|31|32) kind="Laptop" ;;
    30) kind="Tablet" ;;
    3|4|5|6|7|13|15|16|17|23|24|35|36) kind="Desktop" ;;
    11) kind="Handheld" ;;
esac
if [ "$kind" = Computer ] && ls /sys/class/power_supply/BAT* >/dev/null 2>&1; then kind="Laptop"; fi
virt=$(systemd-detect-virt 2>/dev/null)
case "$virt" in ""|none) ;; *) kind="Virtual Machine" ;; esac
printf 'model=%s\n' "$(clean "$model")"
printf 'sub=%s\n' "$(clean "$kind${vend:+ · $vend}")"

# ── processor ──
cpu=$(awk -F: '/^model name/ {print $2; exit}' /proc/cpuinfo 2>/dev/null)
[ -n "$cpu" ] || cpu=$(lscpu 2>/dev/null | sed -n 's/^Model name: *//p' | head -n1)
[ -n "$cpu" ] || cpu=$(awk -F: '/^(Hardware|Processor|cpu model)/ {print $2; exit}' /proc/cpuinfo 2>/dev/null)
cpu=$(printf %s "$cpu" | sed -e 's/(R)//g; s/(TM)//g; s/ CPU / /; s/ CPU$//; s/ @ .*//; s/ with Radeon.*//; s/ w\/ .*//; s/  */ /g; s/^ //; s/ $//')
threads=$(nproc --all 2>/dev/null || grep -c '^processor' /proc/cpuinfo)
# every thread of a core lists the same siblings
cores=$(awk '!seen[$0]++ { n++ } END { print n + 0 }' /sys/devices/system/cpu/cpu[0-9]*/topology/core_cpus_list 2>/dev/null)
[ "${cores:-0}" -gt 0 ] || cores=$(lscpu -p=CORE,SOCKET 2>/dev/null | grep -v '^#' | sort -u | wc -l)
printf 'cpu=%s\n' "$(clean "${cpu:-Unknown}")"
if [ "${cores:-0}" -gt 0 ] 2>/dev/null && [ "${threads:-0}" -gt 0 ] 2>/dev/null; then
    if [ "$cores" = "$threads" ]; then printf 'cpusub=%s cores\n' "$cores"; else printf 'cpusub=%s cores, %s threads\n' "$cores" "$threads"; fi
fi

# ── graphics ──
gpu=""
if command -v lspci >/dev/null 2>&1; then
    # only display controllers (class 03): lspci then looks up few names; an lspci without class filters exits non-zero
    gpu=$({ lspci -mm -d ::03xx || lspci -mm; } 2>/dev/null | awk -F'"' 'tolower($2) ~ /vga|3d|display/ {
        v=$4; d=$6
        if (match(d, /\[[^]]*\]/)) d=substr(d, RSTART+1, RLENGTH-2)
        if (v ~ /AMD|ATI|Advanced Micro/) v="AMD"; else if (v ~ /NVIDIA/) v="NVIDIA"; else if (v ~ /Intel/) v="Intel"
        sub(/ Corporation.*/, "", v)
        if (n < 3 && !seen[v " " d]++) out = out (n++ ? "|" : "") v " " d }
        END { print out }')
fi
if [ -z "$gpu" ]; then
    for c in /sys/class/drm/card[0-9]; do
        [ -r "$c/device/vendor" ] || continue
        case "$(cat "$c/device/vendor")" in 0x10de) n="NVIDIA Graphics" ;; 0x1002) n="AMD Graphics" ;; 0x8086) n="Intel Graphics" ;; *) n="" ;; esac
        [ -n "$n" ] && gpu="${gpu:+$gpu|}$n"
    done
fi
printf 'gpu=%s\n' "$(clean "${gpu:-Unknown}")"

# ── memory (MemTotal is a little below the installed size: round up to the usual module sizes) ──
awk '/^MemTotal/ {
    g = $2 / 1048576
    n = split("1 2 3 4 6 8 12 16 24 32 48 64 96 128 192 256 384 512 768 1024", s, " ")
    r = int(g + 0.5)
    for (i = 1; i <= n; i++) if (s[i] >= g) { r = s[i]; break }
    printf "mem=%d GB\n", r }' /proc/meminfo
# ── storage: the disk holding / ──
df -B1 --output=size,avail / 2>/dev/null | awk 'NR==2 {
    t=$1; a=$2
    printf "disk=%s\ndisksub=%s available\n", f(t), f(a) }
    function f(b) { if (b >= 1e12) return sprintf("%.1f TB", b/1e12); return sprintf("%d GB", int(b/1e9 + 0.5)) }'
# ── system ──
printf 'kernel=%s\n' "$(uname -r)"
osname="${NAME:-Linux}"
osname=${osname% GNU/Linux}; osname=${osname% Linux}
osver="${VERSION:-${VERSION_ID:-}}"
if [ -z "$osver" ]; then case "${BUILD_ID:-}" in rolling|"") osver="Rolling Release" ;; *) osver="$BUILD_ID" ;; esac; fi
printf 'osname=%s\nosver=%s\n' "$(clean "$osname")" "$(clean "$osver")"
printf 'pretty=%s\n' "$(clean "${PRETTY_NAME:-Linux}")"
printf 'logo=%s\n' "$(clean "${LOGO:-}")"
printf 'osid=%s\n' "$(clean "${ID:-linux}")"
printf 'home=%s\n' "$(clean "${HOME_URL:-https://www.kernel.org}")"
# a logo the user dropped into assets/ wins over the distribution's own logo
case "$0" in */*) d=${0%/*}/ ;; *) d=. ;; esac
d=$(cd "$d" 2>/dev/null && pwd)
for f in linux-logo.svg linux-logo.png; do [ -f "$d/$f" ] && { printf 'userlogo=%s\n' "$d/$f"; break; }; done
exit 0
