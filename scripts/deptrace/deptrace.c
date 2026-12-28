#define _GNU_SOURCE

#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <unistd.h>

#ifndef PATH_MAX
#define PATH_MAX 4096
#endif

#ifndef PIPE_BUF
#define PIPE_BUF 4096
#endif

#ifndef O_CLOEXEC
#define O_CLOEXEC 0
#endif

#ifndef F_DUPFD_CLOEXEC
#define F_DUPFD_CLOEXEC 1030
#endif

#ifndef AT_EMPTY_PATH
#define AT_EMPTY_PATH 0x1000
#endif

#define LOG_BUF_MAX PIPE_BUF
#define DEDUP_SLOTS 1024
#define DEDUP_PATH_MAX 256

extern char **environ;

struct dedup_entry {
    uint64_t hash;
    char tag;
    uint8_t mirror_all;
    uint16_t len;
    char path[DEDUP_PATH_MAX];
};

static pthread_mutex_t g_mu = PTHREAD_MUTEX_INITIALIZER;
static int g_init_done = 0;
static int g_atfork_done = 0;
static int g_enabled = 0;
static char g_trace_dir[PATH_MAX];
static size_t g_trace_dir_len = 0;
#define MAX_MIRROR_DIRS 4
#define NORM_MAX_DEPTH (PATH_MAX / 2 + 1)
static char g_mirror_dirs[MAX_MIRROR_DIRS][PATH_MAX];
static size_t g_mirror_dirs_len[MAX_MIRROR_DIRS];
static int g_mirror_dir_count = 0;
static int g_mirror_dir_overflow = 0;
static int g_mirror_nested = 0;
static char g_self_lib[PATH_MAX];
static size_t g_self_lib_len = 0;

static int g_log_fd = -1;
static pid_t g_log_pid = -1;
static dev_t g_log_dev = 0;
static ino_t g_log_ino = 0;

static char g_log_path[PATH_MAX];
static char g_enc_buf[LOG_BUF_MAX];
static char g_rec_buf[LOG_BUF_MAX];
static char g_abs_buf[PATH_MAX];
static char g_base_buf[PATH_MAX];
static char g_joined_buf[PATH_MAX * 2];
static char g_cand_buf[PATH_MAX];
static size_t g_norm_lens[NORM_MAX_DEPTH];
static char g_fd_target_buf[PATH_MAX];

static struct dedup_entry g_dedup[DEDUP_SLOTS];

static __thread int g_in_hook = 0;

/* Real libc function pointers */
static int (*real_open)(const char *, int, ...) = NULL;
static int (*real_open64)(const char *, int, ...) = NULL;
static int (*real_openat)(int, const char *, int, ...) = NULL;
static int (*real_openat64)(int, const char *, int, ...) = NULL;
static FILE *(*real_fopen)(const char *, const char *) = NULL;
static FILE *(*real_fopen64)(const char *, const char *) = NULL;
static int (*real_stat)(const char *, struct stat *) = NULL;
static int (*real_lstat)(const char *, struct stat *) = NULL;
static int (*real_fstatat)(int, const char *, struct stat *, int) = NULL;
static int (*real_stat64)(const char *, struct stat64 *) = NULL;
static int (*real_lstat64)(const char *, struct stat64 *) = NULL;
static int (*real_fstatat64)(int, const char *, struct stat64 *, int) = NULL;
static int (*real_statx)(int, const char *, int, unsigned int, struct statx *) = NULL;
static int (*real_xstat)(int, const char *, struct stat *) = NULL;
static int (*real_lxstat)(int, const char *, struct stat *) = NULL;
static int (*real_fxstatat)(int, int, const char *, struct stat *, int) = NULL;
static int (*real_xstat64)(int, const char *, struct stat64 *) = NULL;
static int (*real_lxstat64)(int, const char *, struct stat64 *) = NULL;
static int (*real_fxstatat64)(int, int, const char *, struct stat64 *, int) = NULL;
static int (*real_access)(const char *, int) = NULL;
static int (*real_faccessat)(int, const char *, int, int) = NULL;
static int (*real_faccessat2)(int, const char *, int, int) = NULL;
static DIR *(*real_opendir)(const char *) = NULL;
static DIR *(*real_fdopendir)(int) = NULL;
static int (*real_execve)(const char *, char *const[], char *const[]) = NULL;
static int (*real_execv)(const char *, char *const[]) = NULL;
static int (*real_execvp)(const char *, char *const[]) = NULL;
static int (*real_execvpe)(const char *, char *const[], char *const[]) = NULL;
static int (*real_posix_spawn)(pid_t *, const char *, const posix_spawn_file_actions_t *,
                               const posix_spawnattr_t *, char *const[], char *const[]) = NULL;
static int (*real_posix_spawnp)(pid_t *, const char *, const posix_spawn_file_actions_t *,
                                const posix_spawnattr_t *, char *const[], char *const[]) = NULL;

static void resolve_sym(void **slot, const char *name) {
    if (*slot == NULL) {
        *slot = dlsym(RTLD_NEXT, name);
    }
}

static void init_syms_locked(void) {
    resolve_sym((void **)&real_open, "open");
    resolve_sym((void **)&real_open64, "open64");
    resolve_sym((void **)&real_openat, "openat");
    resolve_sym((void **)&real_openat64, "openat64");
    resolve_sym((void **)&real_fopen, "fopen");
    resolve_sym((void **)&real_fopen64, "fopen64");
    resolve_sym((void **)&real_stat, "stat");
    resolve_sym((void **)&real_lstat, "lstat");
    resolve_sym((void **)&real_fstatat, "fstatat");
    resolve_sym((void **)&real_stat64, "stat64");
    resolve_sym((void **)&real_lstat64, "lstat64");
    resolve_sym((void **)&real_fstatat64, "fstatat64");
    resolve_sym((void **)&real_statx, "statx");
    resolve_sym((void **)&real_xstat, "__xstat");
    resolve_sym((void **)&real_lxstat, "__lxstat");
    resolve_sym((void **)&real_fxstatat, "__fxstatat");
    resolve_sym((void **)&real_xstat64, "__xstat64");
    resolve_sym((void **)&real_lxstat64, "__lxstat64");
    resolve_sym((void **)&real_fxstatat64, "__fxstatat64");
    resolve_sym((void **)&real_access, "access");
    resolve_sym((void **)&real_faccessat, "faccessat");
    resolve_sym((void **)&real_faccessat2, "faccessat2");
    resolve_sym((void **)&real_opendir, "opendir");
    resolve_sym((void **)&real_fdopendir, "fdopendir");
    resolve_sym((void **)&real_execve, "execve");
    resolve_sym((void **)&real_execv, "execv");
    resolve_sym((void **)&real_execvp, "execvp");
    resolve_sym((void **)&real_execvpe, "execvpe");
    resolve_sym((void **)&real_posix_spawn, "posix_spawn");
    resolve_sym((void **)&real_posix_spawnp, "posix_spawnp");
}

static size_t fmt_uint(unsigned long v, char *buf, size_t sz) {
    char tmp[32];
    size_t n = 0;
    if (sz == 0) {
        return 0;
    }
    if (v == 0) {
        buf[0] = '0';
        return 1;
    }
    while (v > 0 && n < sizeof(tmp)) {
        tmp[n++] = (char)('0' + (v % 10));
        v /= 10;
    }
    size_t out = 0;
    while (n > 0 && out < sz) {
        buf[out++] = tmp[--n];
    }
    return out;
}

static void atfork_prepare(void) {
    pthread_mutex_lock(&g_mu);
}

static void atfork_parent(void) {
    pthread_mutex_unlock(&g_mu);
}

static void atfork_child(void) {
    pthread_mutex_init(&g_mu, NULL);
    g_log_pid = -1;
    memset(g_dedup, 0, sizeof(g_dedup));
}

static void strip_trailing_slashes(char *p, size_t *len_out) {
    size_t n = strlen(p);
    while (n > 1 && p[n - 1] == '/') {
        p[--n] = '\0';
    }
    *len_out = n;
}

static bool same_dir_norm(const char *a, const char *b) {
    if (!a || !b) {
        return false;
    }
    size_t la = strlen(a);
    size_t lb = strlen(b);
    while (la > 1 && a[la - 1] == '/') {
        la--;
    }
    while (lb > 1 && b[lb - 1] == '/') {
        lb--;
    }
    return la == lb && memcmp(a, b, la) == 0;
}

