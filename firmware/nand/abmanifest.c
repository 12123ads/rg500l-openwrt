#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "abmanifest.h"
#include "abparts.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <fnmatch.h>
#include <limits.h>
#include <mbedtls/base64.h>
#include <mbedtls/sha256.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef AB_TEST_USIGN
#define AB_TEST_USIGN "/rom/usr/bin/usign"
#endif

static const char digits[] = "0123456789abcdef";

static void hex(const unsigned char *data, size_t n, char *out)
{
    for (size_t i = 0; i < n; i++) {
        *out++ = digits[data[i] >> 4];
        *out++ = digits[data[i] & 15];
    }
    *out = 0;
}

int ab_sha256_fd(int fd, size_t size, char out[65])
{
    unsigned char buf[16384], digest[32];
    mbedtls_sha256_context ctx;
    int rc = -1;
    mbedtls_sha256_init(&ctx);
    if (mbedtls_sha256_starts(&ctx, 0))
        goto done;
    for (size_t pos = 0; pos < size;) {
        size_t n = size - pos;
        ssize_t got = pread(fd, buf, n < sizeof(buf) ? n : sizeof(buf), pos);
        if (got <= 0 || mbedtls_sha256_update(&ctx, buf, got))
            goto done;
        pos += got;
    }
    if (!mbedtls_sha256_finish(&ctx, digest)) {
        hex(digest, sizeof(digest), out);
        rc = 0;
    }
done:
    mbedtls_sha256_free(&ctx);
    return rc;
}

/* The wire grammar has no optional keys, whitespace, escapes or free text.
 * Consume fixed tokens literally, including all locally determined values. */
static int take(const char **p, const char *s)
{
    size_t n = strlen(s);
    if (strncmp(*p, s, n))
        return 0;
    *p += n;
    return 1;
}

static int number(const char **p, unsigned *out)
{
    unsigned n = 0;
    if (**p < '1' || **p > '9')
        return 0;
    while (**p >= '0' && **p <= '9') {
        unsigned d = *(*p)++ - '0';
        if (n > (2147483647U - d) / 10)
            return 0;
        n = 10 * n + d;
    }
    *out = n;
    return 1;
}

static int field(const char **p, char *out, size_t n)
{
    if (strspn(*p, digits) != n)
        return 0;
    memcpy(out, *p, n);
    out[n] = 0;
    *p += n;
    return 1;
}

