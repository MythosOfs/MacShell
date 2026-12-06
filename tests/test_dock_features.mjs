// Unit tests for Roadmap #3 (Dock Folders/Stacks, Left/Right positioning, Badges, Recent Apps, Drag & Drop).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
}

const DL = loadPragmaLib("MacShell/DockLogic.js", [
    "normalizePosition", "isVerticalPosition", "expandHome", "folderBaseName",
    "normalizeFolders", "updateRecentApps", "badgeCountFor", "formatBadgeText",
    "fanItemTransform", "encodeFileUri", "decodeFileUri", "encodeUriList", "decodeUriList",
    "toLocalPath", "toLocalPaths", "parseDesktopMimeLine", "parseDesktopMimeTable",
    "mimeTypesForPath", "mimeMatchesPattern", "appAcceptsDropPaths",
    "dragExceedsThreshold", "clampHotSpot",
    "tokenizeDesktopExec", "buildOpenFilesCommands", "buildOpenFilesArgs", "parseFolderListing"
]);

// Position helpers
assert.equal(DL.normalizePosition("left"), "left");
assert.equal(DL.normalizePosition("RIGHT"), "right");
assert.equal(DL.normalizePosition("invalid"), "bottom");
assert.equal(DL.isVerticalPosition("left"), true);
assert.equal(DL.isVerticalPosition("right"), true);
assert.equal(DL.isVerticalPosition("bottom"), false);

// Folder stacks
const folders = DL.normalizeFolders([
    { path: "~/Downloads", view: "fan" },
    "~/Documents",
    { path: "/home/u/Downloads", view: "grid" } // duplicate after expansion
], "/home/u");
assert.equal(folders.length, 2);
assert.equal(folders[0].path, "/home/u/Downloads");
assert.equal(folders[0].name, "Downloads");
assert.equal(folders[1].path, "/home/u/Documents");

const listing = DL.parseFolderListing("1700.0\tf\tphoto.png\n1600.0\td\tSub\n1500.0\tf\t.hidden\n", "/home/u/Downloads");
assert.equal(listing.length, 2);
assert.equal(listing[0].isImage, true);
assert.equal(listing[1].isDir, true);

const fan0 = DL.fanItemTransform(0, 5);
const fan4 = DL.fanItemTransform(4, 5);
assert.ok(fan4.offsetY < fan0.offsetY);
assert.ok(fan4.rotation < fan0.rotation);

// Recent apps
const rec = DL.updateRecentApps(["gimp", "vlc", "code"], ["firefox", "pinnedapp"], { pinnedapp: true }, { code: true }, 3);
assert.deepEqual(rec, ["firefox", "gimp", "vlc"]);

// Notification badges
assert.equal(DL.badgeCountFor({ kind: "app", key: "discord", appId: "discord", name: "Discord" }, { discord: 5 }, {}), 5);
assert.equal(DL.badgeCountFor({ kind: "app", key: "discord", appId: "discord", name: "Discord" }, { discord: 2 }, { discord: 9 }), 9);
assert.equal(DL.badgeCountFor({ kind: "app", key: "__trash", special: "trash" }, { trash: 3 }, {}), 0);
assert.equal(DL.formatBadgeText(0), "");
assert.equal(DL.formatBadgeText(7), "7");
assert.equal(DL.formatBadgeText(120), "99+");

// RFC 3986 file:// URI & RFC 2483 text/uri-list encoding/decoding
const trickyPath = "/home/leon/Desktop/my file #1?%20[äöü]&+.txt";
const trickyUri = DL.encodeFileUri(trickyPath);
assert.equal(trickyUri, "file:///home/leon/Desktop/my%20file%20%231%3F%2520%5B%C3%A4%C3%B6%C3%BC%5D%26%2B.txt");
assert.equal(DL.decodeFileUri(trickyUri), trickyPath);
assert.equal(DL.decodeFileUri("file://localhost/tmp/a%20b.txt\r\n"), "/tmp/a b.txt");
assert.equal(DL.decodeFileUri("file:///tmp/trailing%20"), "/tmp/trailing ");
assert.equal(DL.encodeFileUri(trickyUri), trickyUri); // idempotent on already-encoded file:// URI

