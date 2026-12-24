#!/bin/sh
# Each WlSessionLock instance is used once. Start a fresh IPC-capable instance per lock.
set -u

# Serialize concurrent locker invocations (idle + lid + before-suspend can fire at once): without a
# lock two of them read "ready" and both start a daemon, leaving competing lock instances.
# Never fall back to a world-writable temporary-directory lock: a foreign flock there would silently disable locking.
# Prefer the private runtime dir, then the user's state dir (0700); if neither is usable, skip the
# lock and fail open into locking the session instead of exiting 0.
lock_dir=""
if [ -n "${XDG_RUNTIME_DIR:-}" ] && mkdir -p "$XDG_RUNTIME_DIR/maclock" 2>/dev/null; then
    lock_dir="$XDG_RUNTIME_DIR/maclock"
    # a symlink here would point chmod at a directory we do not own
    [ ! -L "$lock_dir" ] && chmod 700 "$lock_dir" 2>/dev/null || true
else
    state_base="${XDG_STATE_HOME:-$HOME/.local/state}"
    if mkdir -p "$state_base/maclock" 2>/dev/null; then
        lock_dir="$state_base/maclock"
        [ ! -L "$lock_dir" ] && chmod 700 "$lock_dir" 2>/dev/null || true
    fi
fi
if [ -n "$lock_dir" ] && command -v flock >/dev/null 2>&1 && ( : >>"$lock_dir/lock-via-ipc.lock" ) 2>/dev/null; then
    exec 9>>"$lock_dir/lock-via-ipc.lock"
    flock -n 9 || exit 0
fi

get_state() {
    # A hung qs must never block the suspend/lock hooks: give the state query a hard deadline.
    if command -v timeout >/dev/null 2>&1; then
        timeout 2 qs -c MacLock ipc call lockscreen state 2>/dev/null || true
    else
        qs -c MacLock ipc call lockscreen state 2>/dev/null || true
    fi
}

# Returns only when the instance went away between its "ready" and this call: the caller looks again.
lock_now() {
    qs -c MacLock ipc call lockscreen lock && exit 0
}

state=$(get_state)
# Resolve the current state, waiting out a previous instance that is still shutting down. Re-evaluate
# the state after every wait: a "stopping" instance that finishes turns into "ready" (lock it) or
# "busy" (already locked), and must never fall through to starting a second daemon.
tries=0
while :; do
    case "$state" in
        ready)
            lock_now
            [ "$tries" -lt 60 ] || break
            state=$(get_state)
            tries=$((tries + 1))
            ;;
        busy)
            # Already locked or currently entering the lock; don't start a competing locker.
            exit 0
            ;;
        stopping)
            if [ "$tries" -ge 60 ]; then
                printf '%s\n' 'MacLock is still shutting down; try the lock key again in a moment.' >&2
                exit 1
            fi
            sleep 0.1
            state=$(get_state)
            tries=$((tries + 1))
            continue
            ;;
        *)
            break
            ;;
    esac
done

# No live IPC endpoint: create a new instance, wait for it, then request the lock.
start_daemon() {
    # Close the flock fd in the long-lived daemon: if it inherits fd 9 it would keep the lock
    # forever after this script exits, so every later lock attempt (and the relock path) would
    # silently do nothing and leave the session unlocked.
    setsid env MACLOCK_DAEMON=1 qs -c MacLock 9>&- >/dev/null 2>&1 &
    daemon_pid=$!
}
start_daemon
attempts=0
tries=0
while [ "$tries" -lt 60 ]; do
    state=$(get_state)
    case "$state" in
        ready) lock_now ;;
        busy) exit 0 ;;
    esac
    if ! kill -0 "$daemon_pid" 2>/dev/null; then
        # The daemon died before it could serve the lock (e.g. it crashed at start-up). Retry once
        # with a fresh instance instead of leaving the session unlocked.
        if [ "$attempts" -lt 1 ]; then
            attempts=$((attempts + 1))
            tries=0
            start_daemon
            continue
        fi
        break
    fi
    sleep 0.1
    tries=$((tries + 1))
done

printf '%s\n' 'MacLock IPC did not become ready. Check that Quickshell can load the MacLock config.' >&2
exit 1
