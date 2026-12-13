.pragma library

// Canonical shader padding & backdrop-offset geometry for shared/liquidglass.frag.
//
// Every ShaderEffect running shared/liquidglass.frag.qsb expands itself by SHADER_PAD px on all four
// sides (x: -pad, y: -pad, width: glassW + 2 * pad, height: glassH + 2 * pad) to leave room for the
// outer drop shadow and anti-aliased edge. Because the shader evaluates coordinates relative to that
// padded item, `srcOffset` must always shift the glass rectangle's top-left corner by `-pad` (and by
// `-origin` when the backdrop texture starts at a non-zero offset).
var SHADER_PAD = 10;

// Map a glass rectangle's top-left X coordinate inside a backdrop texture starting at `originX`
// into the padded ShaderEffect's `srcOffset.x` uniform.
function srcOffsetX(glassX, originX, pad) {
    var p = (pad === undefined) ? SHADER_PAD : pad;
    return glassX - p - (originX || 0);
}

// Map a glass rectangle's top-left Y coordinate inside a backdrop texture starting at `originY`
// into the padded ShaderEffect's `srcOffset.y` uniform.
function srcOffsetY(glassY, originY, pad) {
    var p = (pad === undefined) ? SHADER_PAD : pad;
    return glassY - p - (originY || 0);
}
