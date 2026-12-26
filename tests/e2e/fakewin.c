/* Test-only fake application window for tests/e2e_interactive_hyprland.py: a CPU-drawn (wl_shm, no GPU) xdg toplevel that
   reports every input event it receives on stdout, so the harness can prove a click or key really reached the app below a
   shell surface. Same WAYLAND_DISPLAY/VINPUT_ROOT guard as vinput.c.
   Usage: fakewin <app_id> <title> <rrggbb> [w h]; stdin: "fullscreen" | "unfullscreen" | "appid <id>" | "quit".
   stdout (one line each, monotonic ms first): configure W H [fullscreen] | enter X Y | leave | button BTN STATE X Y |
   kbenter | kbleave | key KEY STATE | closed */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <poll.h>
#include <time.h>
#include <sys/mman.h>
#include <wayland-client.h>
#include "xdg-shell.h"

static struct wl_compositor *comp;
static struct wl_shm *shm;
static struct xdg_wm_base *wm;
static struct wl_seat *seat;
static struct wl_surface *surf;
static struct xdg_surface *xsurf;
static struct xdg_toplevel *top;
static struct wl_buffer *buf;
static int W = 640, H = 420, pendW, pendH, pendFs, running = 1;
static uint32_t color = 0x3366cc;
static double px, py;

static unsigned long ms(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1000UL + t.tv_nsec / 1000000; }

static void draw(void) {
    int stride = W * 4, size = stride * H;
    int fd = memfd_create("fakewin", MFD_CLOEXEC);
    if (fd < 0 || ftruncate(fd, size) < 0) { perror("shm"); exit(1); }
    uint32_t *px32 = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    uint32_t r = color >> 16 & 255, g = color >> 8 & 255, b = color & 255;
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            /* app colour with a light 48 px checker: the window stays recognisable in screenshots and previews */
            int chk = ((x / 48) + (y / 48)) & 1;
            uint32_t k = chk ? 24 : 0;
            uint32_t rr = r + k > 255 ? 255 : r + k, gg = g + k > 255 ? 255 : g + k, bb = b + k > 255 ? 255 : b + k;
            if (y < 28) { rr = rr * 3 / 4; gg = gg * 3 / 4; bb = bb * 3 / 4; }   /* a darker "title bar" strip */
            px32[y * W + x] = 0xff000000u | rr << 16 | gg << 8 | bb;
        }
    munmap(px32, size);
    struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, size);
    if (buf) wl_buffer_destroy(buf);
    buf = wl_shm_pool_create_buffer(pool, 0, W, H, stride, WL_SHM_FORMAT_XRGB8888);
    wl_shm_pool_destroy(pool); close(fd);
    wl_surface_attach(surf, buf, 0, 0);
    wl_surface_damage_buffer(surf, 0, 0, W, H);
    wl_surface_commit(surf);
}

static void wm_ping(void *d, struct xdg_wm_base *b, uint32_t s) { (void)d; xdg_wm_base_pong(b, s); }
static const struct xdg_wm_base_listener wml = { wm_ping };
static void xs_conf(void *d, struct xdg_surface *s, uint32_t serial) {
    (void)d;
    xdg_surface_ack_configure(s, serial);
    if (pendW > 0 && pendH > 0) { W = pendW; H = pendH; }
    printf("%lu configure %d %d%s\n", ms(), W, H, pendFs ? " fullscreen" : "");
    draw();
}
static const struct xdg_surface_listener xsl = { xs_conf };
static void tl_conf(void *d, struct xdg_toplevel *t, int32_t w, int32_t h, struct wl_array *states) {
    (void)d; (void)t;
    pendW = w; pendH = h; pendFs = 0;
    uint32_t *st;
    wl_array_for_each(st, states) if (*st == XDG_TOPLEVEL_STATE_FULLSCREEN) pendFs = 1;
}
static void tl_close(void *d, struct xdg_toplevel *t) { (void)d; (void)t; printf("%lu closed\n", ms()); running = 0; }
static void tl_bounds(void *d, struct xdg_toplevel *t, int32_t w, int32_t h) { (void)d; (void)t; (void)w; (void)h; }
static void tl_caps(void *d, struct xdg_toplevel *t, struct wl_array *c) { (void)d; (void)t; (void)c; }
static const struct xdg_toplevel_listener tll = { tl_conf, tl_close, tl_bounds, tl_caps };

