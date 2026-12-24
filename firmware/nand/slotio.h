// SPDX-License-Identifier: GPL-2.0-only
/* Four AB256 misc blocks, written last copy first under AB_LOCK. */
#pragma once
#include <errno.h>
#include <fcntl.h>
#include <mtd/mtd-user.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#define ATTR "/sys/class/mtd/mtd3/"
#define SAFE (O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)
#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, SLOT_TAG " stopped at line %d; do not retry\n", __LINE__); \
    exit(1); \
} } while (0)

static void expect(const char *path, const char *value, size_t length)
{
    char data[128];
    int fd = open(path, O_RDONLY | SAFE);

    CHECK(fd >= 0 && length < sizeof(data));
    CHECK(read(fd, data, sizeof(data)) == (ssize_t)length && !memcmp(data, value, length));
    CHECK(!close(fd));
}

#define TEXT(path, literal) expect(path, literal "\n", sizeof(literal))

static void check_ecc(int fd)
{
    struct mtd_ecc_stats stats;

    CHECK(!ioctl(fd, ECCGETSTATS, &stats));
    CHECK(!stats.failed && !stats.corrected && !stats.badblocks);
}

static int open_misc(int mode)
{
    struct mtd_info_user info;
    struct stat st;
    int fd = open("/dev/mtd3", mode | SAFE);

    CHECK(fd >= 0 && !fstat(fd, &st) && S_ISCHR(st.st_mode) && st.st_rdev == makedev(90, 6));
    TEXT(ATTR "dev", "90:6");
    TEXT(ATTR "offset", "7340032");
    CHECK(!ioctl(fd, MEMGETINFO, &info));
    CHECK(info.type == MTD_NANDFLASH && (info.flags & MTD_WRITEABLE) &&
          info.size == sizeof(image_t) && info.writesize == PAGE && info.erasesize == BLOCK);
    for (int i = 0; i < COPIES; i++) {
        int64_t pos = i * BLOCK;
        CHECK(!ioctl(fd, MEMGETBADBLOCK, &pos));
    }
    check_ecc(fd);
    return fd;
}

static void compare_block(int fd, int i, const unsigned char *expected)
{
    static unsigned char actual[BLOCK];

    CHECK(pread(fd, actual, BLOCK, i * BLOCK) == BLOCK && !memcmp(actual, expected, BLOCK));
    check_ecc(fd);
}

static void commit_block(int i, image_t image)
{
    static const unsigned char blank[PAGE] = { [0 ... PAGE - 1] = 0xff };
    struct erase_info_user erase = { .start = i * BLOCK, .length = BLOCK };
    int fd = open_misc(O_RDWR);

    compare_block(fd, i, image[i]);
    MUTATE_SLOT(image[i]);
    CHECK(!ioctl(fd, MEMERASE, &erase));
    for (int j = 0; j < BLOCK; j += PAGE) {
        if (memcmp(image[i] + j, blank, PAGE))
            CHECK(pwrite(fd, image[i] + j, PAGE, i * BLOCK + j) == PAGE);
    }
    check_ecc(fd);
    /* mtdchar has no fsync. Last writable close calls void mtd_sync().
     * Check observable syscall errors and all bytes before touching another
     * block. Neither sync nor readback can guarantee power-loss durability. */
    CHECK(!close(fd));
    CHECK(syscall(SYS_sync) == 0);
    fd = open_misc(O_RDONLY);
    for (int j = 0; j < COPIES; j++)
        compare_block(fd, j, image[j]);
    CHECK(!close(fd));
}

