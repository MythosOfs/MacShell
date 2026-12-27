#!/usr/bin/env python3
"""Phase 2 training pipeline for the shell-ai tiny tool model (run on Google Colab).

NOT run on the desktop. This is the design-complete, runnable-on-Colab script for the
Top-1 base model (``google/functiongemma-270m-it`` by default, or any BPE/Unigram model that
``prune_vocab.py`` handled):

  load base -> load pruned tokenizer -> remap/resize embeddings -> full fine-tune
  (loss on the answer tokens only) for N seeds -> weight soup -> [optional ORPO] ->
  save -> llama.cpp GGUF convert -> Q8_0 + Q4_K_M.

Expected data format (one JSON object per line):
    {"input": "stell die lautstärke auf 30", "output": "set_volume percent=30"}

The system prompt must match what shell-ai.py sends at inference time. Loss is masked to
the assistant target so the model learns to emit the compact wire format, never to
reproduce the request.

Compute-unit estimate
---------------------
``estimate_cu`` prints a transparent CU budget. Colab CU-per-hour figures are estimates
(Google does not publish a fixed table and they change); adjust ``CU_PER_HOUR`` to your
current plan. The dominant cost is 5 training seeds + data generation + conversion.

Usage (Colab):
    !python train_colab.py --data train.jsonl --pruned pruned/ --out out/ --seeds 5
    !python train_colab.py --estimate-cu            # print the budget only
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

SYSTEM_PROMPT = (
    "You are a desktop action router. Answer with exactly one to three action lines, or the "
    "single word chat for a free question. Actions use: set_volume percent=INT, "
    "set_brightness percent=INT, set_dnd on=true|false, set_appearance mode=dark|light, "
    "focus_window query=\"...\", open_app name=\"...\", search_files query=\"...\", "
    "start_timer minutes=NUM[, label=\"...\"], list_reminders. Strings are double-quoted."
)

# Rough Colab compute-unit rates (CU / hour). Tune to the current plan; used only for the
# printed estimate, not for training behaviour.
CU_PER_HOUR = {
    "T4": 1.76,
    "L4": 4.82,
    "A100-40GB": 11.77,
    "A100-80GB": 15.0,
    "H100-80GB": 21.0,
}


def estimate_compute_units(gpu: str, rows: int, seeds: int, epochs: int,
                           gen_hours: float = 3.0, dpo: bool = False) -> dict:
    """Transparent CU budget for Phase 2.

    Per Leon's requirement, *both* the teacher data generation and the fine-tune run on
    Colab (0 % local GPU): the teacher (an 80 GB-class Qwen4-35B-A3B FP8 / Gemma-4-31B via
    vLLM on an A100-80GB or H100-80GB) generates the dataset, then the tiny model is trained.
    Training time scales with rows * epochs; the ~270M full fine-tune on short (<=256 token)
    rows with loss on the answer tokens only. Colab CU-per-hour figures are estimates; the
    shared-GPU contention makes wall time variable.
    """
    rows_per_hour = {"T4": 45_000, "L4": 110_000, "A100-40GB": 200_000,
                     "A100-80GB": 240_000, "H100-80GB": 300_000}
    rph = rows_per_hour.get(gpu, 100_000)
    train_hours_per_seed = (rows / rph) * epochs
    train_hours = train_hours_per_seed * seeds
    dpo_hours = train_hours_per_seed * 0.5 if dpo else 0.0
    convert_hours = 0.25
    total_hours = gen_hours + train_hours + dpo_hours + convert_hours
    rate = CU_PER_HOUR.get(gpu, 4.82)
    return {
        "gpu": gpu,
        "cu_per_hour": rate,
        "colab_teacher_generation_hours": gen_hours,
        "note": "teacher (vLLM, 80GB) and fine-tune both run on Colab; local GPU unused",
        "train_hours_per_seed": round(train_hours_per_seed, 3),
        "train_hours_total": round(train_hours, 3),
        "dpo_hours": round(dpo_hours, 3),
        "convert_hours": convert_hours,
        "total_hours": round(total_hours, 3),
        "total_cu": round(total_hours * rate, 2),
    }


# ── data ─────────────────────────────────────────────────────────────────────

def load_rows(paths: list[str]) -> list[dict]:
    rows = []
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        o = json.loads(line)
                    except ValueError:
                        continue
                    if (isinstance(o, dict) and isinstance(o.get("input"), str)
                            and isinstance(o.get("output"), str)):
                        rows.append(o)
    return rows


def encode_row(tokenizer, row: dict, max_len: int) -> dict:
    enc = tokenizer.apply_chat_template(
        [{"role": "system", "content": SYSTEM_PROMPT},
         {"role": "user", "content": row["input"]}],
        tokenize=True, add_generation_prompt=True,
    )
    # transformers <5 returns a list[int]; transformers >=5 returns a BatchEncoding
    prompt_ids = list(enc["input_ids"] if hasattr(enc, "keys") else enc)
    target_ids = tokenizer(row["output"], add_special_tokens=False)["input_ids"]
    eos = tokenizer.eos_token_id
    if eos is not None:
        target_ids = target_ids + [eos]
    input_ids = (prompt_ids + target_ids)[:max_len]
    labels = ([-100] * len(prompt_ids) + target_ids)[:max_len]
    return {"input_ids": input_ids, "labels": labels}


def report_token_lengths(tokenizer, rows: list[dict], max_len: int) -> dict:
    """P50/P99/max encoded length and how many rows would be truncated at ``max_len``.

    ``encode_row`` truncates silently (the model must never see a half target), so the
    Phase 2c data check needs this explicit count before a long run.
    """
    lengths = sorted(len(encode_row(tokenizer, r, 10 ** 9)["input_ids"]) for r in rows)
    if not lengths:
        return {"n": 0}
    truncated = sum(1 for L in lengths if L > max_len)
    stats = {
        "n": len(lengths),
        "p50": lengths[len(lengths) // 2],
        "p99": lengths[min(len(lengths) - 1, int(len(lengths) * 0.99))],
        "max": lengths[-1],
        "max_len": max_len,
        "truncated": truncated,
    }
    print("token lengths: " + json.dumps(stats), flush=True)
    if truncated:
        print(f"WARNING: {truncated} rows are longer than max_len={max_len} and will be cut",
              flush=True)
    return stats


def build_collator(tokenizer):
    import torch

    pad_id = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id

    def collate(batch):
        maxlen = max(len(b["input_ids"]) for b in batch)
        input_ids, labels, attn = [], [], []
        for b in batch:
            pad = maxlen - len(b["input_ids"])
            input_ids.append(b["input_ids"] + [pad_id] * pad)
            labels.append(b["labels"] + [-100] * pad)
            attn.append([1] * len(b["input_ids"]) + [0] * pad)
        return {
            "input_ids": torch.tensor(input_ids),
            "labels": torch.tensor(labels),
            "attention_mask": torch.tensor(attn),
        }
    return collate


# ── model + embedding remap ───────────────────────────────────────────────────

def load_pruned_model(base: str, pruned_dir: str | None = None, no_prune: bool = False):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    if no_prune:
        tokenizer = AutoTokenizer.from_pretrained(base)
        if tokenizer.pad_token_id is None:
            tokenizer.pad_token = tokenizer.eos_token
        return AutoModelForCausalLM.from_pretrained(base), tokenizer, None

    tokenizer = AutoTokenizer.from_pretrained(pruned_dir)
    with open(os.path.join(pruned_dir, "token_map.json"), encoding="utf-8") as f:
        old2new = {int(k): int(v) for k, v in json.load(f).items()}

    model = AutoModelForCausalLM.from_pretrained(base)
    emb = model.get_input_embeddings()
    lm = model.get_output_embeddings()
    tied = lm is not None and emb.weight.data_ptr() == lm.weight.data_ptr()

    # The pruned tokenizer can expose added/special ids slightly beyond len(token_map):
    # derive the true dense size from the tokenizer itself so config.vocab_size, the
    # embedding matrix and the GGUF converter all agree.
    new_vocab = max(tokenizer.get_vocab().values()) + 1
    base_in = emb.weight.data
    in_w = base_in[0].repeat(new_vocab, 1).clone()
    lm_w = None if (lm is None or tied) else lm.weight.data[0].repeat(new_vocab, 1).clone()
    for old_id, new_id in old2new.items():
        if 0 <= new_id < new_vocab and 0 <= old_id < base_in.shape[0]:
            in_w[new_id] = base_in[old_id]
            if lm_w is not None:
                lm_w[new_id] = lm.weight.data[old_id]
    model.resize_token_embeddings(new_vocab)
    with torch.no_grad():
        model.get_input_embeddings().weight.data.copy_(in_w)
        out = model.get_output_embeddings()
        if out is not None and lm_w is not None:
            out.weight.data.copy_(lm_w)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token
    return model, tokenizer, new_vocab


# ── training ──────────────────────────────────────────────────────────────────

def _manual_train(model, tokenizer, encoded, args, seed: int) -> None:
    """Dependency-light fallback: no HF Trainer (Colab's transformers occasionally has a
    broken lazy `Trainer` import). Plain AdamW loop over the same masked-collated batches."""
    import torch
    from torch.utils.data import DataLoader

    torch.manual_seed(seed)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device)
    model.train()
    collate = build_collator(tokenizer)
    dl = DataLoader(encoded, batch_size=args.batch, shuffle=True, collate_fn=collate)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
    epochs = max(1, int(round(args.epochs)))
    total = epochs * max(1, len(dl))
    warm = min(50, max(1, total // 10))
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda st: (st + 1) / warm if st < warm else 0.5 * (1 + __import__("math").cos(
            __import__("math").pi * (st - warm) / max(1, total - warm))))
    step, acc, nacc = 0, 0.0, 0
    for _ep in range(epochs):
        for batch in dl:
            batch = {k: v.to(device) for k, v in batch.items()}
            out = model(**batch)
            loss = out.loss
            loss.backward()
            opt.step()
            sched.step()
            opt.zero_grad(set_to_none=True)
            step += 1
            acc += float(loss); nacc += 1
            if step % 50 == 0:
                print(f"  seed{seed} step {step}/{total} loss {acc / nacc:.4f}", flush=True)
                acc, nacc = 0.0, 0
    model.to("cpu")


def train_one_seed(base: str, pruned_dir: str, rows: list[dict], seed: int, args) -> dict:
    import torch

    torch.manual_seed(seed)
    model, tokenizer, _ = load_pruned_model(base, pruned_dir, getattr(args, 'no_prune', False))
    try:
        model.gradient_checkpointing_enable()
    except Exception:
        pass
    encoded = [encode_row(tokenizer, r, args.max_len) for r in rows]

    try:
        from transformers import Trainer, TrainingArguments  # noqa: F401
        use_trainer = True
    except Exception as e:  # noqa: BLE001 - Colab transformers lazy-import can be broken
        print(f"  Trainer import failed ({e}); using manual training loop", flush=True)
        use_trainer = False

    if use_trainer:
        class DS(torch.utils.data.Dataset):
            def __len__(self):
                return len(encoded)

            def __getitem__(self, i):
                return encoded[i]

        targs_kwargs = dict(
            output_dir=os.path.join(args.out, f"seed{seed}"),
            num_train_epochs=args.epochs,
            per_device_train_batch_size=args.batch,
            gradient_accumulation_steps=args.grad_accum,
            learning_rate=args.lr,
            warmup_steps=50,
            lr_scheduler_type="cosine",
            bf16=True,
            logging_steps=50,
            save_strategy="no",
            report_to=[],
            seed=seed,
            remove_unused_columns=False,
        )
        import inspect
        accepted = set(inspect.signature(TrainingArguments.__init__).parameters)
        if "warmup_steps" not in accepted and "warmup_ratio" in accepted:
            targs_kwargs.pop("warmup_steps", None)
            targs_kwargs["warmup_ratio"] = 0.05
        targs = TrainingArguments(**{k: v for k, v in targs_kwargs.items() if k in accepted})
        trainer = Trainer(model=model, args=targs, train_dataset=DS(),
                          data_collator=build_collator(tokenizer))
        trainer.train()
    else:
        _manual_train(model, tokenizer, encoded, args, seed)

    sd = {k: v.detach().to("cpu", dtype=torch.float32) for k, v in model.state_dict().items()}
    try:
        del model
        import gc
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass
    return sd


def soup(state_dicts: list[dict]) -> dict:
    import torch
    avg = {k: torch.zeros_like(v) for k, v in state_dicts[0].items()}
    for sd in state_dicts:
        for k in avg:
            avg[k] += sd[k]
    n = len(state_dicts)
    for k in avg:
        avg[k] /= n
    return avg


def save_soup(base: str, pruned_dir: str, soup_sd: dict, out_dir: str, no_prune: bool = False) -> None:
    from transformers import AutoModelForCausalLM, AutoTokenizer
    model, tok, _ = load_pruned_model(base, pruned_dir, no_prune)
    model.load_state_dict(soup_sd)
    os.makedirs(out_dir, exist_ok=True)
    model.save_pretrained(out_dir)
    tok.save_pretrained(out_dir)
    if no_prune:
        try:
            from huggingface_hub import hf_hub_download
            import shutil
            shutil.copyfile(hf_hub_download(base, "tokenizer.model"),
                            os.path.join(out_dir, "tokenizer.model"))
        except Exception:
            pass
    # keep the pruned SentencePiece model so llama.cpp's Gemma converter uses the
    # SentencePiece vocab path (correct U+2581 -> space handling) instead of BPE.
    sp = os.path.join(pruned_dir, "tokenizer.model") if pruned_dir else None
    if sp and os.path.exists(sp):
        import shutil
        shutil.copyfile(sp, os.path.join(out_dir, "tokenizer.model"))


def optional_orpo(base: str, pruned_dir: str, prefs_path: str, seed_sd: dict, args) -> dict:
    """Optional ORPO/DPO round on error cases after the soup (Makase stops at the soup)."""
    from datasets import Dataset
    from transformers import AutoTokenizer
    try:
        from trl import ORPOTrainer, ORPOConfig
    except ImportError as e:  # pragma: no cover
        raise SystemExit("install trl for --orpo: pip install trl") from e

    tok = AutoTokenizer.from_pretrained(pruned_dir)
    model, _tok, _ = load_pruned_model(base, pruned_dir)
    model.load_state_dict(seed_sd)
    rows = load_rows([prefs_path])
    data = Dataset.from_list([{
        "prompt": [{"role": "system", "content": SYSTEM_PROMPT},
                   {"role": "user", "content": r["input"]}],
        "chosen": [{"role": "assistant", "content": r["chosen"]}],
        "rejected": [{"role": "assistant", "content": r["rejected"]}],
    } for r in rows])
    cfg = ORPOConfig(output_dir=os.path.join(args.out, "orpo"), beta=0.1,
                     num_train_epochs=args.epochs, per_device_train_batch_size=args.batch,
                     learning_rate=args.lr * 0.5, bf16=True, report_to=[], remove_unused_columns=False)
    ORPOTrainer(model=model, args=cfg, train_dataset=data, tokenizer=tok).train()
    import torch
    return {k: v.detach().to("cpu", dtype=torch.float32) for k, v in model.state_dict().items()}


def _discover_pre_tokenizer(base: str, llama_cpp: str, out_dir: str) -> str:
    """A pruned BPE vocabulary changes the token ids llama.cpp hashes to identify the
    pre-tokenizer, so conversion fails with 'BPE pre-tokenizer was not recognized'. The
    pre-tokenizer itself is unchanged, so we convert the *original* base once, read
    `tokenizer.ggml.pre` from its GGUF, and force that same id for the pruned model."""
    cache = os.path.join(out_dir, "pre_tokenizer.txt")
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            return f.read().strip()
    from huggingface_hub import snapshot_download
    convert = os.path.join(llama_cpp, "convert_hf_to_gguf.py")
    orig = snapshot_download(base)
    orig_gguf = os.path.join(out_dir, "_orig-f16.gguf")
    subprocess.run([sys.executable, convert, orig, "--outfile", orig_gguf, "--outtype", "f16"], check=True)
    from gguf import GGUFReader
    rd = GGUFReader(orig_gguf)
    v = rd.fields["tokenizer.ggml.pre"].contents()
    pre = v[0] if isinstance(v, (list, tuple)) else v
    if isinstance(pre, bytes):
        pre = pre.decode()
    pre = str(pre)
    with open(cache, "w", encoding="utf-8") as f:
        f.write(pre)
    try:
        os.remove(orig_gguf)
    except OSError:
        pass
    return pre


def _patch_pre_tokenizer(llama_cpp: str, pre: str) -> None:
    path = os.path.join(llama_cpp, "conversion", "base.py")
    with open(path, encoding="utf-8") as f:
        src = f.read()
    if "FORCED_PRE" in src:
        return
    needle = '        if res is None:\n            logger.warning("\\n")'
    if needle not in src:
        return
    src = src.replace(needle, f"        res = {pre!r}  # FORCED_PRE\n" + needle, 1)
    with open(path, "w", encoding="utf-8") as f:
        f.write(src)


def convert_to_gguf(merged_dir: str, llama_cpp: str, out_dir: str, quant_to: dict,
                    base: str | None = None) -> dict:
    results = {}
    if not llama_cpp or not os.path.isdir(llama_cpp):
        return {"error": "llama.cpp path not set; run convert manually"}
    if base and not os.path.exists(os.path.join(merged_dir, "tokenizer.model")):
        try:
            pre = _discover_pre_tokenizer(base, llama_cpp, out_dir)
            _patch_pre_tokenizer(llama_cpp, pre)
            results["pre_tokenizer"] = pre
        except Exception as e:  # noqa: BLE001 - best effort; fall back to stock conversion
            results["pre_tokenizer_error"] = repr(e)
    convert = os.path.join(llama_cpp, "convert_hf_to_gguf.py")
    f16 = os.path.join(out_dir, "shell-ai-tiny-f16.gguf")
    subprocess.run([sys.executable, convert, merged_dir, "--outfile", f16, "--outtype", "f16"], check=True)
    quant_bin = os.path.join(llama_cpp, "build", "bin", "llama-quantize")
    if not os.path.exists(quant_bin):
        quant_bin = os.path.join(llama_cpp, "llama-quantize")
    for name, outfile in quant_to.items():
        dst = os.path.join(out_dir, outfile)
        subprocess.run([quant_bin, f16, dst, name], check=True)
        results[name] = dst
    try:
        os.remove(f16)
    except OSError:
        pass
    return results


# ── main ──────────────────────────────────────────────────────────────────────

def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="google/functiongemma-270m-it")
    ap.add_argument("--pruned", help="dir from prune_vocab.py (tokenizer + token_map.json)")
    ap.add_argument("--no-prune", action="store_true", help="train at full vocab (no pruning); guaranteed GGUF tokenizer")
    ap.add_argument("--data", nargs="+", default=["train.jsonl"])
    ap.add_argument("--out", default="out")
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--epochs", type=float, default=1.0)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--grad-accum", type=int, default=1)
    ap.add_argument("--max-len", type=int, default=256)
    ap.add_argument("--llama-cpp", default="", help="path to a llama.cpp checkout for GGUF export")
    ap.add_argument("--tag", default="shell-ai-tiny", help="GGUF output file prefix")
    ap.add_argument("--orpo", default="", help="preferences JSONL for an optional ORPO round")
    ap.add_argument("--convert-only", action="store_true",
                    help="skip training; export GGUF from an existing <out>/merged directory")
    ap.add_argument("--estimate-cu", action="store_true", help="print the CU budget and exit")
    ap.add_argument("--gpu", default="L4", choices=list(CU_PER_HOUR))
    args = ap.parse_args(argv[1:])

    rows = load_rows(args.data) if os.path.exists(args.data[0]) else []
    if args.estimate_cu:
        print(json.dumps(estimate_compute_units(args.gpu, max(len(rows), 45_000),
                                                 args.seeds, int(args.epochs), dpo=bool(args.orpo)), indent=2))
        return 0

    if args.convert_only:
        merged_dir = os.path.join(args.out, "merged")
        if not os.path.isdir(merged_dir):
            raise SystemExit(f"--convert-only: no merged model at {merged_dir}")
        gguf = convert_to_gguf(merged_dir, args.llama_cpp, args.out,
                               {"Q8_0": f"{args.tag}-Q8_0.gguf", "Q4_K_M": f"{args.tag}-Q4_K_M.gguf"},
                               base=args.base)
        print(f"GGUF: {gguf}")
        return 0

    if not args.pruned and not args.no_prune:
        raise SystemExit("--pruned is required for training (or pass --no-prune)")
    if not rows:
        raise SystemExit("no training rows loaded; check --data paths")
    os.makedirs(args.out, exist_ok=True)

    print(json.dumps(estimate_compute_units(args.gpu, len(rows), args.seeds,
                                            int(args.epochs), dpo=bool(args.orpo)), indent=2))

    try:
        from transformers import AutoTokenizer
        tok_dir = args.base if (args.no_prune or not args.pruned) else args.pruned
        report_token_lengths(AutoTokenizer.from_pretrained(tok_dir), rows, args.max_len)
    except Exception as e:  # noqa: BLE001 - never block training on the diagnostic
        print(f"token-length check skipped: {e}", flush=True)

    state_dicts = []
    for i in range(args.seeds):
        seed = 1000 + i
        ckpt = os.path.join(args.out, f"seed{i + 1}.pt")
        if os.path.exists(ckpt):
            import torch
            print(f"=== seed {i + 1}/{args.seeds} (seed={seed}) resumed from {ckpt} ===")
            state_dicts.append(torch.load(ckpt, map_location="cpu", weights_only=True))
            continue
        print(f"=== seed {i + 1}/{args.seeds} (seed={seed}) ===")
        sd = train_one_seed(args.base, args.pruned, rows, seed, args)
        import torch
        torch.save(sd, ckpt)
        state_dicts.append(sd)

    merged = soup(state_dicts)
    if args.orpo:
        print("=== optional ORPO round ===")
        merged = optional_orpo(args.base, args.pruned, args.orpo, merged, args)

    merged_dir = os.path.join(args.out, "merged")
    save_soup(args.base, args.pruned, merged, merged_dir, no_prune=args.no_prune)
    print(f"saved merged model -> {merged_dir}")

    gguf = convert_to_gguf(merged_dir, args.llama_cpp, args.out,
                           {"Q8_0": f"{args.tag}-Q8_0.gguf", "Q4_K_M": f"{args.tag}-Q4_K_M.gguf"},
                           base=args.base)
    print(f"GGUF: {gguf}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
