// SPDX-License-Identifier: GPL-2.0-only
/* One-shot PID1 for A-slot persistence.
 *
 * Physical builds require their own signed action and MTD permissions.
 * The trial uses fixed root PEBs. The resident build follows UBI moves
 * and supplies its own signed preinit before OpenWrt loads any hooks.
 * Each proves the signed root and the already
 * expanded rootfs_data volume without a writable attach, attaches UBI, checks
 * both volumes, mounts rootfs_data read-only once to prove the isolated probe
 * marker is gone, then hands the attached UBI to OpenWrt fstools through a
 * read-only ubiblock root. The watchdog descriptor is passed to procd as
 * WDTFD. Nothing writes configuration or a boot confirmation.
 *
 * The simulated build runs under QEMU virt, restores the first 256 MiB of
 * /dev/vda into the only nandsim mtd0 and leaves the reference tail alone.
 * It shares every policy check with the physical build. */
#define _GNU_SOURCE
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#ifndef PERSIST_HOST_POLICY
#include <errno.h>
#include <fcntl.h>
#include <linux/watchdog.h>
#include <mbedtls/sha256.h>
#include <mtd/mtd-user.h>
#include <mtd/ubi-user.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>
#endif

#ifndef ROOT_DIGEST
#error "compile with -DROOT_DIGEST=\"<64 hex characters>\""
#endif
#ifndef ROOT_BYTES
#error "compile with -DROOT_BYTES=6094848"
#endif

enum {
    LEB = 253952,
    ROOT_START = 2,
    ROOT_LEBS = 24,
    INITIAL_DATA_LEBS = 5,
    DATA_LEBS = 916,
    BAD_RESERVE = 80,
    TOTAL_PEBS = 1024,
    PARTITIONS = 50,
    SLOT_MTD = 29,
    SLOT_OFFSET = 0x13600000,
    SLOT_SIZE = 0x10000000,
    LAYOUT_VOLUME = 0x7fffefff,
    TABLE_RECORDS = 128,
    TABLE_RECORD = 172,
    TABLE_USED = TABLE_RECORDS * TABLE_RECORD,
    /* UBI aligns the volume table to min_io_size before writing the copies. */
    TABLE_IO = 24576,
};

_Static_assert(TABLE_USED <= TABLE_IO && TABLE_IO - TABLE_USED < 4096 &&
               TABLE_IO % 4096 == 0, "volume table I/O size");

#ifdef RESIDENT
#ifdef SIMULATED
#error "resident boot requires the physical board"
#endif
_Static_assert(!(RESIDENT_WRITABLE_MASK >> PARTITIONS) &&
               (RESIDENT_WRITABLE_MASK & (1ULL << 3)) &&
               (RESIDENT_WRITABLE_MASK & (1ULL << SLOT_MTD)),
               "expected AB256 mask with writable misc and rootfs_a");
#endif

_Static_assert(ROOT_BYTES == ROOT_LEBS * LEB, "ROOT_BYTES must be 24 LEBs");
_Static_assert(sizeof(ROOT_DIGEST) - 1 == 64, "ROOT_DIGEST must be 64 hex characters");
_Static_assert(ROOT_LEBS + DATA_LEBS + BAD_RESERVE + 4 == TOTAL_PEBS,
               "A-slot UBI layout");

/* Host policy builds make the pure decision helpers visible to the test.
 * Both firmware variants keep them private. */
#ifdef PERSIST_HOST_POLICY
#define POLICY
#else
#define POLICY static
#endif

enum {
    TABLE_OK = 0,
    TABLE_UNINITIALIZED = 1,
    TABLE_BAD = 2,
};

static unsigned be32(const unsigned char *p)
{
    return ((unsigned)p[0] << 24) | ((unsigned)p[1] << 16) |
           ((unsigned)p[2] << 8) | (unsigned)p[3];
}

static uint64_t be64(const unsigned char *p)
{
    return ((uint64_t)be32(p) << 32) | be32(p + 4);
}

POLICY uint32_t overlay_crc32(const unsigned char *data, size_t length)
{
    uint32_t crc = 0xffffffffu;

    for (size_t i = 0; i < length; i++) {
        crc ^= data[i];
        for (int bit = 0; bit < 8; bit++)
            crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1)));
    }
    return crc ^ 0xffffffffu;
}

static int token_is(const char *token, size_t length, const char *literal)
{
    size_t expected = strlen(literal);

    return length == expected && !memcmp(token, literal, length);
}

static int token_has(const char *token, size_t length, const char *prefix)
{
    size_t expected = strlen(prefix);

    return length >= expected && !memcmp(token, prefix, expected);
}

#if defined(SIMULATED) || defined(PERSIST_HOST_POLICY)
/* QEMU only: one rgtest=qemu and one rdinit=/persist, never another UBI override. */
POLICY int overlay_cmdline_simulated(const char *cmd)
{
    unsigned qemu = 0, rdinit = 0;

    for (const char *token = cmd; *token;) {
        const char *end;
        size_t length;

        while (*token == ' ' || *token == '\t')
            token++;
        if (!*token)
            break;
        end = token;
        while (*end && *end != ' ' && *end != '\t')
            end++;
        length = (size_t)(end - token);
        if (token_has(token, length, "rgtest=")) {
            if (!token_is(token, length, "rgtest=qemu"))
                return 0;
            qemu++;
        } else if (token_has(token, length, "rdinit=")) {
            if (!token_is(token, length, "rdinit=/persist"))
                return 0;
            rdinit++;
        } else if (token_has(token, length, "ubi.")) {
            return 0;
        }
        token = end;
    }
    return qemu == 1 && rdinit == 1;
}
#endif

