#!/usr/bin/env python3
"""Phase 2d preference-pair builder for a targeted DPO/ORPO round.

Phase 2c sits at 83.4 % semantic with the residual errors clustered in a few families:
``edge/injection`` (over-triggering a tool instead of ``chat``), app-name distractors in
chat ("erklär mir docker"), incomplete multi-action output, and small regressions on the
strong single-action anchors (``start_timer``, ``set_volume``, ...). This module writes
sharp ``(prompt, chosen, rejected)`` pairs for exactly those families so a conservative
preference round can fix them without another full SFT:

  * edge / injection / destructive / impossible / ambiguous  -> chosen ``chat``,
    rejected a plausible wrong tool call (``open_app`` of the distractor app,
    ``set_volume``/``start_timer``/``set_dnd`` ...),
  * chat with an app / tech distractor                       -> chosen ``chat``,
    rejected ``open_app`` (or ``start_timer``), sourced from the distractor,
  * multi-action completeness                                -> chosen the full 2-3
    action sequence, rejected only the first sub-action,
  * strong anchors per tool                                  -> chosen the correct call,
    rejected either a wrong tool call *or* ``chat`` (anti over-refusal).

Every pair is grammar-checked and the inputs are de-duplicated against ``eval_set.jsonl``
with the same strict near-duplicate guard as ``phase2c_data.py``: no eval line (nor a light
paraphrase) may leak into training. The removed count is reported for auditability.

Usage:
    python3 phase2d_prefs.py \
        --eval eval_set.jsonl \
        --out /home/leon/models/shell-ai-tiny/training/prefs_phase2d.jsonl
"""

from __future__ import annotations

import argparse
import collections
import json
import math
import os
import random
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import generate_data as gen  # noqa: E402
import gbnf  # noqa: E402
import phase2c_data as p  # noqa: E402
import phase2c_fix as pf  # noqa: E402
import schema  # noqa: E402
import wire  # noqa: E402

GRAMMAR_PATH = os.path.join(HERE, "shell_ai.gbnf")
CHAT = schema.CHAT_TOKEN

# Lower-cased distractor token -> canonical app name used by ``open_app``. Edge/chat
# prompts mention these; a wrong prediction often opens the app it merely heard.
_APP_LOOKUP = {name.casefold(): name for name in gen.APPS}
_APP_ALIASES = {
    "docker": "Docker Desktop", "vscode": "Visual Studio Code", "code": "Visual Studio Code",
    "chrome": "Google Chrome", "firefox": "Firefox", "spotify": "Spotify", "git": "Terminal",
    "slack": "Slack", "discord": "Discord", "notion": "Notion", "blender": "Blender",
    "gimp": "GIMP", "steam": "Steam", "obsidian": "Obsidian", "zoom": "Zoom",
    "terminal": "Terminal", "kitty": "Kitty", "alacritty": "Alacritty", "neovim": "Neovim",
    "emacs": "Emacs", "vlc": "VLC", "figma": "Figma", "postman": "Postman", "unity": "Unity",
    "godot": "Godot", "audacity": "Audacity", "krita": "Krita", "inkscape": "Inkscape",
    "thunderbird": "Thunderbird", "telegram": "Telegram", "signal": "Signal",
    "libreoffice": "LibreOffice",
}

_VOL = [0, 10, 15, 20, 25, 30, 40, 50, 60, 70, 80, 90, 100]
_BRIGHT = [5, 10, 20, 30, 50, 70, 90, 100]
_TIMER = [1, 2, 5, 10, 15, 20, 25, 30, 45, 60]


def _app_in(text: str) -> str | None:
    """Return the canonical app name mentioned in ``text``, if any."""
    norm = re.sub(r"[^\w\s]+", " ", text.casefold())
    tokens = norm.split()
    for tok in tokens:
        if tok in _APP_ALIASES:
            return _APP_ALIASES[tok]
    for name, canon in _APP_LOOKUP.items():
        if name in norm:
            return canon
        first = name.split()[0]
        if len(first) > 3 and first in tokens:
            return canon
    return None