static bool same_dir_len(const char *a, size_t alen, const char *b, size_t blen) {
    while (alen > 1 && a[alen - 1] == '/') {
        alen--;
    }
    while (blen > 1 && b[blen - 1] == '/') {
        blen--;
    }
    return alen == blen && memcmp(a, b, alen) == 0;
}

static bool mirror_list_has_len_locked(const char *dir, size_t len) {
    for (int i = 0; i < g_mirror_dir_count; i++) {
        if (same_dir_len(dir, len, g_mirror_dirs[i], g_mirror_dirs_len[i])) {
            return true;
        }
    }
    return false;
}

static int mirror_list_add_locked(const char *dir, size_t len) {
    if (len == 0 || dir[0] != '/') {
        return 0;
    }
    while (len > 1 && dir[len - 1] == '/') {
        len--;
    }
    if (len >= PATH_MAX) {
        return -1;
    }
    if (g_trace_dir_len > 0 && same_dir_len(dir, len, g_trace_dir, g_trace_dir_len)) {
        return 0;
    }
    if (mirror_list_has_len_locked(dir, len)) {
        return 0;
    }
    if (g_mirror_dir_count >= MAX_MIRROR_DIRS) {
        return -1;
    }
    int idx = g_mirror_dir_count++;
    memcpy(g_mirror_dirs[idx], dir, len);
    g_mirror_dirs[idx][len] = '\0';
    g_mirror_dirs_len[idx] = len;
    return 0;
}

static void ensure_init_locked(void) {
    if (!g_atfork_done) {
        g_atfork_done = 1;
        pthread_atfork(atfork_prepare, atfork_parent, atfork_child);
    }
    if (g_init_done) {
        return;
    }
    g_init_done = 1;
    init_syms_locked();

    const char *dir = getenv("MACSHELL_DEPTRACE_DIR");
    if (dir && dir[0] == '/') {
        size_t dlen = strlen(dir);
        if (dlen < sizeof(g_trace_dir)) {
            memcpy(g_trace_dir, dir, dlen + 1);
            strip_trailing_slashes(g_trace_dir, &g_trace_dir_len);
            g_enabled = 1;
        }
    }

    const char *mdir = getenv("MACSHELL_DEPTRACE_MIRROR_DIR");
    if (mdir && mdir[0]) {
        const char *p = mdir;
        while (*p) {
            const char *sep = strchr(p, ':');
            size_t mlen = sep ? (size_t)(sep - p) : strlen(p);
            if (mlen > 0) {
                if (mirror_list_add_locked(p, mlen) != 0) {
                    g_mirror_dir_overflow = 1;
                }
            }
            if (!sep) {
                break;
            }
            p = sep + 1;
        }
    }

    const char *mn = getenv("MACSHELL_DEPTRACE_MIRROR_NESTED");
    if (mn && strcmp(mn, "1") == 0) {
        g_mirror_nested = 1;
    }

    Dl_info info;
    if (dladdr((void *)(uintptr_t)&ensure_init_locked, &info) != 0 && info.dli_fname && info.dli_fname[0]) {
        if (realpath(info.dli_fname, g_self_lib) == NULL) {
            if (info.dli_fname[0] == '/' && strlen(info.dli_fname) < sizeof(g_self_lib)) {
                strcpy(g_self_lib, info.dli_fname);
            } else {
                g_self_lib[0] = '\0';
            }
        }
    }
    if (g_self_lib[0] == '\0') {
        const char *env_lib = getenv("MACSHELL_DEPTRACE_LIB");
        if (env_lib && env_lib[0] == '/' && strlen(env_lib) < sizeof(g_self_lib)) {
            strcpy(g_self_lib, env_lib);
        }
    }
    g_self_lib_len = strlen(g_self_lib);
}

static void ensure_init(void) {
    int saved = errno;
    g_in_hook++;
    pthread_mutex_lock(&g_mu);
    ensure_init_locked();
    pthread_mutex_unlock(&g_mu);
    g_in_hook--;
    errno = saved;
}

__attribute__((constructor))
static void deptrace_ctor(void) {
    ensure_init();
}

static bool has_prefix(const char *s, const char *pref) {
    size_t n = strlen(pref);
    return strncmp(s, pref, n) == 0;
}

static bool is_under_dir(const char *p, const char *dir, size_t dir_len) {
    if (dir_len == 0) {
        return false;
    }
    if (strncmp(p, dir, dir_len) != 0) {
        return false;
    }
    return p[dir_len] == '\0' || p[dir_len] == '/';
}

static bool is_proc_fd_dir(const char *abs_path) {
    if (!abs_path || strncmp(abs_path, "/proc/", 6) != 0) {
        return false;
    }
    const char *rest = abs_path + 6;
    if (strcmp(rest, "self/fd") == 0 || strcmp(rest, "thread-self/fd") == 0) {
        return true;
    }
    const char *slash = strchr(rest, '/');
    if (!slash) {
        return false;
    }
    if (slash == rest) {
        return false;
    }
    for (const char *c = rest; c < slash; c++) {
        if (*c < '0' || *c > '9') {
            return false;
        }
    }
    return strcmp(slash, "/fd") == 0;
}

static bool should_skip_path(char tag, const char *abs_path) {
    if (tag == 'X' || tag == 'E') {
        return false;
    }
    if (is_under_dir(abs_path, g_trace_dir, g_trace_dir_len)) {
        return true;
    }
    for (int i = 0; i < g_mirror_dir_count; i++) {
        if (is_under_dir(abs_path, g_mirror_dirs[i], g_mirror_dirs_len[i])) {
            return true;
        }
    }
    if (strcmp(abs_path, "/proc") == 0 || has_prefix(abs_path, "/proc/") ||
        strcmp(abs_path, "/sys") == 0 || has_prefix(abs_path, "/sys/") ||
        strcmp(abs_path, "/dev") == 0 || has_prefix(abs_path, "/dev/")) {
        return true;
    }
    if (has_prefix(abs_path, "/usr/lib/python") ||
        has_prefix(abs_path, "/usr/lib64/python") ||
        has_prefix(abs_path, "/usr/lib/node_modules")) {
        return true;
    }
    return false;
}

static void close_log_fd_locked(void) {
    if (g_log_fd >= 0) {
        struct stat st;
        if (fstat(g_log_fd, &st) == 0 && st.st_dev == g_log_dev && st.st_ino == g_log_ino) {
            close(g_log_fd);
        }
        g_log_fd = -1;
        g_log_dev = 0;
        g_log_ino = 0;
        g_log_pid = -1;
    }
}