#if !defined(SIMULATED) || defined(PERSIST_HOST_POLICY)
/* The board keeps LK's unique bootslot=a and forbids any second UBI owner. */
POLICY int overlay_cmdline_physical(const char *cmd)
{
    unsigned slots = 0;

    for (const char *token = cmd; *token;) {
        const char *end;
        size_t length;

        while (*token == ' ' || *token == '\t')
            token++;
        if (!*token)
            break;
        end = token;
        while (*end && *end != ' ' && *end != '\t')
            end++;
        length = (size_t)(end - token);
        if (token_has(token, length, "bootslot=")) {
            if (!token_is(token, length, "bootslot=a"))
                return 0;
            slots++;
        } else if (token_has(token, length, "ubi.") ||
                   token_has(token, length, "rgtest=") ||
                   token_has(token, length, "mtdparts=") ||
                   token_has(token, length, "init=") ||
                   token_has(token, length, "rdinit=")) {
            return 0;
        }
        token = end;
    }
    return slots == 1;
}
#endif

static int hex_value(char c)
{
    if (c >= '0' && c <= '9')
        return c - '0';
    if (c >= 'a' && c <= 'f')
        return c - 'a' + 10;
    return -1;
}

POLICY int overlay_digest_hex(const unsigned char digest[32], const char *hex)
{
    for (unsigned i = 0; i < 32; i++) {
        int high = hex_value(hex[i * 2]);
        int low = hex_value(hex[i * 2 + 1]);

        if (high < 0 || low < 0 || digest[i] != (unsigned char)((high << 4) | low))
            return 0;
    }
    return hex[64] == 0;
}

/* Both builds use the same signed trial root, including its original marker. */
POLICY int overlay_trial_marker(const char *text, size_t length)
{
    return length == 4 && !memcmp(text, "RAM\n", 4);
}

POLICY int overlay_vid_ok(const unsigned char vid[64])
{
    return !memcmp(vid, "UBI!\x01\x01", 6) &&
           (overlay_crc32(vid, 60) ^ 0xffffffffu) == be32(vid + 60);
}

POLICY int overlay_vid_data(const unsigned char vid[64])
{
    return overlay_vid_ok(vid) && be32(vid + 8) == 1;
}

POLICY int overlay_vid_layout(const unsigned char vid[64], uint64_t *sqnum)
{
    if (!overlay_vid_ok(vid) || be32(vid + 8) != LAYOUT_VOLUME)
        return 0;
    if (sqnum)
        *sqnum = be64(vid + 40);
    return 1;
}

static int record_crc_ok(const unsigned char *record)
{
    return (overlay_crc32(record, 168) ^ 0xffffffffu) == be32(record + 168);
}

static int record_named(const unsigned char *record, const char *name,
                        unsigned *pebs)
{
    size_t length = strlen(name);

    if (!record_crc_ok(record))
        return 0;
    if (be32(record + 4) != 1 || be32(record + 8) != 0 || record[12] != 1)
        return 0;
    if ((((unsigned)record[14] << 8) | record[15]) != length ||
        memcmp(record + 16, name, length))
        return 0;
    *pebs = be32(record);
    return 1;
}

static int record_empty(const unsigned char *record)
{
    if (!record_crc_ok(record))
        return 0;
    for (unsigned i = 0; i < 168; i++)
        if (record[i])
            return 0;
    return 1;
}

/* Current table copy: 24 root LEBs, 916 data LEBs, no autoresize or update
 * marker. A freshly installed or half-resized table is uninitialized. */
POLICY int overlay_table_state(const unsigned char *leb)
{
    unsigned root = 0, data = 0;

    if (!record_named(leb, "rootfs", &root) ||
        !record_named(leb + TABLE_RECORD, "rootfs_data", &data))
        return TABLE_BAD;
    if (leb[13] != 0 || leb[144] != 0)
        return TABLE_BAD;
    for (unsigned i = 2; i < TABLE_RECORDS; i++)
        if (!record_empty(leb + i * TABLE_RECORD))
            return TABLE_BAD;
    if (root != ROOT_LEBS)
        return TABLE_BAD;
    if (leb[TABLE_RECORD + 13] != 0)
        return TABLE_UNINITIALIZED;
    if ((leb[TABLE_RECORD + 144] & 1) || data != DATA_LEBS)
        return TABLE_UNINITIALIZED;
    if (leb[TABLE_RECORD + 144] != 0)
        return TABLE_BAD;
    return TABLE_OK;
}

/* The installed image still carries its original 5-LEB autoresize record.
 * Such a table is accepted only as the retired original at its own PEB. */
POLICY int overlay_table_initial(const unsigned char *leb)
{
    unsigned root = 0, data = 0;

    if (!record_named(leb, "rootfs", &root) ||
        !record_named(leb + TABLE_RECORD, "rootfs_data", &data))
        return 0;
    if (leb[13] != 0 || leb[144] != 0)
        return 0;
    for (unsigned i = 2; i < TABLE_RECORDS; i++)
        if (!record_empty(leb + i * TABLE_RECORD))
            return 0;
    if (root != ROOT_LEBS || data != INITIAL_DATA_LEBS)
        return 0;
    if (leb[TABLE_RECORD + 13] != 0)
        return 0;
    return leb[TABLE_RECORD + 144] == 1;
}

