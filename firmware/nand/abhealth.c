// SPDX-License-Identifier: GPL-2.0-only
/* One pinned, already confirmed AB256 resident. Never change a priority,
 * success flag, B counter, boot target or firmware partition. */
#define _GNU_SOURCE
#include <string.h>

enum { PAGE = 4096, BLOCK = 262144, COPIES = 4, HEADER = 2048, RESET_FROM = 3 };
typedef unsigned char image_t[COPIES][BLOCK];

static int boot_count(const image_t image)
{
    const unsigned char *h = image[0] + HEADER;
    static const unsigned char prefix[] = { 0, 'A','B','0',255,255,255,255,15 };
    static const unsigned char suffix[] = { 1,0,14,0,1,0 };

    if (memcmp(h, prefix, sizeof(prefix)) || h[9] > 6 ||
        memcmp(h + 10, suffix, sizeof(suffix)))
        return -1;
    for (int i = 1; i < COPIES; i++)
        if (memcmp(image[i] + HEADER, h, 32))
            return -1;
    return h[9];
}

static void clear_count(unsigned char block[BLOCK])
{
    block[HEADER + 9] = 0;
}

#ifndef HEALTH_POLICY_ONLY
#include <stddef.h>
#include "abrefs.h"
#define ROOT_BYTES 6094848
#define PERSIST_HOST_POLICY
#include "persistboot.c"
#include <mbedtls/sha256.h>
#include <dirent.h>
#define PREINIT "/rom/lib/preinit/02_default_set_state"
#define PREINIT_SIZE 2331
#define STARTED "/tmp/rg500l-abhealth-started"
#define SLOT_TAG "RG-ABHEALTH"
#define BOOT_STATE() TEXT("/tmp/rg500l-resident-state", "confirmed")
#define MUTATE_SLOT clear_count
#include "slotio.h"

#define MTD "/sys/class/mtd/"
#define UBI "/sys/class/ubi/"
#define CHOSEN DT "chosen/rg500l,"
#define NAND DT "nfi@11005000/nand@0/rg500l,"
#define MODE "/sys/bus/platform/drivers/syscon-reboot-mode/10007000.watchdog:reboot-mode/of_node/"
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))

static void begin_hash(mbedtls_sha256_context *ctx)
{
    mbedtls_sha256_init(ctx);
    CHECK(!mbedtls_sha256_starts(ctx, 0));
}

static void end_hash(mbedtls_sha256_context *ctx, const char *expected)
{
    unsigned char sum[32];

    CHECK(!mbedtls_sha256_finish(ctx, sum));
    mbedtls_sha256_free(ctx);
    CHECK(overlay_digest_hex(sum, expected));
}

static void file_hash(const char *path, const char *expected, unsigned length)
{
    static unsigned char buf[BLOCK];
    mbedtls_sha256_context ctx;
    int fd = open(path, O_RDONLY | SAFE);

    CHECK(fd >= 0);
    begin_hash(&ctx);
    while (length) {
        unsigned n = length < BLOCK ? length : BLOCK;
        CHECK(read(fd, buf, n) == n);
        CHECK(!mbedtls_sha256_update(&ctx, buf, n));
        length -= n;
    }
    CHECK(read(fd, buf, 1) == 0 && !close(fd));
    end_hash(&ctx, expected);
}

/* Only read the unattached B. The 123 LEB SquashFS is independently
 * authenticated by abbackup; never pin a mutable UBIFS image. */
