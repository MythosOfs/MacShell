.pragma library

// System Settings → Spotlight → Model: the pop-up's items and which one is chosen. Pure functions (tests/test_shell_ai_models.mjs).
// Items are [Auto, every model from `shell-ai.py config`, Custom path…]; aiModel stays the exact path, "" = Auto.

function tilde(path) { return String(path || "").replace(/^\/home\/[^\/]+/, "~"); }

// Short names: the file name without .gguf; a name found in several folders gets the first folder where their paths part
// ways, e.g. "Qwen3VL-4B-Instruct-Q4_K_M (macshell-vision)" and "Qwen3VL-4B-Instruct-Q4_K_M (vision-compare)"
function labels(models) {
    var names = models.map(function (m) { return String(m.name || ""); });
    return names.map(function (n, i) {
        var group = [];
        names.forEach(function (o, j) { if (o === n) group.push(j); });
        if (group.length < 2) return n;
        var dirs = group.map(function (j) { return String(models[j].path).split("/").slice(0, -1); });
        var k = 0;
        while (dirs.every(function (d) { return k < d.length && d[k] === dirs[0][k]; })) k++;
        var mine = dirs[group.indexOf(i)];
        var tag = k < mine.length ? mine[k] : mine[mine.length - 1];
        return n + " (" + (tag || "/") + ")";
    });
}

// index into the items: 0 Auto, 1..n a found model, n+1 Custom path… (picked by hand, or a path that is not in the list)
function choice(models, aiModel, custom) {
    var n = models.length;
    if (custom) return n + 1;
    if (!aiModel) return 0;
    for (var i = 0; i < n; i++)
        if (tilde(models[i].path) === tilde(aiModel)) return i + 1;
    return n + 1;
}
