import json, subprocess, sys, time
def ipc(*a):
    t = time.monotonic(); r = subprocess.run(["qs", "-c", "MacShell", "ipc", "call", *a], capture_output=True, text=True, timeout=15)
    return (time.monotonic() - t) * 1000, r.returncode
def client():
    try: cl = json.loads(subprocess.run(["hyprctl", "clients", "-j"], capture_output=True, text=True, timeout=5).stdout)
    except Exception: return None
    if not isinstance(cl, list): return None
    return next((c for c in cl if isinstance(c, dict) and not str(c.get("class") or "").startswith("fw-")), None)
def wait(pred, t=6.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < t:
        if pred(): return (time.monotonic() - t0) * 1000
        time.sleep(0.005)
    return None
out = {}
for tag in ("cold", "warm"):
    ipc_ms, rc = ipc("settings", "open")
    surf = wait(lambda: client() is not None)
    out[tag] = {"ipc_ms": round(ipc_ms, 1), "rc": rc, "surface_ms": None if surf is None else round(surf, 1)}
    time.sleep(1.5)
    if tag == "cold":
        ipc("settings", "toggle"); out["close_ms"] = wait(lambda: client() is None, 5.0); time.sleep(1.0)
print(json.dumps(out))
