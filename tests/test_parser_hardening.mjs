import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const qml = readFileSync(new URL("../MacShell/MacBarHubBackend.qml", import.meta.url), "utf8");

function extractFunction(name) {
    const at = qml.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `${name} missing in MacBarHubBackend.qml`);
    const open = qml.indexOf("{", at);
    let end = open + 1;
    for (let depth = 1; depth > 0; end++) depth += qml[end] === "{" ? 1 : qml[end] === "}" ? -1 : 0;
    return qml.slice(at, end);
}

const Units = new Function(readFileSync(new URL("../shared/Units.js", import.meta.url), "utf8").replace(".pragma library", "")
    + "\nreturn { size, rate, decimals };")();
const parseSrc = extractFunction("parseSysRes");

function makeContext() {
    return {
        _cpuPrev: { idle: 0, total: 0 },
        _gpuPrev: { time: 0, rc6: 0 },
        _netPrev: { time: 0, rx: 0, tx: 0 },
        cpuUsage: 0,
        ramUsage: 0,
        ramUsedGb: 0,
        ramTotalGb: 0,
        diskUsage: 0,
        diskUsedGb: 0,
        diskFreeGb: 0,
        diskTotalGb: 0,
        cpuTemp: 0,
        hasTemp: false,
        gpuUsage: 0,
        hasGpu: false,
        netSpeed: "0 B/s",
        netDownSpeed: "0 B/s",
        netUpSpeed: "0 B/s"
    };
}

function parserFor(ctx) {
    return new Function("barCtx", "Units", "Qt", `return (${parseSrc});`)(ctx, Units, { locale: () => ({ decimalPoint: "," }) });
}

{
    const ctx = makeContext();
    const parse = parserFor(ctx);
    parse("cpu 1000 0 500 8000 100 0 0 0 400 0");
    parse("cpu 1500 0 700 8500 100 0 0 0 1000 0");
    assert.equal(ctx.cpuUsage, 58, "guest ticks are already inside user/nice and must not inflate total");
}

{
    const ctx = makeContext();
    const parse = parserFor(ctx);
    const realNow = Date.now;
    let now = 1000;
    try {
        Date.now = () => now;
        parse("NET:1000:1000");
        now = 2000;
        parse("NET:3000:2000");
        assert.equal(ctx.netSpeed, "3 KB/s");
        now = 3000;
        parse("NET:0:0");
        assert.equal(ctx.netSpeed, "0 B/s");
        assert.equal(ctx.netDownSpeed, "0 B/s");
        assert.equal(ctx.netUpSpeed, "0 B/s");
        now = 4000;
        parse("NET:0:512");
        assert.equal(ctx.netDownSpeed, "0 B/s");
        assert.equal(ctx.netUpSpeed, "512 B/s");
        assert.equal(ctx.netSpeed, "512 B/s");
        now = 5000;
        parse("NET:1572864:512");
        assert.equal(ctx.netDownSpeed, "1,5 MB/s", "the speed uses the locale's decimal separator");
    } finally {
        Date.now = realNow;
    }
}

{
    const ctx = makeContext();
    const parse = parserFor(ctx);
    parse("TEMP:45");
    assert.equal(ctx.cpuTemp, 45);
    assert.equal(ctx.hasTemp, true);
    parse("TEMP:0");
    assert.equal(ctx.cpuTemp, 0);
    assert.equal(ctx.hasTemp, false);
    ctx.cpuTemp = 45;
    ctx.hasTemp = true;
    parse("TEMP:250");
    assert.equal(ctx.cpuTemp, 0);
    assert.equal(ctx.hasTemp, false);
}

console.log("test_parser_hardening: ok");
