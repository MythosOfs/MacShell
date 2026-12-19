# Helium Tab Mixer

Per-tab volume for Helium (or any Chromium browser) in MacShell's sound popover. The Helium row under "Apps" gets a
chevron with the number of tabs that play sound. Unfolded, each tab has its favicon, title, a mute button and a
0–100 % slider.

- `extension/`: MV3 extension. It watches audible tabs, mutes them with `chrome.tabs.update` and scales volume inside
  the page: `<video>`/`<audio>` and WebAudio, in every frame. It uses no `tabCapture`, so you get no "sharing this tab"
  bar. Favicons come from the browser's own favicon cache, so the shell never loads anything from the network.
- `helium-audio-bridge.py`: native-messaging host (python3, stdlib only). The browser starts it. It serves
  `$XDG_RUNTIME_DIR/macshell-helium-audio.sock` (mode 0600, newline-delimited JSON) and removes the socket when the
  browser exits.
- MacShell connects only while a popover is open and Helium is playing audio.

## Install

```sh
contrib/helium-tab-mixer/install-native-host.sh --dry-run   # shows what it would write
contrib/helium-tab-mixer/install-native-host.sh
```

This copies the bridge to `~/.local/share/macshell/helium-tab-mixer/`. It also writes
`~/.config/net.imput.helium/NativeMessagingHosts/dev.macshell.helium_audio.json`. For another Chromium browser, pass
`--browser-dir ~/.config/chromium`.

Then, in Helium:

1. Open `chrome://extensions` and turn on Developer mode.
2. Click "Load unpacked" and choose `contrib/helium-tab-mixer/extension`.

The extension ID is fixed (`ioicngjbcdggipekiidbacflejofojca`, from the `key` in `manifest.json`), so the host
manifest already allows it. Tabs that were open before you installed get the volume hook the first time you move
their slider. To uninstall, run `install-native-host.sh --uninstall` and remove the extension.

## Limits

- Volume reaches `<video>`/`<audio>` and WebAudio in the page and all its frames. It does not reach sound that plays
  on pages extensions may not touch, such as `chrome://` pages and the Web Store. Muting works on every tab.
- A tab stays in the list after it goes quiet if it is muted or below 100 %, so its row doesn't disappear while you
  use it.

## Ladybird (2026.51.1+)

Ladybird 2026.51.1 supports WebExtensions (`tabs`, `scripting` with `world: "MAIN"`, `storage.session`,
`content_scripts`, `background.scripts`), but differs from Chromium in three ways:

1. **No Native Messaging**: `runtime.connectNative` is unimplemented (`api.rs` always returns host-not-found because
   Ladybird starts no external program for an extension). Instead, `ladybird-audio-bridge.py` bridges an authenticated
   loopback WebSocket (`ws://127.0.0.1:<port>/ws?token=<hex>`, requiring `Origin: moz-extension://...`) to the exact
   same `$XDG_RUNTIME_DIR/macshell-helium-audio.sock` (mode `0600`) Unix socket protocol.
2. **MV3 background & CSP**: `background.service_worker` is rejected, so `ladybird/manifest.json` uses
   `background.scripts` with `browser_specific_settings.gecko.id` and omits Chromium-only keys (`key`,
   `minimum_chrome_version`, `favicon`). Its `content_security_policy.extension_pages` drops MV3's default
   `upgrade-insecure-requests` (which otherwise upgrades `http://127.0.0.1` to `https://`) and restricts `connect-src`
   strictly to `http://127.0.0.1:* ws://127.0.0.1:*`.
3. **Favicons**: Ladybird has no `/_favicon/` cache endpoint. To keep the zero-outbound-network guarantee,
   `ladybird/background.js` forwards only inline raster `data:image/...;base64,...` favicons and sends `""` otherwise
   (MacShell shows its globe glyph).

### Stage and activate for Ladybird

```sh
contrib/helium-tab-mixer/install-ladybird-bridge.sh --dry-run
contrib/helium-tab-mixer/install-ladybird-bridge.sh --write-systemd
```

This copies `helium-audio-bridge.py` and `ladybird-audio-bridge.py` to `~/.local/share/macshell/ladybird-tab-mixer/`,
creates a mode-0600 shared token at `~/.config/macshell/ladybird-tab-mixer/token`, stages a self-contained unpacked
extension at `~/.local/share/macshell/ladybird-tab-mixer/extension/` (combining `ladybird/` with the shared
`extension/content.js` and `extension/page-hook.js` plus a mode-0600 `ladybird-config.js`), and writes
`~/.config/systemd/user/macshell-ladybird-audio.service` (without enabling it).

To enable the bridge and load the unsigned extension in Ladybird:

```sh
systemctl --user daemon-reload
systemctl --user enable --now macshell-ladybird-audio.service
ladybird --load-extension ~/.local/share/macshell/ladybird-tab-mixer/extension
```

For launcher integration, copy `/usr/share/applications/org.ladybird.Ladybird.desktop` to
`~/.local/share/applications/org.ladybird.Ladybird.desktop` and append
`--load-extension /home/<user>/.local/share/macshell/ladybird-tab-mixer/extension` to `Exec=`. Note that Ladybird's
single-instance guard ignores `--load-extension` if a browser is already running on the same profile.

**Shell-side note**: `MacShell/MacBar.qml` (`heliumAppKey`) currently matches `"helium"` and `"chromium"` audio
streams; adding `"ladybird"` as a fallback match (and similarly in `spotlight_providers_core.py`) lets MacShell unfold
the Ladybird row automatically once both are merged.