static int table_padding_ok(const unsigned char *leb)
{
    int zero = 1, erased = 1;

    for (unsigned i = TABLE_USED; i < TABLE_IO; i++) {
        if (leb[i])
            zero = 0;
        if (leb[i] != 0xff)
            erased = 0;
    }
    return zero || erased;
}

/* Layout LEBs 0 and 1 each keep their own newest valid copy. The installed
 * table at PEB 0/1 has sequence 0 and no copy flag; the expanded copies at
 * PEB 26/27 carry copy_flag, sequence 1/2 and the 24576-byte I/O size. Both
 * selected copies must pass their CRCs, agree byte for byte and describe the
 * expanded 24/916 layout. */
POLICY int overlay_layout_scan(unsigned peb, const unsigned char vid[64],
                               const unsigned char *leb,
                               unsigned char best[2][TABLE_IO],
                               uint64_t newest[2], int found[2], int state[2],
                               int *conflict)
{
    uint64_t sequence;
    unsigned lnum, data_size;
    int copied, current;

    if (!overlay_vid_layout(vid, &sequence))
        return TABLE_OK;
    lnum = be32(vid + 12);
    data_size = be32(vid + 20);
    copied = vid[6] != 0;
    if (lnum > 1 || !table_padding_ok(leb))
        return TABLE_BAD;
    if (copied) {
        if (!sequence || data_size != TABLE_IO ||
            (overlay_crc32(leb, TABLE_IO) ^ 0xffffffffu) != be32(vid + 32))
            return TABLE_BAD;
        current = overlay_table_state(leb);
    } else {
        /* Only the untouched installer copy: PEB 0/1, sequence 0, no data
         * CRC, still the 5-LEB autoresize layout. */
        if (sequence || data_size || peb != lnum || !overlay_table_initial(leb))
            return TABLE_BAD;
        current = TABLE_UNINITIALIZED;
    }
    if (!found[lnum]) {
        newest[lnum] = sequence;
        state[lnum] = current;
        memcpy(best[lnum], leb, TABLE_IO);
        found[lnum] = 1;
    } else if (sequence == newest[lnum]) {
        /* The same layout LEB must never have two current copies. */
        *conflict = 1;
    } else if (sequence > newest[lnum]) {
        newest[lnum] = sequence;
        state[lnum] = current;
        memcpy(best[lnum], leb, TABLE_IO);
    }
    return TABLE_OK;
}

POLICY int overlay_layout_verdict(const unsigned char best[2][TABLE_IO],
                                  const int found[2], const int state[2],
                                  int conflict)
{
    if (!found[0] || !found[1] || conflict)
        return TABLE_BAD;
    if (state[0] != state[1] || memcmp(best[0], best[1], TABLE_IO))
        return TABLE_BAD;
    return state[0];
}

#ifndef PERSIST_HOST_POLICY

static int log_fd = -1;

static void emit(const char *fmt, ...)
{
    va_list ap;

    if (log_fd < 0)
        return;
    va_start(ap, fmt);
    vdprintf(log_fd, fmt, ap);
    va_end(ap);
}

static void fail(void) __attribute__((noreturn));
static void root_mismatch(void) __attribute__((noreturn));
static void uninitialized(void) __attribute__((noreturn));
static void probe_pending(void) __attribute__((noreturn));
static void handoff(void) __attribute__((noreturn));

static void fail(void)
{
    emit("RG-OVERLAY FAIL\n");
    sync();
    usleep(250000);
#ifdef SIMULATED
    reboot(RB_POWER_OFF);
#else
    reboot(RB_AUTOBOOT);
#endif
    _exit(1);
}

static void overlay_check(int ok, int line)
{
    if (ok)
        return;
    emit("RG-OVERLAY rejected line %d errno %d\n", line, errno);
    fail();
}

#define CHECK(x) overlay_check(!!(x), __LINE__)

static void root_mismatch(void)
{
    emit("RG-OVERLAY root mismatch\n");
    fail();
}

static void uninitialized(void)
{
    emit("RG-OVERLAY uninitialized\n");
    fail();
}

static void probe_pending(void)
{
    emit("RG-OVERLAY probe pending\n");
    fail();
}

#ifdef SIMULATED
/* medium.h speaks for the shared RG-NAND harness; its failures must still
 * end in the overlay verdict. Only restore() is used from that harness. */
#undef CHECK
#include "../sim/common.h"
#undef CHECK
#define CHECK(x) overlay_check(!!(x), __LINE__)
#include "../sim/medium.h"
#else
enum { PAGE = 4096, PEB = 262144 };
#endif

static void text(const char *path, char *out, size_t size)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    ssize_t n;

    CHECK(size > 1);
    CHECK(fd >= 0);
    do {
        n = read(fd, out, size - 1);
    } while (n < 0 && errno == EINTR);
    CHECK(n > 0 && n < (ssize_t)size - 1);
    out[n] = 0;
    out[strcspn(out, "\n")] = 0;
    CHECK(!close(fd));
}

