#!/usr/bin/env bash
# Add MacLock to Hypridle's pre-suspend hook without replacing existing idle settings.
# Lid-close is covered when logind's lid policy suspends the machine.
set -eu

cfg_home="${XDG_CONFIG_HOME:-$HOME/.config}"
hypr_dir="$cfg_home/hypr"
config="$hypr_dir/hypridle.conf"
lock_script="$cfg_home/quickshell/MacLock/lock-via-ipc.sh"
# Quote the path so a config/home directory with spaces still yields a valid shell command.
lock_cmd="sh \"$lock_script\""
mkdir -p "$hypr_dir"

change_state=$(python3 - "$config" "$lock_cmd" <<'PY'
import os
import re
import sys
import tempfile

path, lock_cmd = sys.argv[1:]
try:
    with open(path, "r", encoding="utf-8") as f:
        original = f.read()
except FileNotFoundError:
    original = ""

lines = original.splitlines()
start = end = None
depth = 0
for i, line in enumerate(lines):
    if start is None and re.match(r"^\s*general\s*\{\s*(?:#.*)?$", line):
        start = i
        depth = 1
        continue
    if start is not None:
        code = line.split("#", 1)[0]
        depth += code.count("{") - code.count("}")
        if depth <= 0:
            end = i
            break

if start is None:
    if original and not original.endswith("\n"):
        lines.append("")
    lines.extend([
        "general {",
        "    # wait for the session lock (ext-session-lock) before suspending, so before_sleep_cmd can lock first",
        "    inhibit_sleep = 3",
        f"    before_sleep_cmd = {lock_cmd}",
        "}",
    ])
else:
    if end is None:
        lines.append("}")
        end = len(lines) - 1

    def find_key(key):
        for i in range(start + 1, end):
            if re.match(r"^\s*" + re.escape(key) + r"\s*=", lines[i]):
                return i
        return None

    # inhibit_sleep = 3: hypridle waits for an ext-session-lock before suspending.
    # Idempotent: an existing `inhibit_sleep = 3` is left untouched.
    inh_idx = find_key("inhibit_sleep")
    if inh_idx is None:
        lines.insert(start + 1, "    inhibit_sleep = 3")
        end += 1
    else:
        m = re.match(r"^(\s*inhibit_sleep\s*=\s*)(\S+)(.*)$", lines[inh_idx])
        if m and m.group(2) != "3":
            lines[inh_idx] = f"{m.group(1)}3{m.group(3)}"
        elif not m:
            lines[inh_idx] = "    inhibit_sleep = 3"

    # before_sleep_cmd: add the lock command, or append it to the existing hook. Match on the script
    # name so a hook that already locks (quoted or not) is recognised and never duplicated.
    if "lock-via-ipc.sh" in original:
        pass
    else:
        hook_idx = find_key("before_sleep_cmd")
        if hook_idx is None:
            lines.insert(end, f"    before_sleep_cmd = {lock_cmd}")
        else:
            line = lines[hook_idx]
            m = re.match(r"^(\s*before_sleep_cmd\s*=\s*)(.*?)(\s+#.*)?$", line)
            if m:
                existing = m.group(2).strip()
                suffix = m.group(3) or ""
                combined = f"{existing}; {lock_cmd}" if existing else lock_cmd
                lines[hook_idx] = f"{m.group(1)}{combined}{suffix}"
            else:
                lines[hook_idx] = f"    before_sleep_cmd = {lock_cmd}"
changed = "\n".join(lines).rstrip() + "\n" if (lines or original) else original

if changed != original:
    if os.path.exists(path) and not os.path.exists(path + ".macshell-backup"):
        with open(path + ".macshell-backup", "w", encoding="utf-8") as f:
            f.write(original)
    fd, tmp = tempfile.mkstemp(prefix=".hypridle.", dir=os.path.dirname(path), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(changed)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

print("changed" if changed != original else "unchanged")
PY
)

# The newly written hook only takes effect after Hypridle re-reads its config.
is_hypridle_running() {
    command -v pgrep >/dev/null 2>&1 && pgrep -x -u "$(id -u)" hypridle >/dev/null 2>&1
}
start_hypridle() {
    command -v hypridle >/dev/null 2>&1 || return 0
    (hypridle >/dev/null 2>&1 &)
}
if [ "$change_state" = "changed" ]; then
    restarted=0
    # Prefer the user service so systemd tracks the new process.
    if command -v systemctl >/dev/null 2>&1 && systemctl --user is-active --quiet hypridle.service 2>/dev/null; then
        if systemctl --user try-restart hypridle.service 2>/dev/null; then restarted=1; fi
    fi
    if [ "$restarted" = 0 ]; then
        # No user unit: restart only this user's hypridle processes (never a blind `pkill -f`
        # that could hit unrelated processes), then start a fresh one.
        if is_hypridle_running; then
            pids=$(pgrep -x -u "$(id -u)" hypridle 2>/dev/null || true)
            if [ -n "$pids" ]; then
                # shellcheck disable=SC2086  # pids is a whitespace-separated pid list
                kill $pids 2>/dev/null || true
                sleep 0.2
            fi
        fi
        start_hypridle
    fi
else
    # Config unchanged: only start Hypridle if MacShell has not started it yet.
    if ! is_hypridle_running; then start_hypridle; fi
fi
