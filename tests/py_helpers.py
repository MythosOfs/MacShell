"""Shared Python test helper for module loading without late-import E402 suppressions."""
from __future__ import annotations

import importlib
from pathlib import Path
import sys


def import_from(directory: Path, module_name: str):
    """Import module_name from directory without late-import E402 suppressions."""
    dir_str = str(directory)
    if dir_str not in sys.path:
        sys.path.insert(0, dir_str)
    return importlib.import_module(module_name)
