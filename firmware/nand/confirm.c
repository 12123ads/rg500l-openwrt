// SPDX-License-Identifier: GPL-2.0-only
/* Confirm only this pending A boot. A partial NAND update is never retried. */
#define _GNU_SOURCE
#include <stddef.h>
#include <string.h>

enum { PAGE = 4096, BLOCK = 262144, COPIES = 4, MISC = COPIES * BLOCK, HEADER = 2048 };

static const unsigned char magic[8] = { 0, 'A', 'B', '0', 255, 255, 255, 255 };
static const unsigned char confirmed[8] = { 15, 0, 1, 0, 14, 0, 1, 0 };

int prepare_confirmation(unsigned char *misc, size_t len, const unsigned char expected[8])
{
    if (!misc || len != MISC || !expected || expected[0] != 15 ||
        (expected[1] != 5 && expected[1] != 6) || expected[2] ||
        memcmp(expected + 3, confirmed + 3, 5))
        return -1;

    for (int i = 0; i < COPIES; i++) {
        const unsigned char *head = misc + i * BLOCK + HEADER;

        if (memcmp(head, magic, 8) || memcmp(head + 8, expected, 8))
            return -1;
    }
    for (int i = 0; i < COPIES; i++) {
        unsigned char *slot = misc + i * BLOCK + HEADER + 8;

        slot[1] = confirmed[1];
        slot[2] = confirmed[2];
    }
    return 0;
}

#ifndef CONFIRM_HOST_POLICY
#include <fcntl.h>
#include <mntent.h>
#include <mtd/mtd-user.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <time.h>
#include <unistd.h>

#define LOCK "/tmp/rg500l-slot.lock"
#define FAILED "/tmp/rg500l-confirm-failed"
#define CHOSEN "/proc/device-tree/chosen/rg500l,"
#define HEX "0123456789abcdef"
#define CHECK(test) do { if (!(test)) { \
    fprintf(stderr, "RG-RESIDENT confirmation stopped at line %d\n", __LINE__); \
    exit(1); \
} } while (0)

static void expect(const char *path, const char *value, size_t length)
{
    char buf[128];
    int fd = open(path, O_RDONLY | O_NOFOLLOW);

    CHECK(fd >= 0 && length < sizeof(buf));
    CHECK(read(fd, buf, sizeof(buf)) == (ssize_t)length && !memcmp(buf, value, length));
    CHECK(!close(fd));
}

#define TEXT(path, literal) expect(path, literal "\n", sizeof(literal))

static void check_mounts(void)
{
    FILE *file = fopen("/proc/self/mounts", "r");
    struct mntent *m;
    int root = 0, upper = 0, rom = 0;

    CHECK(file);
    while ((m = getmntent(file))) {
        if (!strcmp(m->mnt_dir, "/")) {
            CHECK(!strcmp(m->mnt_type, "overlay") && hasmntopt(m, "rw") &&
                  (!strcmp(m->mnt_fsname, "overlay") || !strcmp(m->mnt_fsname, "overlayfs:/overlay")) &&
                  (hasmntopt(m, "lowerdir=/") || hasmntopt(m, "lowerdir=/rom")) &&
                  hasmntopt(m, "upperdir=/overlay/upper") && hasmntopt(m, "workdir=/overlay/work"));
            root++;
        } else if (!strcmp(m->mnt_dir, "/overlay")) {
            CHECK(!strcmp(m->mnt_type, "ubifs") && hasmntopt(m, "rw") &&
                  (!strcmp(m->mnt_fsname, "/dev/ubi0_1") || !strcmp(m->mnt_fsname, "ubi0:rootfs_data")));
            upper++;
        } else if (!strcmp(m->mnt_dir, "/rom")) {
            CHECK(!strcmp(m->mnt_type, "squashfs") && hasmntopt(m, "ro") &&
                  !strcmp(m->mnt_fsname, "/dev/ubiblock0_0"));
            rom++;
        }
    }
    CHECK(feof(file) && !ferror(file) && !fclose(file));
    CHECK(root == 1 && upper == 1 && rom == 1);
    TEXT("/sys/class/ubi/ubi0/mtd_num", "29");
    TEXT("/sys/class/ubi/ubi0/ro_mode", "0");
    TEXT("/sys/class/ubi/ubi0_1/name", "rootfs_data");
}