static int token_field(const char **p, char *out, size_t capacity)
{
    static const char names[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-";
    size_t n = strspn(*p, names);
    if (!n || n >= capacity)
        return 0;
    memcpy(out, *p, n);
    out[n] = 0;
    *p += n;
    return 1;
}

static int region(const char **p, struct ab_region *r, unsigned version)
{
    char token[128];
    snprintf(token, sizeof(token), "{\"capacity\":%u,\"kind\":\"", r->capacity);
    if (!take(p, token))
        return 0;
    if (!r->length) {
        if (!take(p, "system")) return 0;
        r->kind = AB_SYSTEM;
    } else if (version == 1) {
        if (!take(p, "pinned")) return 0;
        r->kind = AB_PINNED;
    } else if (take(p, "payload")) {
        r->kind = AB_PAYLOAD;
    } else {
        if (!take(p, "clone")) return 0;
        r->kind = AB_CLONE;
    }
    snprintf(token, sizeof(token), "\",\"label\":\"%s\",\"length\":", r->label);
    if (!take(p, token) || !number(p, &r->length) || r->length > r->capacity ||
        (!strcmp(r->name, "root_ro.sig") && r->length != 3680) ||
        ((r->kind == AB_CLONE || r->kind == AB_PINNED) && r->length != r->capacity))
        return 0;
    snprintf(token, sizeof(token), ",\"mtd\":%u,\"name\":\"", r->mtd);
    if (!take(p, token))
        return 0;
    if (r->kind == AB_PAYLOAD) {
        if (!r->pattern || !token_field(p, r->name, sizeof(r->name)) ||
            fnmatch(r->pattern, r->name, 0))
            return 0;
    } else if (!take(p, r->name))
        return 0;
    snprintf(token, sizeof(token), "\",\"offset\":%u,\"sha256\":\"", r->offset);
    return take(p, token) &&
        (r->kind == AB_PINNED ? take(p, r->sha256) : field(p, r->sha256, 64)) &&
        take(p, "\"}");
}

static int parse(const char *p, struct ab_release *out)
{
    if (!take(&p, "{\"batch\":\"") || !field(&p, out->batch, 32) ||
        !take(&p, "\",\"board\":\"cyber,rg500l-eu-aa\",\"format\":\"rg500l-ab256-release-v") ||
        !number(&p, &out->version) || (out->version != 1 && out->version != 2) ||
        !take(&p, "\",\"layout\":\"ae906066bc0a30388f5c4af065c2485829647cb7643a0f29053ce5e949253711\","
              "\"serial\":") || !number(&p, &out->serial) || out->serial < 8 ||
        (out->version == 2) != (out->serial >= 10) || !take(&p, ",\"slots\":{"))
        return 0;
    for (int i = 0; i < 2; i++) {
        struct ab_slot *s = &out->slots[i];
        memcpy(s->regions, ab_expected[i], sizeof(s->regions));
        if (!take(&p, i ? ",\"b\":{" : "\"a\":{") ||
            !take(&p, "\"data_lebs\":") || !number(&p, &s->data_lebs) ||
            !take(&p, ",\"kernel\":\"") || !field(&p, s->kernel, 64) ||
            !take(&p, "\",\"preinit\":\"") || !field(&p, s->preinit, 64) ||
            !take(&p, "\",\"regions\":["))
            return 0;
        for (int j = 0; j < 16; j++) {
            struct ab_region *r = &s->regions[j];
            if ((j && !take(&p, ",")) || !region(&p, r, out->version))
                return 0;
            if (i) {
                const struct ab_region *a = &out->slots[0].regions[j];
                if (r->kind != a->kind ||
                    (r->kind == AB_SYSTEM ? !strcmp(r->sha256, a->sha256) :
                     (r->length != a->length || strcmp(r->sha256, a->sha256) ||
                      strcmp(r->name, a->name))))
                    return 0;
            }
        }
        if (!take(&p, "],\"root_lebs\":") || !number(&p, &s->root_lebs) ||
            s->root_lebs < 24 || s->root_lebs > 32 || s->data_lebs != 940 - s->root_lebs ||
            !take(&p, ",\"root_sha256\":\"") || !field(&p, s->root_sha256, 64) ||
            !take(&p, "\"}"))
            return 0;
    }
    if (out->slots[0].root_lebs != out->slots[1].root_lebs ||
        !strcmp(out->slots[0].root_sha256, out->slots[1].root_sha256) ||
        !take(&p, "},\"target\":\"mediatek/mt6890\""))
        return 0;
    if (out->version == 2 &&
        (!take(&p, ",\"vendor_info\":{\"ENDC\":\"") ||
         !token_field(&p, out->endc, sizeof(out->endc)) || strchr("._-", out->endc[0]) ||
         !take(&p, "\",\"length\":") || !number(&p, &out->vendor_length) ||
         out->vendor_length > AB_VENDOR_LIMIT || !take(&p, ",\"sha256\":\"") ||
         !field(&p, out->vendor_sha256, 64) || !take(&p, "\"}")))
        return 0;
    return take(&p, "}\n") && !*p;
}

static int decode(const char *line, unsigned char *raw, size_t n)
{
    unsigned char encoded[101];
    size_t len, used;
    if (!line || line[0] != '\n')
        return 0;
    line++;
    len = strlen(line);
    return len && line[len-1] == '\n' &&
        !mbedtls_base64_decode(raw, n, &used, (const unsigned char *)line, len-1) &&
        used == n && !mbedtls_base64_encode(encoded, sizeof(encoded), &used, raw, n) &&
        used == len-1 && !memcmp(encoded, line, used);
}

static int canonical(const char *key, const char *sig)
{
    static const unsigned char order[32] = {
        0xed,0xd3,0xf5,0x5c,0x1a,0x63,0x12,0x58,0xd6,0x9c,0xf7,0xa2,0xde,0xf9,0xde,0x14,
        [31] = 0x10
    };
    unsigned char pub[42], record[74];
    char id[17], comment[64];
    if (strncmp(key, "untrusted comment: ", 19) ||
        !decode(strchr(key, '\n'), pub, sizeof(pub)) || memcmp(pub, "Ed", 2) ||
        !decode(strchr(sig, '\n'), record, sizeof(record)) || memcmp(pub, record, 10))
        return 0;
    hex(pub + 2, 8, id);
    snprintf(comment, sizeof(comment), "untrusted comment: signed by key %s\n", id);
    if (strncmp(sig, comment, strlen(comment)))
        return 0;
    for (int i = 31; i >= 0; i--)
        if (record[42+i] != order[i])
            return record[42+i] < order[i];
    return 0;
}

/* usign must see the exact bytes checked above, even during a rename. */
static int snapshot(int fd, char *buf, size_t limit)
{
    struct stat st;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size <= 0 ||
        (size_t)st.st_size > limit || pread(fd, buf, st.st_size, 0) != st.st_size ||
        memchr(buf, 0, st.st_size))
        return -1;
    buf[st.st_size] = 0;
    int copy = memfd_create("release", MFD_CLOEXEC | MFD_ALLOW_SEALING);
    if (copy >= 0 && (write(copy, buf, st.st_size) != st.st_size ||
        fcntl(copy, F_ADD_SEALS, F_SEAL_WRITE | F_SEAL_GROW | F_SEAL_SHRINK | F_SEAL_SEAL))) {
        close(copy);
        return -1;
    }
    return copy;
}

