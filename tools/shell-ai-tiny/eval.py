#!/usr/bin/env python3
"""Eval harness for the shell-ai tiny tool model.

Loads ``eval_set.jsonl`` and scores model predictions against the expected wire output.

Modes
-----
  python3 eval.py --oracle                 # self-test: serialize(expect) must score 100%
  python3 eval.py --predictions pred.jsonl # score a file of {"id":..., "output":...} lines
  python3 eval.py --endpoint http://127.0.0.1:8080 --model m [--no-grammar]
                                           # query a live llama-server with the GBNF grammar

Predictions are compared semantically: tool names, argument keys and values. String
arguments are compared case-insensitively with whitespace collapsed; numeric arguments
with a small tolerance. Multi-action order is compared strictly (and also reported
order-insensitively). Grammar validity of every prediction is reported separately.
"""

from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import gbnf  # noqa: E402
import schema  # noqa: E402,F401  (kept on path for tooling)
import wire  # noqa: E402
EVAL_SET = os.path.join(HERE, "eval_set.jsonl")
GRAMMAR = os.path.join(HERE, "shell_ai.gbnf")

SYSTEM_PROMPT = (
    "You are a desktop action router. Answer with exactly one to three action lines, or the "
    "single word chat for a free question. Actions use: set_volume percent=INT, "
    "set_brightness percent=INT, set_dnd on=true|false, set_appearance mode=dark|light, "
    "focus_window query=\"...\", open_app name=\"...\", search_files query=\"...\", "
    "start_timer minutes=NUM[, label=\"...\"], list_reminders. Strings are double-quoted."
)


def load_eval(path: str = EVAL_SET) -> list[dict]:
    items = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            for key in ("id", "expect", "input"):
                if key not in item:
                    raise ValueError(f"{path}:{n}: missing {key!r}")
            items.append(item)
    return items


def _norm_str(s: str) -> str:
    return " ".join(str(s).split()).casefold()