static void p_enter(void *d, struct wl_pointer *p, uint32_t s, struct wl_surface *sf, wl_fixed_t x, wl_fixed_t y) {
    (void)d; (void)p; (void)s; (void)sf; px = wl_fixed_to_double(x); py = wl_fixed_to_double(y);
    printf("%lu enter %.0f %.0f\n", ms(), px, py);
}
static void p_leave(void *d, struct wl_pointer *p, uint32_t s, struct wl_surface *sf) { (void)d; (void)p; (void)s; (void)sf; printf("%lu leave\n", ms()); }
static void p_motion(void *d, struct wl_pointer *p, uint32_t t, wl_fixed_t x, wl_fixed_t y) { (void)d; (void)p; (void)t; px = wl_fixed_to_double(x); py = wl_fixed_to_double(y); }
static void p_button(void *d, struct wl_pointer *p, uint32_t s, uint32_t t, uint32_t b, uint32_t st) {
    (void)d; (void)p; (void)s; (void)t; printf("%lu button %u %u %.0f %.0f\n", ms(), b, st, px, py);
}
static void p_axis(void *d, struct wl_pointer *p, uint32_t t, uint32_t a, wl_fixed_t v) { (void)d; (void)p; (void)t; (void)a; (void)v; }
static void p_frame(void *d, struct wl_pointer *p) { (void)d; (void)p; }
static void p_src(void *d, struct wl_pointer *p, uint32_t s) { (void)d; (void)p; (void)s; }
static void p_stop(void *d, struct wl_pointer *p, uint32_t t, uint32_t a) { (void)d; (void)p; (void)t; (void)a; }
static void p_disc(void *d, struct wl_pointer *p, uint32_t a, int32_t v) { (void)d; (void)p; (void)a; (void)v; }
static const struct wl_pointer_listener pl = { p_enter, p_leave, p_motion, p_button, p_axis, p_frame, p_src, p_stop, p_disc };

static void k_map(void *d, struct wl_keyboard *k, uint32_t f, int32_t fd, uint32_t s) { (void)d; (void)k; (void)f; (void)s; close(fd); }
static void k_enter(void *d, struct wl_keyboard *k, uint32_t s, struct wl_surface *sf, struct wl_array *keys) { (void)d; (void)k; (void)s; (void)sf; (void)keys; printf("%lu kbenter\n", ms()); }
static void k_leave(void *d, struct wl_keyboard *k, uint32_t s, struct wl_surface *sf) { (void)d; (void)k; (void)s; (void)sf; printf("%lu kbleave\n", ms()); }
static void k_key(void *d, struct wl_keyboard *k, uint32_t s, uint32_t t, uint32_t key, uint32_t st) { (void)d; (void)k; (void)s; (void)t; printf("%lu key %u %u\n", ms(), key, st); }
static void k_mods(void *d, struct wl_keyboard *k, uint32_t s, uint32_t a, uint32_t b, uint32_t c, uint32_t g) { (void)d; (void)k; (void)s; (void)a; (void)b; (void)c; (void)g; }
static void k_rep(void *d, struct wl_keyboard *k, int32_t r, int32_t dl) { (void)d; (void)k; (void)r; (void)dl; }
static const struct wl_keyboard_listener kl = { k_map, k_enter, k_leave, k_key, k_mods, k_rep };

static struct wl_pointer *ptr;
static struct wl_keyboard *kbd;
static void seat_caps(void *d, struct wl_seat *s, uint32_t caps) {
    (void)d;
    if ((caps & WL_SEAT_CAPABILITY_POINTER) && !ptr) { ptr = wl_seat_get_pointer(s); wl_pointer_add_listener(ptr, &pl, NULL); }
    if ((caps & WL_SEAT_CAPABILITY_KEYBOARD) && !kbd) { kbd = wl_seat_get_keyboard(s); wl_keyboard_add_listener(kbd, &kl, NULL); }
}
static void seat_name(void *d, struct wl_seat *s, const char *n) { (void)d; (void)s; (void)n; }
static const struct wl_seat_listener sl = { seat_caps, seat_name };