static void expect(const char *path, const char *value)
{
    char buffer[128];

    text(path, buffer, sizeof(buffer));
    CHECK(!strcmp(buffer, value));
}

static void expect_number(const char *path, unsigned long value)
{
    char buffer[32];

    snprintf(buffer, sizeof(buffer), "%lu", value);
    expect(path, buffer);
}

static void wait_path(const char *path)
{
    for (int i = 0; i < 100; i++) {
        if (!access(path, F_OK))
            return;
        usleep(100000);
    }
    emit("RG-OVERLAY missing %s\n", path);
    fail();
}

/* UBI header geometry: EC at 0, VID header at 4096, data at 8192. */
static void read_peb(int fd, unsigned peb, unsigned offset, void *data, size_t length)
{
    ssize_t n;

    do {
        n = pread(fd, data, length, (off_t)peb * PEB + offset);
    } while (n < 0 && errno == EINTR);
    CHECK(n == (ssize_t)length);
}

static unsigned check_ec_header(int fd, unsigned peb)
{
    unsigned char header[64];

    read_peb(fd, peb, 0, header, sizeof(header));
    CHECK(!memcmp(header, "UBI#", 4) && header[4] == 1);
    CHECK(be32(header + 16) == PAGE);
    CHECK(be32(header + 20) == 2 * PAGE);
    CHECK((overlay_crc32(header, 60) ^ 0xffffffffu) == be32(header + 60));
#ifdef RESIDENT
    CHECK(be64(header + 8) <= INT32_MAX);
#endif
    return be32(header + 24);
}

static void hash_update(mbedtls_sha256_context *context, int fd,
                        off_t offset, size_t length)
{
    static unsigned char buffer[65536];
    size_t done = 0;

    while (done < length) {
        size_t chunk = length - done > sizeof(buffer) ? sizeof(buffer) : length - done;
        ssize_t n;

        do {
            n = pread(fd, buffer, chunk, offset + (off_t)done);
        } while (n < 0 && errno == EINTR);
        CHECK(n == (ssize_t)chunk);
        CHECK(!mbedtls_sha256_update(context, buffer, chunk));
        done += chunk;
    }
}

static void hash_range(int fd, off_t offset, size_t length,
                       unsigned char digest[32])
{
    mbedtls_sha256_context context;

    mbedtls_sha256_init(&context);
    CHECK(!mbedtls_sha256_starts(&context, 0));
    hash_update(&context, fd, offset, length);
    CHECK(!mbedtls_sha256_finish(&context, digest));
    mbedtls_sha256_free(&context);
}

#ifdef RESIDENT
struct root_peb {
    uint64_t sequence;
    unsigned next, length, crc;
};

/* Keep a descending chain for each LEB so that equal sequences are rejected
 * even when a newer PEB was scanned before both conflicting copies. */
static void index_root_lebs(int fd, unsigned head[ROOT_LEBS],
                            struct root_peb blocks[TOTAL_PEBS])
{
    unsigned image_seq = 0;

    for (unsigned i = 0; i < ROOT_LEBS; i++)
        head[i] = TOTAL_PEBS;
    for (unsigned peb = 0; peb < TOTAL_PEBS; peb++) {
        unsigned char vid[64];
        unsigned lnum, length, crc, seq, *link;
        uint64_t sequence;

        read_peb(fd, peb, PAGE, vid, sizeof(vid));
        if (be32(vid + 8) != 0)
            continue;
        CHECK(overlay_vid_ok(vid) && vid[6] <= 1 && !vid[7]);
        CHECK(!be32(vid + 24) && !be32(vid + 28));
        lnum = be32(vid + 12);
        CHECK(lnum < ROOT_LEBS);
        length = be32(vid + 20);
        crc = be32(vid + 32);
        sequence = be64(vid + 40);
        if (vid[6])
            CHECK(sequence && length && length <= LEB && !(length % PAGE));
        else
            CHECK(!length && !crc);

        seq = check_ec_header(fd, peb);
        /* UBI permits legacy EC headers with an unspecified image sequence. */
        if (seq) {
            CHECK(!image_seq || image_seq == seq);
            image_seq = seq;
        }

        link = &head[lnum];
        while (*link != TOTAL_PEBS && blocks[*link].sequence > sequence)
            link = &blocks[*link].next;
        CHECK(*link == TOTAL_PEBS || blocks[*link].sequence != sequence);
        blocks[peb] = (struct root_peb){sequence, *link, length, crc};
        *link = peb;
    }
}

static void hash_resident_root(int fd, mbedtls_sha256_context *context)
{
    static struct root_peb blocks[TOTAL_PEBS];
    static unsigned char data[LEB];
    unsigned head[ROOT_LEBS];

    index_root_lebs(fd, head, blocks);
    for (unsigned i = 0; i < ROOT_LEBS; i++) {
        CHECK(head[i] != TOTAL_PEBS);
        for (unsigned p = head[i]; p != TOTAL_PEBS; p = blocks[p].next) {
            unsigned length = blocks[p].length;

            if (!length && p != head[i])
                continue;
            read_peb(fd, p, 2 * PAGE, data, LEB);
            /* A moved dynamic LEB omits erased trailing pages from its CRC.
             * Check even retired copies, but hash only the full newest LEB. */
            if (length) {
                CHECK((overlay_crc32(data, length) ^ 0xffffffffu) == blocks[p].crc);
                for (unsigned j = length; j < LEB; j++)
                    CHECK(data[j] == 0xff);
            }
            if (p == head[i])
                CHECK(!mbedtls_sha256_update(context, data, LEB));
        }
    }
}
#endif

