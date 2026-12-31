"""Single source of truth for the shell-ai tool schema used by the tiny model pipeline.

This mirrors ``TOOLS`` in ``MacShell/assets/shell-ai.py``. The test-suite asserts the two
stay identical (``load_reference_tools``) so the GBNF grammar, the data generator, wire
parser and the real shell can never drift apart silently.

Parameter tuple format (identical to shell-ai.py):
    ("int", lo, hi)      integer in [lo, hi]
    ("num", lo, hi)      number in [lo, hi]
    ("bool",)            true | false
    ("enum", a, b, ...)  one of the literals
    ("str", maxlen)      string up to maxlen chars
    a trailing "?" on a kind marks an optional parameter, e.g. ("str?", maxlen)
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SHELL_AI = REPO_ROOT / "MacShell" / "assets" / "shell-ai.py"

TOOLS: dict[str, dict] = {
    "set_volume": {"description": "Set the output volume.",
                   "params": {"percent": ("int", 0, 100)}},
    "adjust_volume": {"description": "Change the output volume by a relative amount in percent (negative = quieter).",
                      "params": {"delta": ("int", -100, 100)}},
    "set_brightness": {"description": "Set the screen brightness.",
                       "params": {"percent": ("int", 1, 100)}},
    "adjust_brightness": {"description": "Change the screen brightness by a relative amount in percent (negative = dimmer).",
                          "params": {"delta": ("int", -100, 100)}},
    "set_dnd": {"description": "Turn Do Not Disturb on or off.", "params": {"on": ("bool",)}},
    "set_appearance": {"description": "Switch between dark and light mode.",
                       "params": {"mode": ("enum", "dark", "light")}},
    "focus_window": {"description": "Focus an open window by its title or app name.",
                     "params": {"query": ("str", 80)}},
    "open_app": {"description": "Open an installed application by name.", "params": {"name": ("str", 80)}},
    "search_files": {"description": "Search the user's own notes and documents.",
                     "params": {"query": ("str", 80)}},
    "open_folder": {"description": "Open one of the user's standard folders (downloads, documents, pictures, desktop, music, videos, home).",
                    "params": {"name": ("enum", "downloads", "documents", "pictures", "desktop", "music", "videos", "home")}},
    "search_folders": {"description": "Find directories under the user's home folder by name. Set open=true to open the best match.",
                       "params": {"query": ("str", 80), "open": ("bool?",)}},
    "start_timer": {"description": "Start a countdown timer.",
                    "params": {"minutes": ("num", 0.1, 1440), "label": ("str?", 60)}},
    "list_reminders": {"description": "Show the most recent saved reminders.", "params": {}},
    "close_window": {"description": "Close an open window. Leave query out for the active window; otherwise its title or "
                                    "app name. The user confirms before anything closes.",
                     "params": {"query": ("str?", 80)}},
    "arrange_window": {"description": "Tile, center, maximize, restore, fullscreen or float the active window.",
                       "params": {"layout": ("enum", "left", "right", "top", "bottom", "center", "maximize",
                                             "restore", "fullscreen", "float")}},
    "switch_workspace": {"description": "Go to a workspace by number.", "params": {"number": ("int", 1, 99)}},
    "move_to_workspace": {"description": "Move the active window to a workspace by number.",
                          "params": {"number": ("int", 1, 99)}},
    "media_control": {"description": "Control the playing music or video: play/pause, next or previous track.",
                      "params": {"action": ("enum", "play_pause", "play", "pause", "next", "previous")}},
    "set_wifi": {"description": "Turn Wi-Fi on or off.", "params": {"on": ("bool",)}},
    "set_bluetooth": {"description": "Turn Bluetooth on or off.", "params": {"on": ("bool",)}},
}

CHAT_TOKEN = "chat"


def _kind(t: tuple) -> str:
    return t[0]


def is_optional(t: tuple) -> bool:
    return t[0].endswith("?")


def required_params(name: str) -> list[str]:
    return [p for p, t in TOOLS[name]["params"].items() if not is_optional(t)]


def load_shell_ai_module():
    """Import the real shell-ai.py module (without running main) and return it."""
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True          # never leave __pycache__ next to installed assets
    try:
        spec = importlib.util.spec_from_file_location("shell_ai_reference", SHELL_AI)
        if spec is None or spec.loader is None:  # pragma: no cover - defensive
            raise RuntimeError(f"cannot load {SHELL_AI}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.dont_write_bytecode = old


def load_reference_tools() -> dict:
    """Return the real shell-ai.py TOOLS dict."""
    return load_shell_ai_module().TOOLS


if __name__ == "__main__":  # pragma: no cover - tiny CLI
    import json
    print(json.dumps(TOOLS, indent=2))
