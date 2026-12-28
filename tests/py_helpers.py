"""Shared Python test helpers for module loading and executable stubs."""
from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path
import sys


def import_from(directory: Path, module_name: str):
    """Import module_name from directory without late-import E402 suppressions."""
    dir_str = str(directory)
    if dir_str not in sys.path:
        sys.path.insert(0, dir_str)
    return importlib.import_module(module_name)


def load_module(name: str, path: Path):
    """Load a Python file by path into a fresh module object."""
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load module {name!r} from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_exe(path: Path, body: str) -> Path:
    """Write an executable script file (0755) and return its path."""
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path