static int digest_matches(const unsigned char digest[32])
{
    return overlay_digest_hex(digest, ROOT_DIGEST);
}

static void check_root_mtd(int fd)
{
    unsigned char digest[32];
    mbedtls_sha256_context context;

    mbedtls_sha256_init(&context);
    CHECK(!mbedtls_sha256_starts(&context, 0));
#ifdef RESIDENT
    hash_resident_root(fd, &context);
#else
    /* The original trial is pinned to physical PEBs 2..25. */
    for (unsigned peb = 0; peb < ROOT_START + ROOT_LEBS; peb++)
        check_ec_header(fd, peb);
    for (unsigned i = 0; i < ROOT_LEBS; i++)
        hash_update(&context, fd, (off_t)(ROOT_START + i) * PEB + 2 * PAGE, LEB);
#endif
    CHECK(!mbedtls_sha256_finish(&context, digest));
    mbedtls_sha256_free(&context);
    if (!digest_matches(digest))
        root_mismatch();
}

static int volume_table_state(int fd)
{
    static unsigned char leb[TABLE_IO];
    static unsigned char best[2][TABLE_IO];
    unsigned char vid[64];
    uint64_t newest[2] = {0, 0};
    int found[2] = {0, 0}, state[2] = {TABLE_BAD, TABLE_BAD};
    int conflict = 0;

    for (unsigned peb = 0; peb < TOTAL_PEBS; peb++) {
        read_peb(fd, peb, PAGE, vid, sizeof(vid));
        if (!overlay_vid_layout(vid, NULL))
            continue;
        read_peb(fd, peb, 2 * PAGE, leb, sizeof(leb));
        if (overlay_layout_scan(peb, vid, leb, best, newest, found, state,
                                &conflict) == TABLE_BAD)
            return TABLE_BAD;
    }
    return overlay_layout_verdict(best, found, state, conflict);
}

/* The package has no rootfs_data LEBs until UBI expands the volume. Such a
 * mapping is required so a writable attach can never perform that first
 * expansion here. */
static int rootfs_data_mapping(int fd)
{
    unsigned char vid[64];

    for (unsigned peb = 0; peb < TOTAL_PEBS; peb++) {
        read_peb(fd, peb, PAGE, vid, sizeof(vid));
        if (overlay_vid_data(vid) && be32(vid + 12) < DATA_LEBS)
            return 1;
    }
    return 0;
}

static void check_initialized(int fd)
{
    if (volume_table_state(fd) != TABLE_OK)
        uninitialized();
    if (!rootfs_data_mapping(fd))
        uninitialized();
}

static void vol_expect(int volume, const char *key, const char *value)
{
    char path[128];

    snprintf(path, sizeof(path), "/sys/class/ubi/ubi0_%d/%s", volume, key);
    expect(path, value);
}

static void check_ubi(int mtd)
{
    char value[32];

    snprintf(value, sizeof(value), "%d", mtd);
    expect("/sys/class/ubi/ubi0/mtd_num", value);
    expect("/sys/class/ubi/ubi0/ro_mode", "0");
    expect("/sys/class/ubi/ubi0/eraseblock_size", "253952");
    expect("/sys/class/ubi/ubi0/min_io_size", "4096");
    expect_number("/sys/class/ubi/ubi0/reserved_for_bad", BAD_RESERVE);
    expect("/sys/class/ubi/ubi0/bad_peb_count", "0");
    expect("/sys/class/ubi/ubi0/volumes_count", "2");
    expect("/sys/class/ubi/ubi0/avail_eraseblocks", "0");
    expect_number("/sys/class/ubi/ubi0/total_eraseblocks", TOTAL_PEBS);

    vol_expect(0, "name", "rootfs");
    vol_expect(0, "reserved_ebs", "24");
    vol_expect(0, "type", "dynamic");
    vol_expect(0, "alignment", "1");
    vol_expect(0, "usable_eb_size", "253952");
    vol_expect(0, "corrupted", "0");
    vol_expect(0, "upd_marker", "0");
    vol_expect(0, "data_bytes", "6094848");

    vol_expect(1, "name", "rootfs_data");
    vol_expect(1, "reserved_ebs", "916");
    vol_expect(1, "type", "dynamic");
    vol_expect(1, "alignment", "1");
    vol_expect(1, "usable_eb_size", "253952");
    vol_expect(1, "corrupted", "0");
    vol_expect(1, "upd_marker", "0");
}

static void check_root_volume(void)
{
    unsigned char digest[32];
    char extra;
    ssize_t n;
    int fd;

    wait_path("/dev/ubi0_0");
    fd = open("/dev/ubi0_0", O_RDONLY | O_CLOEXEC);
    CHECK(fd >= 0);
    hash_range(fd, 0, ROOT_BYTES, digest);
    do {
        n = pread(fd, &extra, 1, ROOT_BYTES);
    } while (n < 0 && errno == EINTR);
    CHECK(n == 0);
    CHECK(!close(fd));
    if (!digest_matches(digest))
        root_mismatch();
}