static __attribute__((noinline)) int ensure_log_fd_locked(void) {
    if (!g_enabled || g_trace_dir_len == 0) {
        return -1;
    }
    pid_t cur_pid = getpid();
    if (g_log_fd >= 0 && g_log_pid == cur_pid) {
        struct stat st;
        if (fstat(g_log_fd, &st) == 0 && st.st_dev == g_log_dev && st.st_ino == g_log_ino) {
            return g_log_fd;
        }
        /* FD was closed or reused by the application; never touch it. */
        g_log_fd = -1;
        g_log_dev = 0;
        g_log_ino = 0;
        g_log_pid = -1;
    } else if (g_log_fd >= 0 && g_log_pid != cur_pid) {
        /* Inherited across fork: close only if it still refers to our old log inode. */
        close_log_fd_locked();
        memset(g_dedup, 0, sizeof(g_dedup));
    }

    char pid_buf[32];
    size_t pid_len = fmt_uint((unsigned long)cur_pid, pid_buf, sizeof(pid_buf));
    if (g_trace_dir_len + 1 + pid_len + 4 + 1 > sizeof(g_log_path)) {
        return -1;
    }
    size_t pos = 0;
    memcpy(g_log_path + pos, g_trace_dir, g_trace_dir_len);
    pos += g_trace_dir_len;
    g_log_path[pos++] = '/';
    memcpy(g_log_path + pos, pid_buf, pid_len);
    pos += pid_len;
    memcpy(g_log_path + pos, ".log", 4);
    pos += 4;
    g_log_path[pos] = '\0';

    int raw_fd = (int)syscall(SYS_openat, AT_FDCWD, g_log_path,
                              O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
    if (raw_fd < 0) {
        return -1;
    }

    static const int min_fds[] = { 900, 500, 200, 50 };
    int fd = -1;
    for (size_t i = 0; i < sizeof(min_fds) / sizeof(min_fds[0]); i++) {
        fd = fcntl(raw_fd, F_DUPFD_CLOEXEC, min_fds[i]);
        if (fd >= 0) {
            close(raw_fd);
            break;
        }
    }
    if (fd < 0) {
        fd = raw_fd;
    }

    struct stat st;
    if (fstat(fd, &st) != 0) {
        close(fd);
        return -1;
    }

    g_log_fd = fd;
    g_log_pid = cur_pid;
    g_log_dev = st.st_dev;
    g_log_ino = st.st_ino;
    return g_log_fd;
}

static __attribute__((noinline)) void write_ephemeral_locked(const char *dir, size_t dir_len,
                                                             pid_t cur_pid, const char *buf,
                                                             size_t total) {
    if (dir_len == 0 || total == 0) {
        return;
    }
    char pid_buf[32];
    size_t pid_len = fmt_uint((unsigned long)cur_pid, pid_buf, sizeof(pid_buf));
    if (dir_len + 1 + pid_len + 4 + 1 > sizeof(g_log_path)) {
        return;
    }
    size_t pos = 0;
    memcpy(g_log_path + pos, dir, dir_len);
    pos += dir_len;
    g_log_path[pos++] = '/';
    memcpy(g_log_path + pos, pid_buf, pid_len);
    pos += pid_len;
    memcpy(g_log_path + pos, ".log", 4);
    pos += 4;
    g_log_path[pos] = '\0';

    int fd = (int)syscall(SYS_openat, AT_FDCWD, g_log_path,
                          O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
    if (fd < 0) {
        return;
    }
    ssize_t rc = write(fd, buf, total);
    (void)rc;
    close(fd);
}

static void write_mirrors_locked(pid_t cur_pid, const char *buf, size_t total) {
    for (int i = 0; i < g_mirror_dir_count; i++) {
        write_ephemeral_locked(g_mirror_dirs[i], g_mirror_dirs_len[i], cur_pid, buf, total);
    }
}

static uint64_t fnv1a(char tag, const char *s, size_t len) {
    uint64_t h = 14695981039346656037ULL;
    h ^= (unsigned char)tag;
    h *= 1099511628211ULL;
    for (size_t i = 0; i < len; i++) {
        h ^= (unsigned char)s[i];
        h *= 1099511628211ULL;
    }
    return h;
}

static bool dedup_check_and_insert_locked(char tag, const char *payload, size_t len,
                                           bool mirror_all) {
    if (len >= DEDUP_PATH_MAX) {
        return false;
    }
    uint8_t ma = mirror_all ? 1 : 0;
    uint64_t h = fnv1a(tag, payload, len);
    if (ma) {
        h ^= 0x9e3779b97f4a7c15ULL;
    }
    size_t idx = (size_t)(h & (DEDUP_SLOTS - 1));
    struct dedup_entry *e = &g_dedup[idx];
    if (e->len == len && e->tag == tag && e->mirror_all == ma &&
        e->hash == h && memcmp(e->path, payload, len) == 0) {
        return true;
    }
    e->hash = h;
    e->tag = tag;
    e->mirror_all = ma;
    e->len = (uint16_t)len;
    memcpy(e->path, payload, len);
    return false;
}

static void write_record_locked(char tag, const char *payload, size_t len, bool exec_ctx,
                                bool mirror_all) {
    if (len == 0) {
        return;
    }
    if (tag != 'E' && payload[0] != '/') {
        return;
    }
    /* Encode paths containing CR/LF using lowercase tag (r/l/s/x) with %25/%0A/%0D
     * escapes so multi-line records are never emitted and real POSIX paths stay tracked.
     * Uses g_enc_buf/g_rec_buf (protected by g_mu) so vfork() children with tiny stacks
     * (e.g. Qt QProcess clone(CLONE_VM|CLONE_VFORK)) never smash the parent stack frame. */
    bool needs_enc = false;
    if (tag != 'E') {
        for (size_t i = 0; i < len; i++) {
            if (payload[i] == '\n' || payload[i] == '\r') {
                needs_enc = true;
                break;
            }
        }
    }
    if (needs_enc) {
        size_t o = 0;
        bool overflow = false;
        for (size_t i = 0; i < len; i++) {
            unsigned char ch = (unsigned char)payload[i];
            if (ch == '\n' || ch == '\r' || ch == '%') {
                if (o + 3 > LOG_BUF_MAX - 3) {
                    overflow = true;
                    break;
                }
                g_enc_buf[o++] = '%';
                if (ch == '\n') {
                    g_enc_buf[o++] = '0';
                    g_enc_buf[o++] = 'A';
                } else if (ch == '\r') {
                    g_enc_buf[o++] = '0';
                    g_enc_buf[o++] = 'D';
                } else {
                    g_enc_buf[o++] = '2';
                    g_enc_buf[o++] = '5';
                }
            } else {
                if (o + 1 > LOG_BUF_MAX - 3) {
                    overflow = true;
                    break;
                }
                g_enc_buf[o++] = (char)ch;
            }
        }
        if (overflow) {
            tag = 'E';
            payload = "path-too-long";
            len = strlen(payload);
        } else {
            if (tag == 'R') tag = 'r';
            else if (tag == 'L') tag = 'l';
            else if (tag == 'S') tag = 's';
            else if (tag == 'X') tag = 'x';
            else {
                tag = 'E';
                payload = "path-contains-newline";
                len = strlen(payload);
            }
            if (tag != 'E') {
                payload = g_enc_buf;
                len = o;
            }
        }
    }
    if (len + 3 > LOG_BUF_MAX) {
        tag = 'E';
        payload = "path-too-long";
        len = strlen(payload);
    }

    pid_t cur_pid = getpid();
    /* In an exec* hook running inside a vfork/CLONE_VM child (getpid() != g_log_pid),
     * write via a local O_CLOEXEC FD and close it immediately without mutating
     * the parent's shared g_log_fd/g_log_pid/g_log_dev/g_log_ino/g_dedup state. */
    if (exec_ctx && cur_pid != g_log_pid) {
        if (!g_enabled || g_trace_dir_len == 0) {
            return;
        }
        g_rec_buf[0] = tag;
        g_rec_buf[1] = ' ';
        memcpy(g_rec_buf + 2, payload, len);
        g_rec_buf[2 + len] = '\n';
        size_t total = len + 3;
        write_ephemeral_locked(g_trace_dir, g_trace_dir_len, cur_pid, g_rec_buf, total);
        if (mirror_all) {
            write_mirrors_locked(cur_pid, g_rec_buf, total);
        }
        return;
    }

    int fd = ensure_log_fd_locked();
    if (fd < 0 && (!mirror_all || g_mirror_dir_count == 0)) {
        return;
    }
    if (dedup_check_and_insert_locked(tag, payload, len, mirror_all)) {
        return;
    }

    g_rec_buf[0] = tag;
    g_rec_buf[1] = ' ';
    memcpy(g_rec_buf + 2, payload, len);
    g_rec_buf[2 + len] = '\n';
    size_t total = len + 3;
    if (fd >= 0) {
        ssize_t rc = write(fd, g_rec_buf, total);
        (void)rc;
    }
    if (mirror_all) {
        write_mirrors_locked(cur_pid, g_rec_buf, total);
    }
}

static void log_record_ctx(char tag, const char *payload, bool exec_ctx, bool mirror_all) {
    if (!g_enabled || !payload || !payload[0]) {
        return;
    }
    if (should_skip_path(tag, payload)) {
        return;
    }
    int saved = errno;
    pthread_mutex_lock(&g_mu);
    write_record_locked(tag, payload, strlen(payload), exec_ctx, mirror_all);
    pthread_mutex_unlock(&g_mu);
    errno = saved;
}

static int normalize_path_locked(const char *in, char *out, size_t out_sz) {
    if (!in || in[0] != '/' || out_sz < 2) {
        return -1;
    }
    size_t depth = 0;
    size_t pos = 0;
    const char *p = in;

    while (*p) {
        while (*p == '/') {
            p++;
        }
        if (!*p) {
            break;
        }
        const char *start = p;
        while (*p && *p != '/') {
            p++;
        }
        size_t clen = (size_t)(p - start);
        if (clen == 1 && start[0] == '.') {
            continue;
        }
        if (clen == 2 && start[0] == '.' && start[1] == '.') {
            if (depth > 0) {
                depth--;
                pos = g_norm_lens[depth];
            }
            continue;
        }
        if (depth >= NORM_MAX_DEPTH) {
            return -1;
        }
        if (pos + 1 + clen + 1 > out_sz) {
            return -1;
        }
        g_norm_lens[depth++] = pos;
        out[pos++] = '/';
        memcpy(out + pos, start, clen);
        pos += clen;
    }
    if (pos == 0) {
        out[0] = '/';
        out[1] = '\0';
        return 0;
    }
    out[pos] = '\0';
    return 0;
}

static int resolve_path_locked(int dirfd, const char *path, char *out, size_t out_sz) {
    if (!path || !path[0]) {
        return -1;
    }
    if (path[0] == '/') {
        return normalize_path_locked(path, out, out_sz);
    }

    if (dirfd == AT_FDCWD) {
        long rc = syscall(SYS_getcwd, g_base_buf, sizeof(g_base_buf));
        if (rc <= 0 || g_base_buf[0] != '/') {
            return -3;
        }
    } else if (dirfd >= 0) {
        char linkp[64];
        char fd_buf[32];
        size_t fdl = fmt_uint((unsigned long)(unsigned int)dirfd, fd_buf, sizeof(fd_buf));
        memcpy(linkp, "/proc/self/fd/", 14);
        memcpy(linkp + 14, fd_buf, fdl);
        linkp[14 + fdl] = '\0';
        long n = syscall(SYS_readlinkat, AT_FDCWD, linkp, g_base_buf, sizeof(g_base_buf) - 1);
        if (n <= 0 || g_base_buf[0] != '/') {
            return -3;
        }
        g_base_buf[n] = '\0';
    } else {
        return -3;
    }

    size_t blen = strlen(g_base_buf);
    size_t plen = strlen(path);
    if (blen + 1 + plen + 1 > sizeof(g_joined_buf)) {
        return -1;
    }
    memcpy(g_joined_buf, g_base_buf, blen);
    g_joined_buf[blen] = '/';
    memcpy(g_joined_buf + blen + 1, path, plen + 1);
    return normalize_path_locked(g_joined_buf, out, out_sz);
}

static void log_path_at_locked(char tag, int dirfd, const char *path, bool exec_ctx) {
    int rc = resolve_path_locked(dirfd, path, g_abs_buf, sizeof(g_abs_buf));
    if (rc == 0) {
        if (!should_skip_path(tag, g_abs_buf)) {
            write_record_locked(tag, g_abs_buf, strlen(g_abs_buf), exec_ctx, true);
        }
    } else if (rc == -1) {
        write_record_locked('E', "path-too-long", strlen("path-too-long"), exec_ctx, true);
    } else {
        write_record_locked('E', "dirfd-resolve-failed", strlen("dirfd-resolve-failed"), exec_ctx, true);
    }
}

static void log_path_at_ctx(char tag, int dirfd, const char *path, bool exec_ctx) {
    if (!g_enabled || !path || !path[0]) {
        return;
    }
    int saved = errno;
    pthread_mutex_lock(&g_mu);
    log_path_at_locked(tag, dirfd, path, exec_ctx);
    pthread_mutex_unlock(&g_mu);
    errno = saved;
}

static void log_path_at(char tag, int dirfd, const char *path) {
    log_path_at_ctx(tag, dirfd, path, false);
}

static void log_path_and_maybe_close_proc_fd(char tag, int dirfd, const char *path) {
    if (!g_enabled || !path || !path[0]) {
        return;
    }
    int saved = errno;
    pthread_mutex_lock(&g_mu);
    int rc = resolve_path_locked(dirfd, path, g_abs_buf, sizeof(g_abs_buf));
    if (rc == 0) {
        if (is_proc_fd_dir(g_abs_buf)) {
            close_log_fd_locked();
        } else if (!should_skip_path(tag, g_abs_buf)) {
            write_record_locked(tag, g_abs_buf, strlen(g_abs_buf), false, true);
        }
    } else if (rc == -1) {
        write_record_locked('E', "path-too-long", strlen("path-too-long"), false, true);
    } else {
        write_record_locked('E', "dirfd-resolve-failed", strlen("dirfd-resolve-failed"), false, true);
    }
    pthread_mutex_unlock(&g_mu);
    errno = saved;
}

static const char *find_env_val(char *const envp[], const char *key, size_t key_len) {
    if (!envp) {
        return NULL;
    }
    for (size_t i = 0; envp[i] != NULL; i++) {
        if (strncmp(envp[i], key, key_len) == 0 && envp[i][key_len] == '=') {
            return envp[i] + key_len + 1;
        }
    }
    return NULL;
}

static bool preload_contains_self(const char *val) {
    if (!val || g_self_lib_len == 0) {
        return false;
    }
    const char *p = val;
    while (*p) {
        while (*p == ':' || *p == ' ' || *p == '\t') {
            p++;
        }
        const char *start = p;
        while (*p && *p != ':' && *p != ' ' && *p != '\t') {
            p++;
        }
        size_t len = (size_t)(p - start);
        if (len == g_self_lib_len && memcmp(start, g_self_lib, len) == 0) {
            return true;
        }
    }
    return false;
}

struct env_alloc {
    char **envp;
    char *ld_str;
    char *dir_str;
    char *mirror_str;
};

static void free_env_alloc(struct env_alloc *ea) {
    if (!ea) {
        return;
    }
    free(ea->ld_str);
    free(ea->dir_str);
    free(ea->mirror_str);
    free(ea->envp);
    ea->ld_str = NULL;
    ea->dir_str = NULL;
    ea->mirror_str = NULL;
    ea->envp = NULL;
}

static int append_mirror_token(char *buf, size_t cap, int *count, size_t *len,
                               const char *dir, size_t dlen) {
    while (dlen > 1 && dir[dlen - 1] == '/') {
        dlen--;
    }
    if (dlen == 0 || dir[0] != '/') {
        return 0;
    }
    if (dlen >= PATH_MAX) {
        return -1;
    }
    size_t pos = 0;
    while (pos < *len) {
        const char *sep = memchr(buf + pos, ':', *len - pos);
        size_t tlen = sep ? (size_t)(sep - (buf + pos)) : (*len - pos);
        if (tlen == dlen && memcmp(buf + pos, dir, dlen) == 0) {
            return 0;
        }
        if (!sep) {
            break;
        }
        pos += tlen + 1;
    }
    if (*count >= MAX_MIRROR_DIRS) {
        return -1;
    }
    size_t need = dlen + (*count > 0 ? 1 : 0);
    if (*len + need + 1 > cap) {
        return -1;
    }
    if (*count > 0) {
        buf[(*len)++] = ':';
    }
    memcpy(buf + *len, dir, dlen);
    *len += dlen;
    buf[*len] = '\0';
    (*count)++;
    return 0;
}

static bool mirror_env_has_abs(const char *s) {
    if (!s) {
        return false;
    }
    const char *p = s;
    while (*p) {
        const char *sep = strchr(p, ':');
        size_t len = sep ? (size_t)(sep - p) : strlen(p);
        if (len > 0 && p[0] == '/') {
            return true;
        }
        if (!sep) {
            break;
        }
        p = sep + 1;
    }
    return false;
}

static int build_mirror_list(const char *existing, bool include_parent,
                             const char *add_trace, size_t add_trace_len,
                             char **out, size_t *out_len) {
    size_t cap = (size_t)MAX_MIRROR_DIRS * PATH_MAX + 1;
    char *buf = (char *)malloc(cap);
    if (!buf) {
        return -1;
    }
    buf[0] = '\0';
    int count = 0;
    size_t len = 0;
    if (existing && existing[0]) {
        const char *p = existing;
        while (*p) {
            const char *sep = strchr(p, ':');
            size_t tlen = sep ? (size_t)(sep - p) : strlen(p);
            if (tlen > 0 && append_mirror_token(buf, cap, &count, &len, p, tlen) != 0) {
                free(buf);
                return -1;
            }
            if (!sep) {
                break;
            }
            p = sep + 1;
        }
    }
    if (include_parent) {
        for (int i = 0; i < g_mirror_dir_count; i++) {
            if (append_mirror_token(buf, cap, &count, &len,
                                    g_mirror_dirs[i], g_mirror_dirs_len[i]) != 0) {
                free(buf);
                return -1;
            }
        }
    }
    if (add_trace && add_trace_len > 0) {
        if (append_mirror_token(buf, cap, &count, &len, add_trace, add_trace_len) != 0) {
            free(buf);
            return -1;
        }
    }
    *out = buf;
    *out_len = len;
    return 0;
}

/* The shim's own path does not exist here (bwrap child after pivot_root): ld.so would complain on the stderr of every
 * program in the sandbox. Return envp without this library; other preloads stay. */
static char *const *drop_self_preload(char *const envp[], struct env_alloc *ea) {
    const char *cur_ld = NULL;
    size_t count = 0;
    for (; envp && envp[count] != NULL; count++) {
        if (strncmp(envp[count], "LD_PRELOAD=", 11) == 0) {
            cur_ld = envp[count] + 11;
        }
    }
    if (!preload_contains_self(cur_ld)) {
        return envp;
    }
    char **out = (char **)malloc((count + 1) * sizeof(char *));
    char *ld = (char *)malloc(11 + strlen(cur_ld) + 1);
    if (!out || !ld) {
        free(out);
        free(ld);
        return envp;
    }
    size_t out_n = 0;
    for (size_t i = 0; i < count; i++) {
        if (strncmp(envp[i], "LD_PRELOAD=", 11) != 0) {
            out[out_n++] = envp[i];
        }
    }
    memcpy(ld, "LD_PRELOAD=", 11);
    size_t n = 11;
    for (const char *p = cur_ld; *(p += strspn(p, ": \t")) != '\0'; ) {
        size_t len = strcspn(p, ": \t");
        if (len != g_self_lib_len || memcmp(p, g_self_lib, len) != 0) {
            if (n > 11) {
                ld[n++] = ':';
            }
            memcpy(ld + n, p, len);
            n += len;
        }
        p += len;
    }
    ld[n] = '\0';
    if (n > 11) {
        out[out_n++] = ld;
    }
    out[out_n] = NULL;
    ea->ld_str = ld;
    ea->envp = out;
    return out;
}

static char *const *prepare_envp(char *const envp[], struct env_alloc *ea, bool exec_ctx) {
    ea->envp = NULL;
    ea->ld_str = NULL;
    ea->dir_str = NULL;
    ea->mirror_str = NULL;
    if (g_self_lib_len > 0) {
        int saved = errno;
        bool hidden = syscall(SYS_faccessat, AT_FDCWD, g_self_lib, R_OK, 0) != 0;
        errno = saved;
        if (hidden) {
            /* Untraced from here on; reaches the log only if the trace dir is still visible. */
            log_record_ctx('E', "shim-hidden", exec_ctx, true);
            return drop_self_preload(envp, ea);
        }
    }
    if (!g_enabled || g_trace_dir_len == 0 || g_self_lib_len == 0) {
        return envp;
    }

    const char *cur_ld = NULL;
    const char *cur_dir = NULL;
    const char *cur_mirror = NULL;
    const char *cur_mn = NULL;
    size_t count = 0;
    if (envp) {
        for (; envp[count] != NULL; count++) {
            if (strncmp(envp[count], "LD_PRELOAD=", 11) == 0) {
                cur_ld = envp[count] + 11;
            } else if (cur_dir == NULL && strncmp(envp[count], "MACSHELL_DEPTRACE_DIR=", 22) == 0) {
                cur_dir = envp[count] + 22;
            } else if (cur_mirror == NULL && strncmp(envp[count], "MACSHELL_DEPTRACE_MIRROR_DIR=", 29) == 0) {
                cur_mirror = envp[count] + 29;
            } else if (cur_mn == NULL && strncmp(envp[count], "MACSHELL_DEPTRACE_MIRROR_NESTED=", 32) == 0) {
                cur_mn = envp[count] + 32;
            }
        }
    }

    bool ld_ok = preload_contains_self(cur_ld);
    bool has_abs_dir = (cur_dir != NULL && cur_dir[0] == '/');
    bool nested_dir = (has_abs_dir && !same_dir_norm(cur_dir, g_trace_dir));
    bool has_abs_mirror = mirror_env_has_abs(cur_mirror);

    bool want_mirror_nested = (g_mirror_nested != 0);
    if (cur_mn != NULL) {
        want_mirror_nested = (strcmp(cur_mn, "1") == 0);
    } else if (!want_mirror_nested) {
        const char *env_mn = getenv("MACSHELL_DEPTRACE_MIRROR_NESTED");
        if (env_mn && strcmp(env_mn, "1") == 0) {
            want_mirror_nested = true;
        }
    }

    const char *inject_mirror = NULL;
    bool nested_needs_mirror = false;

    if (nested_dir) {
        if (!want_mirror_nested) {
            /* Preserve the nested tracer's MACSHELL_DEPTRACE_DIR so inner check-cache
             * invocations receive their own child logs; mark only this trace incomplete
             * while still passing inherited mirror dirs to the grandchild. */
            bool fail_closed = (g_mirror_dir_overflow != 0);
            char *built = NULL;
            size_t built_len = 0;
            if (!fail_closed && g_mirror_dir_count > 0) {
                if (build_mirror_list(cur_mirror, true, NULL, 0, &built, &built_len) != 0) {
                    fail_closed = true;
                } else {
                    size_t cur_len = cur_mirror ? strlen(cur_mirror) : 0;
                    bool same = has_abs_mirror && built_len == cur_len &&
                                memcmp(built, cur_mirror, cur_len) == 0;
                    if (!same) {
                        char *ms = (char *)malloc(29 + built_len + 1);
                        if (!ms) {
                            fail_closed = true;
                        } else {
                            memcpy(ms, "MACSHELL_DEPTRACE_MIRROR_DIR=", 29);
                            memcpy(ms + 29, built, built_len + 1);
                            ea->mirror_str = ms;
                            inject_mirror = ms + 29;
                        }
                    }
                    free(built);
                }
            }
            log_record_ctx('E', "nested-deptrace", exec_ctx, fail_closed);
        } else {
            nested_needs_mirror = true;
            if (g_mirror_dir_overflow) {
                log_record_ctx('E', "nested-deptrace", exec_ctx, true);
                nested_needs_mirror = false;
            } else {
                char *built = NULL;
                size_t built_len = 0;
                if (build_mirror_list(cur_mirror, true, g_trace_dir, g_trace_dir_len,
                                      &built, &built_len) != 0) {
                    log_record_ctx('E', "nested-deptrace", exec_ctx, true);
                    nested_needs_mirror = false;
                } else {
                    size_t cur_len = cur_mirror ? strlen(cur_mirror) : 0;
                    bool same = has_abs_mirror && built_len == cur_len &&
                                memcmp(built, cur_mirror, cur_len) == 0;
                    if (!same) {
                        char *ms = (char *)malloc(29 + built_len + 1);
                        if (!ms) {
                            log_record_ctx('E', "nested-deptrace", exec_ctx, true);
                            nested_needs_mirror = false;
                        } else {
                            memcpy(ms, "MACSHELL_DEPTRACE_MIRROR_DIR=", 29);
                            memcpy(ms + 29, built, built_len + 1);
                            ea->mirror_str = ms;
                            inject_mirror = ms + 29;
                        }
                    }
                    free(built);
                }
            }
        }
    } else if (g_mirror_dir_count > 0 || g_mirror_dir_overflow) {
        bool fail_closed = (g_mirror_dir_overflow != 0);
        if (!fail_closed) {
            char *built = NULL;
            size_t built_len = 0;
            if (build_mirror_list(has_abs_mirror ? cur_mirror : NULL, true, NULL, 0,
                                  &built, &built_len) != 0) {
                fail_closed = true;
            } else {
                size_t cur_len = cur_mirror ? strlen(cur_mirror) : 0;
                bool same = has_abs_mirror && built_len == cur_len &&
                            memcmp(built, cur_mirror, cur_len) == 0;
                if (!same) {
                    char *ms = (char *)malloc(29 + built_len + 1);
                    if (!ms) {
                        fail_closed = true;
                    } else {
                        memcpy(ms, "MACSHELL_DEPTRACE_MIRROR_DIR=", 29);
                        memcpy(ms + 29, built, built_len + 1);
                        ea->mirror_str = ms;
                        inject_mirror = ms + 29;
                        nested_needs_mirror = true;
                    }
                }
                free(built);
            }
        }
        if (fail_closed) {
            log_record_ctx('E', "nested-deptrace", exec_ctx, true);
        }
    }

    bool dir_ok = has_abs_dir;
    bool mirror_ok = (inject_mirror == NULL);
    if (ld_ok && dir_ok && mirror_ok) {
        return envp;
    }

    char **out = (char **)malloc((count + 4) * sizeof(char *));
    if (!out) {
        if (nested_needs_mirror) {
            log_record_ctx('E', "nested-deptrace", exec_ctx, true);
        }
        return envp;
    }

    size_t out_n = 0;
    if (envp) {
        for (size_t i = 0; i < count; i++) {
            if (!ld_ok && strncmp(envp[i], "LD_PRELOAD=", 11) == 0) {
                continue;
            }
            if (!dir_ok && strncmp(envp[i], "MACSHELL_DEPTRACE_DIR=", 22) == 0) {
                continue;
            }
            if (!mirror_ok && strncmp(envp[i], "MACSHELL_DEPTRACE_MIRROR_DIR=", 29) == 0) {
                continue;
            }
            out[out_n++] = envp[i];
        }
    }

    if (!ld_ok) {
        size_t old_len = (cur_ld && cur_ld[0]) ? strlen(cur_ld) : 0;
        size_t need = 11 + old_len + (old_len ? 1 : 0) + g_self_lib_len + 1;
        char *ld = (char *)malloc(need);
        if (!ld) {
            free(out);
            if (nested_needs_mirror) {
                log_record_ctx('E', "nested-deptrace", exec_ctx, true);
            }
            return envp;
        }
        size_t p = 0;
        memcpy(ld + p, "LD_PRELOAD=", 11);
        p += 11;
        if (old_len > 0) {
            memcpy(ld + p, cur_ld, old_len);
            p += old_len;
            ld[p++] = ':';
        }
        memcpy(ld + p, g_self_lib, g_self_lib_len);
        p += g_self_lib_len;
        ld[p] = '\0';
        ea->ld_str = ld;
        out[out_n++] = ld;
    }

    if (!dir_ok) {
        size_t need = 22 + g_trace_dir_len + 1;
        char *ds = (char *)malloc(need);
        if (!ds) {
            free(ea->ld_str);
            ea->ld_str = NULL;
            free(out);
            if (nested_needs_mirror) {
                log_record_ctx('E', "nested-deptrace", exec_ctx, true);
            }
            return envp;
        }
        memcpy(ds, "MACSHELL_DEPTRACE_DIR=", 22);
        memcpy(ds + 22, g_trace_dir, g_trace_dir_len + 1);
        ea->dir_str = ds;
        out[out_n++] = ds;
    }

    if (!mirror_ok) {
        out[out_n++] = ea->mirror_str;
    }

    out[out_n] = NULL;
    ea->envp = out;
    return out;
}

static __attribute__((noinline)) void log_exec_target_oom_locked(const char *file, size_t flen,
                                                                 const char *path_env,
                                                                 bool exec_ctx) {
    pthread_mutex_lock(&g_mu);
    const char *p = path_env;
    while (1) {
        const char *sep = strchr(p, ':');
        size_t dlen = sep ? (size_t)(sep - p) : strlen(p);
        if (dlen == 0) {
            if (flen + 1 < sizeof(g_cand_buf)) {
                memcpy(g_cand_buf, file, flen + 1);
                if (syscall(SYS_faccessat, AT_FDCWD, g_cand_buf, X_OK, 0) == 0) {
                    log_path_at_locked('X', AT_FDCWD, g_cand_buf, exec_ctx);
                    break;
                }
            }
        } else if (flen < sizeof(g_cand_buf) - 2 && dlen < sizeof(g_cand_buf) - 2 - flen) {
            memcpy(g_cand_buf, p, dlen);
            g_cand_buf[dlen] = '/';
            memcpy(g_cand_buf + dlen + 1, file, flen + 1);
            if (syscall(SYS_faccessat, AT_FDCWD, g_cand_buf, X_OK, 0) == 0) {
                log_path_at_locked('X', AT_FDCWD, g_cand_buf, exec_ctx);
                break;
            }
        }
        if (!sep) {
            break;
        }
        p = sep + 1;
    }
    pthread_mutex_unlock(&g_mu);
}

static void log_exec_target(const char *file, bool use_path, char *const envp[], bool exec_ctx) {
    if (!g_enabled || !file || !file[0]) {
        return;
    }
    if (!use_path || strchr(file, '/') != NULL) {
        log_path_at_ctx('X', AT_FDCWD, file, exec_ctx);
        return;
    }
    const char *path_env = find_env_val(envp, "PATH", 4);
    if (!path_env) {
        path_env = getenv("PATH");
    }
    if (!path_env || !path_env[0]) {
        path_env = "/bin:/usr/bin";
    }
    size_t flen = strlen(file);
    int saved = errno;

    /* Scan PATH without holding g_mu over SYS_faccessat while keeping stack usage tiny. */
    size_t max_dlen = 0;
    if (flen < PATH_MAX - 2) {
        for (const char *q = path_env; ; ) {
            const char *sep = strchr(q, ':');
            size_t dlen = sep ? (size_t)(sep - q) : strlen(q);
            if (dlen > max_dlen && dlen <= PATH_MAX - 2 - flen) {
                max_dlen = dlen;
            }
            if (!sep) {
                break;
            }
            q = sep + 1;
        }
    }

    size_t cand_sz = (max_dlen > 0) ? (max_dlen + 1 + flen + 1) : 0;
    char *cand = (cand_sz > 0) ? (char *)malloc(cand_sz) : NULL;
    if (cand_sz > 0 && !cand) {
        log_exec_target_oom_locked(file, flen, path_env, exec_ctx);
        errno = saved;
        return;
    }

    const char *p = path_env;
    while (1) {
        const char *sep = strchr(p, ':');
        size_t dlen = sep ? (size_t)(sep - p) : strlen(p);
        if (dlen == 0) {
            if (flen + 1 < PATH_MAX && syscall(SYS_faccessat, AT_FDCWD, file, X_OK, 0) == 0) {
                log_path_at_ctx('X', AT_FDCWD, file, exec_ctx);
                break;
            }
        } else if (cand && flen < cand_sz - 2 && dlen <= cand_sz - 2 - flen) {
            memcpy(cand, p, dlen);
            cand[dlen] = '/';
            memcpy(cand + dlen + 1, file, flen + 1);
            if (syscall(SYS_faccessat, AT_FDCWD, cand, X_OK, 0) == 0) {
                log_path_at_ctx('X', AT_FDCWD, cand, exec_ctx);
                break;
            }
        }
        if (!sep) {
            break;
        }
        p = sep + 1;
    }
    free(cand);
    errno = saved;
}

static bool flags_need_mode(int flags) {
    if ((flags & O_CREAT) != 0) {
        return true;
    }
#ifdef O_TMPFILE
    if ((flags & O_TMPFILE) == O_TMPFILE) {
        return true;
    }
#endif
    return false;
}

/* ---- open / fopen hooks ---- */

int open(const char *pathname, int flags, ...) {
    mode_t mode = 0;
    if (flags_need_mode(flags)) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, unsigned int);
        va_end(ap);
    }
    if (!real_open) {
        resolve_sym((void **)&real_open, "open");
    }
    if (!real_open) {
        return (int)syscall(SYS_openat, AT_FDCWD, pathname, flags, mode);
    }
    if (g_in_hook) {
        return flags_need_mode(flags) ? real_open(pathname, flags, mode) : real_open(pathname, flags);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        char tag = (flags & O_DIRECTORY) ? 'L' : 'R';
        log_path_and_maybe_close_proc_fd(tag, AT_FDCWD, pathname);
    }
    int rc = flags_need_mode(flags) ? real_open(pathname, flags, mode) : real_open(pathname, flags);
    g_in_hook--;
    return rc;
}

