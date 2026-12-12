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
                    o = json.loads(line)
                    if "input" in o and "output" in o:
                        rows.append(o)
    return rows


def encode_row(tokenizer, row: dict, max_len: int) -> dict:
    prompt_ids = tokenizer.apply_chat_template(
        [{"role": "system", "content": SYSTEM_PROMPT},
         {"role": "user", "content": row["input"]}],
        tokenize=True, add_generation_prompt=True,
    )
    target_ids = tokenizer(row["output"], add_special_tokens=False)["input_ids"]
    eos = tokenizer.eos_token_id
    if eos is not None:
        target_ids = target_ids + [eos]
    input_ids = (prompt_ids + target_ids)[:max_len]
    labels = ([-100] * len(prompt_ids) + target_ids)[:max_len]
    return {"input_ids": input_ids, "labels": labels}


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

def load_pruned_model(base: str, pruned_dir: str):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(pruned_dir)
    with open(os.path.join(pruned_dir, "token_map.json"), encoding="utf-8") as f:
        old2new = {int(k): int(v) for k, v in json.load(f).items()}

    model = AutoModelForCausalLM.from_pretrained(base)
    old_ids = sorted(old2new, key=lambda k: old2new[k])   # new order
    idx = torch.tensor(old_ids, dtype=torch.long)

    emb = model.get_input_embeddings()
    lm = model.get_output_embeddings()
    new_vocab = len(old2new)
    tied = lm is not None and emb.weight.data_ptr() == lm.weight.data_ptr()

    in_w = emb.weight.data[idx].clone()
    lm_w = None if (lm is None or tied) else lm.weight.data[idx].clone()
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

def train_one_seed(base: str, pruned_dir: str, rows: list[dict], seed: int, args) -> dict:
    import torch
    from transformers import Trainer, TrainingArguments

    torch.manual_seed(seed)
    model, tokenizer, _ = load_pruned_model(base, pruned_dir)
    model.gradient_checkpointing_enable()
    encoded = [encode_row(tokenizer, r, args.max_len) for r in rows]

    class DS(torch.utils.data.Dataset):
        def __len__(self):
            return len(encoded)

        def __getitem__(self, i):
            return encoded[i]

    targs = TrainingArguments(
        output_dir=os.path.join(args.out, f"seed{seed}"),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        warmup_ratio=0.05,
        lr_scheduler_type="cosine",
        bf16=True,
        logging_steps=50,
        save_strategy="no",
        report_to=[],
        seed=seed,
        remove_unused_columns=False,
    )
    trainer = Trainer(model=model, args=targs, train_dataset=DS(), data_collator=build_collator(tokenizer))
    trainer.train()
    sd = {k: v.detach().to("cpu", dtype=torch.float32) for k, v in model.state_dict().items()}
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


def save_soup(base: str, pruned_dir: str, soup_sd: dict, out_dir: str) -> None:
    from transformers import AutoModelForCausalLM, AutoTokenizer
    model, tok, _ = load_pruned_model(base, pruned_dir)
    model.load_state_dict(soup_sd)
    os.makedirs(out_dir, exist_ok=True)
    model.save_pretrained(out_dir)
    tok.save_pretrained(out_dir)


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


def convert_to_gguf(merged_dir: str, llama_cpp: str, out_dir: str, quant_to: dict) -> dict:
    import subprocess
    results = {}
    if not llama_cpp or not os.path.isdir(llama_cpp):
        return {"error": "llama.cpp path not set; run convert manually"}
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
    return results


# ── main ──────────────────────────────────────────────────────────────────────

def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="google/functiongemma-270m-it")
    ap.add_argument("--pruned", help="dir from prune_vocab.py (tokenizer + token_map.json)")
    ap.add_argument("--data", nargs="+", default=["train.jsonl"])
    ap.add_argument("--out", default="out")
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--epochs", type=float, default=1.0)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--grad-accum", type=int, default=1)
    ap.add_argument("--max-len", type=int, default=256)
    ap.add_argument("--llama-cpp", default="", help="path to a llama.cpp checkout for GGUF export")
    ap.add_argument("--orpo", default="", help="preferences JSONL for an optional ORPO round")
    ap.add_argument("--estimate-cu", action="store_true", help="print the CU budget and exit")
    ap.add_argument("--gpu", default="L4", choices=list(CU_PER_HOUR))
    args = ap.parse_args(argv[1:])

    rows = load_rows(args.data) if os.path.exists(args.data[0]) else []
    if args.estimate_cu:
        print(json.dumps(estimate_compute_units(args.gpu, max(len(rows), 45_000),
                                                 args.seeds, int(args.epochs), dpo=bool(args.orpo)), indent=2))
        return 0

    if not args.pruned:
        raise SystemExit("--pruned is required for training (run prune_vocab.py first)")
    if not rows:
        raise SystemExit("no training rows loaded; check --data paths")
    os.makedirs(args.out, exist_ok=True)

    print(json.dumps(estimate_compute_units(args.gpu, len(rows), args.seeds,
                                            int(args.epochs), dpo=bool(args.orpo)), indent=2))

    state_dicts = []
    for i in range(args.seeds):
        seed = 1000 + i
        print(f"=== seed {i + 1}/{args.seeds} (seed={seed}) ===")
        state_dicts.append(train_one_seed(args.base, args.pruned, rows, seed, args))

    merged = soup(state_dicts)
    if args.orpo:
        print("=== optional ORPO round ===")
        merged = optional_orpo(args.base, args.pruned, args.orpo, merged, args)

    merged_dir = os.path.join(args.out, "merged")
    save_soup(args.base, args.pruned, merged, merged_dir)
    print(f"saved merged model -> {merged_dir}")

    gguf = convert_to_gguf(merged_dir, args.llama_cpp, args.out,
                           {"Q8_0": "shell-ai-tiny-Q8_0.gguf", "Q4_K_M": "shell-ai-tiny-Q4_K_M.gguf"})
    print(f"GGUF: {gguf}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
