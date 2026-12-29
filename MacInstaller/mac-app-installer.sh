#!/bin/sh
# mac-app-installer.sh FILE...: opens .flatpakref, .flatpak and .AppImage files in the MacShell app installer.
# One window at a time: a file opened meanwhile is handed to the running window, which queues it.
# flock -o keeps the lock out of qs and of the apps started from it.
[ $# -gt 0 ] || { echo "usage: ${0##*/} FILE..." >&2; exit 2; }
ui="$(dirname "$(readlink -f "$0")")/AppInstaller.qml"
MACSHELL_OPEN_FILES=
for f in "$@"; do
    MACSHELL_OPEN_FILES="$MACSHELL_OPEN_FILES$(realpath -m -- "$f")
"
done
export MACSHELL_OPEN_FILES
i=0
while [ $i -lt 100 ]; do      # the window may be starting or closing right now
    flock -n -o -E 75 "${XDG_RUNTIME_DIR:?}/macshell-app-installer.lock" qs -p "$ui"
    rc=$?
    [ $rc = 75 ] || exit $rc
    [ "$(qs -p "$ui" ipc call installer open "$MACSHELL_OPEN_FILES" 2>/dev/null)" = ok ] && exit 0
    sleep 0.1
    i=$((i + 1))
done
echo "${0##*/}: the installer window does not answer" >&2
exit 1
