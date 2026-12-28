// MACSHELL_STRICT_TIMING=1: also enforce wall-clock budgets. They only hold on a quiet host (see AGENTS.md).
export const STRICT_TIMING = process.env.MACSHELL_STRICT_TIMING === "1";