def _arg_equal(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= 1e-6 + 1e-6 * max(abs(float(a)), abs(float(b)))
    if isinstance(a, str) and isinstance(b, str):
        return _norm_str(a) == _norm_str(b)
    return a == b


def action_equal(pred: dict, exp: dict) -> bool:
    if pred.get("tool") != exp.get("tool"):
        return False
    pa, ea = pred.get("args", {}), exp.get("args", {})
    if set(pa) != set(ea):
        return False
    return all(_arg_equal(pa[k], ea[k]) for k in ea)


def sequences_equal(pred: list, exp: list) -> bool:
    return len(pred) == len(exp) and all(action_equal(p, e) for p, e in zip(pred, exp))


def multiset_equal(pred: list, exp: list) -> bool:
    if len(pred) != len(exp):
        return False
    used = [False] * len(pred)
    for e in exp:
        for i, p in enumerate(pred):
            if not used[i] and action_equal(p, e):
                used[i] = True
                break
        else:
            return False
    return True


def score_item(item: dict, prediction: str, grammar: gbnf.Grammar) -> dict:
    expect = item["expect"]
    exp_chat = bool(expect.get("chat"))
    exp_actions = expect.get("actions", [])
    res = {"id": item["id"], "lang": item.get("lang", "?"), "category": item.get("category", "?"),
           "grammar_ok": False, "route_ok": False, "semantic_ok": False, "exact_seq_ok": False}
    try:
        res["grammar_ok"] = grammar.accepts(prediction)
        parsed = wire.parse(prediction)
    except wire.WireError:
        return res
    pred_chat = parsed["kind"] == "chat"
    res["route_ok"] = pred_chat == exp_chat
    if exp_chat:
        res["semantic_ok"] = pred_chat
        res["exact_seq_ok"] = pred_chat
    else:
        pred_actions = parsed.get("actions", [])
        res["semantic_ok"] = multiset_equal(pred_actions, exp_actions)
        res["exact_seq_ok"] = sequences_equal(pred_actions, exp_actions)
    return res


def is_loopback_endpoint(endpoint: str) -> bool:
    """True only for http(s) endpoints on 127.0.0.0/8, localhost or ::1."""
    if not isinstance(endpoint, str) or not endpoint.strip():
        return False
    parsed = urllib.parse.urlsplit(endpoint)
    if parsed.scheme not in ("http", "https"):
        return False
    host = parsed.hostname
    if not host:
        return False
    if host.casefold() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def summarize(results: list[dict], errors: int = 0) -> dict:
    n = len(results)

    def rate(key, subset=None):
        sub = subset if subset is not None else results
        return (sum(1 for r in sub if r[key]) / len(sub)) if sub else 0.0

    by_cat: dict[str, dict] = {}
    by_lang: dict[str, dict] = {}
    for r in results:
        for mapping, label in ((by_cat, r["category"]), (by_lang, r["lang"])):
            d = mapping.setdefault(label, {"n": 0, "grammar_ok": 0, "semantic_ok": 0, "route_ok": 0})
            d["n"] += 1
            for k in ("grammar_ok", "semantic_ok", "route_ok"):
                d[k] += int(r[k])
    return {
        "n": n,
        "errors": errors,
        "grammar_ok": rate("grammar_ok"),
        "route_ok": rate("route_ok"),
        "semantic_ok": rate("semantic_ok"),
        "exact_seq_ok": rate("exact_seq_ok"),
        "by_category": by_cat,
        "by_language": by_lang,
    }


def print_report(summary: dict, failures: list[dict]) -> None:
    print(f"\nItems: {summary['n']}")
    print(f"  HTTP errors   : {summary.get('errors', 0)}")
    print(f"  grammar valid : {summary['grammar_ok']:.1%}")
    print(f"  route correct : {summary['route_ok']:.1%}")
    print(f"  semantic match: {summary['semantic_ok']:.1%}")
    print(f"  exact sequence: {summary['exact_seq_ok']:.1%}")
    print("\nBy category:")
    for cat in sorted(summary["by_category"]):
        d = summary["by_category"][cat]
        print(f"  {cat:16s} n={d['n']:3d}  sem={d['semantic_ok']/d['n']:6.1%}  route={d['route_ok']/d['n']:6.1%}")
    print("\nBy language:")
    for lang in sorted(summary["by_language"]):
        d = summary["by_language"][lang]
        print(f"  {lang:6s} n={d['n']:3d}  sem={d['semantic_ok']/d['n']:6.1%}")
    if failures:
        print(f"\nFirst {min(len(failures), 15)} failures:")
        for f in failures[:15]:
            print(f"  {f['id']:10s} pred={f['pred']!r} exp={f['expect']!r}")


def predict_oracle(items: list[dict]) -> dict[str, str]:
    return {it["id"]: wire.serialize(it["expect"]) for it in items}


def load_predictions(path: str) -> dict[str, str]:
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            val = o.get("output", o.get("prediction"))
            if val is None:
                raise ValueError(f"prediction line without output: {line!r}")
            out[o["id"]] = val if isinstance(val, str) else json.dumps(val)
    return out


def predict_endpoint(items: list[dict], endpoint: str, model: str, use_grammar: bool,
                     allow_remote: bool = False, grammar_path: str = GRAMMAR) -> tuple[dict[str, str], int]:
    """Query a llama-server over one persistent keep-alive HTTPConnection.

    Refuses non-loopback endpoints unless ``allow_remote`` is explicitly set. Returns
    ``(predictions, errors)`` where ``errors`` counts failed HTTP requests.
    """
    if not allow_remote and not is_loopback_endpoint(endpoint):
        raise ValueError(
            f"endpoint {endpoint!r} is not loopback; pass --allow-remote to opt in"
        )
    parsed = urllib.parse.urlsplit(endpoint)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"invalid endpoint {endpoint!r}")
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = (parsed.path.rstrip("/") or "") + "/v1/chat/completions"
    if use_grammar:
        with open(grammar_path, encoding="utf-8") as f:
            grammar_text = f.read()
    else:
        grammar_text = ""
    conn_cls = (http.client.HTTPSConnection if parsed.scheme == "https"
                else http.client.HTTPConnection)
    conn = conn_cls(host, port, timeout=60)
    out: dict[str, str] = {}
    errors = 0
    try:
        for it in items:
            body = {
                "model": model,
                "temperature": 0.0,
                "max_tokens": 96,
                "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                             {"role": "user", "content": it["input"]}],
            }
            if use_grammar:
                body["grammar"] = grammar_text
            payload = json.dumps(body).encode("utf-8")
            try:
                conn.request("POST", path, body=payload,
                             headers={"Content-Type": "application/json"})
                resp = conn.getresponse()
                raw = resp.read()
                if resp.status != 200:
                    raise RuntimeError(f"HTTP {resp.status}")
                data = json.loads(raw)
                out[it["id"]] = data["choices"][0]["message"]["content"]
            except Exception as e:
                errors += 1
                out[it["id"]] = ""
                sys.stderr.write(f"  {it['id']}: request failed ({e})\n")
                try:
                    conn.close()
                except Exception:
                    pass
                conn = conn_cls(host, port, timeout=60)
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return out, errors


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--eval-set", default=EVAL_SET)
    ap.add_argument("--grammar", default=GRAMMAR)
    ap.add_argument("--oracle", action="store_true", help="predict from expect (self-test)")
    ap.add_argument("--predictions", help="JSONL with {id, output}")
    ap.add_argument("--endpoint", help="llama-server base URL")
    ap.add_argument("--model", default="macshell-shell-ai")
    ap.add_argument("--no-grammar", action="store_true", help="do not pass grammar to the endpoint")
    ap.add_argument("--allow-remote", action="store_true",
                    help="allow a non-loopback --endpoint (refused by default)")
    ap.add_argument("--json", action="store_true", help="emit summary as JSON")
    ap.add_argument("--strict", action="store_true", help="non-zero exit unless semantic_ok == 100%%")
    args = ap.parse_args(argv[1:])

    items = load_eval(args.eval_set)
    grammar = gbnf.load(args.grammar)

    errors = 0
    if args.oracle:
        preds = predict_oracle(items)
    elif args.predictions:
        preds = load_predictions(args.predictions)
    elif args.endpoint:
        preds, errors = predict_endpoint(items, args.endpoint, args.model,
                                         not args.no_grammar, allow_remote=args.allow_remote,
                                         grammar_path=args.grammar)
    else:
        ap.error("choose --oracle, --predictions or --endpoint")

    results, failures = [], []
    for it in items:
        pred = preds.get(it["id"], "")
        r = score_item(it, pred, grammar)
        results.append(r)
        if not r["semantic_ok"]:
            failures.append({"id": it["id"], "pred": pred, "expect": wire.serialize(it["expect"])})

    summary = summarize(results, errors=errors)
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print_report(summary, failures)

    if args.strict and summary["semantic_ok"] < 1.0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
