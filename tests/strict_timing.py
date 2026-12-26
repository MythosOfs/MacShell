"""MACSHELL_STRICT_TIMING=1: also enforce wall-clock budgets. They only hold on a quiet host (see AGENTS.md)."""
import os

STRICT_TIMING = os.environ.get("MACSHELL_STRICT_TIMING") == "1"