static int authenticate(int json, int signature, int key, struct ab_release *out)
{
    char msg[16385], sig[257], pub[4097], path[3][32];
    int fd[3] = {snapshot(json, msg, 16384), snapshot(signature, sig, 256),
                 snapshot(key, pub, 4096)};
    int ok = 0, status;
    if (fd[0] < 0 || fd[1] < 0 || fd[2] < 0 || !canonical(pub, sig) ||
        !parse(msg, out) || ab_sha256_fd(fd[0], strlen(msg), out->manifest_sha256))
        goto done;
    for (int i = 0; i < 3; i++)
        snprintf(path[i], sizeof(path[i]), "/proc/self/fd/%d", fd[i]);
    pid_t child = fork();
    if (!child) {
        for (int i = 0; i < 3; i++)
            if (fcntl(fd[i], F_SETFD, 0))
                _exit(127);
        execle(AB_TEST_USIGN, "usign", "-V", "-q", "-m", path[0], "-x", path[1],
               "-p", path[2], (char *)NULL, (char *const[]){NULL});
        _exit(127);
    }
    if (child > 0) {
        pid_t result;
        do {
            result = waitpid(child, &status, 0);
        } while (result < 0 && errno == EINTR);
        ok = result == child && WIFEXITED(status) && !WEXITSTATUS(status);
    }
done:
    for (int i = 0; i < 3; i++)
        if (fd[i] >= 0)
            close(fd[i]);
    return ok;
}

struct entry {
    int parent, fd;
    const char *name;
    struct stat before;
};

static int acquire(struct entry *e, int parent, const char *name, int directory)
{
    e->parent = parent;
    e->name = name;
    e->fd = openat(parent, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK |
                   (directory ? O_DIRECTORY : 0));
    struct stat *s = &e->before;
    return e->fd >= 0 && !fstat(e->fd, s) && s->st_uid == geteuid() &&
        (directory ? s->st_mode == (S_IFDIR | 0700) :
         s->st_mode == (S_IFREG | 0600) && s->st_nlink == 1);
}

static int unchanged(const struct entry *e)
{
    struct stat now;
    const struct stat *s = &e->before;
    return !fstatat(e->parent, e->name, &now, AT_SYMLINK_NOFOLLOW) &&
        now.st_dev == s->st_dev && now.st_ino == s->st_ino && now.st_size == s->st_size &&
        now.st_ctim.tv_sec == s->st_ctim.tv_sec && now.st_ctim.tv_nsec == s->st_ctim.tv_nsec &&
        now.st_mtim.tv_sec == s->st_mtim.tv_sec && now.st_mtim.tv_nsec == s->st_mtim.tv_nsec;
}

/* Each required name is opened separately, so counting excludes extras. */
static int count_is(int fd, int expected)
{
    int copy = dup(fd);
    if (copy < 0)
        return 0;
    DIR *d = fdopendir(copy);
    if (!d) {
        close(copy);
        return 0;
    }
    struct dirent *item;
    errno = 0;
    while ((item = readdir(d)))
        if (strcmp(item->d_name, ".") && strcmp(item->d_name, ".."))
            expected--;
    int ok = !errno && !expected;
    closedir(d);
    return ok;
}

static int vendor_info(const struct entry *e, const struct ab_release *r)
{
    char raw[AB_VENDOR_LIMIT+1], digest[65];
    unsigned char sum[32];
    unsigned n = r->vendor_length;
    if (e->before.st_size != n || pread(e->fd, raw, n, 0) != (ssize_t)n ||
        mbedtls_sha256((const unsigned char *)raw, n, sum, 0))
        return 0;
    hex(sum, sizeof(sum), digest);
    if (strcmp(digest, r->vendor_sha256))
        return 0;
    for (unsigned i = 0; i < n; i++) {
        unsigned char c = raw[i];
        if (c == '\r' && i+1 < n && raw[i+1] == '\n')
            continue;
        if (c != '\t' && c != '\n' && (c < ' ' || c > '~'))
            return 0;
    }
    raw[n] = 0;
    int found = 0;
    char *p = raw;
    while (p) {
        char *line = strsep(&p, "\n");
        size_t len = strlen(line);
        if (len && line[len-1] == '\r')
            line[len-1] = 0;
        if (!strstr(line, "ENDC"))
            continue;
        const char *value;
        if (!strncmp(line, "QL_ENDC=", 8))
            value = line+8;
        else if (!strncmp(line, "ENDC=", 5))
            value = line+5;
        else
            return 0;
        if (found || strcmp(value, r->endc))
            return 0;
        found = 1;
    }
    return found;
}

