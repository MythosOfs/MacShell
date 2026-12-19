// MacShell Tab Mixer, MAIN world: scales this frame's audio by the tab factor (0..1) without tabCapture.
//  - <video>/<audio>: the `volume` property keeps returning what the page set (its own slider stays right); the element
//    really plays at that value x factor. Elements are picked up when played, when their volume is set, and from the DOM.
//  - WebAudio: connections to a realtime AudioContext's destination go through one GainNode per context.
// Every hook falls back to the original behaviour if anything throws.
(() => {
    "use strict";
    const KEY = Symbol.for("macshell.tabmixer");
    if (window[KEY]) return;
    window[KEY] = true;

    let factor = 1, asked = false;
    const need = () => {
        if (asked) return;
        asked = true;
        document.dispatchEvent(new CustomEvent("macshell-tabmixer:need"));
    };

    // ── media elements ──
    const Media = window.HTMLMediaElement;
    const vdesc = Media && Object.getOwnPropertyDescriptor(Media.prototype, "volume");
    const userVol = new WeakMap();      // element -> volume the page asked for
    const routed = new WeakSet();       // elements routed into a realtime AudioContext (scaled via GainNode only)
    const tracked = new Set();          // WeakRefs of elements we scale
    function track(el) {
        if (userVol.has(el)) return;
        userVol.set(el, vdesc.get.call(el));
        tracked.add(new WeakRef(el));
    }
    function applyTo(el) {
        const u = userVol.get(el);
        const eff = routed.has(el) ? u : u * factor;
        try { vdesc.set.call(el, Math.max(0, Math.min(1, eff))); } catch (e) { /* element gone */ }
    }
    function markRouted(el) {
        if (!vdesc || !Media || !(el instanceof Media)) return;
        track(el);
        routed.add(el);
        applyTo(el);
        need();
    }
    if (vdesc && vdesc.get && vdesc.set) {
        try {
            Object.defineProperty(Media.prototype, "volume", {
                configurable: true,
                enumerable: vdesc.enumerable,
                get() {
                    return userVol.has(this) ? userVol.get(this) : vdesc.get.call(this);
                },
                set(v) {
                    const n = Number(v);
                    if (!(n >= 0 && n <= 1)) { vdesc.set.call(this, v); return; }   // native TypeError / IndexSizeError
                    if (!userVol.has(this)) track(this);
                    userVol.set(this, n);
                    vdesc.set.call(this, routed.has(this) ? n : n * factor);
                },
            });
            const play = Media.prototype.play;
            Media.prototype.play = function () {
                try { track(this); need(); if (factor !== 1) applyTo(this); } catch (e) { /* keep playing */ }
                return play.apply(this, arguments);
            };
            // autoplay and native controls start playback without play()
            document.addEventListener("play", e => {
                const el = e.target;
                if (!(el instanceof Media)) return;
                track(el); need();
                if (factor !== 1) applyTo(el);
            }, true);
        } catch (e) { /* leave media alone */ }
    }

    // ── WebAudio ──
    const masters = new WeakMap();      // AudioContext -> GainNode in front of its destination
    const gains = new Set();            // WeakRefs of those gain nodes
    const Node = window.AudioNode, Dest = window.AudioDestinationNode, Ctx = window.AudioContext;
    if (Node && Dest && Ctx && window.GainNode) {
        try {
            const connect = Node.prototype.connect, disconnect = Node.prototype.disconnect;
            const masterFor = dest => {
                const ctx = dest.context;
                if (!(ctx instanceof Ctx)) return null;    // OfflineAudioContext renders, it does not play
                let g = masters.get(ctx);
                if (!g) {
                    g = new GainNode(ctx, { gain: factor });
                    connect.call(g, dest);
                    masters.set(ctx, g);
                    gains.add(new WeakRef(g));
                    need();
                }
                return g;
            };
            Node.prototype.connect = function (dest, ...rest) {
                let g = null;
                try { if (dest instanceof Dest) g = masterFor(dest); } catch (e) { g = null; }
                if (!g) return connect.call(this, dest, ...rest);
                connect.call(this, g, ...rest);
                return dest;                    // connect() returns its argument; chaining sees the real destination
            };
            Node.prototype.disconnect = function (dest, ...rest) {
                try {
                    if (dest instanceof Dest && masters.has(dest.context))
                        return disconnect.call(this, masters.get(dest.context), ...rest);
                } catch (e) { /* fall through */ }
                return disconnect.apply(this, arguments);
            };
            // BUG-218: media elements routed through WebAudio are scaled by the context's master GainNode,
            // so stop scaling HTMLMediaElement.volume to avoid applying the tab factor twice (e.g. 50% -> 25%).
            if (typeof Ctx.prototype.createMediaElementSource === "function") {
                const createMES = Ctx.prototype.createMediaElementSource;
                Ctx.prototype.createMediaElementSource = function (el) {
                    const node = createMES.apply(this, arguments);
                    try { if (this instanceof Ctx) markRouted(el); } catch (e) { /* keep node */ }
                    return node;
                };
            }
            if (typeof window.MediaElementAudioSourceNode === "function") {
                const OrigMESN = window.MediaElementAudioSourceNode;
                window.MediaElementAudioSourceNode = new Proxy(OrigMESN, {
                    construct(target, args, newTarget) {
                        const node = Reflect.construct(target, args, newTarget);
                        try {
                            const ctx = args && args[0], opts = args && args[1];
                            if (ctx instanceof Ctx && opts && opts.mediaElement) markRouted(opts.mediaElement);
                        } catch (e) { /* keep node */ }
                        return node;
                    },
                });
            }
        } catch (e) { /* leave WebAudio alone */ }
    }

    function setFactor(f) {
        f = Math.max(0, Math.min(1, Number(f)));
        if (!Number.isFinite(f) || f === factor) return;
        factor = f;
        if (vdesc) {
            try { for (const el of document.querySelectorAll("video, audio")) track(el); } catch (e) { /* no DOM yet */ }
            for (const ref of tracked) { const el = ref.deref(); if (el) applyTo(el); else tracked.delete(ref); }
        }
        for (const ref of gains) {
            const g = ref.deref();
            if (!g) { gains.delete(ref); continue; }
            try { g.gain.setTargetAtTime(factor, g.context.currentTime, 0.015); } catch (e) { g.gain.value = factor; }
        }
    }
    document.addEventListener("macshell-tabmixer:volume", e => setFactor(e.detail));
})();
