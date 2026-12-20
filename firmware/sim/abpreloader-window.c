// SPDX-License-Identifier: GPL-2.0-only
/* Built only inside the disposable QEMU fixture. No device, offset, length
 * or bad-block substitute can be supplied by an OTA or on the command line. */
#include <fcntl.h>
#include <mtd/mtd-user.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

enum { PAGE = 4096, BLOCK = 262144 };
static unsigned char block[BLOCK], expected[BLOCK];
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "Preloader window rejected at %d\n", __LINE__); exit(1); } } while (0)

static void expect_file(const char *path, const char *text, size_t size)
{
    char data[80];
    int fd = open(path, O_RDONLY | O_NOFOLLOW);
    CHECK(size < sizeof(data) && fd >= 0 && read(fd, data, sizeof(data)) == (ssize_t)size);
    CHECK(!memcmp(data, text, size) && !close(fd));
}

static int nand(unsigned number, int mode)
{
    char path[64], value[48];
    struct stat st;
    struct mtd_info_user info;
    struct mtd_ecc_stats ecc;
    const unsigned capacity[] = {16 * BLOCK, 8 * BLOCK, 0, 4 * BLOCK};
    CHECK(number < 4 && capacity[number] && (mode == O_RDONLY || (number < 2 && mode == O_RDWR)));
    snprintf(path, sizeof(path), "/sys/class/mtd/mtd%u/name", number);
    int len = snprintf(value, sizeof(value), "NAND simulator partition %u\n", number);
    expect_file(path, value, len);
    snprintf(path, sizeof(path), "/dev/mtd%u%s", number, mode == O_RDONLY ? "ro" : "");
    int fd = open(path, mode | O_NOFOLLOW);
    CHECK(fd >= 0 && !fstat(fd, &st) && S_ISCHR(st.st_mode));
    CHECK(st.st_rdev == makedev(90, 2 * number + (mode == O_RDONLY)));
    CHECK(!ioctl(fd, MEMGETINFO, &info) && info.type == MTD_NANDFLASH &&
          info.size == capacity[number] && info.writesize == PAGE && info.erasesize == BLOCK);
    CHECK(!ioctl(fd, ECCGETSTATS, &ecc) && !ecc.failed && !ecc.corrected && !ecc.badblocks);
    return fd;
}

static void check_control(int backup)
{
    int fd = nand(3, O_RDONLY);
    unsigned char first[32], record[32];
    for (unsigned i = 0; i < 4; i++) {
        CHECK(pread(fd, record, sizeof(record), i * BLOCK + 2048) == sizeof(record));
        if (!i)
            memcpy(first, record, sizeof(first));
        else
            CHECK(!memcmp(record, first, sizeof(first)));
    }
    CHECK(!close(fd) && !memcmp(first, "\0AB0\xff\xff\xff\xff", 8));
    for (unsigned i = 16; i < sizeof(first); i++)
        CHECK(first[i] == 0xff);
    const unsigned char *a = first + 8, *b = first + 12;
    const unsigned char *active = a[0] == 15 ? a : b, *peer = active == a ? b : a;
    CHECK(active[0] == 15 && peer[0] == 14);
    if (backup)
        CHECK(!active[1] && !active[2] && active[3] == 1 && peer[2] == 1 && peer[3] == 1);
    else
        CHECK(active[2] == 1 && active[3] == 4 && !peer[2]);
}

int main(int argc, char **argv)
{
    CHECK(argc == 2 && (!strcmp(argv[1], "upgrade") || !strcmp(argv[1], "s99")));
    expect_file("/proc/device-tree/model", "linux,dummy-virt", sizeof("linux,dummy-virt"));
    int backup = !strcmp(argv[1], "s99");
    check_control(backup);
    struct stat st;
    unsigned length = backup ? BLOCK : PROGRAM_BYTES;
    CHECK(!fstat(STDIN_FILENO, &st) && S_ISREG(st.st_mode) && st.st_size == length);
    memset(block, 0xff, sizeof(block));
    CHECK(pread(STDIN_FILENO, block, length, 0) == length);
    int ref = open("/data/window", O_RDONLY | O_NOFOLLOW);
    CHECK(ref >= 0 && !fstat(ref, &st) && S_ISREG(st.st_mode) && st.st_size == BLOCK);
    CHECK(read(ref, expected, BLOCK) == BLOCK && !close(ref) && !memcmp(block, expected, BLOCK));
    if (backup) {
        int primary = nand(0, O_RDONLY);
        CHECK(pread(primary, expected, BLOCK, BLOCK) == BLOCK && !close(primary));
        CHECK(!memcmp(block, expected, BLOCK));
    }

    int fd = nand(backup, O_RDWR);
    for (int64_t off = 0; off <= BLOCK; off += BLOCK)
        CHECK(!ioctl(fd, MEMGETBADBLOCK, &off));
    struct erase_info_user extent = {.start = BLOCK, .length = BLOCK};
    if (ioctl(fd, MEMERASE, &extent)) {
        perror("fixed Preloader erase");
        return 1;
    }
    for (unsigned off = 0; off < length; off += PAGE)
        CHECK(pwrite(fd, block + off, PAGE, BLOCK + off) == PAGE);
    CHECK(!close(fd));
    fd = nand(backup, O_RDONLY);
    CHECK(pread(fd, expected, BLOCK, BLOCK) == BLOCK && !memcmp(block, expected, BLOCK));
    CHECK(!close(fd));
    return 0;
}
