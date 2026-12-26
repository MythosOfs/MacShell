#!/usr/bin/env python3
"""Phase 2d run script for a Colab L4 VM: soup -> DPO -> Q8_0/Q4_K_M GGUF.

Starts from the *existing* Phase 2c 5-seed checkpoints (the seed state dicts downloaded
after Phase 2c), never a fresh SFT. It
  1. rebuilds the Phase 2c weight soup from ``/content/seeds/seed{1..5}.pt`` on CPU,
  2. runs one conservative DPO round on ``prefs_phase2d.jsonl`` (low LR, beta 0.1),
  3. converts the DPO model to Q8_0 + Q4_K_M GGUF.

Designed to be started detached (``setsid nohup python3 colab_phase2d_run.py ... &``) so a
dropped ``colab exec`` connection cannot kill the job. Progress goes to
``/content/phase2d.status.json`` and the log to ``/content/phase2d.log``.

Environment knobs: P2D_BASE, P2D_SEEDS, P2D_DATA, P2D_WORK, P2D_TAG, P2D_EPOCHS (2),
P2D_LR (5e-6), P2D_BETA (0.1), P2D_BATCH (8), P2D_GRAD_ACCUM (2), P2D_MAX_LEN (256).
"""

from __future__ import annotations

import glob
import inspect
import json
import os
import subprocess
import sys
import time

WORK = os.environ.get("P2D_WORK", "/content")
TOOLS = f"{WORK}/shell-ai-tiny"
SEEDS = os.environ.get("P2D_SEEDS", f"{WORK}/seeds")
DATA = os.environ.get("P2D_DATA", f"{WORK}/data/prefs_phase2d.jsonl")
OUT = f"{WORK}/out"
MERGED = f"{OUT}/merged"
ORPO_DIR = f"{OUT}/orpo"
LLAMA = f"{WORK}/llama.cpp"
GGUF_DIR = f"{WORK}/gguf"
STATUS = f"{WORK}/phase2d.status.json"
TAG = os.environ.get("P2D_TAG", "phase2d_orpo")
BASE = os.environ.get("P2D_BASE", "google/functiongemma-270m-it")


