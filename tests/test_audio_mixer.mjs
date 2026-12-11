// Runs isAppAudioStream + audioAppsFromNodes from MacBar.qml on realistic PipeWire / pw-dump fixtures.
// Usage: node tests/test_audio_mixer.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const qml = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8");

function extractFn(name) {
    const decl = qml.indexOf(`function ${name}(`);
    assert.ok(decl >= 0, `function ${name} not found in MacBar.qml`);
    const bodyStart = qml.indexOf("{", decl) + 1;
    let end = bodyStart;
    for (let depth = 1; depth > 0; end++) {
        depth += qml[end] === "{" ? 1 : qml[end] === "}" ? -1 : 0;
    }
    return qml.slice(decl, end);
}

// Mirror Quickshell's composite PwNodeType bitflags: AudioOutStream and AudioInStream share Audio | Stream bits.
const PwNodeType = {
    Audio: 1,
    Stream: 2,
    Sink: 4,
    Source: 8,
    AudioSink: 1 | 4,
    AudioSource: 1 | 8,
    AudioOutStream: 1 | 2 | 4,
    AudioInStream: 1 | 2 | 8,
};

const build = new Function(
    "PwNodeType",
    `${extractFn("isAppAudioStream")}\n${extractFn("audioAppsFromNodes")}\nreturn { isAppAudioStream, audioAppsFromNodes };`
);
const { isAppAudioStream, audioAppsFromNodes } = build(PwNodeType);

const node = (name, props, opts = {}) => ({
    name,
    description: props["node.description"] || props["media.name"] || name,
    isStream: opts.isStream ?? true,
    isSink: opts.isSink ?? false,
    type: opts.type !== undefined ? opts.type : PwNodeType.AudioOutStream,
    audio: opts.audio === null ? null : { volume: opts.volume ?? 1.0, muted: opts.muted ?? false },
    properties: props,
});

// 1. Live PipeWire fixtures from pw-dump: AutoEQ filter-chains, Broadcast Mic Chain, ALSA split loopbacks, Discord
const zero2Sink = node("zero2-eq-sink", {
    "media.class": "Audio/Sink",
    "node.description": "7Hz Zero 2 (AutoEQ)",
    "node.group": "filter-chain-1260-29",
    "node.link-group": "filter-chain-1260-29",
    "node.virtual": "true",
}, { isStream: false, isSink: true, type: PwNodeType.AudioSink });

const zero2Playback = node("zero2-eq-playback", {
    "media.class": "Stream/Output/Audio",
    "media.name": "7Hz Zero 2 (AutoEQ)",
    "node.description": "7Hz Zero 2 (AutoEQ)",
    "node.group": "filter-chain-1260-29",
    "node.link-group": "filter-chain-1260-29",
    "node.passive": "true",
    "node.virtual": "true",
    "stream.is-live": "true",
    "target.object": "alsa_output.usb-Focusrite_Scarlett_Solo_USB-00.HiFi__Line__sink",
});

const dt770Playback = node("dt770-eq-playback", {
    "media.class": "Stream/Output/Audio",
    "media.name": "DT 770 Pro (AutoEQ)",
    "node.description": "DT 770 Pro (AutoEQ)",
    "node.group": "filter-chain-1260-30",
    "node.link-group": "filter-chain-1260-30",
    "node.passive": "true",
    "node.virtual": "true",
});

const broadcastMicCapture = node("broadcast-mic-capture", {
    "media.class": "Stream/Input/Audio",
    "media.name": "Broadcast Microphone Chain",
    "node.description": "Broadcast Microphone Chain",
    "node.group": "filter-chain-1260-31",
    "node.link-group": "filter-chain-1260-31",
    "node.passive": "true",
    "node.virtual": "true",
}, { type: PwNodeType.AudioInStream });

const alsaMicSplit = node("alsa_input.usb-Focusrite_Scarlett_Solo_USB.HiFi__Mic1__source.split", {
    "media.class": "Stream/Input/Audio/Internal",
    "node.group": "loopback-1261-16",
    "node.link-group": "loopback-1261-16",
    "node.passive": "true",
    "node.virtual": "true",
}, { type: PwNodeType.AudioInStream });

const discordPlayback = node("discord-playback", {
    "application.name": "Discord",
    "media.category": "Playback",
    "media.class": "Stream/Output/Audio",
    "media.name": "Discord playback",
    "media.type": "Audio",
    "stream.is-live": "true",
}, { volume: 1.0 });

const discordCapture = node("discord-capture", {
    "application.name": "Discord",
    "media.category": "Capture",
    "media.class": "Stream/Input/Audio",
    "media.name": "Discord capture",
    "media.type": "Audio",
}, { type: PwNodeType.AudioInStream, volume: 0.2 });

const appsLive = audioAppsFromNodes([
    zero2Sink,
    zero2Playback,
    dt770Playback,
    broadcastMicCapture,
    alsaMicSplit,
    discordPlayback,
    discordCapture,
]);

