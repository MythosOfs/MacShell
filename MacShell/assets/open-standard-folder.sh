#!/bin/sh
# Opens an XDG standard folder only when it exists as a directory; exits 1 otherwise.
home="${HOME%/}"
key="$1"
name="$2"
dir=$(xdg-user-dir "$key" 2>/dev/null)
dir="${dir%/}"
if [ -z "$dir" ] || [ "$dir" = "$home" ] || [ ! -d "$dir" ]; then
    dir="$home/$name"
fi
[ -n "$name" ] && [ "$dir" != "$home" ] && [ -d "$dir" ] || exit 1
exec xdg-open "$dir"
