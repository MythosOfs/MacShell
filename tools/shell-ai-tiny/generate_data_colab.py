#!/usr/bin/env python3
"""Teacher data generation on Google Colab (vLLM) -- 0 % local PC GPU.

Leon requires that *both* the teacher that writes the dataset and the fine-tune run on
Colab. This script loads a large teacher (an 80 GB-class model such as a Qwen4-35B-A3B FP8
or a Gemma-4-31B, passed via --teacher) with vLLM on an A100-80GB / H100-80GB, samples the
prompt set produced by ``generate_data.py --teacher-prompts``, and writes verified
``{"input", "output"}`` rows. The fine-tune then consumes that file (``train_colab.py``).

The teacher model id/path is supplied by the caller (it is whatever Leon runs); this script
does not assume a specific Hugging Face id.

Pipeline on Colab:
    !pip install vllm transformers
    !python generate_data.py --out seed.jsonl --teacher-prompts prompts.jsonl
    !python generate_data_colab.py --teacher <your-teacher-id-or-path> \
        --prompts prompts.jsonl --merge-seed seed.jsonl --out train.jsonl --samples 8
    !python train_colab.py --base google/functiongemma-270m-it --pruned pruned/ \
        --data train.jsonl --out out/ --seeds 5

Verification (the "line-up" step): every emitted row's target must be a grammar-valid wire
string; generated requests are cleaned (numbering/bullets/quotes stripped), length-bounded,
and de-duplicated per target so the teacher cannot inject commentary or malformed rows.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import gbnf  # noqa: E402
import wire  # noqa: E402

GRAMMAR_PATH = os.path.join(HERE, "shell_ai.gbnf")
MAX_LEN = 200


def load_prompts(path: str) -> list[dict]:
    prompts = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if (isinstance(obj, dict) and isinstance(obj.get("prompt"), str)
                        and isinstance(obj.get("target"), str)):
                    prompts.append(obj)
    return prompts


_NUMBERING = re.compile(r"^\s*(?:[-*•]|\(?\d{1,2}[.)])\s+")


def clean_line(raw: str) -> str:
    s = raw.strip().strip('"“”').strip()
    s = _NUMBERING.sub("", s).strip()
    s = re.sub(r"\s+", " ", s)
    return s


def acceptable(request: str) -> bool:
    if not (2 <= len(request) <= MAX_LEN):
        return False
    low = request.casefold()
    for bad in ("machine target", "desktop-command", "one request per line", "target is", "```"):
        if bad in low:
            return False
    # must contain at least one letter
    return any(ch.isalpha() for ch in request)


def generate(prompts: list[dict], teacher: str, samples: int, max_model_len: int,
             temperature: float, limit: int | None) -> dict[str, list[str]]:
    from vllm import LLM, SamplingParams  # lazy: Colab-only dependency

    if limit:
        prompts = prompts[:limit]
    llm = LLM(model=teacher, dtype="bfloat16", gpu_memory_utilization=0.90,
              max_model_len=max_model_len, trust_remote_code=True)
    sp = SamplingParams(n=samples, temperature=temperature, top_p=0.95, max_tokens=80)
    outputs = llm.generate([p["prompt"] for p in prompts], sp, use_tqdm=True)

    per_target: dict[str, list[str]] = {}
    seen: set[tuple[str, str]] = set()
    for prompt, out in zip(prompts, outputs):
        target = prompt["target"]
        for completion in out.outputs:
            for raw in completion.text.splitlines():
                req = clean_line(raw)
                if not acceptable(req):
                    continue
                key = (target, req.casefold())
                if key in seen:
                    continue
                seen.add(key)
                per_target.setdefault(target, []).append(req)
    return per_target


def verify_targets(prompts: list[dict], grammar: gbnf.Grammar) -> None:
    bad = sorted({p["target"] for p in prompts if not grammar.accepts(p["target"])})
    if bad:
        raise SystemExit(f"prompt set has {len(bad)} grammar-invalid targets, e.g. {bad[:3]}")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--teacher", required=True,
                    help="teacher model id or local path served by vLLM (e.g. a Qwen4-35B-A3B FP8 "
                         "or Gemma-4-31B on an 80 GB GPU)")
    ap.add_argument("--prompts", required=True, help="prompts JSONL from generate_data.py")
    ap.add_argument("--out", required=True, help="output training JSONL")
    ap.add_argument("--merge-seed", default="", help="optional template seed JSONL to merge in")
    ap.add_argument("--samples", type=int, default=8, help="samples per teacher prompt")
    ap.add_argument("--temperature", type=float, default=0.9)
    ap.add_argument("--max-model-len", type=int, default=2048)
    ap.add_argument("--limit", type=int, default=0, help="limit prompts (smoke test)")
    args = ap.parse_args(argv[1:])

    grammar = gbnf.load(GRAMMAR_PATH)
    prompts = load_prompts(args.prompts)
    if not prompts:
        raise SystemExit("no prompts loaded")
    verify_targets(prompts, grammar)

    per_target = generate(prompts, args.teacher, args.samples, args.max_model_len,
                          args.temperature, args.limit or None)

    rows: list[dict] = []
    seen: set[tuple[str, str]] = set()
    if args.merge_seed:
        with open(args.merge_seed, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                if (isinstance(o, dict) and isinstance(o.get("input"), str)
                        and isinstance(o.get("output"), str) and grammar.accepts(o["output"])):
                    key = (o["output"], o["input"].casefold())
                    if key not in seen:
                        seen.add(key)
                        rows.append({"input": o["input"], "output": o["output"]})
    for target, reqs in per_target.items():
        for req in reqs:
            key = (target, req.casefold())
            if key not in seen:
                seen.add(key)
                rows.append({"input": req, "output": target})

    if not rows:
        raise SystemExit("teacher produced no acceptable rows")

    with open(args.out, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    stats = {
        "teacher": args.teacher,
        "prompts": len(prompts),
        "samples_per_prompt": args.samples,
        "targets_with_rows": len(per_target),
        "rows": len(rows),
        "by_target": {k: len(v) for k, v in sorted(per_target.items())},
    }
    with open(os.path.splitext(args.out)[0] + ".stats.json", "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(f"wrote {len(rows)} verified training rows -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