const uriList = DL.encodeUriList([trickyPath, "/tmp/b.md", trickyPath]);
assert.equal(uriList, `${trickyUri}\r\nfile:///tmp/b.md\r\n`);
assert.deepEqual(DL.decodeUriList(`# comment\r\n${uriList}\r\n`), [trickyPath, "/tmp/b.md"]);
assert.equal(DL.encodeUriList([]), "");

// XDG Desktop Entry Exec tokenization & field-code expansion (%f/%F/%u/%U/%%)
assert.deepEqual(
    DL.tokenizeDesktopExec('"/opt/My App/bin" --arg="a \\"b\\" \\\\c" --flag %F'),
    ["/opt/My App/bin", '--arg=a "b" \\c', "--flag", "%F"]
);
assert.deepEqual(
    DL.buildOpenFilesArgs("code --reuse-window %F", ["file:///tmp/my%20file.txt", "/tmp/b.md"]),
    ["code", "--reuse-window", "/tmp/my file.txt", "/tmp/b.md"]
);
assert.deepEqual(
    DL.buildOpenFilesCommands("nautilus --new-window %U", [trickyPath, "/tmp/b.md"]),
    [["nautilus", "--new-window", trickyUri, "file:///tmp/b.md"]]
);
assert.deepEqual(
    DL.buildOpenFilesCommands("flatpak run --file-forwarding org.mozilla.firefox @@u %U @@", ["/tmp/a b.html"]),
    [["flatpak", "run", "--file-forwarding", "org.mozilla.firefox", "@@u", "file:///tmp/a%20b.html", "@@"]]
);
// Single-file codes (%f / %u) spawn one command per file
assert.deepEqual(
    DL.buildOpenFilesCommands("/opt/zen-browser-bin/zen-bin %u", ["/tmp/a.html", "/tmp/b #2.pdf"]),
    [
        ["/opt/zen-browser-bin/zen-bin", "file:///tmp/a.html"],
        ["/opt/zen-browser-bin/zen-bin", "file:///tmp/b%20%232.pdf"]
    ]
);
assert.deepEqual(
    DL.buildOpenFilesCommands("gimp %f", ["/tmp/1.png", "/tmp/2.png"]),
    [["gimp", "/tmp/1.png"], ["gimp", "/tmp/2.png"]]
);
// Embedded codes, %% escaping, %i/%c/%k, deprecated codes, env vars, shell metachars (no sh -c)
assert.deepEqual(
    DL.buildOpenFilesCommands('FOO=1 "/opt/My App/ed" --open=%f --pct=100%% --lit=%%f %i %c %d', ["/tmp/a $(id);`rm`.txt"], { icon: "ed-icon", name: "Editor" }),
    [["env", "FOO=1", "/opt/My App/ed", "--open=/tmp/a $(id);`rm`.txt", "--pct=100%", "--lit=%f", "--icon", "ed-icon", "Editor"]]
);
assert.deepEqual(
    DL.buildOpenFilesCommands("env BAR=2 app %F", ["/tmp/x.txt"]),
    [["env", "BAR=2", "app", "/tmp/x.txt"]]
);
// No field code -> append paths; empty Exec -> xdg-open per file; empty paths -> [] / null
assert.deepEqual(DL.buildOpenFilesCommands("myviewer --fast", ["/tmp/a.txt", "/tmp/b.txt"]), [["myviewer", "--fast", "/tmp/a.txt", "/tmp/b.txt"]]);
assert.deepEqual(DL.buildOpenFilesCommands("", ["/tmp/a.txt", "/tmp/b.txt"]), [["xdg-open", "/tmp/a.txt"], ["xdg-open", "/tmp/b.txt"]]);
assert.deepEqual(DL.buildOpenFilesCommands("code %F", []), []);
assert.equal(DL.buildOpenFilesArgs("code %F", []), null);

// Local path extraction without double-decoding (Review 227 follow-up #1)
assert.equal(DL.toLocalPath("file:///tmp/My%2520File.pdf"), "/tmp/My%20File.pdf");
assert.equal(DL.toLocalPath("/tmp/My%20File.pdf"), "/tmp/My%20File.pdf"); // already decoded: must NOT decode %20 again!
assert.equal(DL.toLocalPath("https://example.com/a.pdf"), "");
assert.deepEqual(
    DL.toLocalPaths(["file:///tmp/My%2520File.pdf", "/tmp/My%20File.pdf", "/tmp/a b.txt"]),
    ["/tmp/My%20File.pdf", "/tmp/a b.txt"]
);

