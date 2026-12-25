/* Test-only virtual pointer + keyboard for tests/e2e_interactive_hyprland.py.
   Talks only to the compositor named by WAYLAND_DISPLAY, which the harness sets to an absolute socket path inside its own
   private XDG_RUNTIME_DIR (never uinput, never the user's session). It refuses relative names and any socket outside
   $VINPUT_ROOT so a mis-set environment cannot reach the live desktop.
   Usage: vinput <layout_w> <layout_h>   then one command per line on stdin, "ok <ms>" (or "err ...") per command:
     move X Y | down [l|r|m] | up [l|r|m] | click [l|r|m] | scroll N | scrollpx DY
     hold MS SPEC | key SPEC     SPEC = [ctrl+][shift+][alt+][super+]<keysym name>, e.g. Escape, Down, super+space, ctrl+a
     type TEXT    UTF-8 text; every character gets its own keycode in a generated keymap (like wtype)
     delay MS     gap between typed characters (default 12)
     sync         roundtrip only */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <time.h>
#include <sys/mman.h>
#include <wayland-client.h>
#include <xkbcommon/xkbcommon.h>
#include "vp.h"
#include "vk.h"

static struct zwlr_virtual_pointer_manager_v1 *pmgr;
static struct zwp_virtual_keyboard_manager_v1 *kmgr;
static struct wl_seat *seat;
static struct wl_display *dpy;
static struct zwp_virtual_keyboard_v1 *kb;

static void reg(void *d, struct wl_registry *r, uint32_t n, const char *i, uint32_t v) {
    (void)d; (void)v;
    if (!strcmp(i, zwlr_virtual_pointer_manager_v1_interface.name)) pmgr = wl_registry_bind(r, n, &zwlr_virtual_pointer_manager_v1_interface, 1);
    else if (!strcmp(i, zwp_virtual_keyboard_manager_v1_interface.name)) kmgr = wl_registry_bind(r, n, &zwp_virtual_keyboard_manager_v1_interface, 1);
    else if (!strcmp(i, wl_seat_interface.name) && !seat) seat = wl_registry_bind(r, n, &wl_seat_interface, 1);
}
static void rem(void *d, struct wl_registry *r, uint32_t n) { (void)d; (void)r; (void)n; }
static const struct wl_registry_listener rl = { reg, rem };

static uint32_t now_ms(void) {
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint32_t)(ts.tv_sec * 1000 + ts.tv_nsec / 1000000);
}

/* keymap: every key has its real evdev code where it has one (Hyprland matches key binds through its own default-layout
   translation of the keycode, so Super+Space only fires when "space" sits on evdev 57); characters without a US key
   get codes from 0x200 upward, which no layout binds. */