int open64(const char *pathname, int flags, ...) {
    mode_t mode = 0;
    if (flags_need_mode(flags)) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, unsigned int);
        va_end(ap);
    }
    if (!real_open64) {
        resolve_sym((void **)&real_open64, "open64");
    }
    if (!real_open64) {
        return (int)syscall(SYS_openat, AT_FDCWD, pathname, flags, mode);
    }
    if (g_in_hook) {
        return flags_need_mode(flags) ? real_open64(pathname, flags, mode) : real_open64(pathname, flags);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        char tag = (flags & O_DIRECTORY) ? 'L' : 'R';
        log_path_and_maybe_close_proc_fd(tag, AT_FDCWD, pathname);
    }
    int rc = flags_need_mode(flags) ? real_open64(pathname, flags, mode) : real_open64(pathname, flags);
    g_in_hook--;
    return rc;
}

int openat(int dirfd, const char *pathname, int flags, ...) {
    mode_t mode = 0;
    if (flags_need_mode(flags)) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, unsigned int);
        va_end(ap);
    }
    if (!real_openat) {
        resolve_sym((void **)&real_openat, "openat");
    }
    if (!real_openat) {
        return (int)syscall(SYS_openat, dirfd, pathname, flags, mode);
    }
    if (g_in_hook) {
        return flags_need_mode(flags) ? real_openat(dirfd, pathname, flags, mode)
                                      : real_openat(dirfd, pathname, flags);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        char tag = (flags & O_DIRECTORY) ? 'L' : 'R';
        log_path_and_maybe_close_proc_fd(tag, dirfd, pathname);
    }
    int rc = flags_need_mode(flags) ? real_openat(dirfd, pathname, flags, mode)
                                  : real_openat(dirfd, pathname, flags);
    g_in_hook--;
    return rc;
}

