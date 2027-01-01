/*
 * Native directory walker for Spotlight fallback search (C99, libc/POSIX only).
 *
 * Mirrors the Python fallback walk in spotlight_search_core.py: skips dot entries and SKIP_DIRS,
 * never follows symlinked directories, traverses to depth 4, and matches names case-insensitively
 * (ASCII only; non-ASCII names/needles abort so the Python path handles them).
 * Uses raw getdents64 on Linux; other platforms return an error and the Python fallback runs.
 * Output records are 1 type byte ('d' dir, 's' symlink, 'f' file) + NUL-terminated path.
 */

#define _GNU_SOURCE

#include <dirent.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#define WALK_MAX_DEPTH 4
#define WALK_BUF_BYTES 32768

static inline unsigned char ascii_low(unsigned char c) {
    return (c >= 'A' && c <= 'Z') ? (unsigned char)(c + 32) : c;
}

static int name_matches(const char *name, size_t nlen, const char *needle, size_t qlen) {
    if (qlen == 0 || nlen < qlen) return 0;
    for (size_t i = 0; i + qlen <= nlen; i++) {
        size_t j = 0;
        while (j < qlen && ascii_low((unsigned char)name[i + j]) == ascii_low((unsigned char)needle[j])) j++;
        if (j == qlen) return 1;
    }
    return 0;
}

static int has_non_ascii(const char *s) {
    for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
        if (*p >= 0x80) return 1;
    }
    return 0;
}

static int is_skipped(const char *name, const char *const *skip, int nskip) {
    for (int i = 0; i < nskip; i++) {
        if (strcmp(name, skip[i]) == 0) return 1;
    }
    return 0;
}

struct strlist {
    char **items;
    size_t len;
    size_t cap;
};

static int strlist_push(struct strlist *l, char *s) {
    if (l->len == l->cap) {
        size_t ncap = l->cap ? l->cap * 2 : 8;
        char **n = realloc(l->items, ncap * sizeof(char *));
        if (!n) return 0;
        l->items = n;
        l->cap = ncap;
    }
    l->items[l->len++] = s;
    return 1;
}

static void strlist_free(struct strlist *l) {
    for (size_t i = 0; i < l->len; i++) free(l->items[i]);
    free(l->items);
    l->items = NULL;
    l->len = l->cap = 0;
}

struct walk_ctx {
    const char *needle;
    size_t qlen;
    const char *const *skip;
    int nskip;
    char *out;
    size_t out_cap;
    size_t out_len;
    size_t max_matches;
    size_t matches;
    size_t nodes;
    size_t max_nodes;
    long long deadline_ns;
    int err;
};

static long long now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (long long)ts.tv_sec * 1000000000LL + (long long)ts.tv_nsec;
}

static int emit_record(struct walk_ctx *c, char type, const char *path, size_t plen) {
    if (c->matches >= c->max_matches) return 0;
    if (c->out_len + 1 + plen + 1 > c->out_cap) {
        c->err = -2;
        return 0;
    }
    c->out[c->out_len++] = type;
    memcpy(c->out + c->out_len, path, plen);
    c->out_len += plen;
    c->out[c->out_len++] = '\0';
    c->matches++;
    return 1;
}

