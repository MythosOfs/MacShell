/*
 * Native Quick Look preview helper for MacShell (C99, libc only).
 *
 * Built by scripts/build-preview-helper.sh into macshell-preview and called from QuickLook.qml as
 *   macshell-preview preview <path> [--max-chars <64..65536>]
 * It mirrors `_safe_preview_path` / `read_preview` in spotlight_search_core.py: same path containment
 * (symlinks, sensitive dirs/prefixes/substrings), same regular/dir/FIFO/device handling, same text
 * head + NUL padding rules, maxChars default 24000 (client clamp 64..65536), `truncated` flag,
 * directory list (hidden entries skipped, sorted, first 16), PDF via pdftotext with execvp (no shell),
 * and compact JSON with ASCII escaping for all non-ASCII/control characters like Python's json.dumps.
 * Exit code is 0 for preview results (including missing/forbidden), 2 for CLI usage errors.
 */

#define _XOPEN_SOURCE 700

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <poll.h>
#include <pwd.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define PREVIEW_DEFAULT_CHARS 24000
#define PREVIEW_MIN_CHARS 64
#define PREVIEW_MAX_CHARS 65536
#define DIR_LIST_LIMIT 16

/* ── growable output buffer ── */
struct buf {
    char *data;
    size_t len;
    size_t cap;
};

static int buf_reserve(struct buf *b, size_t extra) {
    if (extra > SIZE_MAX - b->len - 1) return 0;
    size_t need = b->len + extra + 1;
    if (need <= b->cap) return 1;
    size_t cap = b->cap ? b->cap : 256;
    while (cap < need) {
        if (cap > SIZE_MAX / 2) { cap = need; break; }
        cap *= 2;
    }
    char *p = (char *)realloc(b->data, cap);
    if (!p) return 0;
    b->data = p;
    b->cap = cap;
    return 1;
}

static int buf_putn(struct buf *b, const char *s, size_t n) {
    if (!buf_reserve(b, n)) return 0;
    memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = '\0';
    return 1;
}

static int buf_puts(struct buf *b, const char *s) {
    return buf_putn(b, s, strlen(s));
}

static int buf_putc(struct buf *b, char c) {
    return buf_putn(b, &c, 1);
}

static int buf_put_ll(struct buf *b, long long v) {
    char tmp[32];
    int n = snprintf(tmp, sizeof(tmp), "%lld", v);
    return n > 0 && buf_putn(b, tmp, (size_t)n);
}

static int buf_put_double(struct buf *b, double v) {
    if (v != v) return buf_puts(b, "null");
    if (v == 0.0) return buf_puts(b, signbit(v) ? "-0.0" : "0.0");
    /* shortest decimal digits that round-trip, formatted like Python's repr(float) */
    char sci[64];
    int prec = 17;
    for (int p = 1; p <= 17; p++) {
        int m = snprintf(sci, sizeof(sci), "%.*e", p - 1, v);
        if (m <= 0) break;
        char *end = NULL;
        double back = strtod(sci, &end);
        if (end && *end == '\0' && back == v) { prec = p; break; }
    }
    if (prec > 17) snprintf(sci, sizeof(sci), "%.17e", v);
    (void)prec;
    const char *q = sci;
    bool neg = false;
    if (*q == '-') { neg = true; q++; }
    else if (*q == '+') q++;
    char digits[32];
    int nd = 0;
    while (*q && *q != 'e' && *q != 'E') {
        if (*q >= '0' && *q <= '9' && nd < 31) digits[nd++] = *q;
        q++;
    }
    int E = 0;
    if (*q == 'e' || *q == 'E') E = atoi(q + 1);
    while (nd > 1 && digits[nd - 1] == '0') nd--;
    if (nd == 0) return buf_puts(b, "0.0");
    int decpt = E + 1;
    if (neg && !buf_putc(b, '-')) return 0;
    if (E < -4 || E >= 16) {
        if (!buf_putc(b, digits[0])) return 0;
        if (nd > 1) {
            if (!buf_putc(b, '.') || !buf_putn(b, digits + 1, (size_t)(nd - 1))) return 0;
        }
        char exp[16];
        snprintf(exp, sizeof(exp), "e%+03d", E);
        return buf_puts(b, exp);
    }
    if (decpt <= 0) {
        if (!buf_puts(b, "0.")) return 0;
        for (int i = 0; i < -decpt; i++) if (!buf_putc(b, '0')) return 0;
        return buf_putn(b, digits, (size_t)nd);
    }
    if (decpt >= nd) {
        if (!buf_putn(b, digits, (size_t)nd)) return 0;
        for (int i = 0; i < decpt - nd; i++) if (!buf_putc(b, '0')) return 0;
        return buf_puts(b, ".0");
    }
    if (!buf_putn(b, digits, (size_t)decpt) || !buf_putc(b, '.')) return 0;
    return buf_putn(b, digits + decpt, (size_t)(nd - decpt));
}

