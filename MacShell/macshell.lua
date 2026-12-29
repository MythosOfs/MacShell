-- >>> MacShell module (added by install.sh) >>>
-- autostart (remove other bars / docks / notification daemons first).
-- install.sh adds this for you; macshell-start waits for the compositor and restarts the shell if it crashes.
hl.on("hyprland.start", function()
    hl.exec_cmd("awww-daemon")
    -- Install/update Hypridle's before_sleep_cmd hook (lid close is covered when it suspends).
    hl.exec_cmd("sh ~/.config/quickshell/MacLock/enable-sleep-lock.sh || notify-send -a MacShell 'Lock on sleep' 'enable-sleep-lock.sh failed'")
    hl.exec_cmd("sh ~/.local/bin/macshell-start")
end)
-- The Settings window floats and centres itself: the shell registers its own window rule at start-up, so this file needs none.

-- keybinds (the name after -c is the config folder name, case-sensitive)
local qs = "qs -c MacShell ipc call "
-- The shell listens for these events on Hyprland's own socket: no `qs` process has to start first, so a panel opens about 20 ms sooner.
local function act(a) return hl.dsp.event("macshell " .. a) end

hl.bind("SUPER + Z",          act("settings toggle"))
hl.bind("SUPER + V",          act("spotlight clipboard"))
hl.bind("SUPER + period",     act("spotlight emoji"))
hl.bind("SUPER + Space",      act("spotlight toggle"))
hl.bind("SUPER + X",          hl.dsp.exec_cmd("bash ~/.config/quickshell/MacShell/assets/quicklook-clipboard.sh"))  -- Quick Look: the copied file, path or picture
-- Talk to Shell AI: press, speak, press again (or Return) to send. Not bound by default; take a free key:
-- hl.bind("SUPER + A",       act("spotlight voice"))
-- Hold to talk needs a key without modifiers, so that the release always arrives:
-- hl.bind("F9",              act("spotlight voiceStart"))
-- hl.bind("F9",              act("spotlight voiceStop"), { release = true })
hl.bind("ALT + Tab",          act("switcher next"))
hl.bind("CTRL + ALT + W",     act("wallpapers toggle"))
hl.bind("PRINT",              act("screenshot region"))
hl.bind("CTRL + F2",          act("menubar focus"))   -- macOS: move focus to the menu bar
hl.bind("SUPER + CTRL + I",   hl.dsp.exec_cmd(qs .. "iphone control"))  -- PC -> iPhone Control (Settings › Sharing); Ctrl+Alt+Esc gives it back

-- Hardware keys (laptop buttons too): volume, mute, brightness, media. MacShell handles them itself and shows its
-- on-screen display. If the shell is not running, wpctl / brightnessctl do the work instead.
-- "locked" keeps the keys working on the lock screen. Any earlier bind on the same key is dropped first, so a key never fires twice.
local function hw(action, fallback)
    return "sh -c '" .. qs .. "hardware " .. action .. " >/dev/null 2>&1 || { " .. fallback .. "; }'"
end
local hwkeys = {
    { "XF86AudioRaiseVolume",  hw("volumeUp",       "wpctl set-volume -l 1 @DEFAULT_AUDIO_SINK@ 5%+"),   true  },
    { "XF86AudioLowerVolume",  hw("volumeDown",     "wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%-"),        true  },
    { "XF86AudioMute",         hw("mute",           "wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle"),       false },
    { "XF86AudioMicMute",      hw("micMute",        "wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle"),     false },
    { "XF86MonBrightnessUp",   hw("brightnessUp",   "brightnessctl -q -c backlight set 5%+ 2>/dev/null || ddcutil --sleep-multiplier 1.5 --maxtries 1 setvcp 10 + 5"),   true  },
    { "XF86MonBrightnessDown", hw("brightnessDown", "brightnessctl -q -n1 -c backlight set 5%- 2>/dev/null || ddcutil --sleep-multiplier 1.5 --maxtries 1 setvcp 10 - 5"), true  },
    { "XF86KbdBrightnessUp",   hw("kbdBrightnessUp",   "brightnessctl -q -d \"*kbd_backlight*\" set 10%+"), true  },
    { "XF86KbdBrightnessDown", hw("kbdBrightnessDown", "brightnessctl -q -d \"*kbd_backlight*\" set 10%-"), true  },
    { "XF86AudioPlay",         "playerctl play-pause",                                                   false },
    { "XF86AudioPause",        "playerctl pause",                                                        false },
    { "XF86AudioNext",         "playerctl next",                                                         false },
    { "XF86AudioPrev",         "playerctl previous",                                                     false },
}
for _, k in ipairs(hwkeys) do
    pcall(hl.unbind, k[1])
    hl.bind(k[1], hl.dsp.exec_cmd(k[2]), { locked = true, repeating = k[3] })
end
-- Caps Lock OSD: a non-consuming bind on release (the key still toggles Caps Lock as usual); the shell then reads the new state.
-- ignore_mods: on release the Lock modifier is already part of the mod mask, an exact-mods bind would never match.
hl.bind("Caps_Lock", hl.dsp.exec_cmd(hw("capsLock", "true")), { locked = true, release = true, non_consuming = true, ignore_mods = true })

-- MacLock (lock screen)
hl.bind("SUPER + L",          hl.dsp.exec_cmd("sh ~/.config/quickshell/MacLock/lock-via-ipc.sh"))
-- <<< MacShell module <<<