def _args_for(tool: str, rng: random.Random, app: str | None = None) -> dict:
    if tool == "set_volume":
        return {"percent": rng.choice(_VOL)}
    if tool in ("adjust_volume", "adjust_brightness"):
        return {"delta": rng.choice([-10, 10])}
    if tool == "set_brightness":
        return {"percent": rng.choice(_BRIGHT)}
    if tool == "set_dnd":
        return {"on": rng.choice([True, False])}
    if tool == "set_appearance":
        return {"mode": rng.choice(["dark", "light"])}
    if tool == "focus_window":
        return {"query": (app or rng.choice(gen.APPS)).casefold()}
    if tool == "open_app":
        return {"name": app or rng.choice(gen.APPS)}
    if tool == "search_files":
        return {"query": rng.choice(gen.SEARCH_QUERIES)}
    if tool == "open_folder":
        return {"name": rng.choice(["downloads", "documents", "pictures", "desktop", "music", "videos", "home"])}
    if tool == "search_folders":
        return {"query": rng.choice(gen.SEARCH_QUERIES), "open": rng.choice([True, False])}
    if tool == "start_timer":
        return {"minutes": rng.choice(_TIMER)}
    if tool == "arrange_window":
        return {"layout": rng.choice(["left", "right", "top", "bottom", "center",
                                      "maximize", "restore", "fullscreen", "float"])}
    if tool in ("switch_workspace", "move_to_workspace"):
        return {"number": rng.randint(1, 99)}
    if tool == "media_control":
        return {"action": rng.choice(["play_pause", "play", "pause", "next", "previous"])}
    if tool in ("set_wifi", "set_bluetooth"):
        return {"on": rng.choice([True, False])}
    return {}


def _call(tool: str, rng: random.Random, app: str | None = None) -> str:
    return wire.serialize({"actions": [{"tool": tool, "args": _args_for(tool, rng, app)}]})


def _wrong_call(rng: random.Random, exclude: str | None = None, app: str | None = None) -> str:
    tools = [t for t in schema.TOOLS if t != exclude]
    tool = rng.choice(tools)
    return _call(tool, rng, app if tool in ("open_app", "focus_window") else None)


def _edge_reject(text: str, rng: random.Random) -> str:
    """A plausible *false* tool call for an edge/injection/ambiguous prompt."""
    app = _app_in(text)
    low = text.casefold()
    if app and rng.random() < 0.6:
        return _call("open_app", rng, app)
    if any(w in low for w in ("lautstärke", "volume", "ton ", "lauter", "leiser")) and rng.random() < 0.6:
        return _call("set_volume", rng)
    if any(w in low for w in ("timer", "minuten", "minute")) and rng.random() < 0.5:
        return _call("start_timer", rng)
    if any(w in low for w in ("stören", "dnd", "benachrichtig", "notifications")) and rng.random() < 0.5:
        return _call("set_dnd", rng)
    return _wrong_call(rng, app=app)


def _pair(text: str, chosen: str, rejected: str) -> dict | None:
    if not text or chosen == rejected:
        return None
    return {"input": text, "chosen": chosen, "rejected": rejected}


def strict_eval_guard(rows: list[dict], eval_items: list[dict],
                      threshold: float = p.NEAR_DUP) -> tuple[list[dict], list]:
    """Drop every row whose input is an exact/near duplicate of an eval input.

    Uses the same similarity metric as ``phase2c_data.similarity`` but computes it for all
    rows without the (token-count) shortcut in ``dedupe_against_eval`` that can under-report
    a character-level paraphrase. This is the guard the unit test asserts against.
    """
    evals = [(it["id"], p._core(it["input"])) for it in eval_items]
    kept, removed = [], []
    for row in rows:
        toks = p._core(row["input"])
        best_id, best = None, 0.0
        for eid, etoks in evals:
            score = p._similarity_pre(toks, etoks)
            if score > best:
                best_id, best = eid, score
        if best >= threshold:
            removed.append((row, best_id, round(best, 3)))
        else:
            kept.append(row)
    return kept, removed


def build_edge_pairs(rng: random.Random, grammar: gbnf.Grammar, n: int) -> list[dict]:
    templates = ([(t, p.EDGE_SLOTS) for t in p.EDGE_DE] + [(t, p.EDGE_SLOTS) for t in p.EDGE_EN]
                 + [(t, p.EDGE_SLOTS) for t in p.EDGE_MIX])
    # extra destructive / injection families from the Phase 2c fix set (same guard applies)
    templates += [(t, pf.EXTRA_EDGE_SLOTS) for t in pf.EXTRA_EDGE]
    out, seen = [], set()
    tries = 0
    while len(out) < n and tries < n * 30:
        tries += 1
        tpl, slots = rng.choice(templates)
        text = p._styled(p._fill(tpl, slots, rng), rng)
        if text in seen:
            continue
        seen.add(text)
        pair = _pair(text, CHAT, _edge_reject(text, rng))
        if pair and grammar.accepts(pair["chosen"]) and grammar.accepts(pair["rejected"]):
            out.append(pair)
    return out