/* ── UTF-8 decode with Python "replace" maximal-subpart semantics ── */
struct cps {
    uint32_t *v;
    size_t len;
};

static struct cps decode_utf8(const unsigned char *s, size_t n) {
    struct cps out = {NULL, 0};
    out.v = (uint32_t *)malloc((n ? n : 1) * sizeof(uint32_t));
    if (!out.v) return out;
    size_t i = 0;
    while (i < n) {
        unsigned char b0 = s[i];
        if (b0 < 0x80) {
            out.v[out.len++] = b0;
            i++;
            continue;
        }
        uint32_t cp = 0;
        size_t need = 0;
        unsigned char lo = 0x80, hi = 0xBF;
        if (b0 >= 0xC2 && b0 <= 0xDF) {
            cp = (uint32_t)(b0 & 0x1F);
            need = 1;
        } else if (b0 >= 0xE0 && b0 <= 0xEF) {
            cp = (uint32_t)(b0 & 0x0F);
            need = 2;
            if (b0 == 0xE0) lo = 0xA0;
            else if (b0 == 0xED) hi = 0x9F;
        } else if (b0 >= 0xF0 && b0 <= 0xF4) {
            cp = (uint32_t)(b0 & 0x07);
            need = 3;
            if (b0 == 0xF0) lo = 0x90;
            else if (b0 == 0xF4) hi = 0x8F;
        } else {
            out.v[out.len++] = 0xFFFD;
            i++;
            continue;
        }
        size_t j = 1;
        bool bad = false;
        for (; j <= need; j++) {
            if (i + j >= n) { bad = true; break; }
            unsigned char b = s[i + j];
            unsigned char l = (j == 1) ? lo : 0x80;
            unsigned char h = (j == 1) ? hi : 0xBF;
            if (b < l || b > h) { bad = true; break; }
            cp = (cp << 6) | (uint32_t)(b & 0x3F);
        }
        if (!bad) {
            out.v[out.len++] = cp;
            i += need + 1;
        } else {
            /* maximal subpart: consume the lead plus the valid continuation bytes already seen */
            size_t consumed = (j > 1) ? j : 1;
            if (consumed == 0) consumed = 1;
            out.v[out.len++] = 0xFFFD;
            i += consumed;
        }
    }
    return out;
}

static bool is_unicode_space(uint32_t cp) {
    if (cp == 0x09 || cp == 0x0A || cp == 0x0B || cp == 0x0C || cp == 0x0D || cp == 0x20) return true;
    if (cp == 0x85 || cp == 0xA0 || cp == 0x1680) return true;
    if (cp >= 0x2000 && cp <= 0x200A) return true;
    if (cp == 0x2028 || cp == 0x2029 || cp == 0x202F || cp == 0x205F || cp == 0x3000) return true;
    return false;
}