static void verify_b(int fd)
{
    enum { N = 123 };
    static unsigned char page[PAGE], data[LEB], table[2][TABLE_IO];
    static const unsigned char empty[64] = { [0 ... 63] = 255 };
    unsigned offsets[N] = {0}, copies = 0;
    mbedtls_sha256_context ctx;

    for (unsigned i = 0; i < TOTAL_PEBS; i++) {
        unsigned base = i * BLOCK;
        CHECK(pread(fd, page, PAGE, base) == PAGE);
        CHECK(!memcmp(page, "UBI#\x01", 5) && be32(page + 16) == PAGE &&
              be32(page + 20) == 2 * PAGE &&
              (overlay_crc32(page, 60) ^ 0xffffffffu) == be32(page + 60));
        CHECK(pread(fd, page, PAGE, base + PAGE) == PAGE);
        if (!memcmp(page, empty, 64))
            continue;
        CHECK(overlay_vid_ok(page));
        unsigned vol = be32(page + 8), n = be32(page + 12);
        if (vol == 1) {
            CHECK(n < 889);
        } else if (!vol) {
            CHECK(n < N && !offsets[n]);
            offsets[n] = base + 2 * PAGE;
        } else {
            CHECK(vol == LAYOUT_VOLUME && n < 2 && !(copies & (1u << n)));
            CHECK(pread(fd, table[n], TABLE_IO, base + 2 * PAGE) == TABLE_IO);
            CHECK(page[6] == 1 && be64(page + 40) && be32(page + 20) == TABLE_IO &&
                  (overlay_crc32(table[n], TABLE_IO) ^ 0xffffffffu) == be32(page + 32));
            copies |= 1u << n;
        }
    }
    CHECK(copies == 3 && !memcmp(table[0], table[1], TABLE_USED));
    for (unsigned i = 0; i < TABLE_RECORDS; i++) {
        unsigned char *rec = table[0] + TABLE_RECORD * i;
        unsigned size;
        if (i >= 2)
            CHECK(record_empty(rec));
        else
            CHECK(record_named(rec, i ? "rootfs_data" : "rootfs", &size) &&
                  size == (i ? 889 : N) && !rec[13] && !rec[144]);
    }
    begin_hash(&ctx);
    for (unsigned i = 0; i < N; i++) {
        CHECK(offsets[i] && pread(fd, data, LEB, offsets[i]) == LEB);
        CHECK(!mbedtls_sha256_update(&ctx, data, LEB));
    }
    end_hash(&ctx, B_DIGEST);
}

static void property(unsigned index, const char *attr, const char *value)
{
    char path[96], line[64];
    int n = snprintf(line, sizeof(line), "%s\n", value);
    CHECK(n > 0 && n < (int)sizeof(line));
    snprintf(path, sizeof(path), MTD "mtd%u/%s", index, attr);
    expect(path, line, n);
}

static void storage(void)
{
    _Static_assert(ARRAY_SIZE(regions) == 50, "AB256 geometry");
    for (unsigned i = 0; i < ARRAY_SIZE(regions); i++) {
        const struct region *r = &regions[i];
        property(i, "name", r->name);
        property(i, "offset", r->offset);
        property(i, "size", r->size);
        property(i, "flags", r->flags);
        if (r->sha || i == 3 || i == 29 || i == 42) {
            property(i, "bad_blocks", "0");
            property(i, "ecc_failures", "0");
            property(i, "corrected_bits", "0");
        }
    }
    absent(MTD "mtd50");
    DIR *dir = opendir(UBI);
    CHECK(dir);
    for (;;) {
        errno = 0;
        struct dirent *d = readdir(dir);
        if (!d) {
            CHECK(!errno);
            break;
        }
        if (!strncmp(d->d_name, "ubi", 3))
            CHECK(!strcmp(d->d_name, "ubi0") || !strcmp(d->d_name, "ubi0_0") ||
                  !strcmp(d->d_name, "ubi0_1"));
    }
    CHECK(!closedir(dir));
    TEXT(UBI "ubi0/bad_peb_count", "0");
    TEXT(UBI "ubi0_0/reserved_ebs", "24");
    TEXT(UBI "ubi0_0/corrupted", "0");
    TEXT(UBI "ubi0_1/corrupted", "0");
    TEXT(UBI "ubi0_0/upd_marker", "0");
    TEXT(UBI "ubi0_1/upd_marker", "0");
}

static void current_boot(const char *id)
{
    check_boot(id);
    expect(CHOSEN "root-sha256", ROOT_DIGEST, sizeof(ROOT_DIGEST));
    expect(CHOSEN "root-lebs", "24", 3);
    expect(CHOSEN "data-lebs", "916", 4);
    expect(NAND "resident", "", 0);
    absent(NAND "aonly");
    absent(NAND "ubi-test");
    absent(NAND "scratch-test");
    TEXT("/rom/etc/rg500l/model", "cellular\ngeneric\n6");
    TEXT("/etc/rg500l/model", "cellular\ngeneric\n6");
    expect("/tmp/rg500l/management-ready", "", 0);
    absent("/tmp/rg500l-confirm-failed");
    absent("/tmp/rg500l-returnb-started");
    absent("/tmp/rg500l-upgrade");
    absent("/tmp/rg500l-full");
    absent("/tmp/rgfull");
    absent("/etc/rg500l-restore.failed");
    absent("/tmp/sysupgrade");
    absent("/tmp/sysupgrade.tgz");
    absent("/tmp/rg500l-download-started");
    storage();
}