// Desktop Entry MimeType parsing & matching
assert.deepEqual(
    DL.parseDesktopMimeLine("MimeType=image/png;IMAGE/JPEG;;text/html;"),
    ["image/png", "image/jpeg", "text/html"]
);
const mimeTable = DL.parseDesktopMimeTable(
    "discord\tx-scheme-handler/discord;\n" +
    "helium\tapplication/pdf;image/png;image/jpeg;text/html;x-scheme-handler/https;\n" +
    "orca\ttext/markdown;text/csv;x-scheme-handler/orca;\n" +
    "steam\tx-scheme-handler/steam;x-scheme-handler/steamlink;\n" +
    "discord\t\n" + // user override clears MimeType
    "kitty\t\n" +
    "org.gnome.Nautilus\tinode/directory;application/zip;application/x-compressed-tar;\n"
);
assert.deepEqual(mimeTable.discord, []);
assert.deepEqual(mimeTable.kitty, []);
assert.ok(mimeTable.helium.includes("image/png") && mimeTable.helium.includes("application/pdf"));

assert.deepEqual(DL.mimeTypesForPath("/home/u/Desktop/photo.png", false), ["image/png"]);
assert.deepEqual(DL.mimeTypesForPath("/home/u/Desktop/archive.tar.gz", false), ["application/x-compressed-tar", "application/gzip"]);
assert.deepEqual(DL.mimeTypesForPath("/home/u/Desktop/FolderA", true), ["inode/directory"]);
assert.deepEqual(DL.mimeTypesForPath("/home/u/Desktop/FolderA/", false), ["inode/directory"]);
assert.ok(DL.mimeTypesForPath("/home/u/Desktop/notes.md", false).includes("text/markdown"));

assert.equal(DL.mimeMatchesPattern("image/png", "image/png"), true);
assert.equal(DL.mimeMatchesPattern("image/png", "image/*"), true);
assert.equal(DL.mimeMatchesPattern("image/png", "*/*"), true);
assert.equal(DL.mimeMatchesPattern("image/png", "text/*"), false);
assert.equal(DL.mimeMatchesPattern("image/png", "x-scheme-handler/http"), false);
assert.equal(DL.mimeMatchesPattern("inode/directory", "application/octet-stream"), false);
assert.equal(DL.mimeMatchesPattern("application/octet-stream", "application/octet-stream"), true);

assert.equal(DL.appAcceptsDropPaths(mimeTable.helium, ["/tmp/photo.png"]), true);
assert.equal(DL.appAcceptsDropPaths(mimeTable.helium, ["/tmp/report.pdf"]), true);
assert.equal(DL.appAcceptsDropPaths(mimeTable.helium, ["/tmp/notes.md"]), false);
assert.equal(DL.appAcceptsDropPaths(mimeTable.orca, ["/tmp/notes.md"]), true);
assert.equal(DL.appAcceptsDropPaths(mimeTable.orca, ["/tmp/photo.png"]), false);
assert.equal(DL.appAcceptsDropPaths(mimeTable.steam, ["/tmp/photo.png"]), false);
assert.equal(DL.appAcceptsDropPaths(mimeTable.discord, ["/tmp/photo.png"]), false);
assert.equal(DL.appAcceptsDropPaths(mimeTable.kitty, ["/tmp/notes.md"]), false);
assert.equal(DL.appAcceptsDropPaths(mimeTable["org.gnome.nautilus"], ["/tmp/FolderA"], { "/tmp/FolderA": true }), true);
assert.equal(DL.appAcceptsDropPaths(mimeTable["org.gnome.nautilus"], ["/tmp/photo.png"], {}), false);
// Opaque external drag (null paths before drop): only file-handling apps accept
assert.equal(DL.appAcceptsDropPaths(mimeTable.helium, null), true);
assert.equal(DL.appAcceptsDropPaths(mimeTable.steam, null), false);
assert.equal(DL.appAcceptsDropPaths(mimeTable.kitty, null), false);