/* ── JSON string writer (ensure_ascii, matching Python encode_basestring_ascii) ── */
static int buf_put_json_cps(struct buf *b, const uint32_t *v, size_t len) {
    static const char hex[] = "0123456789abcdef";
    if (!buf_putc(b, '"')) return 0;
    for (size_t i = 0; i < len; i++) {
        uint32_t cp = v[i];
        switch (cp) {
        case '"': if (!buf_puts(b, "\\\"")) return 0; break;
        case '\\': if (!buf_puts(b, "\\\\")) return 0; break;
        case '\b': if (!buf_puts(b, "\\b")) return 0; break;
        case '\f': if (!buf_puts(b, "\\f")) return 0; break;
        case '\n': if (!buf_puts(b, "\\n")) return 0; break;
        case '\r': if (!buf_puts(b, "\\r")) return 0; break;
        case '\t': if (!buf_puts(b, "\\t")) return 0; break;
        default:
            if (cp >= 0x20 && cp <= 0x7E) {
                if (!buf_putc(b, (char)cp)) return 0;
            } else if (cp <= 0xFFFF) {
                char esc[7] = {'\\', 'u', hex[(cp >> 12) & 0xF], hex[(cp >> 8) & 0xF],
                               hex[(cp >> 4) & 0xF], hex[cp & 0xF], 0};
                if (!buf_putn(b, esc, 6)) return 0;
            } else {
                uint32_t u = cp - 0x10000;
                uint32_t hi = 0xD800 + (u >> 10);
                uint32_t lo = 0xDC00 + (u & 0x3FF);
                char esc[13] = {'\\', 'u', hex[(hi >> 12) & 0xF], hex[(hi >> 8) & 0xF],
                                hex[(hi >> 4) & 0xF], hex[hi & 0xF],
                                '\\', 'u', hex[(lo >> 12) & 0xF], hex[(lo >> 8) & 0xF],
                                hex[(lo >> 4) & 0xF], hex[lo & 0xF], 0};
                if (!buf_putn(b, esc, 12)) return 0;
            }
            break;
        }
    }
    return buf_putc(b, '"');
}

/* ── path expanduser / safe path checks ── */
static char *expand_user(const char *p) {
    if (!p || p[0] != '~') return strdup(p ? p : "");
    if (p[1] == '\0' || p[1] == '/') {
        const char *home = getenv("HOME");
        if (!home || home[0] == '\0') {
            struct passwd *pw = getpwuid(getuid());
            home = pw ? pw->pw_dir : NULL;
        }
        if (!home || home[0] == '\0') return strdup(p);
        size_t hl = strlen(home), rl = strlen(p + 1);
        char *r = (char *)malloc(hl + rl + 1);
        if (!r) return NULL;
        memcpy(r, home, hl);
        memcpy(r + hl, p + 1, rl + 1);
        return r;
    }
    const char *slash = strchr(p + 1, '/');
    size_t ul = slash ? (size_t)(slash - (p + 1)) : strlen(p + 1);
    if (ul == 0 || ul > 255) return strdup(p);
    char user[256];
    memcpy(user, p + 1, ul);
    user[ul] = '\0';
    struct passwd pw;
    struct passwd *res = NULL;
    char tmp[4096];
    if (getpwnam_r(user, &pw, tmp, sizeof(tmp), &res) == 0 && res && res->pw_dir) {
        const char *rest = slash ? slash : "";
        size_t hl = strlen(res->pw_dir), rl = strlen(rest);
        char *r = (char *)malloc(hl + rl + 1);
        if (!r) return NULL;
        memcpy(r, res->pw_dir, hl);
        memcpy(r + hl, rest, rl + 1);
        return r;
    }
    return strdup(p);
}

static bool is_sensitive_dir_part(const char *part, size_t len) {
    static const char *parts[] = {".ssh", ".gnupg", ".pki", ".aws", ".password-store", ".kube", NULL};
    for (int i = 0; parts[i]; i++) {
        if (strlen(parts[i]) == len && memcmp(parts[i], part, len) == 0) return true;
    }
    return false;
}

