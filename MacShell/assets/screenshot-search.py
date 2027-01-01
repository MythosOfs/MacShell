#!/usr/bin/env python3
"""Index saved screenshots and serve ranked Spotlight results as JSON.

Thin entry-point (<10 ms NDJSON client cold-start); --help, tag and the client handshake are
answered here, and heavy indexing, schema migration, FTS5 search, and daemon logic live in
screenshot_search_core.py.
"""

import posix
import sys

_CORE = None
_BOOT = None
_HELP_BODY = (
    "Index saved screenshots and serve ranked Spotlight results as JSON. Thin\n"
    "entry-point (<10 ms NDJSON client cold-start); --help, tag and the client\n"
    "handshake are answered here, and heavy indexing, schema migration, FTS5\n"
    "search, and daemon logic live in screenshot_search_core.py.\n\n"
    "positional arguments:\n  {index,search,tag}\n\n"
    "options:\n  -h, --help          show this help message and exit\n"
)
_MODES = ("screen", "window", "region", "geom")


def _boot(filename: str) -> dict:
    base = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
    path = base + "/" + filename
    ns = {"__name__": "macshell_" + filename[:-3], "__file__": path, "__package__": None}
    with open(path, "r", encoding="utf-8") as fh:
        exec(compile(fh.read(), path, "exec"), ns)
    return ns


def _launcher_boot() -> dict:
    global _BOOT
    if _BOOT is None:
        _BOOT = _boot("_launcher_boot.py")
    return _BOOT


def _core():
    global _CORE
    if _CORE is None:
        import os
        script_path = os.path.abspath(__file__)
        core_path = os.path.join(os.path.dirname(script_path), "screenshot_search_core.py")
        if not os.path.isfile(core_path):
            raise RuntimeError("screenshot_search_core.py not found next to screenshot-search.py")
        mod_name = "macshell_screenshot_search_core" if __name__ == "__main__" else f"macshell_screenshot_search_core_{__name__}"
        mod = _launcher_boot()["load_core_module"](mod_name, core_path)
        mod.bind(globals(), script_path)
        _CORE = mod
    return _CORE


def __getattr__(name: str):
    return getattr(_core(), name)


def _help_text():
    if sys.stdout.isatty():
        return None
    try:
        width = max(int(posix.environ[b"COLUMNS"]) - 2, 11)
    except (KeyError, ValueError):
        width = 78
    usage = "usage: %s [-h] {index,search,tag} ...\n\n" % (sys.argv[0] or "").rsplit("/", 1)[-1]
    return usage + _HELP_BODY if width == 78 and len(usage) - 2 <= width else None


def _tag_arguments():
    tokens = []
    end_of_options = False
    for token in sys.argv[2:]:
        if not end_of_options and token == "--":
            end_of_options = True
            continue
        if not end_of_options and not _positional_token(token):
            return None
        tokens.append(token)
    if not 2 <= len(tokens) <= 5 or tokens[1] not in _MODES:
        return None
    return tokens + [""] * (5 - len(tokens))


def _positional_token(token) -> bool:
    if not token or token[0] != "-" or len(token) == 1:
        return True
    if " " in token:
        return True
    if len(token) > 1 and token[1:].isdigit():
        return True
    whole, dot, frac = token[1:].partition(".")
    return bool(dot) and "." not in frac and (not whole or whole.isdigit()) and frac.isdigit()


def _fast_path():
    if len(sys.argv) < 2:
        return None
    command = sys.argv[1]
    if len(sys.argv) == 2 and command in ("-h", "--help"):
        text = _help_text()
        if text is None:
            return None
        sys.stdout.write(text)
        return 0
    if command != "tag":
        return None
    arguments = _tag_arguments()
    if arguments is None:
        return None
    path, mode, arg1, arg2, arg3 = arguments
    try:
        _boot("_screenshot_tag.py")["tag_screenshot"](path, mode, arg1, arg2, arg3)
    except (OSError, ValueError) as error:
        print(f"Screenshot search: {error}", file=sys.stderr)
        return 1
    return 0


def _stdin_waiting() -> bool:
    return _launcher_boot()["stdin_waiting"]()


def _client_fast_entry() -> int:
    try:
        sys.stdout.write('{"type":"ready"}\n')
        sys.stdout.flush()
    except BrokenPipeError:
        _silence_stdout()
        return 0
    import select
    idle = 600.0
    for key in (b"MACSHELL_SCREENSHOT_CLIENT_IDLE", b"MACSHELL_CLIENT_IDLE"):
        raw = posix.environ.get(key)
        if raw:
            try:
                idle = max(0.05, min(86400.0, float(raw.decode())))
                break
            except (ValueError, UnicodeDecodeError):
                pass
    try:
        ready, _, _ = select.select([0], [], [], idle)
    except (OSError, ValueError):
        return 0
    if not ready or not _stdin_waiting():
        return 0
    core = _core()
    core._PDEATHSIG_ON_SPAWN = True     # only the long-lived QML client owns the daemon's lifetime
    return core.client_loop(ready_emitted=True)


def _silence_stdout() -> None:
    try:
        import os
        fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(fd, sys.stdout.fileno())
        finally:
            os.close(fd)
    except Exception:
        pass


def main() -> int:
    try:
        if len(sys.argv) >= 2 and sys.argv[1] == "client":
            return _client_fast_entry()
        fast = _fast_path()
        if fast is not None:
            return fast
        return _core().main(description=__doc__)
    except BrokenPipeError:
        _silence_stdout()
        return 0


if __name__ == "__main__":
    sys.exit(main())