int openat64(int dirfd, const char *pathname, int flags, ...) {
    mode_t mode = 0;
    if (flags_need_mode(flags)) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, unsigned int);
        va_end(ap);
    }
    if (!real_openat64) {
        resolve_sym((void **)&real_openat64, "openat64");
    }
    if (!real_openat64) {
        return (int)syscall(SYS_openat, dirfd, pathname, flags, mode);
    }
    if (g_in_hook) {
        return flags_need_mode(flags) ? real_openat64(dirfd, pathname, flags, mode)
                                      : real_openat64(dirfd, pathname, flags);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        char tag = (flags & O_DIRECTORY) ? 'L' : 'R';
        log_path_and_maybe_close_proc_fd(tag, dirfd, pathname);
    }
    int rc = flags_need_mode(flags) ? real_openat64(dirfd, pathname, flags, mode)
                                  : real_openat64(dirfd, pathname, flags);
    g_in_hook--;
    return rc;
}

FILE *fopen(const char *pathname, const char *mode) {
    if (!real_fopen) {
        resolve_sym((void **)&real_fopen, "fopen");
    }
    if (!real_fopen) {
        errno = ENOSYS;
        return NULL;
    }
    if (g_in_hook) {
        return real_fopen(pathname, mode);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_and_maybe_close_proc_fd('R', AT_FDCWD, pathname);
    }
    FILE *fp = real_fopen(pathname, mode);
    g_in_hook--;
    return fp;
}

