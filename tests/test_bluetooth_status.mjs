// Runs the Bluetooth device mapping used by MacBar.qml.   node tests/test_bluetooth_status.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const src = readFileSync(new URL("../MacShell/BluetoothModel.js", import.meta.url), "utf8")
    .replace(/^\s*\.pragma\s+library\s*/m, "");
const BM = new Function(`${src}\nreturn { entries, connectedCount, connectedName };`)();
const iconFor = () => "bluetooth";

const devices = [
    { address: "AA:AA", name: "Speaker", connected: false, paired: true, bonded: true, batteryAvailable: false, battery: 0 },
    { address: "BB:BB", name: "Buds", connected: true, paired: false, bonded: true, batteryAvailable: true, battery: 80 },
    { address: "CC:CC", name: " ", deviceName: "CC:CC", connected: false, paired: false, bonded: false, batteryAvailable: false, battery: 0 },
];

assert.equal(BM.connectedCount(devices), 1);
assert.equal(BM.connectedName(devices), "Buds");
assert.deepEqual(BM.entries(devices, iconFor).map(d => [d.mac, d.name, d.connected, d.paired, d.bat]), [
    ["BB:BB", "Buds", true, true, "80"],        // connected first, bonded counts as paired
    ["AA:AA", "Speaker", false, true, ""],
    ["CC:CC", "CC:CC", false, false, ""],       // blank alias falls back to the device name/address
]);

// bluetoothd stopped: the service model is empty
assert.equal(BM.connectedCount([]), 0);
assert.equal(BM.connectedName([]), "");
assert.deepEqual(BM.entries([], iconFor), []);
console.log("ok");