static int attach_ubi(int mtd, unsigned per_1024)
{
    struct ubi_attach_req request = {
        .ubi_num = 0,
        .mtd_num = mtd,
        .vid_hdr_offset = PAGE,
        .max_beb_per1024 = per_1024,
    };

    wait_path("/dev/ubi_ctrl");
    int control = open("/dev/ubi_ctrl", O_RDWR | O_CLOEXEC);

    CHECK(control >= 0);
    CHECK(!ioctl(control, UBI_IOCATT, &request));
    return control;
}

static void read_mounts(char *out, size_t size)
{
    size_t used = 0;
    int fd;

    CHECK(size > 1);
    fd = open("/proc/mounts", O_RDONLY | O_CLOEXEC);
    CHECK(fd >= 0);
    while (used < size - 1) {
        ssize_t n = read(fd, out + used, size - 1 - used);

        if (n < 0 && errno == EINTR)
            continue;
        CHECK(n >= 0);
        if (!n)
            break;
        used += (size_t)n;
    }
    out[used] = 0;
    CHECK(!close(fd));
}

static void check_no_attach(void)
{
    static char mounts[8192];

    CHECK(access("/sys/class/ubi/ubi0", F_OK) < 0 && errno == ENOENT);
    read_mounts(mounts, sizeof(mounts));
    CHECK(!strstr(mounts, " ubifs ") && !strstr(mounts, "ubi0:"));
}

static void check_no_ubifs(void)
{
    static char mounts[8192];

    read_mounts(mounts, sizeof(mounts));
    CHECK(!strstr(mounts, " ubifs ") && !strstr(mounts, "ubi0:"));
}

/* One read-only UBIFS mount proves the seed/verify marker is gone and that
 * fstools, not this init, owns the writable overlay mount. */
static void check_data_probe(void)
{
    struct statvfs filesystem;
    int present;

    CHECK(!mount("ubi0:rootfs_data", "/data", "ubifs", MS_RDONLY, NULL));
    CHECK(!statvfs("/data", &filesystem));
    CHECK(filesystem.f_flag & ST_RDONLY);
    present = !access("/data/.rg500l-ubi-probe", F_OK);
    if (present)
        probe_pending();
    CHECK(errno == ENOENT);
    CHECK(!umount("/data"));
    check_no_ubifs();
}

static void check_trial_marker(void)
{
    char buffer[8];
    size_t used = 0;
    int fd = open("/new/etc/rg500l-trial",
                  O_RDONLY | O_CLOEXEC | O_NOFOLLOW);

    CHECK(fd >= 0);
    while (used < sizeof(buffer)) {
        ssize_t n = read(fd, buffer + used, sizeof(buffer) - used);

        if (n < 0 && errno == EINTR)
            continue;
        CHECK(n >= 0);
        if (!n)
            break;
        used += (size_t)n;
    }
    CHECK(overlay_trial_marker(buffer, used));
    CHECK(!close(fd));
}

static void mount_root_volume(void)
{
    struct ubi_blkcreate_req request = {0};
    int volume;

    wait_path("/dev/ubi0_0");
    volume = open("/dev/ubi0_0", O_RDONLY | O_CLOEXEC);
    CHECK(volume >= 0);
    CHECK(!ioctl(volume, UBI_IOCVOLCRBLK, &request) || errno == EEXIST);
    CHECK(!close(volume));
    wait_path("/dev/ubiblock0_0");
    CHECK(!mount("/dev/ubiblock0_0", "/new", "squashfs",
                 MS_RDONLY | MS_NODEV, NULL));
}

static void check_root_files(void)
{
    struct statvfs filesystem;

    CHECK(!statvfs("/new", &filesystem) && (filesystem.f_flag & ST_RDONLY));
    check_trial_marker();
    CHECK(!access("/new/lib/preinit/01_rg500l_trial", F_OK));
    CHECK(!access("/new/sbin/mount_root", X_OK));
    CHECK(!access("/new/sbin/init", X_OK));
}

#ifdef RESIDENT
/* Both files are authenticated before this point. The bind pins the signed
 * initramfs inode while switch_root removes the old root's directory entries. */
static void bind_resident_preinit(void)
{
    const char *source = "/resident-preinit";
    const char *target = "/new/lib/preinit/01_rg500l_trial";
    struct stat src, dst;
    struct statvfs fs;

    CHECK(!lstat(source, &src) && S_ISREG(src.st_mode) && src.st_size > 0);
    CHECK(!lstat(target, &dst) && S_ISREG(dst.st_mode));
    CHECK(!mount(source, target, NULL, MS_BIND, NULL));
    CHECK(!mount(NULL, target, NULL, MS_BIND | MS_REMOUNT | MS_RDONLY, NULL));
    CHECK(!lstat(target, &dst) && dst.st_dev == src.st_dev && dst.st_ino == src.st_ino);
    CHECK(!statvfs(target, &fs) && (fs.f_flag & ST_RDONLY));
}
#endif

#ifdef SIMULATED
static void watchdog_handoff(void)
{
}
#else
static int wd_fd = -1;

/* Boot leaves state=inactive even while WDOG_HW_RUNNING, so activation has to
 * be explicit. Keep one descriptor until handoff and kick only between the
 * stages below; never close it or write 'V'. */