// Drag threshold & hotSpot clamping
assert.equal(DL.dragExceedsThreshold(3, 0, 4), false);
assert.equal(DL.dragExceedsThreshold(4, 0, 4), true);
assert.equal(DL.dragExceedsThreshold(3, 3, 4), true);
assert.deepEqual(DL.clampHotSpot(-10, 500, 120, 120), { x: 4, y: 116 });
assert.deepEqual(DL.clampHotSpot(52.4, 48.6, 120, 120), { x: 52, y: 49 });

// Static wiring & perf guards
const dockQml = readFileSync(new URL("../MacShell/MacDock.qml", import.meta.url), "utf8");
assert.ok(dockQml.includes("dockPosition") && dockQml.includes("isVertical"), "Vertical Dock positioning missing");
assert.ok(dockQml.includes("stackPopLoader") && dockQml.includes("fanItemTransform"), "Dock Folder Stacks missing");
assert.ok(dockQml.includes("badgePill") && dockQml.includes("badgeCountFor"), "Dock notification badges missing");
assert.ok(dockQml.includes("recentApps") && dockQml.includes("sep:recent"), "Recent Apps section missing");
assert.ok(dockQml.includes("DropArea") && dockQml.includes("dropFilesOnApp"), "Dock Drag & Drop missing");
assert.ok(dockQml.includes("springTimer") && dockQml.includes("springLoadItem"), "Dock spring-loading missing");
assert.ok(dockQml.includes("springBlinkAnim") && dockQml.includes("springOpenedStack") && dockQml.includes("onFileDragEnded"), "Dock macOS spring blink & stack auto-close missing");
assert.ok(dockQml.includes("dragActiveHover") && dockQml.includes("appAcceptsDragPaths") && dockQml.includes("dockDrop"), "Dock drag magnification & MimeType filtering missing");
assert.ok(dockQml.includes('dropAppKey = root.appAcceptsDragPaths(md, info.paths, info.dirs) ? String(md.key || "") : "";\n                    beginSpringHover(md, cp.x, cp.y);\n                    drag.accept(Qt.CopyAction);'), "Dock must highlight only matching apps while still allowing spring-loading and drops on all app icons");
assert.ok(dockQml.includes("if (hub && hub.wm && hub.wm.desktopRevealed) hub.wm.restoreDesktop(genieAddr(chosen));"), "Dock activate must restore desktop reveal border when activating a running app");
assert.ok(dockQml.includes("toLocalPaths") && !dockQml.includes("DockLogic.decodeFileUri(paths[i])"), "Dock must not double-decode local paths");
assert.ok(dockQml.includes("buildOpenFilesCommands") && dockQml.indexOf("ent.execString") < dockQml.indexOf("ent.command"), "Dock must prefer DesktopEntry.execString for field codes");
assert.ok(dockQml.includes("live: menu.visible && root.liquidActive"), "Dock menu glass must be gated on menu.visible");

const deskQml = readFileSync(new URL("../MacShell/Desktop.qml", import.meta.url), "utf8");
assert.ok(deskQml.includes("appDropHit") && deskQml.includes("dropFilesOnApp"), "Desktop -> Dock app drop wiring missing");
assert.ok(deskQml.includes("Drag.Automatic") && deskQml.includes("text/uri-list") && deskQml.includes("deskDrop"), "Desktop Wayland drag wiring missing");
assert.ok(deskQml.includes("dragPreviewBox") && deskQml.includes("grabToImage") && deskQml.includes("flyBackAnim") && deskQml.includes("dragFxOverlay") && deskQml.includes("performDockTrashDrop"), "Desktop macOS drag preview, fly-back, and overlay trash flight missing");

const deskIconQml = readFileSync(new URL("../MacShell/DesktopIcon.qml", import.meta.url), "utf8");
assert.ok(deskIconQml.includes("opacity: dragging ? 0.36 : 1.0"), "DesktopIcon dimmed-in-place opacity missing");

const wmQml = readFileSync(new URL("../MacShell/WindowMgmt.qml", import.meta.url), "utf8");
assert.ok(wmQml.includes("dragThrough") && wmQml.includes("preferredAddr"), "Desktop reveal drag-through / restore focus missing");

console.log("ok");
