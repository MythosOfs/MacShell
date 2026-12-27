import os, sys, time, random, json, subprocess, shutil, statistics, atexit
if len(sys.argv) != 2:
    print("usage: backend.py REPO_TREE", file=sys.stderr)
    sys.exit(2)
A = sys.argv[1] + "/MacShell/assets"; SH = sys.argv[1] + "/MacShell/Spotlight.js"
B = subprocess.check_output(["mktemp", "-d", "/tmp/dx5g-be.XXXXXX"], text=True).strip(); atexit.register(lambda: shutil.rmtree(B, ignore_errors=True))
H = B + "/home"; random.seed(1)
words = "fire fox file final fir foo report data image photo notes budget draft alpha beta gamma".split()
for d in range(200):
    dd = f"{H}/Documents/dir{d:03d}"; os.makedirs(dd)
    for i in range(100): open(f"{dd}/{random.choice(words)}_{random.choice(words)}_{d}_{i}.txt", "w").write("x")
for k in ("cache", "run"): os.makedirs(f"{B}/{k}")
def env(): return dict(os.environ, HOME=H, XDG_CACHE_HOME=B + "/cache", XDG_RUNTIME_DIR=B + "/run")
out = {}
# calculator via node
js = r'''const fs=require("fs"),vm=require("vm");const c={};vm.createContext(c);vm.runInContext(fs.readFileSync(process.argv[1],"utf8").replace(/^\.pragma.*$/m,""),c);
const t=[["2^10",1024],["sqrt(144)",12],["ln(e)",1],["5!",120],["1e3+1",1001],["2(3)",6],["1.000,5*2",2001]];
let ok=0;const r=[];for(const [e,w] of t){const v=c.evalMath(e);const val=(v&&typeof v==="object")?(v.value!==undefined?v.value:v.result):v;const p=Math.abs(Number(val)-w)<1e-9;if(p)ok++;r.push([e,val,p]);}
console.log(JSON.stringify({ok,total:t.length,r}));'''
out["calc"] = json.loads(subprocess.check_output(["node", "-e", js, SH], text=True))
def _shutdown(p, graceful, timeout):
    try:
        p.stdin.close()
    except OSError:
        pass
    if not graceful and p.poll() is None:
        p.terminate()
    try:
        p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        if p.poll() is None:
            p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
def client(delay):
    t0 = time.perf_counter()
    p = subprocess.Popen([sys.executable, "-S", "-I", "-B", A + "/spotlight-search.py", "client"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env())
    ok = False
    try:
        if not p.stdout.readline():
            raise RuntimeError("spotlight client exited before ready")
        ready = (time.perf_counter() - t0) * 1e3; time.sleep(delay)
        res = {}
        for rnd in range(3):
            for i, q in enumerate(["f", "fi", "fir", "fire"]):
                t = time.perf_counter()
                p.stdin.write((json.dumps({"id": rnd * 10 + i, "op": "search", "query": q, "root": H, "limit": 40}) + "\n").encode()); p.stdin.flush()
                r = json.loads(p.stdout.readline()); res.setdefault(q, []).append(round((time.perf_counter() - t) * 1e3, 2))
        rss = [l for l in open(f"/proc/{p.pid}/status") if l.startswith("VmRSS")][0].split()[1]
        out = {"ready_ms": round(ready, 2), "rss_mb": round(int(rss) / 1024, 2), "rounds": res,
               "first_round": {q: v[0] for q, v in res.items()}, "warm_median": {q: statistics.median(v[1:]) for q, v in res.items()}}
        ok = True
        return out
    finally:
        _shutdown(p, ok, 5)
out["spotlight_cold_delay0"] = client(0); shutil.rmtree(B + "/cache"); os.makedirs(B + "/cache")
out["spotlight_prewarm1_5s"] = client(1.5)
out["spotlight_warm_snapshot_immediate"] = client(0)
def prewarm(script):
    p = subprocess.Popen([sys.executable, "-S", "-I", "-B", A + "/" + script, "client"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env())
    ok = False
    try:
        if not p.stdout.readline():
            raise RuntimeError(script + " exited before ready")
        ts = []; rs = []
        for i in range(5):
            t = time.perf_counter(); p.stdin.write((json.dumps({"id": i, "op": "prewarm"}) + "\n").encode()); p.stdin.flush()
            line = p.stdout.readline()
            if not line:
                raise RuntimeError(script + " exited during prewarm")
            rs.append(line.decode().strip()[:80]); ts.append(round((time.perf_counter() - t) * 1e3, 3))
        out = {"ms": ts, "median_ms": statistics.median(ts), "median_excl_first_ms": statistics.median(ts[1:]), "replies": rs[:2]}
        ok = True
        return out
    finally:
        _shutdown(p, ok, 10)
out["writing_tools"] = prewarm("writing-tools.py"); out["notif_ai"] = prewarm("notif-ai.py")
sys.path.insert(0, A)
import importlib.util
sp = importlib.util.spec_from_file_location("w", A + "/writing_tools_core.py"); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
msgs = m.build_messages("concise", "Hallo Welt dies ist ein Text") if hasattr(m, "build_messages") else None
c = msgs[-1]["content"] if msgs else ""; out["prompt_task_first"] = bool(c) and c.find("Aufgabe") < c.find("Text:")
print(json.dumps(out, indent=1))
