"""Zero-dependency bootstrap helpers shared by MacShell's thin AI/Spotlight launchers and ai_core.

Imports nothing at module top level (not even __future__) so loading it lazily on `status`/`stop`
or post-`select` stdin checks adds minimal overhead to cold-start commands.
"""


def runtime_dir():
    """Resolve the user-private runtime directory (XDG_RUNTIME_DIR -> safe /run/user/<uid> -> XDG_STATE_HOME).

    Never falls back to shared /tmp.
    """
    import os
    rd = os.environ.get("XDG_RUNTIME_DIR")
    if rd:
        return rd
    uid = os.getuid()
    run_user = "/run/user/%d" % uid
    try:
        st = os.lstat(run_user)
        import stat
        if stat.S_ISDIR(st.st_mode) and st.st_uid == uid and (stat.S_IMODE(st.st_mode) & 0o077) == 0:
            return run_user
    except OSError:
        pass
    home = os.environ.get("HOME") or os.path.expanduser("~")
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(home, ".local", "state")
    return os.path.join(state, "macshell", "run")


def stdin_waiting(fd=0):
    """True when stdin holds bytes to serve, False when a readable stdin is simply at EOF.

    FIONREAD (Linux TIOCINQ) is the only way to tell the two apart without consuming a request that
    the client loop below has to read from this same fd.
    """
    import fcntl
    try:
        pending = fcntl.ioctl(fd, 0x541B, b"\0\0\0\0")
    except OSError:
        return True
    return int.from_bytes(pending, "little") > 0