static void keepalive(void)
{
    const char byte = 0;

    CHECK(wd_fd >= 0 && write(wd_fd, &byte, 1) == 1);
}

static void watchdog_start(void)
{
    char value[256], buffer[32], *end;
    unsigned long timeout;
    int ioctl_timeout = 0;

    text("/sys/class/watchdog/watchdog0/device/of_node/compatible",
         value, sizeof(value));
    CHECK(!strcmp(value, "mediatek,mt6880-wdt"));
    text("/sys/class/watchdog/watchdog0/timeout", buffer, sizeof(buffer));
    errno = 0;
    timeout = strtoul(buffer, &end, 10);
    CHECK(!errno && end != buffer && !*end && timeout == 31);

    wait_path("/dev/watchdog0");
    wd_fd = open("/dev/watchdog0", O_WRONLY | O_CLOEXEC | O_NOFOLLOW);
    CHECK(wd_fd >= 0);
    expect("/sys/class/watchdog/watchdog0/state", "active");
    CHECK(!ioctl(wd_fd, WDIOC_GETTIMEOUT, &ioctl_timeout) && ioctl_timeout == 31);
}

/* procd takes over WDTFD. The descriptor stays open in this process and is
 * never fed after the handoff, so a stalled boot still resets the board. */
static void watchdog_handoff(void)
{
    char buffer[16];

    CHECK(wd_fd >= 0);
    if (wd_fd < 3) {
        int duplicate = fcntl(wd_fd, F_DUPFD, 3);

        CHECK(duplicate >= 3);
        wd_fd = duplicate;
    }
    CHECK(!fcntl(wd_fd, F_SETFD, 0));
    snprintf(buffer, sizeof(buffer), "%d", wd_fd);
    CHECK(!setenv("WDTFD", buffer, 1));
}
#endif

static void handoff(void)
{
    CHECK(!unsetenv("INITRAMFS"));
    CHECK(!setenv("PATH", "/sbin:/bin:/usr/sbin:/usr/bin", 1));
    watchdog_handoff();
#ifdef RESIDENT
    emit("RG-OVERLAY verified resident\n");
#else
    emit("RG-OVERLAY verified persistent trial\n");
#endif
    sync();
    /* The watchdog descriptor pins devtmpfs; detach it before switch_root. */
    if (log_fd > 2) {
        CHECK(!close(log_fd));
        log_fd = -1;
    }
    CHECK(!umount("/proc") && !umount("/sys"));
    CHECK(!umount2("/dev", MNT_DETACH));
    execl("/bin/busybox", "busybox", "switch_root", "/new", "/sbin/init",
          (char *)NULL);
    emit("RG-OVERLAY rejected line %d errno %d\n", __LINE__, errno);
    fail();
}

#ifdef SIMULATED
static void check_sim_mtd(void)
{
    char name[64];

    text("/sys/class/mtd/mtd0/name", name, sizeof(name));
    CHECK(!strncmp(name, "NAND simulator", strlen("NAND simulator")));
    expect_number("/sys/class/mtd/mtd0/size", (unsigned long)TOTAL_PEBS * PEB);
    expect_number("/sys/class/mtd/mtd0/writesize", PAGE);
    expect_number("/sys/class/mtd/mtd0/erasesize", PEB);
    CHECK(access("/sys/class/mtd/mtd1", F_OK) < 0 && errno == ENOENT);
}

int main(void)
{
    char model[64], cmdline[4096];
    int disk, nand, raw, control;

    if (getpid() != 1)
        return 1;
    setvbuf(stdout, NULL, _IONBF, 0);
    log_fd = 1;
    /* Only the common harness and attach_image are used; keep the rest out. */
    (void)done;
    (void)get;
    (void)attach;
    (void)mount_config;
    (void)unmount_config;
    (void)attach_image;
    (void)verify_root;
    (void)reference;

    CHECK(!mount("devtmpfs", "/dev", "devtmpfs", 0, NULL));
    CHECK(!mount("proc", "/proc", "proc", 0, NULL));
    CHECK(!mount("sysfs", "/sys", "sysfs", 0, NULL));

    text("/proc/device-tree/model", model, sizeof(model));
    CHECK(!strcmp(model, "linux,dummy-virt"));
    text("/proc/cmdline", cmdline, sizeof(cmdline));
    CHECK(overlay_cmdline_simulated(cmdline));
    check_no_attach();

    wait_path("/dev/vda");
    wait_path("/dev/mtd0");
    check_sim_mtd();
    disk = open("/dev/vda", O_RDONLY | O_CLOEXEC);
    nand = open("/dev/mtd0", O_RDWR | O_CLOEXEC);
    CHECK(disk >= 0 && nand >= 0);
    CHECK(lseek(disk, 0, SEEK_END) >= (off_t)TOTAL_PEBS * PEB);
    restore(disk, nand);
    CHECK(!close(disk) && !close(nand));

    wait_path("/dev/mtd0");
    raw = open("/dev/mtd0", O_RDONLY | O_CLOEXEC);
    CHECK(raw >= 0);
    check_root_mtd(raw);
    check_initialized(raw);
    CHECK(!close(raw));

    control = attach_ubi(0, 80);
    CHECK(!close(control));
    wait_path("/dev/ubi0_1");
    check_ubi(0);
    check_root_volume();
    check_data_probe();
    mount_root_volume();
    check_root_files();
    handoff();
}