FILE *fopen64(const char *pathname, const char *mode) {
    if (!real_fopen64) {
        resolve_sym((void **)&real_fopen64, "fopen64");
    }
    if (!real_fopen64) {
        errno = ENOSYS;
        return NULL;
    }
    if (g_in_hook) {
        return real_fopen64(pathname, mode);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_and_maybe_close_proc_fd('R', AT_FDCWD, pathname);
    }
    FILE *fp = real_fopen64(pathname, mode);
    g_in_hook--;
    return fp;
}

/* ---- stat / access hooks ---- */

int stat(const char *pathname, struct stat *statbuf) {
    if (!real_stat) {
        resolve_sym((void **)&real_stat, "stat");
    }
    if (!real_stat) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_stat(pathname, statbuf);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_at('S', AT_FDCWD, pathname);
    }
    int rc = real_stat(pathname, statbuf);
    g_in_hook--;
    return rc;
}

int lstat(const char *pathname, struct stat *statbuf) {
    if (!real_lstat) {
        resolve_sym((void **)&real_lstat, "lstat");
    }
    if (!real_lstat) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_lstat(pathname, statbuf);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_at('S', AT_FDCWD, pathname);
    }
    int rc = real_lstat(pathname, statbuf);
    g_in_hook--;
    return rc;
}

