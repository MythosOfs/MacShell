#!/usr/bin/env python3
"""Phase 2c run script for a Colab L4 VM (full-vocab 5-seed soup + GGUF export).

Designed to be started detached (``setsid nohup python3 colab_phase2c_run.py ... &``) so a
dropped ``colab exec`` connection cannot kill the job (the Phase 2b lesson). Progress is
written to ``/content/phase2c.status.json`` and the full log to ``/content/phase2c.log``.

Expected layout on the VM (uploaded by the operator):
    /content/shell-ai-tiny/train_colab.py
    /content/data/train_phase2c.jsonl

Environment knobs: P2C_SEEDS (default 5), P2C_EPOCHS (1), P2C_BATCH (16), P2C_GRAD_ACCUM (2),
P2C_LR (2e-4), P2C_MAX_LEN (256), P2C_TAG (shell-ai-tiny-phase2c).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

WORK = os.environ.get("P2C_WORK", "/content")
TOOLS = f"{WORK}/shell-ai-tiny"
DATA = os.environ.get("P2C_DATA", f"{WORK}/data/train_phase2c.jsonl")
OUT = f"{WORK}/out"
LLAMA = f"{WORK}/llama.cpp"
GGUF_DIR = f"{WORK}/gguf"
STATUS = f"{WORK}/phase2c.status.json"


def write_status(**kw) -> None:
    kw["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    tmp = STATUS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(kw, f, indent=2)
    os.replace(tmp, STATUS)


def sh(cmd: str) -> None:
    print("+ " + cmd, flush=True)
    subprocess.run(cmd, shell=True, check=True)


def main() -> int:
    os.makedirs(GGUF_DIR, exist_ok=True)
    write_status(stage="start", pid=os.getpid())
    try:
        write_status(stage="deps")
        # Colab already ships transformers/accelerate/sentencepiece/torch; only add what
        # the GGUF converter needs, and never upgrade the training stack mid-run.
        sh("pip install -q gguf protobuf")

        merged = f"{OUT}/merged"
        if not os.path.isdir(merged):
            write_status(stage="train")
            sh(
                f"python3 {TOOLS}/train_colab.py "
                f"--base {os.environ.get('P2C_BASE', 'unsloth/functiongemma-270m-it')} --no-prune "
                f"--data {DATA} --out {OUT} "
                f"--seeds {os.environ.get('P2C_SEEDS', '5')} "
                f"--epochs {os.environ.get('P2C_EPOCHS', '1')} "
                f"--lr {os.environ.get('P2C_LR', '2e-4')} "
                f"--batch {os.environ.get('P2C_BATCH', '16')} "
                f"--grad-accum {os.environ.get('P2C_GRAD_ACCUM', '2')} "
                f"--max-len {os.environ.get('P2C_MAX_LEN', '256')} "
                f"--llama-cpp {LLAMA} --tag {os.environ.get('P2C_TAG', 'shell-ai-tiny-phase2c')}"
            )
        else:
            write_status(stage="train-skipped-existing")

        if not os.path.exists(f"{LLAMA}/build/bin/llama-quantize"):
            write_status(stage="build-llama.cpp")
            if not os.path.isdir(LLAMA):
                sh(f"git clone --depth 1 https://github.com/ggml-org/llama.cpp {LLAMA}")
            sh(f"cmake -S {LLAMA} -B {LLAMA}/build -DGGML_NATIVE=OFF -DLLAMA_CURL=OFF "
               "-DCMAKE_BUILD_TYPE=Release")
            sh(f"cmake --build {LLAMA}/build --target llama-quantize -j 8")

        tag = os.environ.get("P2C_TAG", "shell-ai-tiny-phase2c")
        if not os.path.exists(f"{OUT}/{tag}-Q4_K_M.gguf"):
            write_status(stage="convert")
            sh(
                f"python3 {TOOLS}/train_colab.py "
                f"--base {os.environ.get('P2C_BASE', 'unsloth/functiongemma-270m-it')} --no-prune "
                f"--data {DATA} --out {OUT} --llama-cpp {LLAMA} --tag {tag} --convert-only"
            )
        produced = {}
        for name in (f"{tag}-Q8_0.gguf", f"{tag}-Q4_K_M.gguf"):
            src = f"{OUT}/{name}"
            if os.path.exists(src):
                dst = f"{GGUF_DIR}/{name}"
                sh(f"cp -f {src} {dst}")
                produced[name] = {"path": dst, "bytes": os.path.getsize(dst)}
        write_status(stage="done", gguf=produced)
        return 0
    except Exception as e:  # noqa: BLE001 - report the failure into the status file
        write_status(stage="failed", error=repr(e))
        raise


if __name__ == "__main__":
    sys.exit(main())
