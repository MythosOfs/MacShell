#!/usr/bin/env bash
# Read-only verification gate for MacShell. Run from anywhere: bash scripts/check.sh
cd "$(dirname "$0")/.." || exit 1
fail=0
step() { printf '\n== %s\n' "$1"; }
run() { "$@" || { echo "FAILED: $*"; fail=1; }; }
list_file=$(mktemp)
trap '[ -e "$list_file" ] && rm "$list_file"' EXIT

step "python syntax"
if git ls-files -z -- '*.py' > "$list_file"; then
    while IFS= read -r -d '' f; do
        run python3 -B -c 'import ast,sys; ast.parse(open(sys.argv[1]).read(), sys.argv[1])' "$f"
    done < "$list_file"
else
    echo "FAILED: git ls-files '*.py'"
    fail=1
fi
for f in MacShell/assets/mac-discord-ctl MacShell/assets/mac-earbuds-ctl contrib/genie/macshell-genie; do
    run python3 -B -c 'import ast,sys; ast.parse(open(sys.argv[1]).read(), sys.argv[1])' "$f"
done

# Shell scripts, split by shebang.
sh_files="install.sh MacShell/macshell-update MacShell/assets/*.sh MacGreeter/*.sh MacGreeter/macshell-greeter* MacLock/*.sh hypr-macshell/scripts/*.sh scripts/check.sh scripts/sync-shared.sh contrib/quickshell-capture-fix/manage contrib/luciole/macshell-luciole contrib/luciole/scripts/* tests/e2e/*.sh"

step "shell syntax"
for f in $sh_files; do
    case $(head -n 1 -- "$f") in
        '#!/bin/sh'*) run sh -n -- "$f" ;;
        *) run bash -n -- "$f" ;;
    esac
done

step "shellcheck (errors only)"
if command -v shellcheck >/dev/null; then
    # shellcheck disable=SC2086 # sh_files is an intentional glob list
    run shellcheck -S error -- $sh_files
else
    echo "skipped: shellcheck not installed"
fi

step "lua syntax"
if command -v luac >/dev/null; then
    if git ls-files -z --cached --others --exclude-standard -- '*.lua' > "$list_file"; then
        while IFS= read -r -d '' f; do
            run luac -p -- "$f"
        done < "$list_file"
    else
        echo "FAILED: git ls-files '*.lua'"
        fail=1
    fi
    if git ls-files -z --cached --others --exclude-standard -- '*.lua.in' > "$list_file"; then
        while IFS= read -r -d '' f; do
            run bash -c 'set -o pipefail; sed "s/@[A-Z0-9_]*@/stub/g" -- "$1" | luac -p -' _ "$f"
        done < "$list_file"
    else
        echo "FAILED: git ls-files '*.lua.in'"
        fail=1
    fi
else
    echo "skipped: luac not installed"
fi

step "shared-file sync"
run bash scripts/sync-shared.sh --check

step "qmllint (errors only)"
qmllint=/usr/lib/qt6/bin/qmllint
[ -x "$qmllint" ] || qmllint=$(command -v qmllint)
if [ -n "$qmllint" ]; then
    if ! git ls-files -z --cached --others --exclude-standard -- '*.qml' > "$list_file"; then
        echo "FAILED: git ls-files '*.qml'"
        fail=1
    else
        mapfile -d '' -t qml_files < "$list_file"
        if [ "${#qml_files[@]}" -gt 0 ]; then
            for f in "${qml_files[@]}"; do
                if [ ! -r "$f" ]; then
                    echo "FAILED: unreadable QML file: $f"
                    fail=1
                fi
            done
            out=$("$qmllint" -I /usr/lib/qt6/qml --unqualified disable --missing-property disable \
                --missing-type disable --import disable --unused-imports disable \
                --attached-property-reuse disable --unresolved-type disable \
                --block-scope-var-declaration disable --incompatible-type disable \
                -- "${qml_files[@]}" 2>&1)
            rc=$?
            if [ "$rc" -ne 0 ]; then
                printf '%s\n' "$out"
                echo "FAILED: qmllint exited with $rc"
                fail=1
            elif printf '%s\n' "$out" | grep -qE '^Error:|Failed to open file|Could not open|No such file or directory|Unknown option'; then
                printf '%s\n' "$out" | grep -E -A3 '^Error:|Failed to open file|Could not open|No such file or directory|Unknown option'
                fail=1
            fi
            # Plan 002 fixed the only id-shadows-member; keep it locked out.
            if printf '%s\n' "$out" | grep -q '\[id-shadows-member\]'; then
                printf '%s\n' "$out" | grep -B2 -A3 '\[id-shadows-member\]'
                fail=1
            fi
        fi
    fi
else
    echo "skipped: qmllint not installed"
fi

step "node tests"
for t in tests/test_*.mjs; do
    run node -- "$t"
done

step "python tests"
run python3 -B -m unittest discover -s tests -v

echo
[ "$fail" = 0 ] && echo "ALL CHECKS PASSED" || echo "CHECKS FAILED"
exit "$fail"