#define MAXSYMS 512
static xkb_keysym_t syms[MAXSYMS];
static uint32_t codes[MAXSYMS];
static int nsyms;
static uint32_t next_free = 0x200;
enum { K_SHIFT, K_CTRL, K_ALT, K_SUPER };
static const struct { xkb_keysym_t sym; uint32_t code; } EVDEV[] = {
    { XKB_KEY_Shift_L, 42 }, { XKB_KEY_Control_L, 29 }, { XKB_KEY_Alt_L, 56 }, { XKB_KEY_Super_L, 125 },
    { XKB_KEY_Escape, 1 }, { XKB_KEY_Return, 28 }, { XKB_KEY_Tab, 15 }, { XKB_KEY_BackSpace, 14 }, { XKB_KEY_space, 57 },
    { XKB_KEY_Up, 103 }, { XKB_KEY_Down, 108 }, { XKB_KEY_Left, 105 }, { XKB_KEY_Right, 106 }, { XKB_KEY_Home, 102 },
    { XKB_KEY_End, 107 }, { XKB_KEY_Delete, 111 }, { XKB_KEY_Page_Up, 104 }, { XKB_KEY_Page_Down, 109 },
    { XKB_KEY_F1, 59 }, { XKB_KEY_F2, 60 }, { XKB_KEY_F3, 61 }, { XKB_KEY_F4, 62 }, { XKB_KEY_F5, 63 }, { XKB_KEY_F6, 64 },
    { XKB_KEY_F7, 65 }, { XKB_KEY_F8, 66 }, { XKB_KEY_F9, 67 }, { XKB_KEY_F10, 68 }, { XKB_KEY_F11, 87 }, { XKB_KEY_F12, 88 },
    { XKB_KEY_F24, 194 }, { XKB_KEY_XF86AudioRaiseVolume, 115 }, { XKB_KEY_XF86AudioLowerVolume, 114 },
    { XKB_KEY_XF86AudioMute, 113 }, { XKB_KEY_XF86MonBrightnessUp, 225 }, { XKB_KEY_XF86MonBrightnessDown, 224 },
    { XKB_KEY_a, 30 }, { XKB_KEY_b, 48 }, { XKB_KEY_c, 46 }, { XKB_KEY_d, 32 }, { XKB_KEY_e, 18 }, { XKB_KEY_f, 33 },
    { XKB_KEY_g, 34 }, { XKB_KEY_h, 35 }, { XKB_KEY_i, 23 }, { XKB_KEY_j, 36 }, { XKB_KEY_k, 37 }, { XKB_KEY_l, 38 },
    { XKB_KEY_m, 50 }, { XKB_KEY_n, 49 }, { XKB_KEY_o, 24 }, { XKB_KEY_p, 25 }, { XKB_KEY_q, 16 }, { XKB_KEY_r, 19 },
    { XKB_KEY_s, 31 }, { XKB_KEY_t, 20 }, { XKB_KEY_u, 22 }, { XKB_KEY_v, 47 }, { XKB_KEY_w, 17 }, { XKB_KEY_x, 45 },
    { XKB_KEY_y, 21 }, { XKB_KEY_z, 44 }, { XKB_KEY_1, 2 }, { XKB_KEY_2, 3 }, { XKB_KEY_3, 4 }, { XKB_KEY_4, 5 },
    { XKB_KEY_5, 6 }, { XKB_KEY_6, 7 }, { XKB_KEY_7, 8 }, { XKB_KEY_8, 9 }, { XKB_KEY_9, 10 }, { XKB_KEY_0, 11 },
};

static int sym_index(xkb_keysym_t s, int *added) {
    for (int i = 0; i < nsyms; i++) if (syms[i] == s) return i;
    if (nsyms >= MAXSYMS) return -1;
    uint32_t code = 0;
    for (unsigned k = 0; k < sizeof EVDEV / sizeof EVDEV[0]; k++) if (EVDEV[k].sym == s) code = EVDEV[k].code;
    if (!code) code = next_free++;
    syms[nsyms] = s; codes[nsyms] = code; *added = 1;
    return nsyms++;
}

static int upload_keymap(void) {
    size_t cap = 4096 + (size_t)nsyms * 96, len = 0;
    char *km = malloc(cap), name[64];
    if (!km) return -1;
    uint32_t maxc = 8;
    for (int i = 0; i < nsyms; i++) if (codes[i] + 8 > maxc) maxc = codes[i] + 8;
    len += snprintf(km + len, cap - len, "xkb_keymap {\nxkb_keycodes \"(unnamed)\" {\nminimum = 8;\nmaximum = %u;\n", maxc + 1);
    for (int i = 0; i < nsyms; i++) len += snprintf(km + len, cap - len, "<K%d> = %u;\n", i, codes[i] + 8);
    len += snprintf(km + len, cap - len, "};\nxkb_types \"(unnamed)\" { include \"complete\" };\n"
                    "xkb_compatibility \"(unnamed)\" { include \"complete\" };\nxkb_symbols \"(unnamed)\" {\n");
    for (int i = 0; i < nsyms; i++) {
        xkb_keysym_get_name(syms[i], name, sizeof name);
        len += snprintf(km + len, cap - len, "key <K%d> {[ %s ]};\n", i, name);
    }
    len += snprintf(km + len, cap - len, "modifier_map Shift { <K%d> };\nmodifier_map Control { <K%d> };\n"
                    "modifier_map Mod1 { <K%d> };\nmodifier_map Mod4 { <K%d> };\n};\n};\n", K_SHIFT, K_CTRL, K_ALT, K_SUPER);
    int fd = memfd_create("vinput-keymap", MFD_CLOEXEC);
    if (fd < 0 || write(fd, km, len + 1) != (ssize_t)(len + 1)) { free(km); return -1; }
    zwp_virtual_keyboard_v1_keymap(kb, WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1, fd, (uint32_t)(len + 1));
    close(fd); free(km);
    wl_display_roundtrip(dpy);
    return 0;
}

