"""Repo-gate wrapper: expose the tools/shell-ai-tiny unittest suite to `unittest discover`.

The actual tests live next to the pipeline artifacts (tools/shell-ai-tiny/test_tiny.py).
unittest discovery only scans this tests/ directory, so we load that module by path and
re-export its TestCase classes into this module's namespace.
"""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
TARGET = TESTS_DIR.parent / "tools" / "shell-ai-tiny" / "test_tiny.py"

_spec = importlib.util.spec_from_file_location("shell_ai_tiny_suite", TARGET)
if _spec is None or _spec.loader is None:  # pragma: no cover - defensive
    raise ImportError(f"cannot load {TARGET}")
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

for _name in dir(_mod):
    _obj = getattr(_mod, _name)
    if isinstance(_obj, type) and issubclass(_obj, unittest.TestCase) and _obj is not unittest.TestCase:
        globals()[_name] = _obj

del _name, _obj, _spec, _mod