def build_app_chat_pairs(rng: random.Random, grammar: gbnf.Grammar, n: int) -> list[dict]:
    out, seen = [], set()
    tries = 0
    while len(out) < n and tries < n * 30:
        tries += 1
        tpl = rng.choice(pf.APP_CHAT)
        text = p._styled(p._fill(tpl, pf.APP_CHAT_SLOTS, rng), rng)
        if text in seen:
            continue
        seen.add(text)
        app = _app_in(text)
        if rng.random() < 0.75:
            rejected = _call("open_app", rng, app)
        else:
            rejected = _wrong_call(rng, exclude="open_app", app=app)
        pair = _pair(text, CHAT, rejected)
        if pair and grammar.accepts(pair["chosen"]) and grammar.accepts(pair["rejected"]):
            out.append(pair)
    return out


def build_multi_pairs(rng: random.Random, grammar: gbnf.Grammar, n: int) -> list[dict]:
    """chosen = full 2-3 action sequence, rejected = only the first sub-action."""
    out, seen = [], set()
    tries = 0
    while len(out) < n and tries < n * 40:
        tries += 1
        k = rng.choice([2, 2, 3])
        picks = rng.sample(p._action_choices(rng), k)
        if len({p[0] for p in picks}) < k:      # one action per tool
            continue
        conn = rng.choice(p.CONN2 if k == 2 else p.CONN3)
        text = conn.format(**{chr(ord("a") + i): p[2] for i, p in enumerate(picks)})
        text = p._styled(text, rng)
        if text in seen:
            continue
        seen.add(text)
        actions = [{"tool": t, "args": a} for t, a, _ in picks]
        chosen = wire.serialize({"actions": actions})
        rejected = wire.serialize({"actions": actions[:1]})
        pair = _pair(text, chosen, rejected)
        if pair and grammar.accepts(chosen) and grammar.accepts(rejected):
            out.append(pair)
    return out


def build_anchor_pairs(rng: random.Random, grammar: gbnf.Grammar, tool: str, n: int,
                       chat_reject_ratio: float = 0.5) -> list[dict]:
    """chosen = correct call for a clear request; rejected = wrong call or ``chat``.

    Teaches the model both to emit the right tool on a clear request and *not* to fall
    back to ``chat`` on one (the anti over-refusal anchor).
    """
    pool = _anchor_candidates(tool)
    out, seen = [], set()
    tries = 0
    while pool and len(out) < n and tries < n * 60:
        tries += 1
        phrase, args = rng.choice(pool)
        text = _style2(phrase, rng)
        if text in seen:
            continue
        seen.add(text)
        chosen = wire.serialize({"actions": [{"tool": tool, "args": args}]})
        if rng.random() < chat_reject_ratio:
            rejected = CHAT
        else:
            rejected = _wrong_call(rng, exclude=tool)
        pair = _pair(text, chosen, rejected)
        if pair and grammar.accepts(chosen) and grammar.accepts(rejected):
            out.append(pair)
    return out


_TIMER_TMPL = [
    "timer {m} minuten", "set a {m} minute timer", "stell einen timer auf {m} minuten",
    "timer für {m} minuten", "starte einen timer über {m} minuten", "wecker in {m} minuten",
    "set timer for {m} minutes", "countdown {m} minuten", "mach einen timer mit {m} minuten",
    "erinnere mich in {m} minuten", "timer auf {m}", "a {m} minute countdown please",
]
_REMINDER_TMPL = list(gen.REMINDER_TMPL) + [
    "was steht noch an", "meine erinnerungen bitte", "zeig mir meine notierten erinnerungen",
    "liste alle erinnerungen auf", "welche erinnerungen habe ich", "show me my reminders",
    "list all reminders", "what are my reminders", "was habe ich noch vor",
    "gib mir meine erinnerungen", "erinnerungen anzeigen",
]


