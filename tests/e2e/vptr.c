/* Test-only virtual pointer for tests/e2e/bar-focus.sh: clicks inside the private nested compositor only (never uinput, so never
   the user's desktop). One device for the whole run: a device per click made the seat gain and lose its pointer, clients got
   enter at -1,-1 and missed the click. Usage: vptr <layout_w> <layout_h> < commands; "move X Y" (layout px), "click", "press" or "release", "scroll N" (wheel notches), "scrollpx DY" (px, + = down), "ok" each. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <wayland-client.h>
#include "vp.h"
static struct zwlr_virtual_pointer_manager_v1 *mgr;
static void reg(void *d, struct wl_registry *r, uint32_t n, const char *i, uint32_t v) {
    if (!strcmp(i, zwlr_virtual_pointer_manager_v1_interface.name)) mgr = wl_registry_bind(r, n, &zwlr_virtual_pointer_manager_v1_interface, 1);
}
static void rem(void *d, struct wl_registry *r, uint32_t n) {}
static const struct wl_registry_listener rl = { reg, rem };
int main(int c, char **v) {
    if (c < 3) { fprintf(stderr, "usage: vptr w h < commands\n"); return 2; }
    unsigned w = atoi(v[1]), h = atoi(v[2]), t = 1, x = 0, y = 0; int dy;
    struct wl_display *dpy = wl_display_connect(NULL); if (!dpy) return 1;
    struct wl_registry *r = wl_display_get_registry(dpy); wl_registry_add_listener(r, &rl, NULL); wl_display_roundtrip(dpy);
    if (!mgr) { fprintf(stderr, "no virtual pointer manager\n"); return 1; }
    struct zwlr_virtual_pointer_v1 *p = zwlr_virtual_pointer_manager_v1_create_virtual_pointer(mgr, NULL);
    wl_display_roundtrip(dpy);
    char line[128];
    setvbuf(stdout, NULL, _IOLBF, 0);
    while (fgets(line, sizeof line, stdin)) {
        if (sscanf(line, "move %u %u", &x, &y) == 2) {
            zwlr_virtual_pointer_v1_motion_absolute(p, t += 16, x, y, w, h); zwlr_virtual_pointer_v1_frame(p);
        } else if (!strncmp(line, "click", 5)) {
            zwlr_virtual_pointer_v1_motion_absolute(p, t += 16, x, y, w, h); zwlr_virtual_pointer_v1_frame(p);
            wl_display_roundtrip(dpy); usleep(30000);
            zwlr_virtual_pointer_v1_button(p, t += 16, 0x110, 1); zwlr_virtual_pointer_v1_frame(p); wl_display_roundtrip(dpy); usleep(90000);
            zwlr_virtual_pointer_v1_button(p, t += 90, 0x110, 0); zwlr_virtual_pointer_v1_frame(p);
        } else if (sscanf(line, "scrollpx %d", &dy) == 1) {
            zwlr_virtual_pointer_v1_axis_source(p, WL_POINTER_AXIS_SOURCE_WHEEL);
            zwlr_virtual_pointer_v1_axis(p, t += 16, WL_POINTER_AXIS_VERTICAL_SCROLL, wl_fixed_from_int(dy)); zwlr_virtual_pointer_v1_frame(p);
        } else if (!strncmp(line, "press", 5) || !strncmp(line, "release", 7)) {
            zwlr_virtual_pointer_v1_button(p, t += 16, 0x110, line[0] == 'p'); zwlr_virtual_pointer_v1_frame(p);
        } else if (sscanf(line, "scroll %d", &dy) == 1) {      /* wheel notches, positive = down */
            zwlr_virtual_pointer_v1_axis_source(p, WL_POINTER_AXIS_SOURCE_WHEEL);
            zwlr_virtual_pointer_v1_axis_discrete(p, t += 16, WL_POINTER_AXIS_VERTICAL_SCROLL, wl_fixed_from_int(dy * 15), dy);
            zwlr_virtual_pointer_v1_frame(p);
        } else continue;
        wl_display_roundtrip(dpy); printf("ok\n");
    }
    zwlr_virtual_pointer_v1_destroy(p); wl_display_roundtrip(dpy); wl_display_disconnect(dpy); return 0;
}
