// SPDX-License-Identifier: GPL-2.0-only
/* One transition on the accepted first resident boot. The host independently
 * checks the signed preinit digest, legacy evidence and saved configuration.
 * No reboot, repair, slot argument or caller-supplied control data. */
#define _GNU_SOURCE
#include <string.h>

enum { PAGE = 4096, BLOCK = 262144, COPIES = 4, HEADER = 2048 };
typedef unsigned char image_t[COPIES][BLOCK];

static int eligible(const image_t image)
{
    static const unsigned char before[] = {
        0, 'A', 'B', '0', 255, 255, 255, 255, 15, 1, 1, 0, 14, 0, 1, 0
    };

    for (int i = 0; i < COPIES; i++)
        if (memcmp(image[i] + HEADER, before, sizeof(before)))
            return 0;
    return 1;
}

static void exchange_priority(unsigned char block[BLOCK])
{
    unsigned char *slot = block + HEADER + 8;
    unsigned char a = slot[0];

    slot[0] = slot[4];
    slot[4] = a;
}

#ifndef RETURNB_POLICY_ONLY
#include <errno.h>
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
#include <sys/statvfs.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <time.h>
#include <unistd.h>

#define INITIAL_KEY "914c73058fea44a6a4999706471fb8f03374978680194813e1b4bfbe1a4ddf04"
#define SLOT_LOCK "/tmp/rg500l-slot.lock"
#define STARTED "/tmp/rg500l-returnb-started"
#define PREINIT "/rom/lib/preinit/01_rg500l_trial"
#define DT "/proc/device-tree/"
#define ATTR "/sys/class/mtd/mtd3/"
#define SAFE (O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)
#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "RG-RETURNB stopped at line %d; do not retry\n", __LINE__); \
    exit(1); \
} } while (0)

static void absent(const char *path)
{
    struct stat st;

    CHECK(lstat(path, &st) < 0 && errno == ENOENT);
}

static void expect(const char *path, const char *value, size_t length)
{
    char data[128];
    int fd = open(path, O_RDONLY | SAFE);

    CHECK(fd >= 0 && length < sizeof(data));
    CHECK(read(fd, data, sizeof(data)) == (ssize_t)length && !memcmp(data, value, length));
    CHECK(!close(fd));
}

#define TEXT(path, literal) expect(path, literal "\n", sizeof(literal))