static void reg(void *d, struct wl_registry *r, uint32_t n, const char *i, uint32_t v) {
    (void)d; (void)v;
    if (!strcmp(i, wl_compositor_interface.name)) comp = wl_registry_bind(r, n, &wl_compositor_interface, 4);
    else if (!strcmp(i, wl_shm_interface.name)) shm = wl_registry_bind(r, n, &wl_shm_interface, 1);
    else if (!strcmp(i, xdg_wm_base_interface.name)) { wm = wl_registry_bind(r, n, &xdg_wm_base_interface, 2); xdg_wm_base_add_listener(wm, &wml, NULL); }
    else if (!strcmp(i, wl_seat_interface.name) && !seat) { seat = wl_registry_bind(r, n, &wl_seat_interface, 5); wl_seat_add_listener(seat, &sl, NULL); }
}
static void rem(void *d, struct wl_registry *r, uint32_t n) { (void)d; (void)r; (void)n; }
static const struct wl_registry_listener rl = { reg, rem };

int main(int c, char **v) {
    if (c < 4) { fprintf(stderr, "usage: fakewin app_id title rrggbb [w h]\n"); return 2; }
    const char *wd = getenv("WAYLAND_DISPLAY"), *root = getenv("VINPUT_ROOT");
    if (!wd || wd[0] != '/' || !root || !root[0] || strncmp(wd, root, strlen(root)) || wd[strlen(root)] != '/') {
        fprintf(stderr, "fakewin: WAYLAND_DISPLAY must be an absolute socket inside $VINPUT_ROOT\n"); return 3;
    }
    color = (uint32_t)strtoul(v[3], NULL, 16);
    if (c >= 6) { W = atoi(v[4]); H = atoi(v[5]); }
    setvbuf(stdout, NULL, _IOLBF, 0);
    struct wl_display *dpy = wl_display_connect(NULL); if (!dpy) return 1;
    struct wl_registry *r = wl_display_get_registry(dpy); wl_registry_add_listener(r, &rl, NULL); wl_display_roundtrip(dpy);
    if (!comp || !shm || !wm) { fprintf(stderr, "fakewin: missing globals\n"); return 1; }
    wl_display_roundtrip(dpy);
    surf = wl_compositor_create_surface(comp);
    xsurf = xdg_wm_base_get_xdg_surface(wm, surf); xdg_surface_add_listener(xsurf, &xsl, NULL);
    top = xdg_surface_get_toplevel(xsurf); xdg_toplevel_add_listener(top, &tll, NULL);
    xdg_toplevel_set_app_id(top, v[1]); xdg_toplevel_set_title(top, v[2]);
    wl_surface_commit(surf);
    struct pollfd fds[2] = { { wl_display_get_fd(dpy), POLLIN, 0 }, { 0, POLLIN, 0 } };
    char line[256];
    while (running) {
        while (wl_display_prepare_read(dpy) != 0) wl_display_dispatch_pending(dpy);
        wl_display_flush(dpy);
        if (poll(fds, 2, -1) < 0) { wl_display_cancel_read(dpy); break; }
        if (fds[0].revents & POLLIN) { if (wl_display_read_events(dpy) < 0) break; } else wl_display_cancel_read(dpy);
        if (fds[0].revents & (POLLERR | POLLHUP)) break;
        wl_display_dispatch_pending(dpy);
        if (fds[1].revents & (POLLIN | POLLHUP)) {
            if (!fgets(line, sizeof line, stdin)) { fds[1].fd = -1; continue; }
            if (!strncmp(line, "fullscreen", 10)) xdg_toplevel_set_fullscreen(top, NULL);
            else if (!strncmp(line, "unfullscreen", 12)) xdg_toplevel_unset_fullscreen(top);
            else if (!strncmp(line, "color ", 6)) { color = (uint32_t)strtoul(line + 6, NULL, 16); draw(); }
            else if (!strncmp(line, "appid ", 6)) { line[strcspn(line, "\n")] = 0; xdg_toplevel_set_app_id(top, line + 6); }
            else if (!strncmp(line, "quit", 4)) running = 0;
            wl_display_flush(dpy);
        }
    }
    return 0;
}