int fstatat(int dirfd, const char *pathname, struct stat *statbuf, int flags) {
    if (!real_fstatat) {
        resolve_sym((void **)&real_fstatat, "fstatat");
    }
    if (!real_fstatat) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_fstatat(dirfd, pathname, statbuf, flags);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled && !(pathname && pathname[0] == '\0' && (flags & AT_EMPTY_PATH))) {
        log_path_at('S', dirfd, pathname);
    }
    int rc = real_fstatat(dirfd, pathname, statbuf, flags);
    g_in_hook--;
    return rc;
}

int stat64(const char *pathname, struct stat64 *statbuf) {
    if (!real_stat64) {
        resolve_sym((void **)&real_stat64, "stat64");
    }
    if (!real_stat64) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_stat64(pathname, statbuf);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_at('S', AT_FDCWD, pathname);
    }
    int rc = real_stat64(pathname, statbuf);
    g_in_hook--;
    return rc;
}

int lstat64(const char *pathname, struct stat64 *statbuf) {
    if (!real_lstat64) {
        resolve_sym((void **)&real_lstat64, "lstat64");
    }
    if (!real_lstat64) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_lstat64(pathname, statbuf);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_at('S', AT_FDCWD, pathname);
    }
    int rc = real_lstat64(pathname, statbuf);
    g_in_hook--;
    return rc;
}

int fstatat64(int dirfd, const char *pathname, struct stat64 *statbuf, int flags) {
    if (!real_fstatat64) {
        resolve_sym((void **)&real_fstatat64, "fstatat64");
    }
    if (!real_fstatat64) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_fstatat64(dirfd, pathname, statbuf, flags);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled && !(pathname && pathname[0] == '\0' && (flags & AT_EMPTY_PATH))) {
        log_path_at('S', dirfd, pathname);
    }
    int rc = real_fstatat64(dirfd, pathname, statbuf, flags);
    g_in_hook--;
    return rc;
}

int statx(int dirfd, const char *pathname, int flags, unsigned int mask, struct statx *statxbuf) {
    if (!real_statx) {
        resolve_sym((void **)&real_statx, "statx");
    }
    if (!real_statx) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_statx(dirfd, pathname, flags, mask, statxbuf);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled && !(pathname && pathname[0] == '\0' && (flags & AT_EMPTY_PATH))) {
        log_path_at('S', dirfd, pathname);
    }
    int rc = real_statx(dirfd, pathname, flags, mask, statxbuf);
    g_in_hook--;
    return rc;
}

int __xstat(int ver, const char *path, struct stat *stat_buf) {
    if (!real_xstat) {
        resolve_sym((void **)&real_xstat, "__xstat");
    }
    if (!real_xstat) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_xstat(ver, path, stat_buf);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_at('S', AT_FDCWD, path);
    }
    int rc = real_xstat(ver, path, stat_buf);
    g_in_hook--;
    return rc;
}

int __lxstat(int ver, const char *path, struct stat *stat_buf) {
    if (!real_lxstat) {
        resolve_sym((void **)&real_lxstat, "__lxstat");
    }
    if (!real_lxstat) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_lxstat(ver, path, stat_buf);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_at('S', AT_FDCWD, path);
    }
    int rc = real_lxstat(ver, path, stat_buf);
    g_in_hook--;
    return rc;
}

int __fxstatat(int ver, int dirfd, const char *path, struct stat *stat_buf, int flags) {
    if (!real_fxstatat) {
        resolve_sym((void **)&real_fxstatat, "__fxstatat");
    }
    if (!real_fxstatat) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_fxstatat(ver, dirfd, path, stat_buf, flags);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled && !(path && path[0] == '\0' && (flags & AT_EMPTY_PATH))) {
        log_path_at('S', dirfd, path);
    }
    int rc = real_fxstatat(ver, dirfd, path, stat_buf, flags);
    g_in_hook--;
    return rc;
}

int __xstat64(int ver, const char *path, struct stat64 *stat_buf) {
    if (!real_xstat64) {
        resolve_sym((void **)&real_xstat64, "__xstat64");
    }
    if (!real_xstat64) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_xstat64(ver, path, stat_buf);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_at('S', AT_FDCWD, path);
    }
    int rc = real_xstat64(ver, path, stat_buf);
    g_in_hook--;
    return rc;
}

int __lxstat64(int ver, const char *path, struct stat64 *stat_buf) {
    if (!real_lxstat64) {
        resolve_sym((void **)&real_lxstat64, "__lxstat64");
    }
    if (!real_lxstat64) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_lxstat64(ver, path, stat_buf);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_at('S', AT_FDCWD, path);
    }
    int rc = real_lxstat64(ver, path, stat_buf);
    g_in_hook--;
    return rc;
}

int __fxstatat64(int ver, int dirfd, const char *path, struct stat64 *stat_buf, int flags) {
    if (!real_fxstatat64) {
        resolve_sym((void **)&real_fxstatat64, "__fxstatat64");
    }
    if (!real_fxstatat64) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_fxstatat64(ver, dirfd, path, stat_buf, flags);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled && !(path && path[0] == '\0' && (flags & AT_EMPTY_PATH))) {
        log_path_at('S', dirfd, path);
    }
    int rc = real_fxstatat64(ver, dirfd, path, stat_buf, flags);
    g_in_hook--;
    return rc;
}

