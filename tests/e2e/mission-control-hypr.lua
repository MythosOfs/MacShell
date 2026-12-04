-- Mission Control e2e: 3 headless outputs at Leon's refresh rates, his layer + workspace animations
hl.monitor({ output = "DP-1", mode = "2560x1440@170", position = "0x0",    scale = 1 })
hl.monitor({ output = "DP-2", mode = "2560x1440@360", position = "2560x0", scale = 1 })
hl.monitor({ output = "DP-3", mode = "2560x1440@144", position = "5120x0", scale = 1 })
hl.monitor({ output = "WAYLAND-1", disabled = true })
hl.workspace_rule({ workspace = "1", monitor = "DP-1", default = true })
hl.workspace_rule({ workspace = "2", monitor = "DP-2", default = true })
hl.workspace_rule({ workspace = "3", monitor = "DP-3", default = true })
hl.workspace_rule({ workspace = "4", monitor = "DP-2" })
hl.config({
    xwayland = { enabled = false },
    misc = { disable_hyprland_logo = true, disable_splash_rendering = true },
    general = { gaps_in = 5, gaps_out = 20, border_size = 2 },
    decoration = { rounding = 10, rounding_power = 2, shadow = { enabled = true, range = 4, render_power = 3, color = 0xee1a1a1a } },
})
hl.curve("easeOutQuint", { type = "bezier", points = { {0.23, 1}, {0.32, 1} } })
hl.curve("almostLinear", { type = "bezier", points = { {0.5, 0.5}, {0.75, 1} } })
hl.curve("linear", { type = "bezier", points = { {0, 0}, {1, 1} } })
hl.animation({ leaf = "layers",        enabled = true, speed = 3.81, bezier = "easeOutQuint" })
hl.animation({ leaf = "layersIn",      enabled = true, speed = 4,    bezier = "easeOutQuint", style = "fade" })
hl.animation({ leaf = "layersOut",     enabled = true, speed = 1.5,  bezier = "linear",       style = "fade" })
hl.animation({ leaf = "fadeLayersIn",  enabled = true, speed = 1.79, bezier = "almostLinear" })
hl.animation({ leaf = "fadeLayersOut", enabled = true, speed = 1.39, bezier = "almostLinear" })
hl.animation({ leaf = "workspaces",    enabled = true, speed = 1.94, bezier = "almostLinear", style = "fade" })
hl.animation({ leaf = "workspacesIn",  enabled = true, speed = 1.21, bezier = "almostLinear", style = "fade" })
hl.animation({ leaf = "workspacesOut", enabled = true, speed = 1.94, bezier = "almostLinear", style = "fade" })
