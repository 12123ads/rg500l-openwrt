// SPDX-License-Identifier: GPL-2.0-only
/* Validate one signed single-slot release without taking a path from it.
 *
 * The caller owns the upload: it has opened an O_NOFOLLOW read-only
 * descriptor, pinned this boot's /rom unit digest, checked the expected
 * media and reserved memory.  Only the compiled layout and the preinstalled
 * release key are trusted here.  Children receive that same descriptor
 * through /proc/self/fd, so no byte of the upload is ever reopened by name.
 *
 * Only the simulation build accepts a bare Image and usign root.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#include "rgfull.h"

#ifndef RG_SIMULATED
#error "Explicit layout profile required"
#endif

#define RG_DEVICE "quectel_rg500l-eu"
#define RG_PREFIX "sysupgrade-" RG_DEVICE "/"
#define RG_CONTROL "BOARD=" RG_DEVICE "\n"
#define RG_EPOCH 1797201928ULL
#define RG_INFO_MAX (30 * 1024)
#define RG_SIGNATURE_MAX 1024
#define RG_USIGN_SIZE 151
#if RG_SIMULATED
#define RG_ROOT_SIGNATURE RG_USIGN_SIZE
#else
#define RG_ROOT_SIGNATURE 3680
#endif
#define RG_PACKAGE_MAX (300U << 20)
#define RG_MAGIC 0x46577830U
#define RG_IMAGE_MAGIC "ARM\x64"
#define RG_HEX "0123456789abcdef"
#define RG_LAST_ELEMENT 160U

static unsigned char io[64 * 1024];
static unsigned char io2[64 * 1024];
static unsigned char filebuf[4096];
static unsigned char certbuf[RG_SIGNATURE_MAX];
static char infobuf[RG_INFO_MAX + 1];
static char expectbuf[2048];
static const char temp_template[] = "/tmp/rg-full-verify.XXXXXX";
static char tempdir[sizeof(temp_template)];
static int temp_active;

struct members {
    size_t boot_off, boot_len;
    size_t root_off, root_len;
    size_t sig_off, sig_len;
};

/* ---- private temporary area ------------------------------------------- */

static void path_join(char *out, size_t cap, const char *name)
{
    int length = snprintf(out, cap, "%s/%s", tempdir, name);

    RG_CHECK(length > 0 && (size_t)length < cap, "temp");
}

static void cleanup(void)
{
    static const char *const files[] = {"cert", "sig", "rootsig"};
    char path[160];

    if (!temp_active)
        return;
    for (unsigned i = 0; i < sizeof(files) / sizeof(files[0]); i++) {
        (void)snprintf(path, sizeof(path), "%s/%s", tempdir, files[i]);
        (void)unlink(path);
    }
    (void)snprintf(path, sizeof(path), "%s/keys/%s", tempdir, RG_KEY_NAME);
    (void)unlink(path);
    (void)snprintf(path, sizeof(path), "%s/keys", tempdir);
    (void)rmdir(path);
    (void)rmdir(tempdir);
    temp_active = 0;
}

static void temp_setup(void)
{
    char path[160];

    /* RG_KEY_SHA256 is the SHA-256 of the two-line public key file at
     * RG_PUB; RG_KEY_NAME is its usign fingerprint. */
    RG_CHECK(strlen(RG_KEY_NAME) == 16 && strspn(RG_KEY_NAME, RG_HEX) == 16 &&
             strlen(RG_KEY_SHA256) == 64 && strspn(RG_KEY_SHA256, RG_HEX) == 64,
             "key");
    RG_CHECK(!atexit(cleanup), "temp");
    memcpy(tempdir, temp_template, sizeof(temp_template));
    RG_CHECK(mkdtemp(tempdir) != NULL, "temp");
    temp_active = 1;
    path_join(path, sizeof(path), "keys");
    RG_CHECK(!mkdir(path, 0700), "temp");
}

