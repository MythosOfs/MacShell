#!/bin/bash
# recent-files.sh [N]: prints the N most recent files / folders of the user, newest first, one per line:
#   <epoch>\t<f|d>\t<absolute path>
# Sources: recently used files of GTK/Qt apps (recently-used.xbel) + whatever changed lately in Downloads, Documents,
# Desktop, Pictures, Videos, Music and the top of $HOME. "Changed" is the newer of mtime / ctime, so a file that was just
# downloaded or moved there counts as recent even when it carries an old modification date.
# Bash 5.2+ patsub_replacement treats "&" in a replacement as the matched text; keep plain literal replacements.
shopt -u patsub_replacement 2>/dev/null || true
N="${1:-40}"
H="${HOME:-/}"
dirs=()
add() { [ -n "$1" ] && [ -d "$1" ] && [ "$1" != "$H" ] && [ "$1" != "$H/" ] && dirs+=("$1"); }
if command -v xdg-user-dir >/dev/null 2>&1; then
    for k in DOWNLOAD DOCUMENTS DESKTOP PICTURES VIDEOS MUSIC; do add "$(xdg-user-dir "$k" 2>/dev/null)"; done
fi
for d in Downloads Documents Desktop Pictures Videos Music Applications; do add "$H/$d"; done
mapfile -t dirs < <(printf '%s\n' "${dirs[@]}" | awk 'NF && !s[$0]++')

PRUNE=( \( -name '.*' -o -name node_modules -o -name __pycache__ -o -name $'*\n*' -o -name $'*\t*' \) -prune -o )
{
    for d in "${dirs[@]}"; do
        find "$d" -maxdepth 3 "${PRUNE[@]}" \( \
            -type f -printf '%T@\t%C@\tf\t%p\t%d\n' -o \
            -type d -printf '%T@\t%C@\td\t%p\t%d\n' \) 2>/dev/null
    done
    find "$H" -mindepth 1 -maxdepth 1 "${PRUNE[@]}" \( -type f -o -type d \) -printf '%T@\t%C@\t%y\t%p\n' 2>/dev/null

    xbel="${XDG_DATA_HOME:-$H/.local/share}/recently-used.xbel"
    if [ -r "$xbel" ]; then
        # No fork per bookmark: the URL decode stays in the shell and one `date` converts every timestamp
        # (a subshell plus a `date` for each of the 120 entries was three quarters of this script's runtime).
        ps=(); tss=()
        while IFS= read -r line; do
            href=${line#*href=\"}; href=${href%%\"*}
            p=${href#file://}
            # XML attribute entities first (amp last so "&amp;lt;" stays "&lt;"), then URL-decode.
            p=${p//&lt;/<}
            p=${p//&gt;/>}
            p=${p//&quot;/\"}
            p=${p//&apos;/\'}
            p=${p//&amp;/\&}
            # Escape literal backslashes so printf %b only decodes the %xx escapes we added.
            p=${p//\\/\\\\}
            printf -v p '%b' "${p//%/\\x}"
            [ -e "$p" ] || continue
            # A crafted xbel entry must not inject extra TSV rows / newlines into the recents stream.
            case "$p" in *$'\n'*|*$'\r'*|*$'\t'*) continue ;; esac
            ts=""
            for key in visited modified added; do
                if [[ $line == *" $key=\""* ]]; then ts=${line#* $key=\"}; ts=${ts%%\"*}; break; fi
            done
            ps+=("$p"); tss+=("$ts")
        done < <(grep -o '<bookmark href="file://[^"]*"[^>]*>' "$xbel" 2>/dev/null | tail -n 120)
        es=()
        [ "${#ps[@]}" -gt 0 ] && mapfile -t es < <(printf '%s\n' "${tss[@]}" | date -f - +%s 2>/dev/null)
        for i in "${!ps[@]}"; do
            # `date -f` prints nothing for a timestamp it rejects, so the lines no longer pair up: ask one by one then.
            if [ "${#es[@]}" = "${#ps[@]}" ]; then e=${es[i]}; else e=$(date -d "${tss[i]}" +%s 2>/dev/null) || continue; fi
            if [ -d "${ps[i]}" ]; then k=d; else k=f; fi
            printf '%s\t%s\t%s\t%s\n' "$e" "$e" "$k" "${ps[i]}"
        done
    fi
} | awk -F'\t' '
    $3 != "f" && $3 != "d" { next }
    $3 == "d" && $5 != "" && ($5 + 0 < 1 || $5 + 0 > 2) { next }
    { t = ($1 + 0 > $2 + 0) ? $1 : $2 }
    $4 ~ /\.(part|crdownload|tmp|swp)$/ { next }
    $4 ~ /\/(\.cache|\.local\/share\/Trash)\// { next }
    { printf "%d\t%s\t%s\n", t, $3, $4 }
' | sort -t "$(printf '\t')" -k1,1nr | awk -F'\t' -v n="$N" '!seen[$3]++ { print; if (++c >= n) exit }'
