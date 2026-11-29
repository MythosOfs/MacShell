// Runs btSinkScan from MacBar.qml on canned PipeWire node lists.   node tests/test_bt_autoswitch.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const qml = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8");
const start = qml.indexOf("{", qml.indexOf("function btSinkScan(")) + 1;
let end = start;
for (let depth = 1; depth > 0; end++) depth += qml[end] === "{" ? 1 : qml[end] === "}" ? -1 : 0;
// the body reads btSinkSeen / btSinkPrimed unqualified, as QML resolves them on the root item
const scan = new Function("root", "nodes", "now", "with (root) {" + qml.slice(start, end - 1) + "}");
const root = { btSinkSeen: {}, btSinkPrimed: false, btSinkProf: {} };
const picked = (nodes, now) => { const r = scan(root, nodes, now); return r.node ? r.node.name : (r.retry ? "retry" : null); };

const sink = (name, props = {}, ready = true) => ({ name, isSink: true, isStream: false, ready, properties: props });
const alsa = sink("alsa_output.pci-0000_0b_00.4.analog-stereo", { "device.api": "alsa" });
const buds = sink("bluez_output.AA_BB_CC_DD_EE_FF.1", { "device.api": "bluez5", "api.bluez5.profile": "a2dp-sink" });
const budsHfp = sink("bluez_output.AA_BB_CC_DD_EE_FF.1", { "device.api": "bluez5", "api.bluez5.profile": "headset-head-unit" });
const budsMic = { name: "bluez_input.AA_BB_CC_DD_EE_FF.0", isSink: false, isStream: false, ready: true, properties: { "device.api": "bluez5" } };
const btStream = { name: "bluez_output.AA_BB_CC_DD_EE_FF.1", isSink: true, isStream: true, ready: true, properties: {} };
const speaker = sink("bt_speaker", { "device.bus": "bluetooth", "api.bluez5.address": "11:22:33:44:55:66" });
const usb = sink("alsa_output.usb-Focusrite_Scarlett_Solo.analog-stereo", { "device.api": "alsa", "device.bus": "usb" });

// shell start with the buds already connected: recorded, not grabbed (even unbound, the name identifies them)
assert.equal(picked([alsa, sink(buds.name, {}, false)], 0), "retry");
assert.equal(picked([alsa, buds], 1000), null);
// wired / USB output appears: no switch
assert.equal(picked([alsa, buds, usb], 2000), null);
// mic of a Bluetooth headset and stream nodes never count
assert.equal(picked([alsa, buds, usb, budsMic, btStream], 3000), null);
// A2DP -> HFP: sink removed and re-created within seconds is the same connection
assert.equal(picked([alsa, usb], 4000), null);
assert.equal(picked([alsa, usb, budsHfp], 6000), null);
assert.equal(picked([alsa, usb, buds], 7000), null);   // and back to A2DP without a gap
// real disconnect, reconnect later: switch
assert.equal(picked([alsa, usb], 8000), null);
assert.equal(picked([alsa, usb, buds], 30000), buds.name);
assert.equal(picked([alsa, usb, buds], 31000), null);   // once per connect, so a manual pick afterwards sticks
// a new Bluetooth speaker known only by its properties, first unbound: wait for it, then switch
assert.equal(picked([alsa, usb, buds, sink("bt_speaker", {}, false)], 32000), null);   // unbound and no bluez name: unknown yet
assert.equal(picked([alsa, usb, buds, speaker], 33000), "bt_speaker");
const late = sink("bluez_output.11_00_00_00_00_01.1", {}, false);
assert.equal(picked([alsa, usb, buds, speaker, late], 34000), "retry");
assert.equal(picked([alsa, usb, buds, speaker, { ...late, ready: true }], 35000), late.name);
// A10: short drop, reconnect within 10 s with the same profile after a manual pick: switch back
assert.equal(picked([alsa, usb, speaker], 36000), null);
assert.equal(picked([alsa, usb, speaker, buds], 39000), buds.name);
// A2DP -> HFP swapped inside one debounce (no gap seen), then HFP -> A2DP with a gap: still a profile switch
assert.equal(picked([alsa, usb, speaker, budsHfp], 40000), null);
assert.equal(picked([alsa, usb, speaker], 41000), null);
assert.equal(picked([alsa, usb, speaker, buds], 43000), null);
// swapped node still unbound: wait for its profile instead of keeping the old one
assert.equal(picked([alsa, usb, speaker, sink(buds.name, {}, false)], 44000), "retry");
assert.equal(picked([alsa, usb, speaker, budsHfp], 45000), null);
assert.equal(picked([alsa, usb, speaker], 46000), null);
assert.equal(picked([alsa, usb, speaker, budsHfp], 48000), buds.name);   // same profile as last seen: a reconnect
console.log("bt autoswitch: ok");