static int temp_create(const char *name, int flags)
{
    char path[160];
    int fd;

    path_join(path, sizeof(path), name);
    fd = open(path, flags | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
    RG_CHECK(fd >= 0, "temp");
    return fd;
}

/* ---- small bounded I/O helpers ---------------------------------------- */

static void read_at(int fd, void *buf, size_t length, off_t offset,
                    const char *phase)
{
    unsigned char *cursor = buf;

    while (length) {
        ssize_t done = pread(fd, cursor, length, offset);

        if (done < 0) {
            if (errno == EINTR)
                continue;
            rg_fail(phase);
        }
        if (!done)
            rg_fail(phase);
        cursor += (size_t)done;
        offset += done;
        length -= (size_t)done;
    }
}

static void write_all(int fd, const void *buf, size_t length,
                      const char *phase)
{
    const unsigned char *cursor = buf;

    while (length) {
        ssize_t done = write(fd, cursor, length);

        if (done < 0) {
            if (errno == EINTR)
                continue;
            rg_fail(phase);
        }
        if (!done)
            rg_fail(phase);
        cursor += (size_t)done;
        length -= (size_t)done;
    }
}

static uint32_t be32(const unsigned char *p)
{
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static uint32_t be24(const unsigned char *p)
{
    return ((uint32_t)p[0] << 16) | ((uint32_t)p[1] << 8) | (uint32_t)p[2];
}

static uint16_t le16(const unsigned char *p)
{
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static uint64_t le64(const unsigned char *p)
{
    uint64_t value = 0;

    for (int i = 7; i >= 0; i--)
        value = (value << 8) | p[i];
    return value;
}

/* fwtool stores the raw table CRC (init 0xffffffff, no final xor). */
static uint32_t crc_table[256];
static int crc_ready;

static void crc_prepare(void)
{
    for (unsigned i = 0; i < 256; i++) {
        uint32_t value = i;

        for (unsigned bit = 0; bit < 8; bit++)
            value = (value & 1) ? (value >> 1) ^ 0xedb88320U : value >> 1;
        crc_table[i] = value;
    }
    crc_ready = 1;
}

static uint32_t crc_update(uint32_t crc, const unsigned char *data,
                           size_t length)
{
    while (length--)
        crc = crc_table[(crc ^ *data++) & 0xff] ^ (crc >> 8);
    return crc;
}

static uint32_t crc_region(int fd, off_t end, const char *phase)
{
    uint32_t crc = 0xffffffffU;
    off_t offset = 0;

    if (!crc_ready)
        crc_prepare();
    while (offset < end) {
        size_t length = end - offset > (off_t)sizeof(io) ?
                        sizeof(io) : (size_t)(end - offset);

        read_at(fd, io, length, offset, phase);
        crc = crc_update(crc, io, length);
        offset += (off_t)length;
    }
    return crc;
}

/* ---- usign signature text --------------------------------------------- */

static int b64_value(unsigned char c)
{
    if (c >= 'A' && c <= 'Z')
        return c - 'A';
    if (c >= 'a' && c <= 'z')
        return c - 'a' + 26;
    if (c >= '0' && c <= '9')
        return c - '0' + 52;
    if (c == '+')
        return 62;
    if (c == '/')
        return 63;
    return -1;
}

static void b64_encode(const unsigned char *in, size_t length, char *out)
{
    static const char alphabet[] =
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t used = 0;
    size_t i = 0;

    while (i + 3 <= length) {
        uint32_t value = ((uint32_t)in[i] << 16) |
                         ((uint32_t)in[i + 1] << 8) | in[i + 2];

        out[used++] = alphabet[(value >> 18) & 63];
        out[used++] = alphabet[(value >> 12) & 63];
        out[used++] = alphabet[(value >> 6) & 63];
        out[used++] = alphabet[value & 63];
        i += 3;
    }
    if (length - i == 1) {
        out[used++] = alphabet[in[i] >> 2];
        out[used++] = alphabet[(in[i] & 3) << 4];
        out[used++] = '=';
        out[used++] = '=';
    } else if (length - i == 2) {
        out[used++] = alphabet[in[i] >> 2];
        out[used++] = alphabet[((in[i] & 3) << 4) | (in[i + 1] >> 4)];
        out[used++] = alphabet[(in[i + 1] & 15) << 2];
        out[used++] = '=';
    }
    out[used] = 0;
}

static int b64_decode(const unsigned char *in, size_t length,
                      unsigned char *out, size_t outlength)
{
    size_t used = 0;

    if (length % 4)
        return 0;
    for (size_t i = 0; i < length; i += 4) {
        int a = b64_value(in[i]);
        int b = b64_value(in[i + 1]);
        int c, d;
        unsigned pad = 0;
        uint32_t value;

        if (a < 0 || b < 0)
            return 0;
        if (in[i + 2] == '=' && in[i + 3] == '=') {
            c = d = 0;
            pad = 2;
        } else if (in[i + 3] == '=') {
            c = b64_value(in[i + 2]);
            d = 0;
            pad = 1;
            if (c < 0)
                return 0;
        } else {
            c = b64_value(in[i + 2]);
            d = b64_value(in[i + 3]);
            if (c < 0 || d < 0)
                return 0;
        }
        if (pad && i + 4 != length)
            return 0;
        value = ((uint32_t)a << 18) | ((uint32_t)b << 12) |
                ((uint32_t)c << 6) | (uint32_t)d;
        if (used >= outlength)
            return 0;
        out[used++] = (unsigned char)(value >> 16);
        if (pad < 2) {
            if (used >= outlength)
                return 0;
            out[used++] = (unsigned char)(value >> 8);
        }
        if (pad < 1) {
            if (used >= outlength)
                return 0;
            out[used++] = (unsigned char)value;
        }
    }
    return used == outlength;
}

/* Ed25519 requires a canonical scalar: S < 2^252 + 2774231777737235353585193
 * 779083648493, compared little-endian. */
static int scalar_canonical(const unsigned char *scalar)
{
    static const unsigned char order[32] = {
        0xed, 0xd3, 0xf5, 0x5c, 0x1a, 0x63, 0x12, 0x58,
        0xd6, 0x9c, 0xf7, 0xa2, 0xde, 0xf9, 0xde, 0x14,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
        0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10,
    };

    for (int i = 31; i >= 0; i--) {
        if (scalar[i] < order[i])
            return 1;
        if (scalar[i] > order[i])
            return 0;
    }
    return 0;
}

/* The pinned usign text: one canonical comment for the trusted key id and one
 * canonical Ed25519 record.  usign itself is checked separately. */
static void check_signature(const unsigned char *sig, size_t length,
                            const char *phase)
{
    static const char comment[] = "untrusted comment: signed by key ";
    unsigned char record[74];
    char text[101];
    char hex[17];

    RG_CHECK(length == RG_USIGN_SIZE, phase);
    RG_CHECK(!memcmp(sig, comment, sizeof(comment) - 1), phase);
    RG_CHECK(!memcmp(sig + sizeof(comment) - 1, RG_KEY_NAME, 16), phase);
    RG_CHECK(sig[49] == '\n' && sig[150] == '\n', phase);
    RG_CHECK(b64_decode(sig + 50, 100, record, sizeof(record)), phase);
    b64_encode(record, sizeof(record), text);
    RG_CHECK(!memcmp(text, sig + 50, 100), phase);
    RG_CHECK(record[0] == 'E' && record[1] == 'd', phase);
    for (int i = 0; i < 8; i++)
        snprintf(hex + 2 * i, 3, "%02x", record[2 + i]);
    RG_CHECK(!strcmp(hex, RG_KEY_NAME), phase);
    RG_CHECK(scalar_canonical(record + 42), phase);
}

/* ---- child processes --------------------------------------------------- */

static void inherit(int fd, int on)
{
    int flags;

    if (fd < 0)
        return;
    flags = fcntl(fd, F_GETFD);
    RG_CHECK(flags >= 0, "input");
    flags = on ? (flags | FD_CLOEXEC) : (flags & ~FD_CLOEXEC);
    RG_CHECK(!fcntl(fd, F_SETFD, flags), "input");
}

/* Keep pipe ends out of 0..2 so a child that starts with a closed standard
 * descriptor can never keep its own pipe write end open and block EOF. */
static void make_pipe(int pipefd[2])
{
    int pair[2];

    RG_CHECK(!pipe(pair), "process");
    for (unsigned i = 0; i < 2; i++) {
        if (pair[i] <= STDERR_FILENO) {
            int high = fcntl(pair[i], F_DUPFD_CLOEXEC, STDERR_FILENO + 1);

            RG_CHECK(high >= 0, "process");
            RG_CHECK(!close(pair[i]), "process");
            pair[i] = high;
        }
    }
    pipefd[0] = pair[0];
    pipefd[1] = pair[1];
}

static void child_exec(char *const argv[], int in, int out,
                       int close1, int close2, int keep)
{
    if (in >= 0 && dup2(in, STDIN_FILENO) < 0)
        _exit(126);
    if (out >= 0 && dup2(out, STDOUT_FILENO) < 0)
        _exit(126);
    if (close1 > STDERR_FILENO && close1 != keep)
        close(close1);
    if (close2 > STDERR_FILENO && close2 != keep && close2 != close1)
        close(close2);
    execvp(argv[0], argv);
    _exit(127);
}

static int reap(pid_t pid)
{
    int status;

    while (waitpid(pid, &status, 0) < 0) {
        if (errno != EINTR)
            return 0;
    }
    return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

static void run_child(char *const argv[], int fd, const char *phase)
{
    pid_t pid;

    inherit(fd, 0);
    pid = fork();
    if (pid < 0) {
        inherit(fd, 1);
        rg_fail("process");
    }
    if (!pid)
        child_exec(argv, -1, -1, -1, -1, fd);
    inherit(fd, 1);
    RG_CHECK(reap(pid), phase);
}

/* fwtool output is fed to ucert without a second copy of the image. */
static void pipe_exec(char *const left[], char *const right[], int fd,
                      const char *phase)
{
    int pipefd[2];
    pid_t first, second;
    int left_ok, right_ok;

    make_pipe(pipefd);
    inherit(fd, 0);
    first = fork();
    if (first < 0) {
        inherit(fd, 1);
        (void)close(pipefd[0]);
        (void)close(pipefd[1]);
        rg_fail("process");
    }
    if (!first)
        child_exec(left, -1, pipefd[1], pipefd[0], pipefd[1], fd);
    inherit(fd, 1);
    second = fork();
    if (second < 0) {
        (void)close(pipefd[0]);
        (void)close(pipefd[1]);
        (void)reap(first);
        rg_fail("process");
    }
    if (!second)
        child_exec(right, pipefd[0], -1, pipefd[0], pipefd[1], -1);
    (void)close(pipefd[0]);
    (void)close(pipefd[1]);
    left_ok = reap(first);
    right_ok = reap(second);
    RG_CHECK(left_ok && right_ok, phase);
}

/* Feed a region of the image, plus its virtual 0xff padding, to a child's
 * stdin.  Used for both detached usign checks. */
static void run_stream(char *const argv[], int fd, off_t offset,
                       size_t length, size_t padding, const char *phase)
{
    struct sigaction ignore = {0}, previous;
    int pipefd[2];
    pid_t pid;
    size_t sent = 0, padded = 0;
    int broken = 0;
    int status;

    make_pipe(pipefd);
    pid = fork();
    if (pid < 0) {
        (void)close(pipefd[0]);
        (void)close(pipefd[1]);
        rg_fail("process");
    }
    if (!pid)
        child_exec(argv, pipefd[0], -1, pipefd[0], pipefd[1], fd);
    (void)close(pipefd[0]);

    ignore.sa_handler = SIG_IGN;
    sigemptyset(&ignore.sa_mask);
    RG_CHECK(!sigaction(SIGPIPE, &ignore, &previous), "process");
    while (sent < length && !broken) {
        size_t chunk = length - sent > sizeof(io) ? sizeof(io) : length - sent;
        size_t done = 0;

        read_at(fd, io, chunk, offset + (off_t)sent, phase);
        while (done < chunk) {
            ssize_t written = write(pipefd[1], io + done, chunk - done);

            if (written < 0) {
                if (errno == EINTR)
                    continue;
                if (errno == EPIPE) {
                    broken = 1;
                    break;
                }
                rg_fail("process");
            }
            done += (size_t)written;
        }
        sent += done;
    }
    while (padded < padding && !broken) {
        size_t chunk = padding - padded > sizeof(io) ?
                       sizeof(io) : padding - padded;
        size_t done = 0;

        memset(io, 0xff, chunk);
        while (done < chunk) {
            ssize_t written = write(pipefd[1], io + done, chunk - done);

            if (written < 0) {
                if (errno == EINTR)
                    continue;
                if (errno == EPIPE) {
                    broken = 1;
                    break;
                }
                rg_fail("process");
            }
            done += (size_t)written;
        }
        padded += done;
    }
    (void)close(pipefd[1]);
    RG_CHECK(!sigaction(SIGPIPE, &previous, NULL), "process");
    while (waitpid(pid, &status, 0) < 0) {
        if (errno != EINTR)
            rg_fail("process");
    }
    RG_CHECK(!broken && sent == length && padded == padding &&
             WIFEXITED(status) && WEXITSTATUS(status) == 0, phase);
}

/* Compare a child's stdout byte for byte with one image region. */
static void compare_stream(char *const argv[], int fd, size_t length,
                           const char *phase)
{
    int pipefd[2];
    pid_t pid;
    size_t seen = 0;

    make_pipe(pipefd);
    inherit(fd, 0);
    pid = fork();
    if (pid < 0) {
        inherit(fd, 1);
        (void)close(pipefd[0]);
        (void)close(pipefd[1]);
        rg_fail("process");
    }
    if (!pid)
        child_exec(argv, -1, pipefd[1], pipefd[0], pipefd[1], fd);
    inherit(fd, 1);
    (void)close(pipefd[1]);
    for (;;) {
        ssize_t got = read(pipefd[0], io, sizeof(io));

        if (got < 0) {
            if (errno == EINTR)
                continue;
            rg_fail("package");
        }
        if (!got)
            break;
        RG_CHECK((size_t)got <= length - seen, phase);
        read_at(fd, io2, (size_t)got, (off_t)seen, phase);
        RG_CHECK(!memcmp(io, io2, (size_t)got), phase);
        seen += (size_t)got;
    }
    (void)close(pipefd[0]);
    RG_CHECK(reap(pid) && seen == length, phase);
}

static void capture(char *const argv[], char *out, size_t capacity,
                    const char *phase)
{
    int pipefd[2];
    pid_t pid;
    size_t used = 0;

    make_pipe(pipefd);
    pid = fork();
    if (pid < 0) {
        (void)close(pipefd[0]);
        (void)close(pipefd[1]);
        rg_fail("process");
    }
    if (!pid)
        child_exec(argv, -1, pipefd[1], pipefd[0], pipefd[1], -1);
    (void)close(pipefd[1]);
    for (;;) {
        char chunk[32];
        ssize_t got;

        got = read(pipefd[0], chunk, sizeof(chunk));
        if (got < 0) {
            if (errno == EINTR)
                continue;
            rg_fail("process");
        }
        if (!got)
            break;
        if (used + (size_t)got + 1 > capacity)
            rg_fail(phase);
        memcpy(out + used, chunk, (size_t)got);
        used += (size_t)got;
    }
    (void)close(pipefd[0]);
    out[used] = 0;
    RG_CHECK(reap(pid), phase);
}

static void image_path(char *out, size_t capacity, int fd)
{
    int length = snprintf(out, capacity, "/proc/self/fd/%d", fd);

    RG_CHECK(length > 0 && (size_t)length < capacity, "input");
}

/* ---- release key ------------------------------------------------------- */

static unsigned char keybuf[4096];

/* The two-line usign public key the pinned digest covers. */
static void check_key_text(size_t length)
{
    static const char comment[] = "untrusted comment: ";
    unsigned char raw[42];
    char hex[17];
    size_t first = 0, second;

    while (first < length && keybuf[first] != '\n')
        first++;
    RG_CHECK(first > 0 && first < length && first + 1 < length, "key");
    second = first + 1;
    while (second < length && keybuf[second] != '\n')
        second++;
    RG_CHECK(second < length && second + 1 == length, "key");
    RG_CHECK(first >= sizeof(comment) - 1 &&
             !memcmp(keybuf, comment, sizeof(comment) - 1), "key");
    RG_CHECK(b64_decode(keybuf + first + 1, second - first - 1, raw,
                        sizeof(raw)), "key");
    RG_CHECK(raw[0] == 'E' && raw[1] == 'd', "key");
    for (int i = 0; i < 8; i++)
        snprintf(hex + 2 * i, 3, "%02x", raw[2 + i]);
    RG_CHECK(!strcmp(hex, RG_KEY_NAME), "key");
}

static void load_key(const char *keypath)
{
    struct stat before, after;
    char digest[65];
    int fd, out;
    char *const check[] = {"usign", "-F", "-p", (char *)keypath, NULL};
    char fingerprint[32];

    fd = open(RG_PUB, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    RG_CHECK(fd >= 0 && !fstat(fd, &before) && S_ISREG(before.st_mode) &&
             before.st_nlink == 1 && before.st_size > 0 &&
             (size_t)before.st_size <= sizeof(keybuf), "key");
    read_at(fd, keybuf, (size_t)before.st_size, 0, "key");
    RG_CHECK(!fstat(fd, &after) && after.st_dev == before.st_dev &&
             after.st_ino == before.st_ino && after.st_nlink == 1 &&
             after.st_size == before.st_size, "key");
    RG_CHECK(!close(fd), "key");

    out = temp_create("keys/" RG_KEY_NAME, O_WRONLY);
    write_all(out, keybuf, (size_t)before.st_size, "key");
    RG_CHECK(!close(out), "key");

    /* Pin and validate the private copy, not the name that produced it. */
    fd = open(keypath, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    RG_CHECK(fd >= 0 && !fstat(fd, &after) && S_ISREG(after.st_mode) &&
             after.st_nlink == 1 && after.st_size == before.st_size, "key");
    rg_hash(fd, 0, (size_t)after.st_size, 0, digest);
    RG_CHECK(!memcmp(digest, RG_KEY_SHA256, 64), "key");
    RG_CHECK(!close(fd), "key");
    check_key_text((size_t)before.st_size);

    capture(check, fingerprint, sizeof(fingerprint), "key");
    RG_CHECK(!strcmp(fingerprint, RG_KEY_NAME "\n"), "key");
}

/* ---- signed trailer and certificate ------------------------------------ */

static void split_trailers(int fd, size_t length, size_t *signed_length,
                           size_t *tar_length, size_t *info_off,
                           size_t *info_len, size_t *cert_len)
{
    unsigned char header[16];
    uint32_t total, crc;

    RG_CHECK(length >= 32 && length <= RG_PACKAGE_MAX, "package");
    read_at(fd, header, sizeof(header), (off_t)(length - 16), "package");
    RG_CHECK(be32(header) == RG_MAGIC && be32(header + 8) == 0, "package");
    total = be32(header + 12);
    crc = be32(header + 4);
    RG_CHECK(total > 16 && total <= 16 + RG_SIGNATURE_MAX && total <= length,
             "package");
    RG_CHECK(crc_region(fd, (off_t)(length - 16), "package") == crc, "package");
    *cert_len = total - 16;
    *signed_length = length - total;
    RG_CHECK(*signed_length > 24, "package");

    read_at(fd, header, sizeof(header), (off_t)(*signed_length - 16),
            "package");
    RG_CHECK(be32(header) == RG_MAGIC && be32(header + 8) == 0x01000000U,
             "package");
    total = be32(header + 12);
    crc = be32(header + 4);
    RG_CHECK(total > 24 && total <= 24 + RG_INFO_MAX &&
             total <= *signed_length, "package");
    RG_CHECK(crc_region(fd, (off_t)(*signed_length - 16), "package") == crc,
             "package");
    read_at(fd, header, 8, (off_t)(*signed_length - total), "package");
    for (unsigned i = 0; i < 8; i++)
        RG_CHECK(!header[i], "package");
    *info_off = *signed_length - total + 8;
    *info_len = total - 24;
    *tar_length = *signed_length - total;
    RG_CHECK(*tar_length >= 512, "package");
}

/* One AUTH element and one detached signature, exactly as ucert -A leaves
 * them.  This mirrors the host check so the device never trusts a different
 * certificate shape. */
static void check_certificate(const unsigned char *cert, size_t length)
{
    size_t boundary;

    RG_CHECK(length > 324 && length <= RG_SIGNATURE_MAX, "package");
    boundary = length - RG_LAST_ELEMENT;
    RG_CHECK(be32(cert) == boundary && be32(cert + 4) == 155, "package");
    RG_CHECK(cert[159] == 0 && cert[160] == 1 &&
             be24(cert + 161) == boundary - RG_LAST_ELEMENT, "package");
    RG_CHECK(be32(cert + boundary) == RG_LAST_ELEMENT &&
             be32(cert + boundary + 4) == 155, "package");
    RG_CHECK(cert[length - 1] == 0, "package");
    check_signature(cert + length - 152, RG_USIGN_SIZE, "package");
}

/* ---- tar members ------------------------------------------------------- */

static uint64_t octal(const unsigned char *field, size_t length,
                      const char *phase)
{
    uint64_t value = 0;
    size_t i = 0;
    unsigned digits = 0;

    while (i < length && field[i] == ' ')
        i++;
    while (i < length && field[i] >= '0' && field[i] <= '7') {
        RG_CHECK(value <= (UINT64_MAX >> 3), phase);
        value = (value << 3) | (uint64_t)(field[i] - '0');
        i++;
        digits++;
    }
    RG_CHECK(digits > 0, phase);
    for (; i < length; i++)
        RG_CHECK(field[i] == 0 || field[i] == ' ', phase);
    return value;
}

static uint64_t tar_header(int fd, size_t pos, size_t limit,
                           const char *name, unsigned char type,
                           uint64_t minimum, uint64_t maximum,
                           const char *phase)
{
    unsigned char header[512];
    size_t name_length = strlen(name);
    uint64_t sum = 0, size;

    RG_CHECK(name_length < 100 && pos <= limit && limit - pos >= 512,
             phase);
    read_at(fd, header, sizeof(header), (off_t)pos, phase);
    for (size_t i = 0; i < sizeof(header); i++)
        sum += (i >= 148 && i < 156) ? 32U : header[i];
    RG_CHECK(sum == octal(header + 148, 8, phase), phase);
    RG_CHECK(header[156] == type, phase);
    RG_CHECK(!memcmp(header, name, name_length), phase);
    for (size_t i = name_length; i < 100; i++)
        RG_CHECK(!header[i], phase);
    for (size_t i = 157; i < 257; i++)
        RG_CHECK(!header[i], phase);
    for (size_t i = 345; i < sizeof(header); i++)
        RG_CHECK(!header[i], phase);
    RG_CHECK(!octal(header + 108, 8, phase) &&
             !octal(header + 116, 8, phase), phase);
    RG_CHECK(octal(header + 136, 12, phase) == RG_EPOCH, phase);
    size = octal(header + 124, 12, phase);
    RG_CHECK(size >= minimum && size <= maximum, phase);
    return size;
}

static size_t member_end(int fd, size_t data, uint64_t size, size_t limit,
                         const char *phase)
{
    size_t pad = (size_t)((512 - size % 512) % 512);
    size_t end;

    RG_CHECK(data <= limit && size <= (uint64_t)(limit - data), phase);
    end = data + (size_t)size;
    RG_CHECK(pad <= limit - end, phase);
    if (pad) {
        read_at(fd, io, pad, (off_t)end, phase);
        for (size_t i = 0; i < pad; i++)
            RG_CHECK(!io[i], phase);
    }
    return end + pad;
}

static void parse_tar(int fd, size_t length, struct members *members)
{
    uint64_t size;
    size_t pos = 0;
    unsigned long long boot_limit =
        (unsigned long long)rg_parts[RG_BOOT].size - 1;

    tar_header(fd, pos, length, RG_PREFIX, '5', 0, 0, "tar");
    pos += 512;

    size = tar_header(fd, pos, length, RG_PREFIX "CONTROL", '0',
                      sizeof(RG_CONTROL) - 1, sizeof(RG_CONTROL) - 1,
                      "tar");
    read_at(fd, filebuf, (size_t)size, (off_t)(pos + 512), "tar");
    RG_CHECK(!memcmp(filebuf, RG_CONTROL, sizeof(RG_CONTROL) - 1), "tar");
    pos = member_end(fd, pos + 512, size, length, "tar");

    size = tar_header(fd, pos, length, RG_PREFIX "kernel", '0', 1,
                      boot_limit, "tar");
    members->boot_off = pos + 512;
    members->boot_len = (size_t)size;
    pos = member_end(fd, pos + 512, size, length, "tar");

    size = tar_header(fd, pos, length, RG_PREFIX "root", '0', 1,
                      rg_parts[RG_UBI].size, "tar");
    members->root_off = pos + 512;
    members->root_len = (size_t)size;
    pos = member_end(fd, pos + 512, size, length, "tar");

    size = tar_header(fd, pos, length, RG_PREFIX "root_ro.sig", '0',
                      RG_ROOT_SIGNATURE, RG_ROOT_SIGNATURE, "tar");
    members->sig_off = pos + 512;
    members->sig_len = (size_t)size;
    pos = member_end(fd, pos + 512, size, length, "tar");

    RG_CHECK(length == (pos + 1024 + 10239) / 10240 * 10240, "tar");
    while (pos < length) {
        size_t chunk = length - pos > sizeof(io) ? sizeof(io) : length - pos;

        read_at(fd, io, chunk, (off_t)pos, "tar");
        for (size_t i = 0; i < chunk; i++)
            RG_CHECK(!io[i], "tar");
        pos += chunk;
    }
}

/* ---- metadata ---------------------------------------------------------- */

/* Byte for byte the record built by firmware/fullimage.py:metadata(): sorted
 * keys, compact separators and one trailing newline.  Every field is derived
 * here from the verified tar and compiled layout except the strictly newer
 * release number. Reconstructing it also enforces canonical decimal syntax. */
static size_t expected_info(const char *kernel_sha, const char *root_sha,
                            const char *unit, int root_lebs, int data_lebs)
{
#ifdef RG_MODEL_PROFILE
    (void)unit;
    const char *runtime = !strcmp(RG_MODEL_PROFILE, "management") ?
                          "none" : "rg500l-eu-mt6890-musl-v1";
    RG_CHECK(!strcmp(RG_MODEL_PROFILE, "management") || !strcmp(RG_MODEL_PROFILE, "cellular"),
             "profile");
    RG_CHECK(!strcmp(RG_BOARD, RG_SIMULATED ? "rg500l-sim" : "cyber,rg500l-eu-aa") &&
             !strcmp(RG_TARGET, "mediatek/mt6890"), "board");
    const char *tag = "\"release\":";
    const char *release = strstr(infobuf, tag);
    RG_CHECK(release, "metadata");
    release += strlen(tag);
    size_t digits = strspn(release, "0123456789");
    RG_CHECK(digits && digits <= 10 && release[digits] == ',', "metadata");
    unsigned long long version = strtoull(release, NULL, 10);
    RG_CHECK(version > RG_MODEL_VERSION && version <= 2147483647, RG_MODEL_ID);
    int length = snprintf(
        expectbuf, sizeof(expectbuf),
        "{\"compat_version\":\"1.0\",\"metadata_version\":\"1.1\","
        "\"rg500l\":{\"boot\":\"fixed-a\",\"data_lebs\":%d,\"format\":2,"
        "\"hardware\":\"AA\",\"kernel_sha256\":\"%s\",\"layout_sha256\":\"%s\","
        "\"minimum_upgrader\":2,\"profile\":\"%s\",\"release\":%llu,"
        "\"root_lebs\":%d,\"root_sha256\":\"%s\",\"runtime\":\"%s\"},"
#else
    int length = snprintf(
        expectbuf, sizeof(expectbuf),
        "{\"compat_version\":\"1.0\",\"metadata_version\":\"1.1\","
        "\"rg500l\":{\"data_lebs\":%d,\"kernel_sha256\":\"%s\","
        "\"layout_sha256\":\"%s\",\"root_lebs\":%d,"
        "\"root_sha256\":\"%s\",\"unit_sha256\":\"%s\"},"
#endif
        "\"supported_devices\":[\"%s\"],"
        "\"version\":{\"board\":\"" RG_DEVICE "\",\"dist\":\"OpenWrt\","
        "\"revision\":\"%s\",\"target\":\"%s\",\"version\":\"SNAPSHOT\"}}\n",
#ifdef RG_MODEL_PROFILE
        data_lebs, kernel_sha, RG_LAYOUT, RG_MODEL_PROFILE, version, root_lebs, root_sha, runtime,
#else
        data_lebs, kernel_sha, RG_LAYOUT, root_lebs, root_sha, unit,
#endif
        RG_BOARD, RG_REVISION, RG_TARGET);

    RG_CHECK(length > 0 && (size_t)length < sizeof(expectbuf), "metadata");
    return (size_t)length;
}

#if !RG_SIMULATED
#include "lkverify.h"
#endif

/* ---- entry point ------------------------------------------------------- */

void rg_verify(int fd, size_t length, const char *unit,
               struct rg_image *image)
{
    struct members members = {0};
    struct rg_image result = {0};
    struct stat status;
    char image_name[32], keys[160], key[160], cert[160], sig[160];
    char kernel_sha[65], root_sha[65];
    unsigned char root_header[96];
    unsigned char root_signature[RG_ROOT_SIGNATURE];
    unsigned long long blocks, data;
    size_t signed_length, tar_length, info_off, info_len, cert_len;
    size_t padding, root_lebs;
    int cert_fd, signature_fd, flags, access;
    char *extract_cert[] = {"fwtool", "-s", NULL, image_name, NULL};
    char *const truncate[] = {"fwtool", "-T", "-s", "/dev/null", image_name,
                              NULL};
    char *const verify_cert[] = {"ucert", "-V", "-q", "-m", "-", "-c", cert,
                                 "-P", keys, NULL};
    char *const verify_direct[] = {"usign", "-V", "-q", "-p", key, "-x", sig,
                                   "-m", "-", NULL};

    RG_CHECK(fd >= 0 && image && unit, "input");
    RG_CHECK(!fstat(fd, &status) && S_ISREG(status.st_mode) &&
             status.st_nlink == 1 && status.st_size > 0 &&
             (uint64_t)status.st_size == (uint64_t)length, "input");
    flags = fcntl(fd, F_GETFD);
    access = fcntl(fd, F_GETFL);
    RG_CHECK(flags >= 0 && (flags & FD_CLOEXEC) && access >= 0 &&
             (access & O_ACCMODE) == O_RDONLY, "input");
    RG_CHECK(strlen(unit) == 64 && strspn(unit, RG_HEX) == 64, "input");

    temp_setup();
    path_join(keys, sizeof(keys), "keys");
    path_join(key, sizeof(key), "keys/" RG_KEY_NAME);
    path_join(cert, sizeof(cert), "cert");
    path_join(sig, sizeof(sig), "sig");
    image_path(image_name, sizeof(image_name), fd);
    load_key(key);

    split_trailers(fd, length, &signed_length, &tar_length, &info_off,
                   &info_len, &cert_len);
    RG_CHECK(cert_len <= sizeof(certbuf), "package");
    read_at(fd, certbuf, cert_len, (off_t)(length - cert_len - 16),
            "package");
    check_certificate(certbuf, cert_len);

    /* fwtool must extract exactly the bytes the trailer parser accepted. */
    cert_fd = temp_create("cert", O_WRONLY);
    RG_CHECK(!close(cert_fd), "temp");
    extract_cert[2] = cert;
    run_child(extract_cert, fd, "package");
    cert_fd = open(cert, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    RG_CHECK(cert_fd >= 0 && !fstat(cert_fd, &status) &&
             S_ISREG(status.st_mode) &&
             (size_t)status.st_size == cert_len, "package");
    read_at(cert_fd, filebuf, cert_len, 0, "package");
    RG_CHECK(!memcmp(filebuf, certbuf, cert_len), "package");
    RG_CHECK(!close(cert_fd), "package");

    /* And the signed stream it produces must be the same fd region. */
    compare_stream(truncate, fd, signed_length, "package");

    signature_fd = temp_create("sig", O_WRONLY);
    write_all(signature_fd, certbuf + cert_len - 152, RG_USIGN_SIZE,
              "package");
    RG_CHECK(!close(signature_fd), "package");
    pipe_exec(truncate, verify_cert, fd, "package");
    run_stream(verify_direct, fd, 0, signed_length, 0, "package");

    parse_tar(fd, tar_length, &members);
    read_at(fd, infobuf, info_len, (off_t)info_off, "metadata");
    infobuf[info_len] = 0;

#if RG_SIMULATED
    RG_CHECK(members.boot_len >= 64, "boot");
    read_at(fd, filebuf, 64, (off_t)members.boot_off, "boot");
    RG_CHECK(!memcmp(filebuf + 56, RG_IMAGE_MAGIC, 4), "boot");
    rg_hash(fd, (off_t)members.boot_off, members.boot_len, 0, kernel_sha);
#endif

    RG_CHECK(members.root_len >= 96 && members.root_len % RG_PAGE == 0,
             "root");
    read_at(fd, root_header, sizeof(root_header), (off_t)members.root_off,
            "root");
    RG_CHECK(!memcmp(root_header, "hsqs", 4), "root");
    RG_CHECK(le16(root_header + 20) == 4, "root");
    {
        uint64_t used = le64(root_header + 40);
        uint64_t aligned;

        RG_CHECK(used >= 96 && used <= members.root_len, "root");
        aligned = (used + RG_PAGE - 1) / RG_PAGE * RG_PAGE;
        RG_CHECK(aligned == members.root_len, "root");
        for (off_t offset = (off_t)used; offset < (off_t)members.root_len;) {
            size_t chunk = (size_t)((off_t)members.root_len - offset) >
                           sizeof(io) ? sizeof(io) :
                           (size_t)((off_t)members.root_len - offset);

            read_at(fd, io, chunk, (off_t)members.root_off + offset, "root");
            for (size_t i = 0; i < chunk; i++)
                RG_CHECK(!io[i], "root");
            offset += (off_t)chunk;
        }
    }

    RG_CHECK(members.boot_len < rg_parts[RG_BOOT].size &&
             ((members.sig_len + RG_PAGE - 1) / RG_PAGE * RG_PAGE) <=
             rg_parts[RG_SIG].size, "root");
    RG_CHECK(!(rg_parts[RG_UBI].size % RG_PEB), "root");
    blocks = rg_parts[RG_UBI].size / RG_PEB;
    RG_CHECK(blocks <= 4096, "root");
    root_lebs = (members.root_len + RG_LEB - 1) / RG_LEB;
    RG_CHECK(root_lebs > 0 && root_lebs <= 4096, "root");
    RG_CHECK(blocks > (unsigned long long)RG_RESERVE + 4 + root_lebs,
             "root");
    data = blocks - RG_RESERVE - 4 - root_lebs;
    RG_CHECK(data >= RG_MIN_DATA, "root");
    padding = root_lebs * RG_LEB - members.root_len;
    RG_CHECK(padding < RG_LEB, "root");
    rg_hash(fd, (off_t)members.root_off, members.root_len, padding, root_sha);

    read_at(fd, root_signature, sizeof(root_signature),
            (off_t)members.sig_off, "root");
#if RG_SIMULATED
    int root_fd;
    char root_sig_path[160];
    char *const verify_root[] = {"usign", "-V", "-q", "-p", key, "-x",
                                 root_sig_path, "-m", "-", NULL};

    path_join(root_sig_path, sizeof(root_sig_path), "rootsig");
    check_signature(root_signature, sizeof(root_signature), "root");
    root_fd = temp_create("rootsig", O_WRONLY);
    write_all(root_fd, root_signature, sizeof(root_signature), "root");
    RG_CHECK(!close(root_fd), "root");
    run_stream(verify_root, fd, (off_t)members.root_off, members.root_len,
               padding, "root");
#else
    char payload_sha[65];
    rg_hash(fd, members.root_off, (le64(root_header + 40) + 15) & ~15ULL,
            0, payload_sha);
    lk_pair(root_signature, payload_sha, NULL);
    lk_boot(fd, &members, kernel_sha, root_sha, root_lebs, data);
#endif

    RG_CHECK(expected_info(kernel_sha, root_sha, unit, (int)root_lebs,
                           (int)data) == info_len &&
             !memcmp(expectbuf, infobuf, info_len), "metadata");

    result.boot_off = (off_t)members.boot_off;
    result.boot_len = members.boot_len;
    result.root_off = (off_t)members.root_off;
    result.root_len = members.root_len;
    result.sig_off = (off_t)members.sig_off;
    result.sig_len = members.sig_len;
    result.root_lebs = (int)root_lebs;
    result.data_lebs = (int)data;

    cleanup();
    *image = result;
}
