"""Start condition for the helper daemons under test, shared by the tests that start `serve` themselves."""
import json
import os
import socket
import time


def wait_ready(proc, sock_path, op="ping", hang=60.0):
    """Return once the daemon answers `op`. Its start-up takes as long as the host's load makes it, so only its exit is
    a failure; `hang` ends the test when it neither answers nor exits. A socket file alone is no sign of a listener."""
    end = time.monotonic() + hang
    while time.monotonic() < end:
        rc = proc.poll()
        if rc is not None:
            raise AssertionError(f"daemon exited with {rc} before it answered on {sock_path}")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(10)
                s.connect(os.fspath(sock_path))
                s.sendall(json.dumps({"op": op}).encode() + b"\n")
                if json.loads(s.makefile("rb").readline() or b"{}").get("ok"):
                    return
        except (OSError, ValueError):
            pass
        time.sleep(0.01)
    raise AssertionError(f"daemon neither answered on {sock_path} nor exited within {hang} s")