static void integrity(void)
{
    file_hash(PREINIT, PREINIT_DIGEST, PREINIT_SIZE);
    file_hash("/dev/ubiblock0_0", ROOT_DIGEST, ROOT_BYTES);
    for (unsigned i = 0; i < ARRAY_SIZE(regions); i++) {
        char path[64];
        if (!regions[i].sha)
            continue;
        snprintf(path, sizeof(path), "/dev/mtd%uro", i);
        file_hash(path, regions[i].sha, strtoul(regions[i].size, NULL, 10));
    }
    int fd = open("/dev/mtd42ro", O_RDONLY | SAFE);
    struct stat st;
    CHECK(fd >= 0 && !fstat(fd, &st) && S_ISCHR(st.st_mode) && st.st_rdev == makedev(90, 85));
    check_ecc(fd);
    verify_b(fd);
    check_ecc(fd);
    CHECK(!close(fd));
}

static int snapshot(image_t image)
{
    int fd = open_misc(O_RDONLY);
    for (int i = 0; i < COPIES; i++)
        CHECK(pread(fd, image[i], BLOCK, i * BLOCK) == BLOCK);
    check_ecc(fd);
    CHECK(!close(fd));
    int count = boot_count(image);
    CHECK(count >= 0);
    return count;
}

static void record_health(image_t image)
{
    sigset_t signals;
    CHECK(boot_count(image) >= RESET_FROM);
    /* Do not let a service stop interrupt an erase. SIGKILL and power
     * loss remain possible. No repair or automatic retry on an error. */
    CHECK(!sigemptyset(&signals) && !sigaddset(&signals, SIGTERM) &&
          !sigaddset(&signals, SIGINT) && !sigaddset(&signals, SIGHUP));
    CHECK(!sigprocmask(SIG_BLOCK, &signals, NULL));
    int mark = open(STARTED, O_WRONLY | O_CREAT | O_EXCL | SAFE, 0600);
    CHECK(mark >= 0 && !close(mark));
    for (int i = COPIES - 1; i >= 0; i--)
        commit_block(i, image);
}

static void check_download(int count)
{
    CHECK(count < 5);
    expect(MODE "offset", "\0\0\0\x24", 4);
    expect(MODE "mask", "\0\0\0\x0f", 4);
    expect(MODE "mode-download", "\0\0\0\x09", 4);
    /* A legacy update hook is not a dual-slot download implementation. */
    absent("/rom/sbin/rgfull");
    absent("/sbin/rgfull");
}

int main(int argc, char **argv)
{
    static image_t before, after;
    CHECK(argc == 3 && geteuid() == 0);
    int health = !strcmp(argv[2], "--after-boot");
    int download = !strcmp(argv[2], "--check-download");
    CHECK(health || download || !strcmp(argv[2], "--check"));
    if (health) {
        struct timespec until = { .tv_sec = 310 };
        CHECK(!clock_nanosleep(CLOCK_BOOTTIME, TIMER_ABSTIME, &until, NULL));
    }
    CHECK(signal(SIGHUP, SIG_IGN) != SIG_ERR);
    int lock = lock_slot();
    current_boot(argv[1]);
    int count = snapshot(before);
    if (!health || count >= RESET_FROM) {
        integrity();
        current_boot(argv[1]);
        CHECK(snapshot(after) == count && !memcmp(before, after, sizeof(before)));
        if (download)
            check_download(count);
        if (health)
            record_health(before);
    }
    CHECK(!close(lock));
    printf("RG-ABHEALTH count=%d result=%s\n", count,
           !health ? "checked" : count >= RESET_FROM ? "reset" : "unchanged");
    return 0;
}
#endif
