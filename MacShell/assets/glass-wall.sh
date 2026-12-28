#!/bin/sh
# Small copies of the wallpaper for the glass (GlassWallpaper.qml). Qt has to decode a progressive JPEG or a PNG in full
# before it can shrink it, which for a 24-megapixel photo was the largest single piece of work at shell start.
#   glass-wall.sh lookup WIDTH FILE...   one line per FILE: the copy that belongs to exactly this file, or an empty line
#   glass-wall.sh make WIDTH FILE        writes that copy (nothing for a picture with transparency: a JPEG would fill it)
# The name of a copy holds inode, size, mtime and ctime of its picture: replaced or edited, the old copy no longer matches.
export LC_ALL=C
mode=$1 w=$2
shift 2
case $w in ''|*[!0-9]*) exit 2 ;; esac
dir=${XDG_CACHE_HOME:-$HOME/.cache}/macshell/glass-wall
base() { s=$(stat -Lc '%i-%s-%.Y-%.Z' -- "$1" 2>/dev/null) && printf '%s' "$dir/$w-$s"; }

if [ "$mode" = lookup ]; then
    for f; do
        b=$(base "$f") && [ -s "$b.jpg" ] && touch -c "$b.jpg" && printf '%s' "$b.jpg"
        echo
    done
    exit 0
fi

b=$(base "$1") || exit 1
[ -s "$b.jpg" ] || [ -e "$b.none" ] && exit 0
for m in magick convert; do command -v "$m" >/dev/null 2>&1 && break; m=; done
[ -n "$m" ] || exit 1
umask 077
mkdir -p "$dir" && t=$(mktemp "$dir/tmp.XXXXXX") || exit 1
trap 'rm -f "$t"' EXIT
trap 'exit 1' HUP INT TERM
# Raw pixels like Qt's Image shows them: no EXIF rotation, no colour profile.
opaque=$("$m" -limit thread 1 -define "jpeg:size=${w}x1" '-[0]' -resize "${w}x>" -colorspace sRGB -strip \
    -format '%[opaque]' -write info:- -quality 92 -sampling-factor 4:4:4 "jpeg:$t" <"$1" 2>/dev/null) || exit 1
[ "$(base "$1")" = "$b" ] || exit 1
case $opaque in
    [Tt]rue) sync "$t"; mv -f "$t" "$b.jpg" ;;
    *) : >"$b.none" ;;
esac
# the 24 used last stay
find "$dir" -maxdepth 1 -mindepth 1 \( -type f -o -type l \) -printf '%T@ %f\n' | sort -rn | tail -n +25 | while IFS= read -r line; do
    old=${line#* }
    rm -f -- "$dir/$old"
done
