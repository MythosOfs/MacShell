"""MACSHELL_STRICT_TIMING=1: also enforce wall-clock budgets. They only hold on a quiet host (see AGENTS.md).

MACSHELL_TIME_FACTOR=n: n times the hang bounds of short external commands. Only scripts/check-container/run.sh sets it, for
the slower, shared laptop; everywhere else it is 1.
"""
import os

STRICT_TIMING = os.environ.get("MACSHELL_STRICT_TIMING") == "1"
TIME_FACTOR = float(os.environ.get("MACSHELL_TIME_FACTOR") or 1)
