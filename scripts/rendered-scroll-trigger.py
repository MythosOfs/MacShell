#!/usr/bin/env python3
"""Decide whether scripts/check.sh must run the rendered scroll/visibility E2E check.

Exits 0 (printing a short reason) when the working tree or branch diff touches
FeatherBlur / SettingsWindow / settings-scroll.sh or any QML diff hunk mentioning
FeatherBlur, ShaderEffectSource, or layer.enabled. Exits 1 otherwise.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

TRIGGER_PATHS = frozenset({
    "shared/FeatherBlur.qml",
    "MacShell/FeatherBlur.qml",
    "MacInstaller/FeatherBlur.qml",
    "MacShell/SettingsWindow.qml",
    "tests/e2e/settings-scroll.sh",
})

TRIGGER_PATTERN = re.compile(r"\b(?:FeatherBlur|ShaderEffectSource)\b|\blayer\.enabled\b")


GIT_TIMEOUT_S = 30


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    cmd = ["git", *args]
    try:
        return subprocess.run(
            cmd,
            cwd=repo,
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=GIT_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "git timed out")
    except OSError as exc:
        return subprocess.CompletedProcess(cmd, 127, "", str(exc))


def _resolve_base_ref(repo: Path) -> str | None:
    head = _git(repo, "rev-parse", "--verify", "HEAD")
    if head.returncode != 0:
        return None
    head_sha = head.stdout.strip()
    for candidate in ("main", "origin/main"):
        ref = _git(repo, "rev-parse", "--verify", candidate)
        if ref.returncode != 0:
            continue
        if ref.stdout.strip() == head_sha:
            continue
        mb = _git(repo, "merge-base", "HEAD", candidate)
        if mb.returncode == 0 and mb.stdout.strip():
            return mb.stdout.strip()
    return "HEAD"


def detect_trigger_reason(repo: Path) -> str | None:
    base = _resolve_base_ref(repo)
    if base is None:
        return "git base unavailable (fail-safe)"

    changed_paths: set[str] = set()
    for args in (
        ("diff", "--name-only", base),
        ("diff", "--cached", "--name-only", base),
        ("ls-files", "--others", "--exclude-standard"),
    ):
        res = _git(repo, *args)
        if res.returncode != 0:
            return f"git {args[0]} failed (fail-safe)"
        for line in res.stdout.splitlines():
            p = line.strip()
            if p:
                changed_paths.add(p)

    hit_paths = sorted(changed_paths & TRIGGER_PATHS)
    if hit_paths:
        return f"modified {', '.join(hit_paths)}"

    # Inspect QML diff hunks (with 5 lines of context so edits inside a ShaderEffectSource block match).
    for args in (
        ("diff", "-U5", base, "--", "*.qml"),
        ("diff", "--cached", "-U5", base, "--", "*.qml"),
    ):
        res = _git(repo, *args)
        if res.returncode != 0:
            return "git diff *.qml failed (fail-safe)"
        current_file = ""
        for line in res.stdout.splitlines():
            if line.startswith("+++ b/"):
                current_file = line[6:]
                continue
            if line.startswith(("--- ", "+++ ", "diff --git ", "index ", "@@ ")):
                continue
            m = TRIGGER_PATTERN.search(line)
            if m:
                label = current_file or "QML diff"
                return f"{label} touches {m.group(0)}"

    # Inspect untracked QML files.
    untracked_qml = _git(repo, "ls-files", "--others", "--exclude-standard", "--", "*.qml")
    if untracked_qml.returncode == 0:
        for rel in untracked_qml.stdout.splitlines():
            rel = rel.strip()
            if not rel:
                continue
            full = repo / rel
            if not full.is_file():
                continue
            try:
                text = full.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            m = TRIGGER_PATTERN.search(text)
            if m:
                return f"new {rel} uses {m.group(0)}"

    return None


def main(argv: list[str]) -> int:
    repo = Path(argv[1]).resolve() if len(argv) > 1 else Path(os.getcwd()).resolve()
    reason = detect_trigger_reason(repo)
    if reason:
        print(reason)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