int access(const char *pathname, int mode) {
    if (!real_access) {
        resolve_sym((void **)&real_access, "access");
    }
    if (!real_access) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_access(pathname, mode);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_at('S', AT_FDCWD, pathname);
    }
    int rc = real_access(pathname, mode);
    g_in_hook--;
    return rc;
}

int faccessat(int dirfd, const char *pathname, int mode, int flags) {
    if (!real_faccessat) {
        resolve_sym((void **)&real_faccessat, "faccessat");
    }
    if (!real_faccessat) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_faccessat(dirfd, pathname, mode, flags);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_at('S', dirfd, pathname);
    }
    int rc = real_faccessat(dirfd, pathname, mode, flags);
    g_in_hook--;
    return rc;
}

int faccessat2(int dirfd, const char *pathname, int mode, int flags) {
    if (!real_faccessat2) {
        resolve_sym((void **)&real_faccessat2, "faccessat2");
    }
    if (!real_faccessat2) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_faccessat2(dirfd, pathname, mode, flags);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_at('S', dirfd, pathname);
    }
    int rc = real_faccessat2(dirfd, pathname, mode, flags);
    g_in_hook--;
    return rc;
}

/* ---- directory listing hooks ---- */

DIR *opendir(const char *name) {
    if (!real_opendir) {
        resolve_sym((void **)&real_opendir, "opendir");
    }
    if (!real_opendir) {
        errno = ENOSYS;
        return NULL;
    }
    if (g_in_hook) {
        return real_opendir(name);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled) {
        log_path_and_maybe_close_proc_fd('L', AT_FDCWD, name);
    }
    DIR *d = real_opendir(name);
    g_in_hook--;
    return d;
}

DIR *fdopendir(int fd) {
    if (!real_fdopendir) {
        resolve_sym((void **)&real_fdopendir, "fdopendir");
    }
    if (!real_fdopendir) {
        errno = ENOSYS;
        return NULL;
    }
    if (g_in_hook) {
        return real_fdopendir(fd);
    }
    g_in_hook++;
    ensure_init();
    if (g_enabled && fd >= 0) {
        int saved = errno;
        pthread_mutex_lock(&g_mu);
        char linkp[64];
        char fd_buf[32];
        size_t fdl = fmt_uint((unsigned long)(unsigned int)fd, fd_buf, sizeof(fd_buf));
        memcpy(linkp, "/proc/self/fd/", 14);
        memcpy(linkp + 14, fd_buf, fdl);
        linkp[14 + fdl] = '\0';
        long n = syscall(SYS_readlinkat, AT_FDCWD, linkp, g_fd_target_buf, sizeof(g_fd_target_buf) - 1);
        if (n > 0 && g_fd_target_buf[0] == '/') {
            g_fd_target_buf[n] = '\0';
            if (is_proc_fd_dir(g_fd_target_buf)) {
                close_log_fd_locked();
            } else {
                log_path_at_locked('L', AT_FDCWD, g_fd_target_buf, false);
            }
        }
        pthread_mutex_unlock(&g_mu);
        errno = saved;
    }
    DIR *d = real_fdopendir(fd);
    g_in_hook--;
    return d;
}

/* ---- exec / posix_spawn hooks (with re-injection) ---- */

int execve(const char *pathname, char *const argv[], char *const envp[]) {
    if (!real_execve) {
        resolve_sym((void **)&real_execve, "execve");
    }
    if (!real_execve) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_execve(pathname, argv, envp);
    }
    g_in_hook++;
    ensure_init();
    struct env_alloc ea;
    char *const *use_env = prepare_envp(envp, &ea, true);
    if (g_enabled) {
        log_exec_target(pathname, false, use_env, true);
    }
    g_in_hook--;
    int rc = real_execve(pathname, argv, use_env);
    int saved = errno;
    g_in_hook++;
    free_env_alloc(&ea);
    g_in_hook--;
    errno = saved;
    return rc;
}

int execv(const char *pathname, char *const argv[]) {
    if (!real_execv) {
        resolve_sym((void **)&real_execv, "execv");
    }
    if (!real_execve) {
        resolve_sym((void **)&real_execve, "execve");
    }
    if (g_in_hook) {
        return real_execv ? real_execv(pathname, argv) : -1;
    }
    g_in_hook++;
    ensure_init();
    struct env_alloc ea;
    char *const *use_env = prepare_envp(environ, &ea, true);
    if (g_enabled) {
        log_exec_target(pathname, false, use_env, true);
    }
    int rc;
    g_in_hook--;
    if (ea.envp != NULL && real_execve != NULL) {
        rc = real_execve(pathname, argv, use_env);
    } else if (real_execv != NULL) {
        rc = real_execv(pathname, argv);
    } else {
        errno = ENOSYS;
        rc = -1;
    }
    int saved = errno;
    g_in_hook++;
    free_env_alloc(&ea);
    g_in_hook--;
    errno = saved;
    return rc;
}

int execvp(const char *file, char *const argv[]) {
    if (!real_execvp) {
        resolve_sym((void **)&real_execvp, "execvp");
    }
    if (!real_execvpe) {
        resolve_sym((void **)&real_execvpe, "execvpe");
    }
    if (g_in_hook) {
        return real_execvp ? real_execvp(file, argv) : -1;
    }
    g_in_hook++;
    ensure_init();
    struct env_alloc ea;
    char *const *use_env = prepare_envp(environ, &ea, true);
    if (g_enabled) {
        log_exec_target(file, true, use_env, true);
    }
    int rc;
    g_in_hook--;
    if (ea.envp != NULL && real_execvpe != NULL) {
        rc = real_execvpe(file, argv, use_env);
    } else if (real_execvp != NULL) {
        rc = real_execvp(file, argv);
    } else {
        errno = ENOSYS;
        rc = -1;
    }
    int saved = errno;
    g_in_hook++;
    free_env_alloc(&ea);
    g_in_hook--;
    errno = saved;
    return rc;
}

int execvpe(const char *file, char *const argv[], char *const envp[]) {
    if (!real_execvpe) {
        resolve_sym((void **)&real_execvpe, "execvpe");
    }
    if (!real_execvpe) {
        errno = ENOSYS;
        return -1;
    }
    if (g_in_hook) {
        return real_execvpe(file, argv, envp);
    }
    g_in_hook++;
    ensure_init();
    struct env_alloc ea;
    char *const *use_env = prepare_envp(envp, &ea, true);
    if (g_enabled) {
        log_exec_target(file, true, use_env, true);
    }
    g_in_hook--;
    int rc = real_execvpe(file, argv, use_env);
    int saved = errno;
    g_in_hook++;
    free_env_alloc(&ea);
    g_in_hook--;
    errno = saved;
    return rc;
}

int posix_spawn(pid_t *pid, const char *path,
                const posix_spawn_file_actions_t *file_actions,
                const posix_spawnattr_t *attrp,
                char *const argv[], char *const envp[]) {
    if (!real_posix_spawn) {
        resolve_sym((void **)&real_posix_spawn, "posix_spawn");
    }
    if (!real_posix_spawn) {
        return ENOSYS;
    }
    if (g_in_hook) {
        return real_posix_spawn(pid, path, file_actions, attrp, argv, envp);
    }
    g_in_hook++;
    ensure_init();
    struct env_alloc ea;
    char *const *use_env = prepare_envp(envp ? envp : environ, &ea, false);
    if (g_enabled) {
        log_exec_target(path, false, use_env, false);
    }
    int rc = real_posix_spawn(pid, path, file_actions, attrp, argv, use_env);
    free_env_alloc(&ea);
    g_in_hook--;
    return rc;
}

int posix_spawnp(pid_t *pid, const char *file,
                 const posix_spawn_file_actions_t *file_actions,
                 const posix_spawnattr_t *attrp,
                 char *const argv[], char *const envp[]) {
    if (!real_posix_spawnp) {
        resolve_sym((void **)&real_posix_spawnp, "posix_spawnp");
    }
    if (!real_posix_spawnp) {
        return ENOSYS;
    }
    if (g_in_hook) {
        return real_posix_spawnp(pid, file, file_actions, attrp, argv, envp);
    }
    g_in_hook++;
    ensure_init();
    struct env_alloc ea;
    char *const *use_env = prepare_envp(envp ? envp : environ, &ea, false);
    if (g_enabled) {
        log_exec_target(file, true, use_env, false);
    }
    int rc = real_posix_spawnp(pid, file, file_actions, attrp, argv, use_env);
    free_env_alloc(&ea);
    g_in_hook--;
    return rc;
}