static void key_ev(int idx, int down) { zwp_virtual_keyboard_v1_key(kb, now_ms(), codes[idx], down); }
static uint32_t modmask(int m) { return (m & 1 ? 1u : 0) | (m & 2 ? 4u : 0) | (m & 4 ? 8u : 0) | (m & 8 ? 64u : 0); }

static int do_key(char *spec, int hold_ms) {
    int mods = 0; char *p = spec, *plus;
    while ((plus = strchr(p, '+')) && plus[1]) {
        *plus = 0;
        if (!strcasecmp(p, "shift")) mods |= 1;
        else if (!strcasecmp(p, "ctrl") || !strcasecmp(p, "control")) mods |= 2;
        else if (!strcasecmp(p, "alt")) mods |= 4;
        else if (!strcasecmp(p, "super") || !strcasecmp(p, "logo")) mods |= 8;
        else return -1;
        p = plus + 1;
    }
    xkb_keysym_t s = xkb_keysym_from_name(p, XKB_KEYSYM_NO_FLAGS);
    if (s == XKB_KEY_NoSymbol) s = xkb_keysym_from_name(p, XKB_KEYSYM_CASE_INSENSITIVE);
    if (s == XKB_KEY_NoSymbol) return -1;
    int added = 0, idx = sym_index(s, &added);
    if (idx < 0 || (added && upload_keymap())) return -1;
    static const int order[4] = { K_SHIFT, K_CTRL, K_ALT, K_SUPER };
    for (int b = 0; b < 4; b++) if (mods & (1 << b)) key_ev(order[b], 1);
    if (mods) zwp_virtual_keyboard_v1_modifiers(kb, modmask(mods), 0, 0, 0);
    wl_display_roundtrip(dpy); usleep(15000);
    key_ev(idx, 1); wl_display_roundtrip(dpy); usleep(hold_ms * 1000);
    key_ev(idx, 0); wl_display_roundtrip(dpy);
    for (int b = 3; b >= 0; b--) if (mods & (1 << b)) key_ev(order[b], 0);
    if (mods) zwp_virtual_keyboard_v1_modifiers(kb, 0, 0, 0, 0);
    return 0;
}

static int do_type(const char *text, int gap_ms) {
    int idx[1024], n = 0, added = 0;
    for (const unsigned char *s = (const unsigned char *)text; *s && n < 1024;) {
        uint32_t cp; int len;
        if (*s < 0x80) { cp = *s; len = 1; }
        else if ((*s & 0xe0) == 0xc0) { cp = *s & 0x1f; len = 2; }
        else if ((*s & 0xf0) == 0xe0) { cp = *s & 0x0f; len = 3; }
        else { cp = *s & 0x07; len = 4; }
        for (int k = 1; k < len; k++) { if (!s[k]) return -1; cp = (cp << 6) | (s[k] & 0x3f); }
        s += len;
        xkb_keysym_t sym = cp == '\n' ? XKB_KEY_Return : cp == '\t' ? XKB_KEY_Tab : xkb_utf32_to_keysym(cp);
        if (sym == XKB_KEY_NoSymbol) return -1;
        idx[n] = sym_index(sym, &added);
        if (idx[n++] < 0) return -1;
    }
    if (added && upload_keymap()) return -1;
    for (int i = 0; i < n; i++) {
        key_ev(idx[i], 1); wl_display_flush(dpy); usleep(4000);
        key_ev(idx[i], 0); wl_display_roundtrip(dpy);
        if (gap_ms > 0) usleep((useconds_t)gap_ms * 1000);
    }
    return 0;
}

static uint32_t btn(const char *arg) {
    while (*arg == ' ') arg++;
    return *arg == 'r' ? 0x111 : *arg == 'm' ? 0x112 : 0x110;
}