static bool path_is_sensitive(const char *real) {
    const char *p = real;
    while (*p) {
        while (*p == '/') p++;
        if (!*p) break;
        const char *seg = p;
        while (*p && *p != '/') p++;
        if (is_sensitive_dir_part(seg, (size_t)(p - seg))) return true;
    }
    static const char *prefixes[] = {"/etc", "/proc", "/sys", "/dev", "/root", "/boot", NULL};
    for (int i = 0; prefixes[i]; i++) {
        size_t n = strlen(prefixes[i]);
        if (strncmp(real, prefixes[i], n) == 0 && (real[n] == '\0' || real[n] == '/')) return true;
    }
    static const char *substrings[] = {"/.local/share/keyrings", "/.mozilla/", "/.config/chromium/",
                                       "/.config/google-chrome/", NULL};
    for (int i = 0; substrings[i]; i++) {
        if (strstr(real, substrings[i])) return true;
    }
    return false;
}

static char *safe_preview_path(const char *p) {
    struct stat st;
    if (lstat(p, &st) != 0) return NULL;
    if (S_ISLNK(st.st_mode)) return NULL;
    char *real = realpath(p, NULL);
    if (!real) return NULL;
    if (path_is_sensitive(real)) {
        free(real);
        return NULL;
    }
    return real;
}

static double stat_mtime(const struct stat *st) {
    return (double)st->st_mtim.tv_sec + (double)st->st_mtim.tv_nsec / 1e9;
}

/* ── extension helpers matching os.path.splitext().lower() ── */
static bool has_text_ext(const char *path) {
    static const char *exts[] = {
        ".txt", ".md", ".markdown", ".json", ".js", ".mjs", ".ts", ".tsx", ".py",
        ".qml", ".sh", ".bash", ".fish", ".lua", ".toml", ".yaml", ".yml", ".ini",
        ".conf", ".cfg", ".css", ".html", ".xml", ".c", ".cpp", ".h", ".rs", ".go",
        ".csv", ".log", ".org", ".tex", NULL
    };
    const char *base = strrchr(path, '/');
    base = base ? base + 1 : path;
    const char *dot = strrchr(base, '.');
    if (!dot) return false;
    const char *f = base;
    while (f < dot && *f == '.') f++;
    if (f >= dot) return false;
    size_t el = strlen(dot);
    char ext[32];
    if (el >= sizeof(ext)) return false;
    for (size_t i = 0; i < el; i++) {
        unsigned char c = (unsigned char)dot[i];
        ext[i] = (c >= 'A' && c <= 'Z') ? (char)(c - 'A' + 'a') : (char)c;
    }
    ext[el] = '\0';
    for (int i = 0; exts[i]; i++) {
        if (strcmp(ext, exts[i]) == 0) return true;
    }
    return false;
}

static bool has_pdf_ext(const char *path) {
    const char *base = strrchr(path, '/');
    base = base ? base + 1 : path;
    const char *dot = strrchr(base, '.');
    if (!dot) return false;
    const char *f = base;
    while (f < dot && *f == '.') f++;
    if (f >= dot) return false;
    char ext[8];
    size_t el = strlen(dot);
    if (el != 4) return false;
    for (size_t i = 0; i < 4; i++) {
        unsigned char c = (unsigned char)dot[i];
        ext[i] = (c >= 'A' && c <= 'Z') ? (char)(c - 'A' + 'a') : (char)c;
    }
    ext[4] = '\0';
    return strcmp(ext, ".pdf") == 0;
}

/* ── binary NUL inside raw buffer ── */
static long find_nul(const unsigned char *raw, size_t n) {
    for (size_t i = 0; i < n; i++) if (raw[i] == 0) return (long)i;
    return -1;
}