enum verification { PREVIOUS, CACHE_MANIFEST, FULL_PACKAGE };

static int verify(const char *dir, const char *key, struct ab_release *out, enum verification mode,
                  struct ab_payloads *payloads)
{
    int full = mode == FULL_PACKAGE;
    /* root, manifest/signature, two slots with three files, payload directory
     * and up to thirteen shared files opened separately for each consumer. */
    struct entry entries[11 + 1 + 1 + 2*13], *files[2][16] = {0};
    struct ab_release result = {0};
    int n = 0, ok = 0;
    if (!dir || !*dir || dir[strlen(dir)-1] == '/' || !key || !out)
        return -1;
    int pub = open(key, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (pub < 0)
        return -1;
    if (!acquire(&entries[n++], AT_FDCWD, dir, 1))
        goto done;
    int root = entries[0].fd;
    if (!acquire(&entries[n++], root, "manifest.json", 0) ||
        !acquire(&entries[n++], root, "manifest.sig", 0))
        goto done;
    for (int i = 0; mode != PREVIOUS && i < 2; i++) {
        struct entry *slot = &entries[n++];
        if (!acquire(slot, root, i ? "b" : "a", 1))
            goto done;
        if (!full)
            continue;
        if (!count_is(slot->fd, 3))
            goto done;
        for (int j = 12; j <= 14; j++) {
            files[i][j] = &entries[n++];
            if (!acquire(files[i][j], slot->fd, ab_expected[i][j].name, 0))
                goto done;
        }
    }
    if (!authenticate(entries[1].fd, entries[2].fd, pub, &result))
        goto done;
    int extras = 0;
    for (int j = 0; j < 16; j++)
        extras += result.slots[0].regions[j].kind == AB_PAYLOAD;
    int vendor = result.version == 2 && mode != PREVIOUS;
    if (!count_is(root, mode == PREVIOUS ? 2 : 4 + vendor + !!extras))
        goto done;
    if (vendor) {
        struct entry *info = &entries[n++];
        if (!acquire(info, root, "vendor_info", 0) || !vendor_info(info, &result))
            goto done;
    }
    if (mode != PREVIOUS && extras) {
        struct entry *dirent = &entries[n++];
        if (!acquire(dirent, root, "payload", 1) || (full && !count_is(dirent->fd, extras)))
            goto done;
        for (int j = 0; full && j < 16; j++) {
            const struct ab_region *r = &result.slots[0].regions[j];
            if (r->kind != AB_PAYLOAD)
                continue;
            for (int i = 0; i < (payloads ? 2 : 1); i++) {
                files[i][j] = &entries[n++];
                if (!acquire(files[i][j], dirent->fd, r->name, 0))
                    goto done;
            }
        }
    }
    for (int i = 0; full && i < 2; i++) {
        for (int j = 0; j < 16; j++) {
            const struct ab_region *r = &result.slots[i].regions[j];
            struct entry *file = files[i][j];
            if (!file || (i && r->kind == AB_PAYLOAD))
                continue;
            char digest[65];
            if (file->before.st_size != r->length ||
                ab_sha256_fd(file->fd, r->length, digest) || strcmp(digest, r->sha256))
                goto done;
        }
    }
    for (int i = n-1; i >= 0; i--)
        if (!unchanged(&entries[i]))
            goto done;
    if (payloads) {
        for (int i = 0; i < 2; i++)
            for (int j = 0; j < 16; j++) {
                struct entry *file = files[i][j];
                payloads->fd[i][j] = file ? file->fd : -1;
                if (file)
                    file->fd = -1;
            }
    }
    *out = result;
    ok = 1;
done:
    while (n)
        if (entries[--n].fd >= 0)
            close(entries[n].fd);
    close(pub);
    return ok ? 0 : -1;
}

int ab_verify(const char *dir, const char *public_key, struct ab_release *out)
{
    return verify(dir, public_key, out, FULL_PACKAGE, NULL);
}

int ab_verify_manifest(const char *dir, const char *public_key, struct ab_release *out)
{
    return verify(dir, public_key, out, PREVIOUS, NULL);
}

int ab_verify_cached_manifest(const char *dir, const char *public_key, struct ab_release *out)
{
    return verify(dir, public_key, out, CACHE_MANIFEST, NULL);
}

int ab_verify_open(const char *dir, const char *public_key, struct ab_release *out,
                   struct ab_payloads *payloads)
{
    return payloads ? verify(dir, public_key, out, FULL_PACKAGE, payloads) : -1;
}

void ab_close_payloads(struct ab_payloads *payloads)
{
    for (int i = 0; i < 2; i++)
        for (int j = 0; j < 16; j++) {
            int fd = payloads->fd[i][j];
            if (fd >= 0) {
                close(fd);
                payloads->fd[i][j] = -1;
            }
        }
}
