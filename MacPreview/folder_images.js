var IMAGE_EXTS = ["png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "ico", "tif", "tiff", "tga", "avif", "heic", "heif", "jxl", "psd", "exr", "qoi", "pnm", "ppm", "pgm"];

function extOf(name) {
    var s = String(name || "");
    var i = s.lastIndexOf(".");
    return i < 0 ? "" : s.slice(i + 1).toLowerCase();
}

function isImageFile(name) {
    return IMAGE_EXTS.indexOf(extOf(name)) >= 0;
}

function fileName(path) {
    var s = String(path || "");
    var i = s.lastIndexOf("/");
    return i < 0 ? s : s.slice(i + 1);
}

function folderOf(path) {
    var s = String(path || "");
    var i = s.lastIndexOf("/");
    if (i <= 0) return "/";
    return s.slice(0, i);
}

function baseName(path) {
    var n = fileName(path);
    var i = n.lastIndexOf(".");
    return i <= 0 ? n : n.slice(0, i);
}

function joinPath(dir, name) {
    var d = String(dir || "");
    if (d === "/") return "/" + name;
    return d.replace(/\/+$/, "") + "/" + name;
}

function sortNames(names) {
    var out = [];
    var list = names || [];
    for (var i = 0; i < list.length; i++) if (isImageFile(list[i])) out.push(String(list[i]));
    out.sort(function (a, b) {
        var sa = a.toLowerCase(), sb = b.toLowerCase();
        var ia = 0, ib = 0;
        while (ia < sa.length && ib < sb.length) {
            var ca = sa.charAt(ia), cb = sb.charAt(ib);
            var da = ca >= "0" && ca <= "9", db = cb >= "0" && cb <= "9";
            if (da && db) {
                var na = ia; while (ia < sa.length && sa.charAt(ia) >= "0" && sa.charAt(ia) <= "9") ia++;
                var nb = ib; while (ib < sb.length && sb.charAt(ib) >= "0" && sb.charAt(ib) <= "9") ib++;
                var va = Number(sa.slice(na, ia)), vb = Number(sb.slice(nb, ib));
                if (va !== vb) return va - vb;
                continue;
            }
            if (ca !== cb) return ca < cb ? -1 : 1;
            ia++; ib++;
        }
        if (ia < sa.length) return 1;
        if (ib < sb.length) return -1;
        return a < b ? -1 : (a > b ? 1 : 0);
    });
    return out;
}

function listFromOutput(text, dir) {
    var lines = String(text || "").split("\n");
    var names = sortNames(lines);
    var files = [];
    for (var i = 0; i < names.length; i++) files.push(joinPath(dir, names[i]));
    return files;
}

function indexOfPath(files, path) {
    for (var i = 0; i < (files || []).length; i++) if (files[i] === path) return i;
    return -1;
}

function neighbor(files, current, delta) {
    var i = indexOfPath(files, current);
    if (i < 0) return "";
    var j = i + delta;
    if (j < 0 || j >= files.length) return "";
    return files[j];
}

function cliFileCommand() {
    return "tr '\\0' '\\n' < \"/proc/$PPID/cmdline\" | while IFS= read -r a; do "
        + "case \"$a\" in */shell.qml|qs|quickshell|*/qs|*/quickshell|-*) ;; "
        + "*) if [ -f \"$a\" ]; then printf \"%s\\n\" \"$a\"; fi ;; esac; done | tail -n 1";
}

function urlToPath(url) {
    var s = String(url || "");
    if (s.indexOf("file://") === 0) s = s.slice(7);
    try { return decodeURIComponent(s); } catch (e) { return s; }
}

function pathToUrl(path) {
    var s = String(path || "");
    if (!s || s.charAt(0) !== "/") return "";
    if (/[\u0000]/.test(s)) return "";
    return "file://" + encodeURI(s).replace(/#/g, "%23").replace(/\?/g, "%3F");
}

if (typeof module !== "undefined") {
    module.exports = {
        IMAGE_EXTS: IMAGE_EXTS, extOf: extOf, isImageFile: isImageFile, fileName: fileName,
        folderOf: folderOf, baseName: baseName, joinPath: joinPath, sortNames: sortNames,
        listFromOutput: listFromOutput, indexOfPath: indexOfPath, neighbor: neighbor,
        cliFileCommand: cliFileCommand, urlToPath: urlToPath, pathToUrl: pathToUrl
    };
}