assert.deepEqual(appsLive.map(a => a.name), ["Discord"]);
assert.equal(appsLive[0].nodes.length, 1, "Discord capture stream must not merge into playback group");
assert.equal(appsLive[0].volume, 1.0, "Discord playback volume must not average with capture stream");

// 2. Other internal PipeWire plumbing (pw-loopback, EasyEffects, combine-stream, echo-cancel, internal, monitor, test)
const internalNodes = [
    node("spatial-360-playback", {
        "application.name": "pw-loopback",
        "media.class": "Stream/Output/Audio",
        "node.link-group": "loopback-9001-1",
        "node.group": "loopback-9001-1",
    }),
    node("easyeffects-sink-out", {
        "application.name": "EasyEffects",
        "media.class": "Stream/Output/Audio",
        "node.link-group": "filter-chain-42-1",
    }),
    node("combine-out", {
        "media.class": "Stream/Output/Audio",
        "node.group": "combine-stream-1234-0",
    }),
    node("echo-cancel-out", {
        "media.class": "Stream/Output/Audio",
        "node.group": "echo-cancel-1234-0",
    }),
    node("internal-out", {
        "media.class": "Stream/Output/Audio/Internal",
        "node.description": "Internal Output",
    }),
    node("pavucontrol-peak", {
        "application.name": "Peak Detect",
        "media.class": "Stream/Output/Audio",
    }),
    node("monitor-stream", {
        "application.name": "OBS",
        "media.class": "Stream/Output/Audio",
        "stream.monitor": "true",
    }),
    node("virtual-no-app", {
        "media.class": "Stream/Output/Audio",
        "node.description": "Custom Virtual Output",
        "node.virtual": true,
    }),
    node("passive-no-app", {
        "media.class": "Stream/Output/Audio",
        "node.description": "Passive Graph Node",
        "node.passive": "true",
    }),
    node("speaker-test", {
        "application.name": "speaker-test",
        "media.class": "Stream/Output/Audio",
        "media.role": "Test",
    }),
];

for (const n of internalNodes) {
    assert.equal(isAppAudioStream(n), false, `expected internal node ${n.name} to be excluded`);
}

// 3. Composite PwNodeType bitmask check when media.class is absent
const inStreamNoClass = node("mic-no-class", { "application.name": "Discord" }, { type: PwNodeType.AudioInStream });
const outStreamNoClass = node("out-no-class", { "application.name": "mpv" }, { type: PwNodeType.AudioOutStream });
assert.equal(isAppAudioStream(inStreamNoClass), false, "AudioInStream must not match AudioOutStream via shared bits");
assert.equal(isAppAudioStream(outStreamNoClass), true, "AudioOutStream without media.class must still pass");

// 4. Real applications: Helium (2 streams grouped), Chromium, Firefox, mpv, Spotify, Tidal, Proton game, E2E null-sink Helium
const realApps = audioAppsFromNodes([
    node("helium-tab-1", {
        "application.name": "Helium",
        "application.process.binary": "helium",
        "application.process.id": "5920",
        "media.class": "Stream/Output/Audio",
    }, { volume: 0.8 }),
    node("helium-tab-2", {
        "application.name": "Helium",
        "application.process.binary": "helium",
        "application.process.id": "5920",
        "media.class": "Stream/Output/Audio",
    }, { volume: 0.4 }),
    node("firefox-playback", {
        "application.name": "Firefox",
        "application.process.binary": "firefox",
        "media.class": "Stream/Output/Audio",
    }, { volume: 0.7 }),
    node("mpv-playback", {
        "application.name": "mpv",
        "application.process.binary": "mpv",
        "media.class": "Stream/Output/Audio",
    }, { volume: 0.9 }),
    node("spotify-playback", {
        "application.name": "Spotify",
        "application.process.binary": "spotify",
        "media.class": "Stream/Output/Audio",
    }, { volume: 0.6 }),
    node("proton-game", {
        "application.name": "Cyberpunk 2077",
        "application.process.binary": "wine64-preloader",
        "media.class": "Stream/Output/Audio",
    }, { volume: 0.5 }),
]);

assert.deepEqual(realApps.map(a => a.name), ["Cyberpunk 2077", "Firefox", "Helium", "mpv", "Spotify"]);
const helium = realApps.find(a => a.name === "Helium");
assert.equal(helium.key, "helium");
assert.equal(helium.nodes.length, 2);
assert.ok(Math.abs(helium.volume - 0.6) < 1e-9);

// E2E test harness fake stream (support.null-audio-sink sets node.virtual=true, but has application.name + binary)
const e2eHelium = node("helium", {
    "media.class": "Stream/Output/Audio",
    "application.name": "Helium",
    "application.process.binary": "helium",
    "node.virtual": true,
});
assert.equal(isAppAudioStream(e2eHelium), true, "E2E mock app stream with application.* must pass");

console.log("audio mixer tests: ok");
