#!/bin/sh
# Rebuilds the clock and glass shaders (glasstext.frag, liquidglass.frag -> .qsb). Needs Qt's shader baker (qt6-shadertools).
cd "$(dirname "$0")" || exit 1
QSB=$(command -v qsb || command -v qsb6 || echo /usr/lib/qt6/bin/qsb)
for s in glasstext liquidglass; do
    "$QSB" --qt6 -o "$s.frag.qsb" "$s.frag" && echo "built $s.frag.qsb" || exit 1
done
