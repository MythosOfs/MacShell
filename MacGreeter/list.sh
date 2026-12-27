#!/bin/sh
# Prints one line of JSON for the greeter: the users it offers, the sessions it can start and the last choices.
# Users come from the data macshell-greeter-sync copied for the greeter; accounts that never synced are listed too (name only).
R="${1:-/var/lib/macshell-greeter}"
case "$R" in /*) ;; *) R="./$R" ;; esac
tab=$(printf '\t')
print_default() {
    jq -nc --arg u "$1" --arg n "${2:-$1}" '{user: $u, name: (if $n == "" then $u else $n end)}'
}
users=$(
    for d in "$R"/users/*/; do
        u=$(basename "$d")
        # Only real directories owned by the user they are named for: a symlink or a
        # foreign-owned folder must not be able to impersonate another account.
        [ -L "${d%/}" ] && continue
        [ -d "${d%/}" ] || continue
        [ "$(stat -c %U -- "${d%/}" 2>/dev/null)" = "$u" ] || continue
        [ -f "${d}profile.json" ] || continue
        # Copy only the known profile fields into the greeter JSON; a tampered profile.json must not inject
        # arbitrary keys into what the greeter (and the QML) reads. Fall back to a default entry if jq fails.
        if out=$(jq -c --arg u "$u" 'def s: if type == "string" then . else "" end;
            {user: $u, name: ((.name | s) as $n | if $n == "" then $u else $n end),
            avatar: (.avatar | s), wallpaper: (.wallpaper | s),
            use24h: (if (.use24h | type) == "boolean" then .use24h else true end),
            language: ((.language | s) as $l | if $l == "" then "auto" else $l end),
            clock: (if (.clock | type) == "object" then .clock else {} end)}' "${d}profile.json" 2>/dev/null) && [ -n "$out" ]; then
            printf '%s\n' "$out"
        else
            print_default "$u"
        fi
    done
    getent passwd | awk -F: '$3 >= 1000 && $3 < 60000 && $7 !~ /(nologin|false)$/ { print $1 "\t" $5 }' | while IFS="$tab" read -r u n; do
        ud="$R/users/$u"
        if [ -f "$ud/profile.json" ] && [ ! -L "$ud" ] && [ -d "$ud" ] && [ "$(stat -c %U -- "$ud" 2>/dev/null)" = "$u" ]; then
            continue
        fi
        print_default "$u" "${n%%,*}"
    done
)
users=$(printf '%s\n' "$users" | jq -s -c '.' 2>/dev/null)
[ -n "$users" ] || users='[]'
sessions=$(
    for f in /usr/share/wayland-sessions/*.desktop; do
        [ -f "$f" ] || continue
        n=$(sed -n 's/^Name=//p' "$f" | head -n1)
        e=$(sed -n 's/^Exec=//p' "$f" | head -n1)
        [ -n "$e" ] && printf '%s\t%s\n' "${n:-$e}" "$e"
    done | jq -R -s -c 'split("\n") | map(select(length > 0) | split("\t") | {name: .[0], exec: .[1]})' 2>/dev/null
)
[ -n "$sessions" ] || sessions='[]'
jq -nc --argjson u "$users" --argjson s "$sessions" \
    --arg lu "$(cat "$R/state/last-user" 2>/dev/null)" --arg ls "$(cat "$R/state/last-session" 2>/dev/null)" \
    '{users: $u, sessions: $s, lastUser: $lu, lastSession: $ls}'
