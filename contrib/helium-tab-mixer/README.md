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
