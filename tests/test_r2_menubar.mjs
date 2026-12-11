// R2 Batch 1 (Item 380): menu bar controls with Always / Show When Active / Never, weather + pinned slots,
// Control Center search, clock options and the energy mode badge.   node tests/test_r2_menubar.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const src = readFileSync(new URL("../MacShell/MenuBar.js", import.meta.url), "utf8").replace(/^\s*\.pragma\s+library\s*/m, "");
const MB = new Function(`${src}\nreturn { DEFAULT_RIGHT_ORDER, normalizeRightOrder, hideableBarItem, barItemMode, setBarItemMode,
    barItemShown, pinnedControls, ccMatches, clockFlashMarkup, clockAnnounceDue, energyBadge };`)();

// an order saved before this update gets the new slots next to focus, not after the clock
const old = ["tray", "liveActivity", "focus", "bluetooth", "volume", "keyboard", "cpuRam", "battery", "notifications", "wifi", "search", "controlCenter", "clock"];
const up = MB.normalizeRightOrder(old);
assert.deepEqual(up.slice(0, 5), ["tray", "liveActivity", "focus", "ccPinned", "weather"]);
assert.equal(up[up.length - 1], "clock");
assert.deepEqual(MB.normalizeRightOrder(MB.DEFAULT_RIGHT_ORDER), MB.DEFAULT_RIGHT_ORDER);
// a user order (clock moved first) stays as it was, the new ids slot in before their default successor
const mine = ["clock", "wifi", "bluetooth", "focus"];
const n2 = MB.normalizeRightOrder(mine);
assert.ok(n2.indexOf("clock") < n2.indexOf("wifi") && n2.indexOf("wifi") < n2.indexOf("bluetooth") && n2.indexOf("bluetooth") < n2.indexOf("focus"));
assert.equal(n2.indexOf("weather") + 1, n2.indexOf("bluetooth"));
assert.equal(new Set(n2).size, MB.DEFAULT_RIGHT_ORDER.length);
assert.deepEqual(MB.hideableBarItem("weather"), { kind: "barWidget", id: "weather" });
assert.deepEqual(MB.hideableBarItem("ccPinned"), { kind: "pinned" });

// modes: defaults, saved values, bar-widget rows, invalid input
assert.equal(MB.barItemMode([], "focus", false), "active");
assert.equal(MB.barItemMode([], "mirroring", false), "never");
assert.equal(MB.barItemMode(["mirroring:always"], "mirroring", false), "always");
assert.equal(MB.barItemMode(["mirroring:bogus"], "mirroring", false), "never");
assert.equal(MB.barItemMode([], "sound", true), "always");
assert.equal(MB.barItemMode(["sound:active"], "sound", true), "active");
assert.equal(MB.barItemMode(["sound:active"], "sound", false), "never", "bar widget off wins");
assert.equal(MB.barItemMode([], "nope", true), "never");
let modes = MB.setBarItemMode([], "timer", "active");
modes = MB.setBarItemMode(modes, "timer", "always");
assert.deepEqual(modes, ["timer:always"], "one entry per id");
assert.deepEqual(MB.setBarItemMode(modes, "nope", "always"), ["timer:always"]);
assert.deepEqual(MB.setBarItemMode(modes, "timer", "x"), [], "invalid mode drops the entry (back to default)");

assert.equal(MB.barItemShown("always", false), true);
assert.equal(MB.barItemShown("active", false), false);
assert.equal(MB.barItemShown("active", true), true);
assert.equal(MB.barItemShown("never", true), false);

// pinned slot: only non-bar controls, focus has its own pill, catalog order
const pins = MB.pinnedControls(["airdrop:always", "mirroring:active", "nowplaying:active", "sound:always", "focus:always", "display:always"],
    { mirroring: true, nowplaying: false });
assert.deepEqual(pins, ["mirroring", "display", "airdrop"]);
assert.deepEqual(MB.pinnedControls([], {}), []);

// Search Controls
assert.equal(MB.ccMatches("Screen Mirroring", "mirroring", "MIRR"), true);
assert.equal(MB.ccMatches("Bildschirmsynchronisierung", "mirroring", "mirror"), true, "the id matches in every language");
assert.equal(MB.ccMatches("Wi-Fi", "wifi", "blue"), false);
assert.equal(MB.ccMatches("Wi-Fi", "wifi", "  "), true);

// clock options
assert.equal(MB.clockFlashMarkup("Fr 11. Dez 10:42", false), "Fr 11. Dez 10:42");
assert.equal(MB.clockFlashMarkup("10:42:07", true), '10<font color="#00000000">:</font>42<font color="#00000000">:</font>07');
assert.equal(MB.clockFlashMarkup("<b>1:2", true).startsWith("&lt;b&gt;1"), true, "text is escaped before it becomes markup");
assert.deepEqual([0, 15, 30, 45, 7].map(m => MB.clockAnnounceDue("quarter", m)), [true, true, true, true, false]);
assert.deepEqual([0, 15, 30].map(m => MB.clockAnnounceDue("half", m)), [true, false, true]);
assert.deepEqual([0, 30].map(m => MB.clockAnnounceDue("hour", m)), [true, false]);
assert.equal(MB.clockAnnounceDue("off", 0), false);

// energy mode badge
assert.equal(MB.energyBadge("active", "balanced"), "");
assert.equal(MB.energyBadge("active", "power-saver"), "leaf");
assert.equal(MB.energyBadge("active", "performance"), "gauge");
assert.equal(MB.energyBadge("always", "balanced"), "gauge");
assert.equal(MB.energyBadge("never", "performance"), "");

console.log("test_r2_menubar: ok");