def write_status(**kw) -> None:
    kw["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    tmp = STATUS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(kw, f, indent=2)
    os.replace(tmp, STATUS)


def sh(cmd: list[str]) -> None:
    print("+ " + " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def build_soup() -> None:
    """Rebuild the Phase 2c soup from the per-seed state dicts (0 GPU needed)."""
    if os.path.exists(os.path.join(MERGED, "config.json")):
        write_status(stage="soup-skipped-existing")
        return
    import torch
    sys.path.insert(0, TOOLS)
    import train_colab as tc

    seed_files = sorted(glob.glob(os.path.join(SEEDS, "seed*.pt")))
    if not seed_files:
        raise SystemExit(f"no seed checkpoints under {SEEDS}")
    write_status(stage="soup", seeds=[os.path.basename(p) for p in seed_files])
    avg = None
    for i, path in enumerate(seed_files):
        print(f"soup: loading {path} ({i + 1}/{len(seed_files)})", flush=True)
        sd = torch.load(path, map_location="cpu", weights_only=True)
        if avg is None:
            avg = {k: v.to(dtype=torch.float32).clone() for k, v in sd.items()}
        else:
            for k in avg:
                avg[k] += sd[k]
        del sd
    n = len(seed_files)
    for k in avg:
        avg[k] /= n
    print(f"soup: averaging {n} seeds -> {MERGED}", flush=True)
    tc.save_soup(BASE, None, avg, MERGED, no_prune=True)
    del avg
    import gc
    gc.collect()


def preference_accuracy(model, tok, rows: list[dict], system_prompt: str,
                        max_len: int = 256) -> float:
    """Fraction of holdout pairs where the model prefers ``chosen`` over ``rejected``.

    Model-only teacher-forced log-prob comparison (no eval set involved); used to decide
    whether a sweep actually learned the preference, not to tune on ``eval_set.jsonl``.
    """
    import torch
    import torch.nn.functional as F

    def logprob(user: str, completion: str) -> float:
        prompt_ids = list(tok.apply_chat_template(
            [{"role": "system", "content": system_prompt}, {"role": "user", "content": user}],
            tokenize=True, add_generation_prompt=True))
        comp_ids = tok(completion, add_special_tokens=False)["input_ids"]
        if tok.eos_token_id is not None:
            comp_ids = comp_ids + [tok.eos_token_id]
        ids = (prompt_ids + comp_ids)[:max_len]
        labels = ([-100] * len(prompt_ids) + comp_ids)[:max_len]
        if len(labels) <= len(prompt_ids):
            return 0.0
        with torch.no_grad():
            logits = model(input_ids=torch.tensor([ids], device=model.device)).logits
        shift_logits = logits[0, :-1].float()
        shift_labels = torch.tensor(labels[1:], device=model.device)
        mask = shift_labels != -100
        lp = F.log_softmax(shift_logits[mask], dim=-1)
        return float(lp.gather(1, shift_labels[mask].unsqueeze(1)).sum())

    model.eval()
    good = 0
    for r in rows:
        if logprob(r["input"], r["chosen"]) > logprob(r["input"], r["rejected"]):
            good += 1
    return good / max(1, len(rows))


def _build_dataset(rows: list[dict], system_prompt: str):
    from datasets import Dataset
    data = [{
        "prompt": [{"role": "system", "content": system_prompt},
                   {"role": "user", "content": r["input"]}],
        "chosen": [{"role": "assistant", "content": r["chosen"]}],
        "rejected": [{"role": "assistant", "content": r["rejected"]}],
    } for r in rows]
    return Dataset.from_list(data)


def _make_trainer(model, tok, train_ds, val_ds, cfg_kwargs):
    """DPOTrainer across TRL versions (tokenizer -> processing_class rename).

    TRL >= 1.20 dropped ORPOTrainer, so Phase 2d uses DPO with a frozen reference copy of
    the Phase 2c soup (ref_model=None makes TRL create it). ``beta`` is the DPO KL weight.
    """
    last_err = None
    try:
        from trl import DPOTrainer, DPOConfig
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"trl DPO unavailable: {e!r}") from e
    accepted = set(inspect.signature(DPOConfig.__init__).parameters)
    cfg = DPOConfig(**{k: v for k, v in cfg_kwargs.items() if k in accepted})
    for kwargs in ({"processing_class": tok}, {"tokenizer": tok}, {}):
        try:
            return DPOTrainer(model=model, ref_model=None, args=cfg, train_dataset=train_ds,
                              eval_dataset=val_ds, **kwargs)
        except TypeError as e:  # unknown kwarg -> try the next naming
            last_err = e
    raise last_err if last_err else RuntimeError("DPOTrainer init failed")


def run_dpo() -> str:
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    sys.path.insert(0, TOOLS)
    import train_colab as tc

    if os.path.exists(os.path.join(ORPO_DIR, "config.json")):
        write_status(stage="dpo-skipped-existing", dpo=ORPO_DIR)
        return ORPO_DIR

    write_status(stage="dpo-load-model")
    tok = AutoTokenizer.from_pretrained(MERGED)
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(MERGED, torch_dtype=torch.bfloat16)
    try:
        model.gradient_checkpointing_enable()
    except Exception:
        pass

    rows = []
    with open(DATA, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                o = json.loads(line)
                if o.get("input") and o.get("chosen") and o.get("rejected"):
                    rows.append(o)
    if not rows:
        raise SystemExit(f"no preference rows in {DATA}")
    # internal holdout for a sanity val-loss log (never the eval set)
    import random
    rng = random.Random(443)
    rng.shuffle(rows)
    n_val = max(1, len(rows) // 20)
    train_rows, val_rows = rows[n_val:], rows[:n_val]
    train_ds = _build_dataset(train_rows, tc.SYSTEM_PROMPT)
    val_ds = _build_dataset(val_rows, tc.SYSTEM_PROMPT)
    print(f"dpo: train={len(train_rows)} val={len(val_rows)}", flush=True)

    cfg_kwargs = dict(
        output_dir=ORPO_DIR,
        beta=float(os.environ.get("P2D_BETA", "0.1")),
        num_train_epochs=float(os.environ.get("P2D_EPOCHS", "2")),
        per_device_train_batch_size=int(os.environ.get("P2D_BATCH", "8")),
        gradient_accumulation_steps=int(os.environ.get("P2D_GRAD_ACCUM", "2")),
        learning_rate=float(os.environ.get("P2D_LR", "5e-6")),
        warmup_ratio=0.05,
        lr_scheduler_type="cosine",
        bf16=True,
        max_length=int(os.environ.get("P2D_MAX_LEN", "256")),
        precompute_ref_log_probs=True,
        logging_steps=25,
        save_strategy="no",
        report_to=[],
        remove_unused_columns=False,
        seed=443,
    )
    write_status(stage="dpo-train")
    trainer = _make_trainer(model, tok, train_ds, val_ds, cfg_kwargs)
    trainer.train()

    try:
        acc = preference_accuracy(model, tok, val_rows, tc.SYSTEM_PROMPT,
                                  int(os.environ.get("P2D_MAX_LEN", "256")))
        print(f"holdout preference accuracy: {acc:.3f}", flush=True)
        write_status(stage="dpo-val", holdout_pref_acc=acc)
    except Exception as e:  # noqa: BLE001 - diagnostic only
        print(f"holdout preference accuracy skipped: {e!r}", flush=True)

    os.makedirs(ORPO_DIR, exist_ok=True)
    trainer.save_model(ORPO_DIR)
    tok.save_pretrained(ORPO_DIR)
    for extra in ("tokenizer.model", "tokenizer.json", "chat_template.jinja"):
        src = os.path.join(MERGED, extra)
        if os.path.exists(src):
            import shutil
            shutil.copyfile(src, os.path.join(ORPO_DIR, extra))
    try:
        del model, trainer
        import gc
        gc.collect()
        torch.cuda.empty_cache()
    except Exception:
        pass
    return ORPO_DIR


def main() -> int:
    os.makedirs(GGUF_DIR, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)
    write_status(stage="start", pid=os.getpid(), base=BASE)
    try:
        write_status(stage="deps")
        sh(["pip", "install", "-q", "gguf", "protobuf", "trl>=0.9", "datasets", "accelerate"])

        build_soup()
        orpo_dir = run_dpo()

        sys.path.insert(0, TOOLS)
        import train_colab as tc
        if not os.path.exists(f"{LLAMA}/build/bin/llama-quantize"):
            write_status(stage="build-llama.cpp")
            if not os.path.isdir(LLAMA):
                sh(["git", "clone", "--depth", "1", "https://github.com/ggml-org/llama.cpp", LLAMA])
            sh(["cmake", "-S", LLAMA, "-B", f"{LLAMA}/build", "-DGGML_NATIVE=OFF", "-DLLAMA_CURL=OFF",
                "-DCMAKE_BUILD_TYPE=Release"])
            sh(["cmake", "--build", f"{LLAMA}/build", "--target", "llama-quantize", "-j", "8"])

        write_status(stage="convert")
        gguf = tc.convert_to_gguf(
            orpo_dir, LLAMA, OUT,
            {"Q8_0": f"{TAG}-Q8_0.gguf", "Q4_K_M": f"{TAG}-Q4_K_M.gguf"}, base=BASE)
        produced = {}
        for name in (f"{TAG}-Q8_0.gguf", f"{TAG}-Q4_K_M.gguf"):
            src = os.path.join(OUT, name)
            if os.path.exists(src):
                dst = f"{GGUF_DIR}/{name}"
                sh(["cp", "-f", src, dst])
                produced[name] = {"path": dst, "bytes": os.path.getsize(dst)}
        write_status(stage="done", gguf=produced, convert=gguf)
        return 0
    except Exception as e:  # noqa: BLE001 - report the failure into the status file
        write_status(stage="failed", error=repr(e))
        raise


if __name__ == "__main__":
    sys.exit(main())
