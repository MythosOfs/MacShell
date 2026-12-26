// MacShell Tab Mixer, isolated world: carries the tab's volume between the service worker and page-hook.js (MAIN world).
// It stays silent until the page actually plays something, so ordinary pages never wake the service worker.
(() => {
    "use strict";
    if (globalThis.__macshellTabMixer) return;
    globalThis.__macshellTabMixer = true;
    let known = false;
    let asking = false;
    const toPage = v => document.dispatchEvent(new CustomEvent("macshell-tabmixer:volume", { detail: v / 100 }));
    chrome.runtime.onMessage.addListener(msg => {
        if (msg && msg.type === "macshell-volume" && typeof msg.volume === "number") { known = true; toPage(msg.volume); }
    });
    document.addEventListener("macshell-tabmixer:need", () => {
        if (known || asking) return;
        asking = true;
        try {
            chrome.runtime.sendMessage({ type: "macshell-get-volume" })
                .then(v => {
                    asking = false;
                    known = true;
                    if (typeof v === "number" && v !== 100) toPage(v);
                })
                .catch(() => { asking = false; });
        } catch (e) { asking = false; }
    });
})();