static void check_boot(const char *boot_id, const char *key)
{
    char id[38], cmd[4096];
    int slots = 0;
    FILE *file;

    CHECK(strlen(boot_id) == 36 && strlen(key) == 64 && strspn(key, HEX) == 64);
    snprintf(id, sizeof(id), "%s\n", boot_id);
    expect("/proc/sys/kernel/random/boot_id", id, 37);
    expect(CHOSEN "action", "resident", sizeof("resident"));
    expect(CHOSEN "kernel-sha256", key, 65);
    TEXT("/tmp/rg500l-resident-state", "pending");
    file = fopen("/proc/cmdline", "r");
    CHECK(file && fgets(cmd, sizeof(cmd), file) && strchr(cmd, '\n'));
    CHECK(!fclose(file));
    for (char *p = strtok(cmd, " \t\n"); p; p = strtok(NULL, " \t\n")) {
        if (!strncmp(p, "bootslot=", 9)) {
            CHECK(!strcmp(p, "bootslot=a"));
            slots++;
        }
    }
    CHECK(slots == 1);
    check_mounts();
}

static void check_window(void)
{
    struct timespec now;

    CHECK(!clock_gettime(CLOCK_BOOTTIME, &now) && now.tv_sec < 240);
}

static void check_ecc(int fd)
{
    struct mtd_ecc_stats stats;

    /* A full-length mtdchar read can still have returned damaged data. */
    CHECK(!ioctl(fd, ECCGETSTATS, &stats));
    CHECK(!stats.failed && !stats.corrected && !stats.badblocks);
}

static int open_misc(int mode)
{
    int fd = open("/dev/mtd3", mode | O_NOFOLLOW);
    struct stat st;
    struct mtd_info_user info;

    CHECK(fd >= 0 && !fstat(fd, &st) && S_ISCHR(st.st_mode) && st.st_rdev == makedev(90, 6));
    TEXT("/sys/class/mtd/mtd3/name", "misc");
    TEXT("/sys/class/mtd/mtd3/offset", "7340032"); /* 0x700000 */
    CHECK(!ioctl(fd, MEMGETINFO, &info));
    CHECK(info.type == MTD_NANDFLASH && (info.flags & MTD_WRITEABLE) &&
          info.size == MISC && info.writesize == PAGE && info.erasesize == BLOCK);
    for (int i = 0; i < COPIES; i++) {
        int64_t pos = i * BLOCK;

        CHECK(!ioctl(fd, MEMGETBADBLOCK, &pos));
    }
    check_ecc(fd);
    return fd;
}

static void commit(int fd, const unsigned char *misc)
{
    static const unsigned char erased[PAGE] = { [0 ... PAGE - 1] = 0xff };
    unsigned char head[16];

    check_ecc(fd);
    check_window();
    /* Leave this interlock in place on any failure, including sudden exit. */
    int marker = open(FAILED, O_WRONLY | O_CREAT | O_EXCL, 0600);
    CHECK(marker >= 0 && !close(marker));
    for (int i = COPIES - 1; i >= 0; i--) {
        struct erase_info_user erase = { .start = i * BLOCK, .length = BLOCK };

        CHECK(!ioctl(fd, MEMERASE, &erase));
        for (int pos = i * BLOCK; pos < (i + 1) * BLOCK; pos += PAGE) {
            if (memcmp(misc + pos, erased, PAGE))
                CHECK(pwrite(fd, misc + pos, PAGE, pos) == PAGE);
        }
    }
    /* mtdchar has no fsync callback. Releasing the writable fd calls mtd_sync. */
    CHECK(!close(fd));
    sync();
    fd = open_misc(O_RDONLY);
    for (int i = 0; i < COPIES; i++) {
        int pos = i * BLOCK + HEADER;

        CHECK(pread(fd, head, sizeof(head), pos) == sizeof(head));
        CHECK(!memcmp(head, magic, 8) && !memcmp(head + 8, confirmed, 8));
    }
    check_ecc(fd);
    CHECK(!close(fd));
    CHECK(!unlink(FAILED));
}

int main(int argc, char **argv)
{
    static unsigned char misc[MISC];
    unsigned char expected[8];
    struct stat st;
    int lock, fd;

    CHECK(argc == 4 && strlen(argv[3]) == 16 && strspn(argv[3], HEX) == 16);
    for (int i = 0; i < 8; i++)
        CHECK(sscanf(argv[3] + 2 * i, "%2hhx", &expected[i]) == 1);
    CHECK(signal(SIGHUP, SIG_IGN) != SIG_ERR);
    lock = open(LOCK, O_RDWR | O_NOFOLLOW);
    CHECK(lock >= 0 && !fstat(lock, &st) && S_ISREG(st.st_mode) && !st.st_uid && st.st_nlink == 1);
    CHECK(!flock(lock, LOCK_EX));
    check_window();
    check_boot(argv[1], argv[2]);
    fd = open_misc(O_RDWR);
    for (int i = 0; i < COPIES; i++)
        CHECK(pread(fd, misc + i * BLOCK, BLOCK, i * BLOCK) == BLOCK);
    check_ecc(fd);
    CHECK(!prepare_confirmation(misc, sizeof(misc), expected));
    commit(fd, misc);
    CHECK(!close(lock));
    puts("RG-RESIDENT confirmed");
    return 0;
}
#endif
