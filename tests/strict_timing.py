"""MACSHELL_STRICT_TIMING=1: also enforce wall-clock budgets. They only hold on a quiet host (see AGENTS.md).

MACSHELL_TIME_FACTOR=n: n times the hang bounds of short external commands. Only scripts/check-container/run.sh sets it, for
the slower, shared laptop; everywhere else it is 1.
"""
import math
import os

STRICT_TIMING = os.environ.get("MACSHELL_STRICT_TIMING") == "1"


def parse_time_factor(raw):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(value) or value < 1.0:
        return 1.0
    return value


TIME_FACTOR = parse_time_factor(os.environ.get("MACSHELL_TIME_FACTOR"))