static void check_mounts(void)
{
    int fd = open("/proc/self/mounts", O_RDONLY | SAFE);
    int root = 0, upper = 0, rom = 0, bound = 0;
    struct mntent *m;
    struct stat st;
    struct statvfs fs;
    char state[2];

    CHECK(fd >= 0);
    FILE *file = fdopen(fd, "r");
    CHECK(file);
    while ((m = getmntent(file))) {
        if (!strcmp(m->mnt_dir, "/")) {
            CHECK(!strcmp(m->mnt_type, "overlay") && hasmntopt(m, "rw") &&
                  (!strcmp(m->mnt_fsname, "overlayfs:/overlay") || !strcmp(m->mnt_fsname, "overlay")) &&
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
        } else if (!strcmp(m->mnt_dir, PREINIT)) {
            CHECK(hasmntopt(m, "ro"));
            bound++;
        }
    }
    CHECK(feof(file) && !ferror(file) && !fclose(file));
    CHECK(root == 1 && upper == 1 && rom == 1 && bound == 1);
    fd = open(PREINIT, O_RDONLY | SAFE);
    CHECK(fd >= 0 && !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_size == 2155);
    CHECK(!fstatvfs(fd, &fs) && (fs.f_flag & ST_RDONLY) && !close(fd));
    CHECK(readlink("/overlay/.fs_state", state, sizeof(state)) == 1 && state[0] == '2');
    TEXT("/sys/class/ubi/ubi0/mtd_num", "29");
    TEXT("/sys/class/ubi/ubi0/ro_mode", "0");
    TEXT("/sys/class/ubi/ubi0_0/name", "rootfs");
    TEXT("/sys/class/ubi/ubi0_1/name", "rootfs_data");
    TEXT("/sys/class/ubi/ubi0_1/reserved_ebs", "916");
}

static void check_boot(const char *boot_id)
{
    char id[38], cmd[4096];
    struct timespec now;
    int slots = 0;

    CHECK(strlen(boot_id) == 36);
    for (int i = 0; i < 36; i++) {
        if (i == 8 || i == 13 || i == 18 || i == 23)
            CHECK(boot_id[i] == '-');
        else
            CHECK(strchr("0123456789abcdef", boot_id[i]));
    }
    snprintf(id, sizeof(id), "%s\n", boot_id);
    expect("/proc/sys/kernel/random/boot_id", id, 37);
    TEXT("/tmp/sysinfo/board_name", "cyber,rg500l-eu-aa");
    expect(DT "model", "MediaTek evb6890v1_64_cpe", sizeof("MediaTek evb6890v1_64_cpe"));
    expect(DT "chosen/rg500l,action", "resident", sizeof("resident"));
    expect(DT "chosen/rg500l,kernel-sha256", INITIAL_KEY, sizeof(INITIAL_KEY));
    CHECK(!clock_gettime(CLOCK_BOOTTIME, &now) && now.tv_sec > 300);
    /* The pinned first preinit rejects count 01. Never manufacture a marker. */
    absent("/tmp/rg500l-resident-state");
    int fd = open("/proc/cmdline", O_RDONLY | SAFE);
    CHECK(fd >= 0);
    ssize_t n = read(fd, cmd, sizeof(cmd));
    CHECK(n > 0 && n < (ssize_t)sizeof(cmd) && cmd[n - 1] == '\n' && !close(fd));
    cmd[n - 1] = 0;
    for (char *p = strtok(cmd, " \t"); p; p = strtok(NULL, " \t")) {
        CHECK(strncmp(p, "rgtest=", 7) && strncmp(p, "rdinit=", 7) &&
              strncmp(p, "init=", 5) && strncmp(p, "ubi.", 4) && strncmp(p, "mtdparts=", 9));
        if (!strncmp(p, "bootslot=", 9)) {
            CHECK(!strcmp(p, "bootslot=a"));
            slots++;
        }
    }
    CHECK(slots == 1);
    check_mounts();
    TEXT(ATTR "name", "misc");
}

static int lock_slot(void)
{
    struct stat st;
    int fd = open(SLOT_LOCK, O_RDONLY | SAFE);

    CHECK(fd >= 0 && !fstat(fd, &st) && S_ISREG(st.st_mode) && !st.st_uid && st.st_nlink == 1);
    CHECK(!flock(fd, LOCK_EX | LOCK_NB));
    absent("/tmp/rg500l-confirm-failed");
    absent(STARTED);
    return fd;
}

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
    exchange_priority(image[i]);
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

static void maintain(int swap)
{
    static image_t image;
    int fd = open_misc(O_RDONLY);

    for (int i = 0; i < COPIES; i++)
        CHECK(pread(fd, image[i], BLOCK, i * BLOCK) == BLOCK);
    check_ecc(fd);
    CHECK(!close(fd) && eligible(image));
    if (!swap)
        return;

    /* Never remove this interlock, including on success. The host also
     * needs a durable one-shot record because /tmp disappears at reboot. */
    int mark = open(STARTED, O_WRONLY | O_CREAT | O_EXCL | SAFE, 0600);
    CHECK(mark >= 0 && !close(mark));
    for (int i = COPIES - 1; i >= 0; i--)
        commit_block(i, image);
}

int main(int argc, char **argv)
{
    CHECK(argc == 3 && geteuid() == 0);
    int swap = !strcmp(argv[2], "--swap-priorities");
    CHECK(swap || !strcmp(argv[2], "--check"));
    CHECK(signal(SIGHUP, SIG_IGN) != SIG_ERR);
    int lock = lock_slot();
    check_boot(argv[1]);
    maintain(swap);
    CHECK(!close(lock));
    puts(swap ? "RG-RETURNB swapped" : "RG-RETURNB checked");
    return 0;
}
#endif