static bool prefix_has_nonspace(const unsigned char *raw, size_t n) {
    for (size_t i = 0; i < n; i++) {
        unsigned char c = raw[i];
        if (!(c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f')) return true;
    }
    return false;
}

/* ── pdftotext: execvp, no shell, bounded wait, collect stdout ── */
static unsigned char *collect_pdf_text(const char *path, size_t *out_len) {
    static const char *names[] = {"pdftotext", NULL};
    char *exe = NULL;
    const char *penv = getenv("PATH");
    if (!penv || !penv[0]) penv = "/usr/local/bin:/usr/bin:/bin";
    for (int ni = 0; names[ni] && !exe; ni++) {
        const char *start = penv;
        while (*start) {
            const char *end = strchr(start, ':');
            size_t dl = end ? (size_t)(end - start) : strlen(start);
            if (dl > 0 && dl < 4000) {
                char cand[4096];
                memcpy(cand, start, dl);
                cand[dl] = '/';
                snprintf(cand + dl + 1, sizeof(cand) - dl - 1, "%s", names[ni]);
                if (access(cand, X_OK) == 0) {
                    struct stat st;
                    if (stat(cand, &st) == 0 && S_ISREG(st.st_mode)) {
                        exe = strdup(cand);
                        break;
                    }
                }
            }
            if (!end) break;
            start = end + 1;
        }
    }
    if (!exe) return NULL;

    int fds[2];
    if (pipe(fds) != 0) {
        free(exe);
        return NULL;
    }
    pid_t pid = fork();
    if (pid < 0) {
        close(fds[0]);
        close(fds[1]);
        free(exe);
        return NULL;
    }
    if (pid == 0) {
        int devnull = open("/dev/null", O_RDWR);
        if (devnull >= 0) {
            dup2(devnull, STDIN_FILENO);
            dup2(devnull, STDERR_FILENO);
            if (devnull > 2) close(devnull);
        }
        dup2(fds[1], STDOUT_FILENO);
        close(fds[0]);
        close(fds[1]);
        char *argv[] = {exe, "-f", "1", "-l", "2", (char *)path, "-", NULL};
        execvp(exe, argv);
        _exit(127);
    }
    free(exe);
    close(fds[1]);

    struct buf out = {0};
    {
        struct timespec ts;
        clock_gettime(CLOCK_MONOTONIC, &ts);
        double mono_deadline = (double)ts.tv_sec + (double)ts.tv_nsec / 1e9 + 2.0;
        for (;;) {
            clock_gettime(CLOCK_MONOTONIC, &ts);
            double nowm = (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
            double rem = mono_deadline - nowm;
            if (rem <= 0) {
                kill(pid, SIGKILL);
                break;
            }
            struct pollfd pfd;
            pfd.fd = fds[0];
            pfd.events = POLLIN;
            pfd.revents = 0;
            int ms = (int)(rem * 1000.0) + 1;
            int pr = poll(&pfd, 1, ms);
            if (pr < 0) {
                if (errno == EINTR) continue;
                break;
            }
            if (pr == 0) {
                kill(pid, SIGKILL);
                break;
            }
            unsigned char chunk[16384];
            ssize_t r = read(fds[0], chunk, sizeof(chunk));
            if (r > 0) {
                buf_putn(&out, (const char *)chunk, (size_t)r);
            } else if (r == 0) {
                break;
            } else if (errno == EINTR) {
                continue;
            } else {
                break;
            }
        }
    }
    close(fds[0]);
    int status = 0;
    while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
    *out_len = out.len;
    if (!out.data) out.data = (char *)malloc(1);   /* successful spawn with empty stdout is not a spawn failure */
    return (unsigned char *)out.data;
}

/* ── JSON emitters matching read_preview's dicts ── */
static void emit_missing(void) {
    fputs("{\"ok\":false,\"error\":\"missing\"}", stdout);
}

static void emit_forbidden(void) {
    fputs("{\"ok\":false,\"error\":\"forbidden\"}", stdout);
}

static int cmp_names(const void *a, const void *b) {
    const char *const *sa = (const char *const *)a;
    const char *const *sb = (const char *const *)b;
    return strcmp(*sa, *sb);
}

static void emit_dir(const char *real, long long sz, double mt, uint32_t max_chars) {
    (void)max_chars;
    char **names = NULL;
    size_t count = 0, cap = 0;
    DIR *d = opendir(real);
    if (d) {
        struct dirent *de;
        while ((de = readdir(d)) != NULL) {
            if (de->d_name[0] == '.') continue;
            if (count == cap) {
                size_t ncap = cap ? cap * 2 : 16;
                char **nn = (char **)realloc(names, ncap * sizeof(char *));
                if (!nn) break;
                names = nn;
                cap = ncap;
            }
            char *copy = strdup(de->d_name);
            if (!copy) break;
            names[count++] = copy;
        }
        closedir(d);
    }
    if (count > 1) qsort(names, count, sizeof(char *), cmp_names);
    size_t keep = count < DIR_LIST_LIMIT ? count : DIR_LIST_LIMIT;

    struct buf out = {0};
    buf_puts(&out, "{\"ok\":true,\"kind\":\"dir\",\"size\":");
    buf_put_ll(&out, sz);
    buf_puts(&out, ",\"mtime\":");
    buf_put_double(&out, mt);
    buf_puts(&out, ",\"text\":");
    /* join kept names with newline, JSON-escaped as one string */
    struct buf joined = {0};
    for (size_t i = 0; i < keep; i++) {
        if (i) buf_putc(&joined, '\n');
        buf_puts(&joined, names[i]);
    }
    struct cps cp = decode_utf8((const unsigned char *)(joined.data ? joined.data : ""), joined.len);
    buf_put_json_cps(&out, cp.v, cp.len);
    free(cp.v);
    free(joined.data);
    buf_puts(&out, ",\"count\":");
    buf_put_ll(&out, (long long)keep);
    buf_puts(&out, "}");
    if (out.data) fwrite(out.data, 1, out.len, stdout);
    free(out.data);
    for (size_t i = 0; i < count; i++) free(names[i]);
    free(names);
}

static void emit_nonreg(double mt) {
    struct buf out = {0};
    buf_puts(&out, "{\"ok\":true,\"kind\":\"file\",\"size\":0,\"mtime\":");
    buf_put_double(&out, mt);
    buf_puts(&out, ",\"text\":\"\"}");
    if (out.data) fwrite(out.data, 1, out.len, stdout);
    free(out.data);
}

static void emit_pdf(const char *real, long long sz, double mt, uint32_t max_chars, bool have_text) {
    if (!have_text) {
        struct buf out = {0};
        buf_puts(&out, "{\"ok\":true,\"kind\":\"pdf\",\"size\":");
        buf_put_ll(&out, sz);
        buf_puts(&out, ",\"mtime\":");
        buf_put_double(&out, mt);
        buf_puts(&out, ",\"text\":\"\"}");
        if (out.data) fwrite(out.data, 1, out.len, stdout);
        free(out.data);
        return;
    }
    size_t raw_len = 0;
    unsigned char *raw = collect_pdf_text(real, &raw_len);
    if (!raw) {
        emit_pdf(real, sz, mt, max_chars, false);
        return;
    }
    struct cps cp = decode_utf8(raw, raw_len);
    free(raw);
    bool truncated = cp.len > (size_t)max_chars;
    size_t n = truncated ? (size_t)max_chars : cp.len;
    size_t a = 0, b = n;
    while (a < b && is_unicode_space(cp.v[a])) a++;
    while (b > a && is_unicode_space(cp.v[b - 1])) b--;
    struct buf out = {0};
    buf_puts(&out, "{\"ok\":true,\"kind\":\"pdf\",\"size\":");
    buf_put_ll(&out, sz);
    buf_puts(&out, ",\"mtime\":");
    buf_put_double(&out, mt);
    buf_puts(&out, ",\"text\":");
    buf_put_json_cps(&out, cp.v + a, b - a);
    buf_puts(&out, ",\"truncated\":");
    buf_puts(&out, truncated ? "true" : "false");
    buf_puts(&out, "}");
    if (out.data) fwrite(out.data, 1, out.len, stdout);
    free(out.data);
    free(cp.v);
}

static void emit_file(const char *kind, long long sz, double mt, const char *text,
                      size_t text_len, bool has_truncated, bool truncated) {
    struct cps cp = decode_utf8((const unsigned char *)text, text_len);
    size_t n = cp.len;
    struct buf out = {0};
    buf_puts(&out, "{\"ok\":true,\"kind\":\"");
    buf_puts(&out, kind);
    buf_puts(&out, "\",\"size\":");
    buf_put_ll(&out, sz);
    buf_puts(&out, ",\"mtime\":");
    buf_put_double(&out, mt);
    buf_puts(&out, ",\"text\":");
    buf_put_json_cps(&out, cp.v, n);
    if (has_truncated) {
        buf_puts(&out, ",\"truncated\":");
        buf_puts(&out, truncated ? "true" : "false");
    }
    buf_puts(&out, "}");
    free(cp.v);
    if (out.data) fwrite(out.data, 1, out.len, stdout);
    free(out.data);
}

int main(int argc, char **argv) {
    const char *path_arg = NULL;
    long long max_chars_ll = PREVIEW_DEFAULT_CHARS;
    if (argc >= 2 && strcmp(argv[1], "preview") == 0) {
        if (argc >= 3) path_arg = argv[2];
        for (int i = 3; i < argc; i++) {
            if ((strcmp(argv[i], "--max-chars") == 0 || strcmp(argv[i], "--maxChars") == 0) && i + 1 < argc) {
                char *end = NULL;
                long long v = strtoll(argv[++i], &end, 10);
                if (end && *end == '\0' && end != argv[i]) {
                    if (v < PREVIEW_MIN_CHARS) v = PREVIEW_MIN_CHARS;
                    if (v > PREVIEW_MAX_CHARS) v = PREVIEW_MAX_CHARS;
                    max_chars_ll = v;
                } else {
                    max_chars_ll = PREVIEW_DEFAULT_CHARS;
                }
            } else {
                fprintf(stderr, "usage: %s preview <path> [--max-chars <64..65536>]\n", argv[0]);
                return 2;
            }
        }
    } else if (argc >= 2 && argv[1][0] != '-') {
        path_arg = argv[1];
        for (int i = 2; i < argc; i++) {
            if ((strcmp(argv[i], "--max-chars") == 0 || strcmp(argv[i], "--maxChars") == 0) && i + 1 < argc) {
                char *end = NULL;
                long long v = strtoll(argv[++i], &end, 10);
                if (end && *end == '\0' && end != argv[i]) {
                    if (v < PREVIEW_MIN_CHARS) v = PREVIEW_MIN_CHARS;
                    if (v > PREVIEW_MAX_CHARS) v = PREVIEW_MAX_CHARS;
                    max_chars_ll = v;
                }
            } else {
                fprintf(stderr, "usage: %s preview <path> [--max-chars <64..65536>]\n", argv[0]);
                return 2;
            }
        }
    } else {
        fprintf(stderr, "usage: %s preview <path> [--max-chars <64..65536>]\n", argv[0]);
        return 2;
    }
    if (!path_arg) {
        fprintf(stderr, "usage: %s preview <path> [--max-chars <64..65536>]\n", argv[0]);
        return 2;
    }
    uint32_t max_chars = (uint32_t)max_chars_ll;

    char *p = expand_user(path_arg);
    if (!p) { emit_missing(); return 0; }
    struct stat lst;
    if (lstat(p, &lst) != 0) {
        free(p);
        emit_missing();
        return 0;
    }
    char *real = safe_preview_path(p);
    free(p);
    if (!real) {
        emit_forbidden();
        return 0;
    }
    struct stat st;
    if (lstat(real, &st) != 0) {
        free(real);
        emit_missing();
        return 0;
    }
    long long sz = (long long)st.st_size;
    double mt = stat_mtime(&st);

    if (S_ISDIR(st.st_mode)) {
        emit_dir(real, sz, mt, max_chars);
        free(real);
        return 0;
    }
    if (!S_ISREG(st.st_mode)) {
        emit_nonreg(mt);
        free(real);
        return 0;
    }
    if (has_pdf_ext(real)) {
        emit_pdf(real, sz, mt, max_chars, true);
        free(real);
        return 0;
    }
    if (has_text_ext(real) || sz <= 65536) {
        int fd = open(real, O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
        if (fd >= 0) {
            struct stat fst;
            if (fstat(fd, &fst) != 0) {
                close(fd);
                emit_file("file", sz, mt, "", 0, false, false);
                free(real);
                return 0;
            }
            if (!S_ISREG(fst.st_mode)) {
                close(fd);
                emit_nonreg(stat_mtime(&fst));
                free(real);
                return 0;
            }
            size_t limit = (size_t)max_chars * 2;
            unsigned char *raw = (unsigned char *)malloc(limit + 1);
            if (raw) {
                size_t total = 0;
                while (total < limit) {
                    ssize_t r = read(fd, raw + total, limit - total);
                    if (r > 0) {
                        total += (size_t)r;
                    } else if (r == 0) {
                        break;
                    } else if (errno == EINTR) {
                        continue;
                    } else {
                        break;
                    }
                }
                close(fd);
                long nul = find_nul(raw, total);
                if (nul < 0) {
                    struct cps cp = decode_utf8(raw, total);
                    bool truncated = cp.len > (size_t)max_chars || sz > (long long)total;
                    size_t n = cp.len > (size_t)max_chars ? (size_t)max_chars : cp.len;
                    struct buf out = {0};
                    buf_puts(&out, "{\"ok\":true,\"kind\":\"text\",\"size\":");
                    buf_put_ll(&out, sz);
                    buf_puts(&out, ",\"mtime\":");
                    buf_put_double(&out, mt);
                    buf_puts(&out, ",\"text\":");
                    buf_put_json_cps(&out, cp.v, n);
                    buf_puts(&out, ",\"truncated\":");
                    buf_puts(&out, truncated ? "true" : "false");
                    buf_puts(&out, "}");
                    if (out.data) fwrite(out.data, 1, out.len, stdout);
                    free(out.data);
                    free(cp.v);
                    free(raw);
                    free(real);
                    return 0;
                }
                if (nul >= 64 && prefix_has_nonspace(raw, (size_t)nul)) {
                    struct cps cp = decode_utf8(raw, (size_t)nul);
                    bool truncated = cp.len > (size_t)max_chars || sz > (long long)total;
                    size_t n = cp.len > (size_t)max_chars ? (size_t)max_chars : cp.len;
                    struct buf out = {0};
                    buf_puts(&out, "{\"ok\":true,\"kind\":\"text\",\"size\":");
                    buf_put_ll(&out, sz);
                    buf_puts(&out, ",\"mtime\":");
                    buf_put_double(&out, mt);
                    buf_puts(&out, ",\"text\":");
                    buf_put_json_cps(&out, cp.v, n);
                    buf_puts(&out, ",\"truncated\":");
                    buf_puts(&out, truncated ? "true" : "false");
                    buf_puts(&out, "}");
                    if (out.data) fwrite(out.data, 1, out.len, stdout);
                    free(out.data);
                    free(cp.v);
                    free(raw);
                    free(real);
                    return 0;
                }
                free(raw);
            } else {
                close(fd);
            }
        }
    }
    emit_file("file", sz, mt, "", 0, false, false);
    free(real);
    return 0;
}
