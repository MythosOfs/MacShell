#!/usr/bin/env python3
"""Cheap gate in front of screenshot-search.py's index pass.

Runs every 20 s from the shell. It only lists the screenshot folders and stats the
OCR tools; when nothing changed and nothing is queued it answers with the cached
result and exits. Otherwise it hands over to the full indexer. This file must stay
small: Python compiles the whole module before running it, and the full indexer is
~1100 lines.
"""
import os
import stat
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FULL = os.path.join(HERE, "screenshot-search.py")


def desktop_folder(home):
    # Same answer as the indexer's `xdg-user-dir DESKTOP` (read directly: this runs every 20 s), and like the indexer a
    # missing entry or one that points at the home folder itself means ~/Desktop.
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    try:
        with open(os.path.join(cfg, "user-dirs.dirs")) as lines:
            for line in lines:
                line = line.strip()
                if line.startswith("XDG_DESKTOP_DIR="):
                    path = line.split("=", 1)[1].strip().strip('"').replace("$HOME", home)
                    if path and os.path.realpath(path) != os.path.realpath(home):
                        return path
    except OSError:
        pass
    return os.path.join(home, "Desktop")


def pictures_folder(home):
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    try:
        with open(os.path.join(cfg, "user-dirs.dirs")) as lines:
            for line in lines:
                line = line.strip()
                if line.startswith("XDG_PICTURES_DIR="):
                    path = line.split("=", 1)[1].strip().strip('"').replace("$HOME", home)
                    if path and os.path.realpath(path) != os.path.realpath(home):
                        return path
    except OSError:
        pass
    return os.path.join(home, "Pictures")


def vision_state():
    raw = os.environ.get("MACSHELL_SCREENSHOT_VISION_PORT", "0")
    try:
        port = int(raw)
    except (TypeError, ValueError):
        return [0, 0]
    if not 0 < port <= 65535:
        return [0, 0]
    # Passive: connecting would activate the systemd socket and load the vision model.
    listening = 0
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(name, "r", encoding="ascii", errors="replace") as fh:
                next(fh, None)
                for line in fh:
                    parts = line.split()
                    if len(parts) > 3 and parts[3] == "0A" and int(parts[1].rsplit(":", 1)[1], 16) == port:
                        listening = 1
                        break
        except (OSError, ValueError, IndexError):
            continue
        if listening:
            break
    return [port, listening]


def signature(home, folder):
    desktop = os.path.realpath(desktop_folder(home))
    raw_folder = os.path.expanduser(folder) if folder else os.path.join(pictures_folder(home), "Screenshots")
    path = os.path.realpath(os.path.join(home, raw_folder))
    files = []
    for source in dict.fromkeys((desktop, path)):
        try:
            entries = os.listdir(source)
        except OSError:
            continue
        for name in entries:
            if os.path.splitext(name)[1].lower() not in (".png", ".jpg", ".jpeg"):
                continue
            if source in (desktop, os.path.realpath(home)) and not name.lower().startswith("screenshot-"):
                continue
            full = os.path.join(source, name)
            try:
                info = os.lstat(full)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and 0 < info.st_size <= 16 * 1024 * 1024:
                # No ctime, like the indexer's file_stamp: tagging a capture with its window xattrs bumps ctime only.
                files.append([full, f"{info.st_ino}:{info.st_size}:{info.st_mtime_ns}"])
    tools = []
    boot_which = None
    boot_path = os.path.join(HERE, "_launcher_boot.py")
    if os.path.isfile(boot_path):
        ns = {"__name__": "macshell_launcher_boot", "__file__": boot_path, "__package__": None}
        with open(boot_path, "r", encoding="utf-8") as fh:
            exec(compile(fh.read(), boot_path, "exec"), ns)
        boot_which = ns.get("which")
    for tool in ("tesseract", "/usr/share/tessdata", "/usr/local/share/tessdata"):
        if tool == "tesseract":
            if boot_which is not None:
                found = boot_which(tool) or None
            else:
                found = None
                for directory in os.environ.get("PATH", "").split(":"):
                    if not directory:
                        continue
                    candidate = os.path.join(directory, tool)
                    if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                        found = candidate
                        break
            tool = found
            if not tool:
                continue
        try:
            info = os.stat(tool)
            tools.append([tool, info.st_mtime_ns, info.st_size])
        except OSError:
            tools.append([tool, 0, 0])
    return repr([sorted(files), tools, vision_state()])


def main(argv):
    if len(argv) < 2 or argv[1] != "index":
        # only the index pass is gated; search/tag/usage go straight to the full script
        os.execve(sys.executable, [sys.executable, "-S", "-I", "-B", FULL] + argv[1:], os.environ)
    folder = ""
    rest = argv[2:]
    i = 0
    while i < len(rest):
        arg = rest[i]
        if arg == "--folder" and i + 1 < len(rest):
            folder = rest[i + 1]
            i += 2
        elif arg.startswith("--folder="):
            folder = arg.split("=", 1)[1]
            i += 1
        elif arg == "--rename-since-ms" and i + 1 < len(rest):
            i += 2
        elif arg.startswith("--rename-since-ms="):
            i += 1
        else:
            os.execve(sys.executable, [sys.executable, "-S", "-I", "-B", FULL] + argv[1:], os.environ)  # let the full parser decide
    import fcntl
    home = os.environ.get("HOME") or os.path.expanduser("~")
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(home, ".cache")
    directory = os.path.join(cache, "macbar", "screenshot-search")
    lock_path = os.path.join(directory, "index.lock")
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        lock_fd = os.open(
            lock_path,
            os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
            0o600,
        )
        try:
            lock_st = os.fstat(lock_fd)
            if not stat.S_ISREG(lock_st.st_mode) or lock_st.st_uid != os.getuid():
                raise PermissionError(f"insecure lock file: {lock_path}")
            if stat.S_IMODE(lock_st.st_mode) != 0o600:
                os.fchmod(lock_fd, 0o600)
            lock = os.fdopen(lock_fd, "a", encoding="utf-8")
        except BaseException:
            os.close(lock_fd)
            raise
    except OSError as exc:
        import errno
        if isinstance(exc, PermissionError) or exc.errno == errno.ELOOP:
            sys.stderr.write(f"screenshot-index-check: refusing unsafe lock file {lock_path}: {exc}\n")
            return 1
        os.execve(sys.executable, [sys.executable, "-S", "-I", "-B", FULL] + argv[1:], os.environ)
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 0  # another shell instance is already updating the same index
    sig = signature(home, folder)
    try:
        with open(os.path.join(directory, "scan.stamp")) as cached:
            lines = cached.read().split("\n")
    except OSError:
        lines = []
    if (len(lines) >= 2 and lines[0] == sig and lines[1] == "clean"
            and os.path.exists(os.path.join(directory, "index.sqlite3"))):
        if len(lines) > 2 and lines[2]:
            print(lines[2])
        return 0
    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    lock.close()
    env = dict(os.environ, MACSHELL_INDEX_SIG=sig)
    os.execve(sys.executable, [sys.executable, "-S", "-I", "-B", FULL] + argv[1:], env)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
