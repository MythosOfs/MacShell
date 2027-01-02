#!/bin/sh
# Resolves an XDG standard folder to an existing directory; prints its path and exits 0, else exits 1.
home="${HOME%/}"
key="$1"
name="$2"
dir=$(xdg-user-dir "$key" 2>/dev/null)
dir="${dir%/}"
if [ -z "$dir" ] || [ "$dir" = "$home" ] || [ ! -d "$dir" ]; then
    dir="$home/$name"
fi
[ -n "$name" ] && [ "$dir" != "$home" ] && [ -d "$dir" ] || exit 1
printf '%s\n' "$dir"
