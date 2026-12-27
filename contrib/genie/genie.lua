-- Genie minimize for MacShell. Add to hyprland.lua:  dofile(os.getenv("HOME") .. "/.config/hypr/genie.lua")
local HOME = os.getenv("HOME")

-- hyprglass (BSD-3, https://github.com/shlok-shinde/hyprglass) built for your Hyprland version, see README.md
local plugin = HOME .. "/.local/lib/hyprglass.so"
local f = io.open(plugin, "r")
if f then
    f:close()
    local ok, loaded = false, false
    if hl.plugin and hl.plugin.load then
        ok, loaded = pcall(hl.plugin.load, plugin)
    end
    if ok and loaded ~= false then
        -- only the genie is wanted here: no glass effect on transparent windows
        pcall(hl.config, { plugin = { hyprglass = { enabled = false } } })
        hl.bind("SUPER + M",         hl.dsp.exec_cmd(HOME .. "/.local/bin/macshell-genie min"))
        hl.bind("SUPER + SHIFT + M", hl.dsp.exec_cmd(HOME .. "/.local/bin/macshell-genie restore"))
    end
end