static int walk_dir(struct walk_ctx *c, const char *dirpath, int depth) {
    int fd = open(dirpath, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (fd < 0) return 1; /* unreadable dirs are skipped like the Python path */
    struct strlist dirm = {0}, filem = {0}, subdirs = {0};
    int stop = 0;
    size_t dlen = strlen(dirpath);
    if (dlen + 2 > 4096) {
        close(fd);
        return 1;
    }
    char buf[WALK_BUF_BYTES] __attribute__((aligned(8)));
    for (;;) {
        long nread = syscall(SYS_getdents64, fd, buf, sizeof(buf));
        if (nread <= 0) break;
        for (long b = 0; b < nread;) {
            struct dirent64 *ent = (struct dirent64 *)(buf + b);
            if (ent->d_reclen <= 0) {
                stop = 1;
                break;
            }
            b += ent->d_reclen;
            const char *name = ent->d_name;
            if (name[0] == '.') continue;
            if (++c->nodes > c->max_nodes) {
                c->err = -4;
                stop = 1;
                break;
            }
            if ((c->nodes & 255) == 0 && now_ns() > c->deadline_ns) {
                c->err = -4;
                stop = 1;
                break;
            }
            if (has_non_ascii(name)) {
                c->err = -3;
                stop = 1;
                break;
            }
            size_t nlen = strlen(name);
            char full[4096];
            if (dlen + 1 + nlen + 1 > sizeof(full)) {
                c->err = -4;
                stop = 1;
                break;
            }
            memcpy(full, dirpath, dlen);
            full[dlen] = '/';
            memcpy(full + dlen + 1, name, nlen + 1);
            unsigned char dtype = ent->d_type;
            int is_dir_real = 0, is_link = 0;
            if (dtype == DT_DIR) {
                is_dir_real = 1;
            } else if (dtype == DT_LNK) {
                is_link = 1;
            } else if (dtype == DT_UNKNOWN) {
                struct stat st;
                if (lstat(full, &st) != 0) continue;
                if (S_ISLNK(st.st_mode)) is_link = 1;
                else if (S_ISDIR(st.st_mode)) is_dir_real = 1;
            }
            if (is_dir_real) {
                if (is_skipped(name, c->skip, c->nskip)) continue;
                if (name_matches(name, nlen, c->needle, c->qlen)) {
                    char *dup = strdup(full);
                    if (!dup || !strlist_push(&dirm, dup)) {
                        free(dup);
                        c->err = -4;
                        stop = 1;
                        break;
                    }
                }
                if (depth < WALK_MAX_DEPTH) {
                    char *dup = strdup(full);
                    if (!dup || !strlist_push(&subdirs, dup)) {
                        free(dup);
                        c->err = -4;
                        stop = 1;
                        break;
                    }
                }
            } else if (is_link) {
                if (name_matches(name, nlen, c->needle, c->qlen)) {
                    char *dup = strdup(full);
                    struct stat st;
                    int link_to_dir = (stat(full, &st) == 0 && S_ISDIR(st.st_mode));
                    if (!dup || !strlist_push(link_to_dir ? &dirm : &filem, dup)) {
                        free(dup);
                        c->err = -4;
                        stop = 1;
                        break;
                    }
                }
            } else if (name_matches(name, nlen, c->needle, c->qlen)) {
                char *dup = strdup(full);
                if (!dup || !strlist_push(&filem, dup)) {
                    free(dup);
                    c->err = -4;
                    stop = 1;
                    break;
                }
            }
        }
        if (stop) break;
    }
    close(fd);
    if (!stop) {
        /* Emit per directory in Python order: dir-like hits, then file hits, then recurse. */
        for (size_t i = 0; i < dirm.len && !stop; i++) {
            const char *p = dirm.items[i];
            char type = 'd';
            struct stat st;
            if (lstat(p, &st) == 0 && S_ISLNK(st.st_mode)) type = 's';
            if (!emit_record(c, type, p, strlen(p))) stop = 1;
        }
        for (size_t i = 0; i < filem.len && !stop; i++) {
            const char *p = filem.items[i];
            if (!emit_record(c, 'f', p, strlen(p))) stop = 1;
        }
        for (size_t i = 0; i < subdirs.len && !stop; i++) {
            if (!walk_dir(c, subdirs.items[i], depth + 1)) stop = 1;
        }
    }
    strlist_free(&dirm);
    strlist_free(&filem);
    strlist_free(&subdirs);
    return !stop;
}

/* Returns number of records on success (>=0), or negative error code (Python falls back). */
int spotlight_walk_find(const char *root, const char *const *skip, int nskip, const char *needle,
                        size_t max_matches, size_t max_nodes, long long deadline_ns,
                        char *out, size_t out_cap, size_t *out_len) {
#if !defined(__linux__)
    (void)root; (void)skip; (void)nskip; (void)needle; (void)max_matches; (void)max_nodes;
    (void)deadline_ns; (void)out; (void)out_cap; (void)out_len;
    return -9;
#else
    if (!root || !needle || !out || !out_len || out_cap == 0) return -1;
    if (has_non_ascii(needle)) return -5;
    size_t qlen = strlen(needle);
    if (qlen == 0) return -1;
    struct walk_ctx c;
    memset(&c, 0, sizeof(c));
    c.needle = needle;
    c.qlen = qlen;
    c.skip = skip;
    c.nskip = nskip;
    c.out = out;
    c.out_cap = out_cap;
    c.max_matches = max_matches;
    c.max_nodes = max_nodes;
    c.deadline_ns = deadline_ns;
    walk_dir(&c, root, 0);
    *out_len = c.out_len;
    if (c.err) return c.err;
    return (int)c.matches;
#endif
}

static void probe_dir(const char *dirpath, int depth, const char *const *skip, int nskip,
                      size_t *count, size_t limit) {
    int fd = open(dirpath, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (fd < 0) return;
    struct strlist subdirs = {0};
    size_t dlen = strlen(dirpath);
    if (dlen + 2 > 4096) {
        close(fd);
        return;
    }
    char buf[WALK_BUF_BYTES] __attribute__((aligned(8)));
    while (*count < limit) {
        long nread = syscall(SYS_getdents64, fd, buf, sizeof(buf));
        if (nread <= 0) break;
        for (long b = 0; b < nread && *count < limit;) {
            struct dirent64 *ent = (struct dirent64 *)(buf + b);
            if (ent->d_reclen <= 0) break;
            b += ent->d_reclen;
            const char *name = ent->d_name;
            if (name[0] == '.') continue;
            if (++(*count) >= limit) break;
            size_t nlen = strlen(name);
            if (dlen + 1 + nlen + 1 > 4096) continue;
            unsigned char dtype = ent->d_type;
            int is_dir_real = 0;
            char full[4096];
            memcpy(full, dirpath, dlen);
            full[dlen] = '/';
            memcpy(full + dlen + 1, name, nlen + 1);
            if (dtype == DT_DIR) is_dir_real = 1;
            else if (dtype == DT_UNKNOWN) {
                struct stat st;
                if (lstat(full, &st) == 0 && S_ISDIR(st.st_mode)) is_dir_real = 1;
            }
            if (is_dir_real) {
                if (is_skipped(name, skip, nskip)) continue;
                if (depth < WALK_MAX_DEPTH) {
                    char *dup = strdup(full);
                    if (dup && !strlist_push(&subdirs, dup)) free(dup);
                }
            }
        }
    }
    close(fd);
    for (size_t i = 0; i < subdirs.len && *count < limit; i++) {
        probe_dir(subdirs.items[i], depth + 1, skip, nskip, count, limit);
    }
    strlist_free(&subdirs);
}

size_t spotlight_walk_probe(const char *root, const char *const *skip, int nskip, size_t limit) {
#if !defined(__linux__)
    (void)root; (void)skip; (void)nskip; (void)limit;
    return 0;
#else
    if (!root || !skip || limit == 0) return 0;
    size_t count = 0;
    probe_dir(root, 0, skip, nskip, &count, limit);
    return count;
#endif
}
