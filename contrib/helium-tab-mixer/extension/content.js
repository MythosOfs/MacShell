// MacShell Tab Mixer, isolated world: carries the tab's volume between the service worker and page-hook.js (MAIN world).
// It stays silent until the page actually plays something, so ordinary pages never wake the service worker.
(() => {
    "use strict";
    if (globalThis.__macshellTabMixer) return;
    globalThis.__macshellTabMixer = true;
    let known = false;
    let asking = false;
    let retryTimer = null;
    let retries = 0;
    const toPage = v => document.dispatchEvent(new CustomEvent("macshell-tabmixer:volume", { detail: v / 100 }));
    const cancelRetry = () => {
        if (retryTimer !== null) { clearTimeout(retryTimer); retryTimer = null; }
    };
    const requestVolume = () => {
        if (known || asking) return;
        asking = true;
        try {
            chrome.runtime.sendMessage({ type: "macshell-get-volume" })
                .then(v => {
                    asking = false;
                    known = true;
                    retries = 0;
                    cancelRetry();
                    if (typeof v === "number" && v !== 100) toPage(v);
                })
                .catch(() => {
                    asking = false;
                    if (retryTimer === null && retries < 3) {
                        const delay = 1000 * Math.pow(2, retries);
                        retries++;
                        retryTimer = setTimeout(() => { retryTimer = null; requestVolume(); }, delay);
                    }
                });
        } catch (e) {
            asking = false;
            if (retryTimer === null && retries < 3) {
                const delay = 1000 * Math.pow(2, retries);
                retries++;
                retryTimer = setTimeout(() => { retryTimer = null; requestVolume(); }, delay);
            }
        }
    };
    chrome.runtime.onMessage.addListener(msg => {
        if (msg && msg.type === "macshell-volume" && typeof msg.volume === "number") {
            known = true;
            retries = 0;
            cancelRetry();
            toPage(msg.volume);
        }
    });
    document.addEventListener("macshell-tabmixer:need", () => {
        if (known || asking || retryTimer !== null) return;
        requestVolume();
    });
})();