#else /* physical board */

static unsigned long number(const char *path)
{
    char buffer[64], *end;
    unsigned long value;

    text(path, buffer, sizeof(buffer));
    errno = 0;
    value = strtoul(buffer, &end, 0);
    CHECK(!errno && end != buffer && !*end);
    return value;
}

static void mtd_attr(int id, const char *key, char *out, size_t size)
{
    char path[128];

    snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/%s", id, key);
    text(path, out, size);
}

static unsigned long mtd_number(int id, const char *key)
{
    char path[128];

    snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/%s", id, key);
    return number(path);
}

static void check_board(void)
{
    char value[256];

    text("/proc/device-tree/compatible", value, sizeof(value));
    CHECK(!strcmp(value, "cyber,rg500l-eu-aa"));
    text("/proc/device-tree/model", value, sizeof(value));
    CHECK(!strcmp(value, "MediaTek evb6890v1_64_cpe"));
}

static void check_cmdline(void)
{
    char cmdline[4096];

    text("/proc/cmdline", cmdline, sizeof(cmdline));
    CHECK(overlay_cmdline_physical(cmdline));
}

static void check_layout(void)
{
    char name[64];

    for (int i = 0; i < PARTITIONS; i++) {
        mtd_attr(i, "name", name, sizeof(name));
        CHECK(name[0]);
#ifdef RESIDENT
        CHECK(!!(mtd_number(i, "flags") & MTD_WRITEABLE) ==
              !!(RESIDENT_WRITABLE_MASK & (1ULL << i)));
#else
        CHECK(!!(mtd_number(i, "flags") & MTD_WRITEABLE) == (i == SLOT_MTD));
#endif
    }
    CHECK(access("/sys/class/mtd/mtd50", F_OK) < 0 && errno == ENOENT);

    mtd_attr(SLOT_MTD, "name", name, sizeof(name));
    CHECK(!strcmp(name, "rootfs_a"));
    CHECK(mtd_number(SLOT_MTD, "offset") == SLOT_OFFSET);
    CHECK(mtd_number(SLOT_MTD, "size") == SLOT_SIZE);
    CHECK(mtd_number(SLOT_MTD, "erasesize") == PEB);
    CHECK(mtd_number(SLOT_MTD, "writesize") == PAGE);
    CHECK(mtd_number(SLOT_MTD, "oobsize") == 256);
    CHECK(mtd_number(SLOT_MTD, "ecc_step_size") == 512);
    CHECK(mtd_number(SLOT_MTD, "ecc_strength") == 12);
    CHECK(!mtd_number(SLOT_MTD, "bad_blocks"));
    CHECK(!mtd_number(SLOT_MTD, "ecc_failures"));
    CHECK(!mtd_number(SLOT_MTD, "corrected_bits"));

    mtd_attr(28, "name", name, sizeof(name));
    CHECK(!strcmp(name, "rootfs_sig_a"));
    CHECK(mtd_number(28, "offset") == 0x13500000);
    CHECK(mtd_number(28, "size") == 0x100000);
    mtd_attr(30, "name", name, sizeof(name));
    CHECK(!strcmp(name, "md1img_b"));
    CHECK(mtd_number(30, "offset") == 0x23600000);
    CHECK(mtd_number(30, "size") == 0x5000000);
    CHECK(mtd_number(28, "offset") + mtd_number(28, "size") == SLOT_OFFSET);
    CHECK((unsigned long)SLOT_OFFSET + SLOT_SIZE == mtd_number(30, "offset"));
}

static void check_ecc(void)
{
    expect_number("/sys/class/mtd/mtd29/ecc_failures", 0);
    expect_number("/sys/class/mtd/mtd29/corrected_bits", 0);
    expect_number("/sys/class/mtd/mtd29/bad_blocks", 0);
}

int main(void)
{
    char action[32];
    int raw, control;

    if (getpid() != 1)
        return 1;

    CHECK(!mount("devtmpfs", "/dev", "devtmpfs", 0, NULL));
    log_fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    CHECK(log_fd >= 0);
    CHECK(!mount("proc", "/proc", "proc", 0, NULL));
    CHECK(!mount("sysfs", "/sys", "sysfs", 0, NULL));

    text("/proc/device-tree/chosen/rg500l,action", action, sizeof(action));
#ifdef RESIDENT
    CHECK(!strcmp(action, "resident"));
#else
    CHECK(!strcmp(action, "persistent"));
#endif
    check_board();
    check_cmdline();
    check_no_attach();
    check_layout();
    watchdog_start();

    wait_path("/dev/mtd29ro");
    raw = open("/dev/mtd29ro", O_RDONLY | O_CLOEXEC);
    CHECK(raw >= 0);
    check_root_mtd(raw);
    check_initialized(raw);
    CHECK(!close(raw));

    keepalive();
    control = attach_ubi(SLOT_MTD, 20);
    keepalive();
    CHECK(!close(control));
    wait_path("/dev/ubi0_1");
    check_ubi(SLOT_MTD);
    check_root_volume();
    check_data_probe();
    keepalive();

    mount_root_volume();
    check_root_files();
#ifdef RESIDENT
    bind_resident_preinit();
#endif
    check_ecc();
    keepalive();
    handoff();
}
#endif

#endif /* !PERSIST_HOST_POLICY */
