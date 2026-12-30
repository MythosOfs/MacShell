#!/usr/bin/env bash
# Single-source-of-truth gate for the shared QML/JS/shader module.
#
# The files listed below live exactly once, in shared/. MacShell, MacLock and MacInstaller reach them through
# their `shared -> ../shared` symlink (`import "shared"`), so there is no copy to drift. This script used to
# copy canonical files over mirrors; it now fails if a mirror (or any same-named copy) comes back.
#
# Usage: sync-shared.sh --check | --apply
#   --check  fail on a missing shared file, any copy under a config folder, or a broken symlink
#   --apply  recreate the three config symlinks, then run the same check
set -euo pipefail

mode="${1:-}"
case "$mode" in
    --check | --apply) ;;
    *) echo "usage: ${0##*/} --check | --apply" >&2; exit 2 ;;
esac
cd "$(dirname "${BASH_SOURCE[0]}")/.."

# Every file that must exist only in shared/ (relative to both shared/ and the config folders).
shared_files=(
    GlassSlab.qml
    GlassSwitch.qml
    GlassSegmented.qml
    FeatherBlur.qml
    CornerBorder.qml
    TLGlyph.qml
    ClockGlyph.qml
    MorphText.qml
    MorphGlyph.qml
    ContourGlow.qml
    WGlyph.qml
    I18n.js
    Fonts.js
    FileUrl.js
    Units.js
    BatchSplit.js
    Contrast.js
    OwnKey.js
    Ics.js
    LiquidGlass.js
    liquidglass.frag
    liquidglass.frag.qsb
    burn.frag
    burn.frag.qsb
    contourglow.frag
    contourglow.frag.qsb
    cornerborder.frag
    cornerborder.frag.qsb
    fade.frag
    fade.frag.qsb
    genius-lyrics.py
    lyrics_fetcher.py
    lang/es.js
    lang/ru.js
    lang/de.js
    fonts/OpenRunde-Regular.otf
    fonts/OpenRunde-Semibold.otf
    assets/macshell-logo.png
)

configs=(MacShell MacLock MacInstaller)
fail=0

if [ "$mode" = --apply ]; then
    for c in "${configs[@]}"; do
        if [ -e "$c/shared" ] && [ ! -L "$c/shared" ]; then
            echo "refusing to replace $c/shared: it is a real file or directory (move it away first)" >&2
            fail=1
            continue
        fi
        if ln -sfn ../shared "$c/shared"; then
            echo "linked: $c/shared -> ../shared"
        else
            echo "could not link $c/shared -> ../shared" >&2
            fail=1
        fi
    done
fi

# 1. Each shared file exists exactly once, in shared/.
for f in "${shared_files[@]}"; do
    if [ ! -f "shared/$f" ]; then
        echo "missing: shared/$f" >&2
        fail=1
    fi
done

# 2. No copy of a shared file may exist under a config folder (the symlink is skipped by -type f).
#    Matching by basename catches copies that were moved to a different subfolder as well.
shared_names=""
for f in "${shared_files[@]}"; do
    base=${f##*/}
    case " $shared_names " in
        *" $base "*) ;;
        *) shared_names="${shared_names:+$shared_names }$base" ;;
    esac
done
while IFS= read -r hit; do
    [ -n "$hit" ] || continue
    echo "duplicate: $hit also lives in shared/ (single source of truth)" >&2
    fail=1
done < <(find "${configs[@]}" -type f -print0 2>/dev/null | awk -v names="$shared_names" '
    BEGIN {
        n = split(names, a, " ")
        for (i = 1; i <= n; i++) want[a[i]] = 1
        RS = "\0"
    }
    {
        p = $0
        sub(/^.*\//, "", p)
        if (p in want) print $0
    }
')

# 3. The symlinks that make `import "shared"` resolve from each config.
for c in "${configs[@]}"; do
    if [ ! -L "$c/shared" ]; then
        echo "missing symlink: $c/shared -> ../shared (run: $0 --apply)" >&2
        fail=1
    elif [ "$(readlink "$c/shared")" != "../shared" ]; then
        echo "wrong symlink: $c/shared -> $(readlink "$c/shared") (expected ../shared)" >&2
        fail=1
    elif [ ! -e "$c/shared" ]; then
        echo "broken symlink: $c/shared -> ../shared (target missing)" >&2
        fail=1
    fi
done

# 4. No config may import a shared JS module by a local path that no longer exists.
if grep -rn --include='*.qml' --include='*.js' -E 'import "(BatchSplit|Contrast|FileUrl|Fonts|I18n|Ics|LiquidGlass|OwnKey|Units)\.js"' "${configs[@]}" >/dev/null 2>&1; then
    grep -rn --include='*.qml' --include='*.js' -E 'import "(BatchSplit|Contrast|FileUrl|Fonts|I18n|Ics|LiquidGlass|OwnKey|Units)\.js"' "${configs[@]}" >&2
    echo "stale import: shared JS must be imported as \"shared/<Name>.js\"" >&2
    fail=1
fi

# 5. The tiny router grammar ships verbatim with the shell.
if ! cmp -s tools/shell-ai-tiny/shell_ai.gbnf MacShell/assets/shell-ai.gbnf; then
    echo "drift: MacShell/assets/shell-ai.gbnf differs from tools/shell-ai-tiny/shell_ai.gbnf" >&2
    fail=1
fi

exit "$fail"