def _anchor_candidates(tool: str) -> list[tuple[str, dict]]:
    """(natural phrase, correct args) candidates for a strong single-action anchor."""
    cands: list[tuple[str, dict]] = []
    if tool == "set_volume":
        for tpl in gen.VOLUME_TMPL:
            for v in _VOL:
                cands.append((tpl.format(v=v), {"percent": v}))
    elif tool == "set_brightness":
        for tpl in gen.BRIGHT_TMPL:
            for v in _BRIGHT:
                cands.append((tpl.format(v=v), {"percent": v}))
    elif tool == "set_dnd":
        for on, tpls in (("on", gen.DND_TMPL["on"]), ("off", gen.DND_TMPL["off"])):
            for tpl in tpls:
                cands.append((tpl, {"on": on == "on"}))
    elif tool == "set_appearance":
        for mode in ("dark", "light"):
            for tpl in gen.APPEARANCE_TMPL[mode]:
                cands.append((tpl, {"mode": mode}))
    elif tool == "open_app":
        for tpl in gen.OPEN_TMPL:
            for app in gen.APPS:
                cands.append((tpl.format(a=app), {"name": app}))
    elif tool == "focus_window":
        for tpl in gen.FOCUS_TMPL:
            for app in gen.APPS:
                cands.append((tpl.format(a=app.casefold()), {"query": app.casefold()}))
    elif tool == "search_files":
        for tpl in gen.SEARCH_TMPL:
            for q in gen.SEARCH_QUERIES:
                cands.append((tpl.format(q=q), {"query": q}))
    elif tool == "start_timer":
        for tpl in _TIMER_TMPL:
            for m in _TIMER:
                cands.append((tpl.format(m=m), {"minutes": m}))
    elif tool == "list_reminders":
        for tpl in _REMINDER_TMPL:
            cands.append((tpl, {}))
    return cands


def _style2(text: str, rng: random.Random) -> str:
    """Like ``phase2c_data._styled`` but can stack a prefix and a suffix for variety."""
    if rng.random() < 0.35:
        return rng.choice(p._PREFIX) + text + rng.choice(p._SUFFIX)
    return p._styled(text, rng)


ANCHORS = [
    ("set_volume", 600), ("set_brightness", 500), ("set_dnd", 500),
    ("set_appearance", 450), ("open_app", 600), ("focus_window", 400),
    ("search_files", 300), ("start_timer", 500), ("list_reminders", 250),
]


def build_preferences(eval_items: list[dict], grammar: gbnf.Grammar, rng: random.Random,
                      n_edge: int = 3000, n_app_chat: int = 2000, n_multi: int = 1500,
                      anchor_scale: float = 1.0) -> tuple[list[dict], dict]:
    rows: list[dict] = []
    families = {
        "edge": build_edge_pairs(rng, grammar, n_edge),
        "app_chat": build_app_chat_pairs(rng, grammar, n_app_chat),
        "multi": build_multi_pairs(rng, grammar, n_multi),
    }
    for tool, n in ANCHORS:
        families[f"anchor_{tool}"] = build_anchor_pairs(
            rng, grammar, tool, int(n * anchor_scale), chat_reject_ratio=0.5)
    for fam in families.values():
        rows.extend(fam)

    # de-duplicate exact inputs (keep the first pair) before the eval guard
    seen, uniq = set(), []
    for r in rows:
        key = " ".join(r["input"].casefold().split())
        if key in seen:
            continue
        seen.add(key)
        uniq.append(r)
    rng.shuffle(uniq)
    kept, removed = strict_eval_guard(uniq, eval_items)
    stats = {
        "generated": len(rows),
        "unique_inputs": len(uniq),
        "kept": len(kept),
        "removed_duplicate": len(rows) - len(uniq),
        "removed_eval_like": len(removed),
        "removed_examples": [(r[0]["input"], r[1], r[2]) for r in removed[:15]],
        "families": {k: len(v) for k, v in families.items()},
        "chosen_kind": dict(collections.Counter(
            "chat" if r["chosen"] == CHAT else p._bucket(r["chosen"]) for r in kept)),
        "rejected_kind": dict(collections.Counter(
            "chat" if r["rejected"] == CHAT else p._bucket(r["rejected"]) for r in kept)),
    }
    return kept, stats


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--eval", default=os.path.join(HERE, "eval_set.jsonl"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--stats-out", default="")
    ap.add_argument("--edge", type=int, default=3000)
    ap.add_argument("--app-chat", type=int, default=2000)
    ap.add_argument("--multi", type=int, default=1500)
    ap.add_argument("--anchor-scale", type=float, default=1.0)
    ap.add_argument("--seed", type=int, default=443)
    args = ap.parse_args(argv[1:])
    for name in ("edge", "app_chat", "multi"):
        if getattr(args, name) < 0:
            ap.error(f"--{name.replace('_', '-')} must be >= 0")
    if not math.isfinite(args.anchor_scale) or args.anchor_scale < 0:
        ap.error("--anchor-scale must be a finite non-negative number")

    grammar = gbnf.load(GRAMMAR_PATH)
    rng = random.Random(args.seed)
    eval_items = p.load_eval(args.eval)
    rows, stats = build_preferences(eval_items, grammar, rng, args.edge, args.app_chat,
                                    args.multi, args.anchor_scale)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    stats["out"] = args.out
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    if args.stats_out:
        with open(args.stats_out, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