int main(int c, char **v) {
    if (c < 3) { fprintf(stderr, "usage: vinput w h < commands\n"); return 2; }
    const char *wd = getenv("WAYLAND_DISPLAY"), *root = getenv("VINPUT_ROOT");
    if (!wd || wd[0] != '/' || !root || !root[0] || strncmp(wd, root, strlen(root)) || wd[strlen(root)] != '/') {
        fprintf(stderr, "vinput: WAYLAND_DISPLAY must be an absolute socket inside $VINPUT_ROOT (got %s, root %s)\n",
                wd ? wd : "(unset)", root ? root : "(unset)");
        return 3;
    }
    unsigned w = (unsigned)atoi(v[1]), h = (unsigned)atoi(v[2]), x = 0, y = 0;
    int dy, at = 0, gap = 12;
    dpy = wl_display_connect(NULL); if (!dpy) { fprintf(stderr, "vinput: cannot connect\n"); return 1; }
    struct wl_registry *r = wl_display_get_registry(dpy); wl_registry_add_listener(r, &rl, NULL); wl_display_roundtrip(dpy);
    if (!pmgr || !kmgr || !seat) { fprintf(stderr, "vinput: missing virtual pointer/keyboard manager or seat\n"); return 1; }
    struct zwlr_virtual_pointer_v1 *p = zwlr_virtual_pointer_manager_v1_create_virtual_pointer(pmgr, seat);
    kb = zwp_virtual_keyboard_manager_v1_create_virtual_keyboard(kmgr, seat);
    int added = 0;
    for (unsigned i = 0; i < sizeof EVDEV / sizeof EVDEV[0]; i++) sym_index(EVDEV[i].sym, &added);   /* K_SHIFT..K_SUPER first */
    if (upload_keymap()) { fprintf(stderr, "vinput: keymap upload failed\n"); return 1; }
    wl_display_roundtrip(dpy);
    char line[4096];
    setvbuf(stdout, NULL, _IOLBF, 0);
    printf("ready\n");
    while (fgets(line, sizeof line, stdin)) {
        line[strcspn(line, "\n")] = 0;
        int rc = 0;
        uint32_t t0 = now_ms();
        if (sscanf(line, "move %u %u", &x, &y) == 2) {
            zwlr_virtual_pointer_v1_motion_absolute(p, now_ms(), x, y, w, h); zwlr_virtual_pointer_v1_frame(p);
        } else if (!strncmp(line, "click", 5)) {
            uint32_t b = btn(line + 5);
            zwlr_virtual_pointer_v1_motion_absolute(p, now_ms(), x, y, w, h); zwlr_virtual_pointer_v1_frame(p);
            wl_display_roundtrip(dpy); usleep(30000);
            zwlr_virtual_pointer_v1_button(p, now_ms(), b, 1); zwlr_virtual_pointer_v1_frame(p); wl_display_roundtrip(dpy); usleep(70000);
            zwlr_virtual_pointer_v1_button(p, now_ms(), b, 0); zwlr_virtual_pointer_v1_frame(p);
        } else if (!strncmp(line, "down", 4) || !strncmp(line, "up", 2)) {
            zwlr_virtual_pointer_v1_button(p, now_ms(), btn(line + (line[0] == 'd' ? 4 : 2)), line[0] == 'd'); zwlr_virtual_pointer_v1_frame(p);
        } else if (sscanf(line, "scrollpx %d", &dy) == 1) {
            zwlr_virtual_pointer_v1_axis_source(p, WL_POINTER_AXIS_SOURCE_WHEEL);
            zwlr_virtual_pointer_v1_axis(p, now_ms(), WL_POINTER_AXIS_VERTICAL_SCROLL, wl_fixed_from_int(dy)); zwlr_virtual_pointer_v1_frame(p);
        } else if (sscanf(line, "scroll %d", &dy) == 1) {
            zwlr_virtual_pointer_v1_axis_source(p, WL_POINTER_AXIS_SOURCE_WHEEL);
            zwlr_virtual_pointer_v1_axis_discrete(p, now_ms(), WL_POINTER_AXIS_VERTICAL_SCROLL, wl_fixed_from_int(dy * 15), dy);
            zwlr_virtual_pointer_v1_frame(p);
        } else if (!strncmp(line, "key ", 4)) {
            rc = do_key(line + 4, 25);
        } else if (sscanf(line, "hold %d %n", &dy, &at) == 1) {
            rc = do_key(line + at, dy);
        } else if (!strncmp(line, "type ", 5)) {
            rc = do_type(line + 5, gap);
        } else if (sscanf(line, "delay %d", &gap) == 1) {
        } else if (!strcmp(line, "sync")) {
        } else { printf("err unknown %s\n", line); continue; }
        if (wl_display_roundtrip(dpy) < 0) { printf("err display\n"); return 1; }
        if (rc) printf("err %s\n", line); else printf("ok %u\n", now_ms() - t0);
    }
    zwlr_virtual_pointer_v1_destroy(p); zwp_virtual_keyboard_v1_destroy(kb);
    wl_display_roundtrip(dpy); wl_display_disconnect(dpy);
    return 0;
}
