#!/usr/bin/env python3
"""Vocabulary pruning for the shell-ai tiny tool model.

The tiny model only ever sees desktop commands (German, English, Denglisch slang, app
names) plus our fixed wire format, so almost none of a 49k/152k/262k vocabulary is used.
Pruning the vocabulary to ~8k-16k tokens shrinks the embedding and lm_head matrices by an
order of magnitude -- for Gemma-3-270M that alone removes ~160M parameters -- without
touching the transformer body. Makase proved this on SmolLM2 (49k -> 6k, 105 MB -> 64 MB).

What it does
------------
1. Count how often each token id occurs in a corpus (our generated DE/EN training text).
2. Keep all special tokens plus the most frequent `--vocab-size` ids.
3. Rebuild ``tokenizer.json`` for the kept subset, remapping ids so 0..N-1 are dense.
   Supports BPE tokenizers (SmolLM2, Qwen2/Qwen3, Llama) and Unigram tokenizers (Gemma).
4. Write ``token_map.json`` (old_id -> new_id) so training can remap the embedding /
   lm_head rows. It does not load a model, so it runs on CPU in seconds.

Usage
-----
    python3 prune_vocab.py --base google/functiongemma-270m-it \
        --corpus data/train.txt --vocab-size 12288 --out pruned/

Requires ``transformers`` (and ``tokenizers``) -- install on Colab, not on the desktop.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter


def load_corpus(paths: list[str]) -> str:
    chunks = []
    for path in paths:
        if path.endswith(".jsonl"):
            with open(path, encoding="utf-8") as f:
                for lineno, line in enumerate(f, 1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError as e:
                        raise ValueError(f"{path}:{lineno}: invalid JSON: {e}") from e
                    if not isinstance(obj, dict):
                        raise ValueError(f"{path}:{lineno}: expected a JSON object")
                    for key in ("text", "input", "output", "target"):
                        if isinstance(obj.get(key), str):
                            chunks.append(obj[key])
        else:
            with open(path, encoding="utf-8") as f:
                chunks.append(f.read())
    return "\n".join(chunks)


def count_token_frequencies(tokenizer, text: str, chunk_chars: int = 2_000_000) -> Counter:
    counts: Counter = Counter()
    for start in range(0, len(text), chunk_chars):
        ids = tokenizer.encode(text[start:start + chunk_chars], add_special_tokens=False)
        counts.update(ids)
    return counts


def select_ids(tokenizer, counts: Counter, target: int) -> list[int]:
    special = [i for i in tokenizer.all_special_ids if isinstance(i, int) and i >= 0]
    keep: list[int] = []
    seen: set[int] = set()
    for i in special:
        if i not in seen:
            keep.append(i)
            seen.add(i)
    limit = max(len(keep), target)
    for tid, _ in counts.most_common():
        if len(keep) >= limit:
            break
        if tid not in seen:
            keep.append(tid)
            seen.add(tid)
    # dense, ascending id order keeps the mapping intuitive and stable
    return sorted(keep)


def _prune_unigram(model_dict: dict, keep: list[int]) -> tuple[list, dict[int, int]]:
    vocab = model_dict["vocab"]              # list[[token, score], ...]
    old2new: dict[int, int] = {}
    new_vocab = []
    for new_id, old_id in enumerate(keep):
        if old_id >= len(vocab):
            continue
        old2new[old_id] = new_id
        new_vocab.append(vocab[old_id])
    model_dict["vocab"] = new_vocab
    model_dict["unk_id"] = old2new.get(model_dict.get("unk_id", 0), 0)
    return new_vocab, old2new


def _prune_bpe(model_dict: dict, keep: list[int]) -> tuple[dict, dict[int, int]]:
    vocab = model_dict["vocab"]              # {token: old_id}
    keep_set = set(keep)
    kept_tokens = [(tok, oid) for tok, oid in vocab.items() if oid in keep_set]
    kept_tokens.sort(key=lambda t: t[1])     # ascending old id
    old2new = {oid: new for new, (_tok, oid) in enumerate(kept_tokens)}
    new_vocab = {tok: old2new[oid] for tok, oid in kept_tokens}
    model_dict["vocab"] = new_vocab
    merges = model_dict.get("merges") or []
    new_merges = []
    keep_tokens = set(new_vocab)
    for m in merges:
        parts = m.split(" ") if isinstance(m, str) else list(m)
        if len(parts) != 2:
            continue
        a, b = parts
        if a in keep_tokens and b in keep_tokens and (a + b) in keep_tokens:
            new_merges.append(m)
    model_dict["merges"] = new_merges
    for key in ("unk_id",):
        if key in model_dict and isinstance(model_dict[key], int):
            model_dict[key] = old2new.get(model_dict[key], 0)
    return new_vocab, old2new


def prune_tokenizer(base: str, keep: list[int], out_dir: str) -> dict[int, int]:
    from transformers import AutoTokenizer  # lazy: only needed when actually pruning

    tok = AutoTokenizer.from_pretrained(base)
    tok.save_pretrained(out_dir)             # materialise tokenizer.json

    tjson_path = os.path.join(out_dir, "tokenizer.json")
    with open(tjson_path, encoding="utf-8") as f:
        tj = json.load(f)

    model = tj["model"]
    mtype = model.get("type")
    if mtype == "Unigram":
        _vocab, old2new = _prune_unigram(model, keep)
    elif mtype == "BPE":
        _vocab, old2new = _prune_bpe(model, keep)
    else:
        raise SystemExit(f"unsupported tokenizer model type {mtype!r} (BPE/Unigram only)")

    # Rewrite added_tokens (special tokens) with their new dense ids.
    new_added = []
    for at in tj.get("added_tokens", []):
        oid = at.get("id")
        if oid in old2new:
            at = dict(at)
            at["id"] = old2new[oid]
            new_added.append(at)
    tj["added_tokens"] = new_added

    with open(tjson_path, "w", encoding="utf-8") as f:
        json.dump(tj, f, ensure_ascii=False)

    # reload to confirm the pruned tokenizer is coherent
    AutoTokenizer.from_pretrained(out_dir)

    # Gemma's llama.cpp converter only uses the correct SentencePiece vocab path when a
    # pruned tokenizer.model is present (otherwise it falls back to BPE and mangles the
    # U+2581 space marker into UNK bytes). Rebuild a matching SentencePiece model.
    _prune_sentencepiece_model(base, old2new, out_dir)

    with open(os.path.join(out_dir, "token_map.json"), "w", encoding="utf-8") as f:
        json.dump({str(k): v for k, v in sorted(old2new.items())}, f)
    return old2new


def _prune_sentencepiece_model(base: str, old2new: dict[int, int], out_dir: str) -> None:
    """Write out_dir/tokenizer.model filtered+reindexed to the kept ids (NEW id order).

    Ids must line up with the fast tokenizer (tokenizer.json) and token_map: piece at new
    id n is the original piece whose old id mapped to n.
    """
    try:
        from huggingface_hub import hf_hub_download
        from sentencepiece import sentencepiece_model_pb2 as sp_pb2
    except ImportError:
        return
    try:
        src = hf_hub_download(base, "tokenizer.model")
    except Exception:
        return
    proto = sp_pb2.ModelProto()
    with open(src, "rb") as f:
        proto.ParseFromString(f.read())
    pieces = list(proto.pieces)
    ordered_old = [old for old, _new in sorted(old2new.items(), key=lambda kv: kv[1])]
    new_pieces = [pieces[old] for old in ordered_old if 0 <= old < len(pieces)]
    if not new_pieces:
        return
    del proto.pieces[:]
    for p in new_pieces:
        proto.pieces.add().CopyFrom(p)
    try:
        proto.trainer_spec.vocab_size = len(new_pieces)
        if proto.trainer_spec.unk_id >= len(new_pieces):
            proto.trainer_spec.unk_id = 0
    except Exception:
        pass
    with open(os.path.join(out_dir, "tokenizer.model"), "wb") as f:
        f.write(proto.SerializeToString())


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True, help="HF model id or path (tokenizer source)")
    ap.add_argument("--corpus", nargs="+", required=True, help=".txt / .jsonl corpus files")
    ap.add_argument("--vocab-size", type=int, default=12288, help="target vocabulary size")
    ap.add_argument("--out", required=True, help="output directory for the pruned tokenizer")
    args = ap.parse_args(argv[1:])

    if args.vocab_size < 1:
        ap.error("--vocab-size must be a positive integer")
    try:
        text = load_corpus(args.corpus)
    except (OSError, ValueError) as e:
        ap.error(str(e))
    if not text.strip():
        raise SystemExit("empty corpus")

    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(args.base)
    counts = count_token_frequencies(tok, text)
    keep = select_ids(tok, counts, args.vocab_size)
    coverage = sum(counts[i] for i in keep) / max(1, sum(counts.values()))

    os.makedirs(args.out, exist_ok=True)
    old2new = prune_tokenizer(args.base, keep, args.out)

    with open(os.path.join(args.out, "prune_report.json"), "w", encoding="utf-8") as f:
        json.dump({
            "base": args.base,
            "original_vocab": len(tok),
            "target_vocab": args.vocab_size,
            "kept_tokens": len(old2new),
            "token_coverage": round(coverage, 6),
            "corpus_tokens": sum(counts.values()),
        }, f, indent=2)

    print(f"pruned {len(tok)} -> {len(old2new)} tokens "
          f"({coverage:.2%} corpus coverage) -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
