// SPDX-License-Identifier: GPL-2.0-only
/* A-trial fallback and A confirmation for the stock 500L 6.18.55 root.
 *
 * This helper runs from START=00 after mount_root and validates the fixed
 * AB256 layout and same-slot UBI root/overlay.  /rom may be recorded as
 * /dev/root by init/do_mounts.c; its st_dev must still match ubiblockN_0.
 * The trial timer creates its one-shot marker, releases the slot lock for the
 * wait, then rechecks and writes the four misc copies to B-preferred /
 * A-unconfirmed even if .fs_state is still PENDING=1.  A late
 * "--confirm BOOT_ID" takes the same lock/checks and writes confirmed A before
 * 240 s only after READY=2 and this boot's late marker.  A normal confirmed-A
 * boot with A retry 1..5 waits up to 300 s for that READY@2 marker and clears
 * only that retry byte; retry 0/6 do not write or wait.  It never writes a
 * firmware partition and never depends on WAN or LuCI.  Kernel or init
 * failures before START=00 are not covered; the Preloader retry path is
 * separate.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/magic.h>
#include <mntent.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/sysmacros.h>
#include <time.h>
#include <unistd.h>

#ifndef ROOT
#define ROOT ""
#endif
#ifndef TEST_MISC
#define TEST_MISC "./media"
#endif
#ifndef STOCK_TRIAL_SECONDS
#define STOCK_TRIAL_SECONDS 300
#endif
#define STOCK_READY_SECONDS 300

#define P(path) (ROOT path)
#define SLOT_TAG "RG-STOCKTRIAL"
#define STOCK_LOCK P("/tmp/rg500l-slot.lock")
#define STOCK_STARTED P("/tmp/rg500l-stock-trial-started")

enum { PAGE = 4096, BLOCK = 262144, COPIES = 4, HEADER = 2048 };
typedef unsigned char image_t[COPIES][BLOCK];

static const unsigned char stock_magic[8] = { 0, 'A', 'B', '0', 255, 255, 255, 255 };
static const unsigned char stock_trial[8] = { 15, 5, 0, 0, 14, 0, 1, 0 };
static const unsigned char stock_retry6[8] = { 15, 6, 0, 0, 14, 0, 1, 0 };
static const unsigned char stock_fallback[8] = { 14, 6, 0, 0, 15, 0, 1, 0 };
static const unsigned char stock_confirmed[8] = { 15, 0, 1, 0, 14, 0, 1, 0 };
static const unsigned char *stock_mutation = stock_fallback;

static void stock_copy_target(unsigned char block[BLOCK])
{
    memcpy(block + HEADER + 8, stock_mutation, 8);
}

#ifdef TRIAL_TEST
#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, SLOT_TAG " stopped at line %d; do not retry\n", __LINE__); \
    exit(1); \
} } while (0)
#define SAFE (O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)
static void stock_test_commit(int index, image_t image);
#define commit_block stock_test_commit
static void stock_test_read(image_t image);
#define stock_read_misc stock_test_read
#else
#define INITIAL_KEY "0000000000000000000000000000000000000000000000000000000000000000"
#define PREINIT "/rom/lib/preinit/80_mount_root"
#define PREINIT_SIZE 1
#define STARTED STOCK_STARTED
#define BOOT_STATE() ((void)0)
#define MUTATE_SLOT stock_copy_target
#include "../nand/slotio.h"

static void stock_read_misc(image_t image)
{
    int fd = open_misc(O_RDONLY);

    for (int i = 0; i < COPIES; i++)
        CHECK(pread(fd, image[i], BLOCK, (off_t)i * BLOCK) == BLOCK);
    check_ecc(fd);
    CHECK(!close(fd));
}
#endif

static void stock_read(const char *path, char *data, size_t length)
{
    char extra;
    int fd = open(path, O_RDONLY | SAFE);

    CHECK(fd >= 0);
    CHECK(read(fd, data, length) == (ssize_t)length && !read(fd, &extra, 1));
    CHECK(!close(fd));
}

static void stock_expect(const char *path, const char *value, size_t length)
{
    char data[4096];

    CHECK(length < sizeof(data));
    stock_read(path, data, length);
    CHECK(!memcmp(data, value, length));
}

#define STEXT(path, literal) stock_expect(path, literal "\n", sizeof(literal))

static void stock_name(const char *path, const char *value)
{
    char data[128];
    int fd = open(path, O_RDONLY | SAFE);

    CHECK(fd >= 0);
    ssize_t n = read(fd, data, sizeof(data));
    CHECK(n > 1 && data[n - 1] == '\n' && (size_t)(n - 1) == strlen(value) &&
          !memcmp(data, value, n - 1));
    CHECK(!close(fd));
}

static unsigned long long stock_number(const char *path)
{
    char data[64], *end;
    int fd = open(path, O_RDONLY | SAFE);

    CHECK(fd >= 0);
    ssize_t n = read(fd, data, sizeof(data));
    CHECK(n > 1 && data[n - 1] == '\n');
    data[n - 1] = 0;
    errno = 0;
    unsigned long long value = strtoull(data, &end, 10);
    CHECK(!errno && end && !*end);
    CHECK(!close(fd));
    return value;
}

static void stock_dev(const char *path, unsigned *major, unsigned *minor)
{
    char data[64], *end;
    int fd = open(path, O_RDONLY | SAFE);

    CHECK(fd >= 0);
    ssize_t n = read(fd, data, sizeof(data));
    CHECK(n > 2 && data[n - 1] == '\n');
    data[n - 1] = 0;
    errno = 0;
    unsigned long ma = strtoul(data, &end, 10);
    CHECK(!errno && end && end > data && *end == ':');
    errno = 0;
    unsigned long mi = strtoul(end + 1, &end, 10);
    CHECK(!errno && end && !*end && ma <= UINT_MAX && mi <= UINT_MAX);
    CHECK(!close(fd));
    *major = (unsigned)ma;
    *minor = (unsigned)mi;
}

static void stock_marker(const char *path)
{
    char data[3];
    int fd = open(path, O_RDONLY | SAFE);
    struct stat st;

    CHECK(fd >= 0 && !fstat(fd, &st) && S_ISREG(st.st_mode) &&
          st.st_size > 0 && st.st_size <= 2);
    ssize_t n = read(fd, data, sizeof(data));
    CHECK(n == st.st_size && data[0] == 'a' &&
          (n == 1 || (n == 2 && data[1] == '\n')));
    CHECK(!close(fd));
}

static void stock_cmdline(void)
{
    char data[4096];
    int fd = open(P("/proc/cmdline"), O_RDONLY | SAFE);
    int slots = 0;

    CHECK(fd >= 0);
    ssize_t n = read(fd, data, sizeof(data));
    CHECK(n > 0 && n < (ssize_t)sizeof(data) && data[n - 1] == '\n' && !close(fd));
    data[n - 1] = 0;
    for (char *p = strtok(data, " \t"); p; p = strtok(NULL, " \t")) {
        if (!strncmp(p, "bootslot=", 9)) {
            CHECK(!strcmp(p, "bootslot=a"));
            slots++;
        }
    }
    CHECK(slots == 1);
}

struct stock_part {
    const char *name;
    unsigned long long offset;
    unsigned long long size;
};

/* Fixed 50-entry AB256 layout.  It is deliberately a compile-time table:
 * the running system cannot supply partition destinations to this writer. */
static const struct stock_part stock_parts[50] = {
    {"preloader", 0, 4194304},
    {"preloader_backup", 4194304, 2097152},
    {"proinfo", 6291456, 1048576},
    {"misc", 7340032, 1048576},
    {"para", 8388608, 1048576},
    {"expdb", 9437184, 20971520},
    {"nvcfg", 30408704, 33554432},
    {"nvdata", 63963136, 33554432},
    {"protect1", 97517568, 8388608},
    {"protect2", 105906176, 8388608},
    {"mcf1_a", 114294784, 8388608},
    {"mcf2_a", 122683392, 8388608},
    {"mcf1_b", 131072000, 8388608},
    {"mcf2_b", 139460608, 8388608},
    {"seccfg", 147849216, 1048576},
    {"boot_para", 148897792, 2097152},
    {"nvram", 150994944, 33554432},
    {"md1img_a", 184549376, 83886080},
    {"md1dsp_a", 268435456, 10485760},
    {"spmfw_a", 278921216, 1048576},
    {"pi_img_a", 279969792, 1048576},
    {"dpm_a", 281018368, 1048576},
    {"medmcu_a", 282066944, 1048576},
    {"sspm_a", 283115520, 2097152},
    {"mcupm_a", 285212672, 2097152},
    {"lk_a", 287309824, 2097152},
    {"tee_a", 289406976, 1048576},
    {"boot_a", 290455552, 33554432},
    {"rootfs_sig_a", 324009984, 1048576},
    {"rootfs_a", 325058560, 268435456},
    {"md1img_b", 593494016, 83886080},
    {"md1dsp_b", 677380096, 10485760},
    {"spmfw_b", 687865856, 1048576},
    {"pi_img_b", 688914432, 1048576},
    {"dpm_b", 689963008, 1048576},
    {"medmcu_b", 691011584, 1048576},
    {"sspm_b", 692060160, 2097152},
    {"mcupm_b", 694157312, 2097152},
    {"lk_b", 696254464, 2097152},
    {"tee_b", 698351616, 1048576},
    {"boot_b", 699400192, 33554432},
    {"rootfs_sig_b", 732954624, 1048576},
    {"rootfs_b", 734003200, 268435456},
    {"loader_ext_a", 1002438656, 1048576},
    {"loader_ext_b", 1003487232, 1048576},
    {"raw1", 1004535808, 2097152},
    {"raw2", 1006632960, 2097152},
    {"qraw", 1008730112, 3145728},
    {"user_data", 1011875840, 60293120},
    {"pmt", 1072168960, 524288},
};

static void stock_geometry(void)
{
    char path[160];
    struct stat st;

    for (unsigned i = 0; i < 50; i++) {
        CHECK(snprintf(path, sizeof(path), P("/sys/class/mtd/mtd%u/name"), i)
              < (int)sizeof(path));
        stock_name(path, stock_parts[i].name);
        CHECK(snprintf(path, sizeof(path), P("/sys/class/mtd/mtd%u/offset"), i)
              < (int)sizeof(path));
        CHECK(stock_number(path) == stock_parts[i].offset);
        CHECK(snprintf(path, sizeof(path), P("/sys/class/mtd/mtd%u/size"), i)
              < (int)sizeof(path));
        CHECK(stock_number(path) == stock_parts[i].size);
    }
    CHECK(lstat(P("/sys/class/mtd/mtd50"), &st) < 0 && errno == ENOENT);
}

static char stock_ubi_name[16];
static char stock_fs_state;

static int stock_ubi_entry(const char *name)
{
    if (strncmp(name, "ubi", 3) || !name[3])
        return 0;
    for (const char *p = name + 3; *p; p++)
        if (*p < '0' || *p > '9')
            return 0;
    return 1;
}

static void stock_ubi(unsigned root_lebs, unsigned data_lebs)
{
    DIR *dir = opendir(P("/sys/class/ubi"));
    struct dirent *entry;
    int found = 0;

    CHECK(dir);
    while ((entry = readdir(dir))) {
        char path[160];
        if (!stock_ubi_entry(entry->d_name))
            continue;
        CHECK(snprintf(path, sizeof(path), P("/sys/class/ubi/%s/mtd_num"),
                       entry->d_name) < (int)sizeof(path));
        if (access(path, F_OK))
            continue;
        if (stock_number(path) == 29) {
            CHECK(!found);
            CHECK(snprintf(stock_ubi_name, sizeof(stock_ubi_name), "%s",
                           entry->d_name) < (int)sizeof(stock_ubi_name));
            found++;
        }
    }
    CHECK(!closedir(dir) && found == 1);

    char path[160];
    CHECK(snprintf(path, sizeof(path), P("/sys/class/ubi/%s/ro_mode"),
                   stock_ubi_name) < (int)sizeof(path));
    STEXT(path, "0");
    CHECK(snprintf(path, sizeof(path), P("/sys/class/ubi/%s_0/name"),
                   stock_ubi_name) < (int)sizeof(path));
    STEXT(path, "rootfs");
    CHECK(snprintf(path, sizeof(path), P("/sys/class/ubi/%s_1/name"),
                   stock_ubi_name) < (int)sizeof(path));
    STEXT(path, "rootfs_data");
    CHECK(snprintf(path, sizeof(path), P("/sys/class/ubi/%s_0/reserved_ebs"),
                   stock_ubi_name) < (int)sizeof(path));
    CHECK(stock_number(path) == root_lebs);
    CHECK(snprintf(path, sizeof(path), P("/sys/class/ubi/%s_1/reserved_ebs"),
                   stock_ubi_name) < (int)sizeof(path));
    CHECK(stock_number(path) == data_lebs);
    CHECK(snprintf(path, sizeof(path), P("/sys/class/ubi/%s_0/corrupted"),
                   stock_ubi_name) < (int)sizeof(path));
    STEXT(path, "0");
    CHECK(snprintf(path, sizeof(path), P("/sys/class/ubi/%s_1/corrupted"),
                   stock_ubi_name) < (int)sizeof(path));
    STEXT(path, "0");
}

static void stock_kernel(void)
{
    struct stat st;

    STEXT(P("/proc/sys/kernel/osrelease"), "6.18.55");
    CHECK(!lstat(P("/rom/lib/modules/6.18.55"), &st) && S_ISDIR(st.st_mode));
}

static void stock_root(void)
{
    stock_marker(P("/rom/etc/rg500l-stock/slot"));
    stock_marker(P("/etc/rg500l-stock/slot"));
}

static void stock_mounts(void)
{
    FILE *file = setmntent(P("/proc/self/mounts"), "r");
    struct mntent *m;
    int root = 0, upper = 0, rom = 0;
    char state[2], overlay_dev[32], overlay_name[32], rom_dev[32];
    char block_dev[160];
    struct stat rom_stat;
    unsigned rom_major, rom_minor;

    CHECK(file);
    CHECK(stock_ubi_name[0]);
    CHECK(snprintf(overlay_dev, sizeof(overlay_dev), "/dev/%s_1", stock_ubi_name)
          < (int)sizeof(overlay_dev));
    CHECK(snprintf(overlay_name, sizeof(overlay_name), "%s:rootfs_data", stock_ubi_name)
          < (int)sizeof(overlay_name));
    CHECK(snprintf(rom_dev, sizeof(rom_dev), "/dev/ubiblock%s_0", stock_ubi_name + 3)
          < (int)sizeof(rom_dev));
    CHECK(snprintf(block_dev, sizeof(block_dev),
                   "%s/sys/class/block/ubiblock%s_0/dev", ROOT,
                   stock_ubi_name + 3) < (int)sizeof(block_dev));
    while ((m = getmntent(file))) {
        if (!strcmp(m->mnt_dir, "/")) {
            CHECK(!strcmp(m->mnt_type, "overlay") && hasmntopt(m, "rw") &&
                  (!strcmp(m->mnt_fsname, "overlayfs:/overlay") ||
                   !strcmp(m->mnt_fsname, "overlay")) &&
                  (hasmntopt(m, "lowerdir=/") || hasmntopt(m, "lowerdir=/rom")) &&
                  hasmntopt(m, "upperdir=/overlay/upper") &&
                  hasmntopt(m, "workdir=/overlay/work"));
            root++;
        } else if (!strcmp(m->mnt_dir, "/overlay")) {
            CHECK(!strcmp(m->mnt_type, "ubifs") && hasmntopt(m, "rw") &&
                  (!strcmp(m->mnt_fsname, overlay_dev) ||
                   !strcmp(m->mnt_fsname, overlay_name)));
            upper++;
        } else if (!strcmp(m->mnt_dir, "/rom")) {
            CHECK(!strcmp(m->mnt_type, "squashfs") && hasmntopt(m, "ro") &&
                  (!strcmp(m->mnt_fsname, rom_dev) ||
                   !strcmp(m->mnt_fsname, "/dev/root")));
            rom++;
        }
    }
    CHECK(!ferror(file) && endmntent(file));
    CHECK(root == 1 && upper == 1 && rom == 1);
    CHECK(!stat(P("/rom"), &rom_stat) && S_ISDIR(rom_stat.st_mode));
    stock_dev(block_dev, &rom_major, &rom_minor);
    CHECK(major(rom_stat.st_dev) == rom_major &&
          minor(rom_stat.st_dev) == rom_minor);
    CHECK(readlink(P("/overlay/.fs_state"), state, sizeof(state)) == 1 &&
          (state[0] == '1' || state[0] == '2'));
    stock_fs_state = state[0];
}

static int stock_boot_valid(const char *id)
{
    if (strlen(id) != 36)
        return 0;
    for (int i = 0; i < 36; i++) {
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (id[i] != '-')
                return 0;
        } else if (!strchr("0123456789abcdef", id[i])) {
            return 0;
        }
    }
    return 1;
}

static void stock_boot_id(char id[37])
{
    char data[40];

    stock_read(P("/proc/sys/kernel/random/boot_id"), data, 37);
    data[36] = 0;
    CHECK(stock_boot_valid(data));
    memcpy(id, data, 37);
}

static unsigned stock_be32(const char *path)
{
    unsigned char data[4];

    stock_read(path, (char *)data, sizeof(data));
    return (unsigned)data[0] << 24 | (unsigned)data[1] << 16 |
           (unsigned)data[2] << 8 | data[3];
}

static void stock_volume_geometry(unsigned *root_lebs, unsigned *data_lebs)
{
    *root_lebs = stock_be32(P("/proc/device-tree/chosen/rg500l,stock-root-lebs"));
    *data_lebs = stock_be32(P("/proc/device-tree/chosen/rg500l,stock-data-lebs"));
    CHECK(*root_lebs > 0 && *data_lebs >= 128 &&
          *root_lebs + *data_lebs <= 940);
}

static void stock_control(const image_t image, const unsigned char expected[8])
{
    for (int i = 1; i < COPIES; i++)
        CHECK(!memcmp(image[i] + HEADER, image[0] + HEADER, 32));
    CHECK(!memcmp(image[0] + HEADER, stock_magic, 8));
    CHECK(!memcmp(image[0] + HEADER + 8, expected, 8));
}

static int stock_trial_control_ok(const image_t image)
{
    for (int i = 1; i < COPIES; i++)
        if (memcmp(image[i] + HEADER, image[0] + HEADER, 32))
            return 0;
    if (memcmp(image[0] + HEADER, stock_magic, 8))
        return 0;
    return !memcmp(image[0] + HEADER + 8, stock_trial, 8) ||
           !memcmp(image[0] + HEADER + 8, stock_retry6, 8);
}

static void stock_trial_control(const image_t image)
{
    CHECK(stock_trial_control_ok(image));
}

static int stock_confirmed_control_ok(const image_t image)
{
    const unsigned char *h = image[0] + HEADER;

    for (int i = 1; i < COPIES; i++)
        if (memcmp(image[i] + HEADER, h, 32))
            return 0;
    return !memcmp(h, stock_magic, 8) && h[8] == 15 && h[9] <= 6 &&
           h[10] == 1 && h[11] == 0 && h[12] == 14 && h[13] <= 6 &&
           h[14] == 1 && h[15] == 0;
}

static int stock_lock(unsigned wait_seconds)
{
    struct stat st;

    CHECK(!lstat(P("/tmp"), &st) && S_ISDIR(st.st_mode));
#ifndef TRIAL_TEST
    struct statfs fs;
    CHECK(!statfs(P("/tmp"), &fs) && fs.f_type == TMPFS_MAGIC);
#endif
    int fd = open(STOCK_LOCK, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
    CHECK(fd >= 0 && !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_nlink == 1 &&
          (st.st_mode & 0777) == 0600);
#ifndef TRIAL_TEST
    CHECK(st.st_uid == 0);
#endif
    unsigned tries = wait_seconds * 20;
    for (;;) {
        if (!flock(fd, LOCK_EX | LOCK_NB))
            return fd;
        CHECK(errno == EWOULDBLOCK || errno == EINTR);
        if (!tries) {
            CHECK(!close(fd));
            return -1;
        }
        struct timespec delay = { 0, 50000000 };
        nanosleep(&delay, NULL);
        tries--;
    }
}

#ifdef TRIAL_TEST
static void stock_wait(unsigned seconds)
{
    struct timespec delay = { .tv_sec = seconds };
    int error;

    while ((error = nanosleep(&delay, &delay)) && errno == EINTR)
        ;
    CHECK(!error);
}
#else
static void stock_wait(unsigned seconds)
{
    struct timespec now, deadline;

    CHECK(!clock_gettime(CLOCK_BOOTTIME, &now));
    if (now.tv_sec >= (time_t)seconds)
        return;
    deadline = now;
    deadline.tv_sec += (time_t)seconds - now.tv_sec;
    int error;
    while ((error = clock_nanosleep(CLOCK_BOOTTIME, TIMER_ABSTIME, &deadline, NULL)) == EINTR)
        ;
    CHECK(!error);
}
#endif

#ifdef TRIAL_TEST
static time_t stock_uptime(void)
{
    const char *value = getenv("TRIAL_UPTIME");
    char *end;
    unsigned long seconds;

    CHECK(value);
    errno = 0;
    seconds = strtoul(value, &end, 10);
    CHECK(!errno && end && !*end && seconds <= 86400);
    return (time_t)seconds;
}
#else
static time_t stock_uptime(void)
{
    struct timespec now;

    CHECK(!clock_gettime(CLOCK_BOOTTIME, &now));
    return now.tv_sec;
}
#endif

static void stock_bindings(unsigned *root_lebs, unsigned *data_lebs, char boot[37])
{
    stock_cmdline();
    stock_expect(P("/proc/device-tree/chosen/rg500l,stock-slot"), "a\0", 2);
    stock_volume_geometry(root_lebs, data_lebs);
    stock_kernel();
    stock_geometry();
    stock_ubi(*root_lebs, *data_lebs);
    stock_root();
    stock_mounts();
    stock_boot_id(boot);
}

static int stock_boot_complete(const char id[37])
{
    char data[40];
    struct stat st;
    int fd = open(P("/tmp/rg500l-stock-boot-complete"), O_RDONLY | SAFE);

    if (fd < 0)
        return 0;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || (st.st_mode & 0777) != 0600 ||
        st.st_size != 37) {
        CHECK(!close(fd));
        return 0;
    }
#ifndef TRIAL_TEST
    if (st.st_uid != 0) {
        CHECK(!close(fd));
        return 0;
    }
#endif
    ssize_t n = read(fd, data, 37);
    CHECK(!close(fd));
    return n == 37 && !memcmp(data, id, 36) && data[36] == '\n';
}

static int stock_ready(const char id[37])
{
    char state[2];

    return readlink(P("/overlay/.fs_state"), state, sizeof(state)) == 1 &&
           state[0] == '2' && stock_boot_complete(id);
}

static int stock_wait_ready(unsigned seconds, const char id[37])
{
#ifdef TRIAL_TEST
    struct timespec start, now, delay = { 0, 50000000 };
    CHECK(!clock_gettime(CLOCK_MONOTONIC, &start));
#else
    struct timespec start, now, delay = { 1, 0 };
    CHECK(!clock_gettime(CLOCK_BOOTTIME, &start));
#endif

    for (;;) {
        if (stock_ready(id))
            return 1;
#ifdef TRIAL_TEST
        CHECK(!clock_gettime(CLOCK_MONOTONIC, &now));
#else
        CHECK(!clock_gettime(CLOCK_BOOTTIME, &now));
#endif
        time_t elapsed = now.tv_sec - start.tv_sec;
        if (elapsed > (time_t)seconds ||
            (elapsed == (time_t)seconds && now.tv_nsec >= start.tv_nsec))
            return 0;
        nanosleep(&delay, NULL);
    }
}

static unsigned stock_boot_seconds(void)
{
#ifdef TRIAL_TEST
    const char *value = getenv("TRIAL_BOOT_SECONDS");
    char *end;
    unsigned long seconds = 300;

    if (value) {
        errno = 0;
        seconds = strtoul(value, &end, 10);
        CHECK(!errno && end && !*end && seconds <= 300);
    }
    return (unsigned)seconds;
#else
    return STOCK_READY_SECONDS;
#endif
}

static void stock_write_control(image_t image, const unsigned char target[8],
                                const char *message)
{
    static image_t after;

    stock_mutation = target;
    for (int i = COPIES - 1; i >= 0; i--)
        commit_block(i, image);
    stock_read_misc(after);
    stock_control(after, target);
    CHECK(!memcmp(after, image, sizeof(after)));
    puts(message);
}

static void stock_timer(unsigned seconds)
{
    static image_t before, current;
    char boot[37], later[37];
    unsigned root_lebs, data_lebs, later_root, later_data;
    int lock, mark;

    CHECK(signal(SIGHUP, SIG_IGN) != SIG_ERR);
    umask(077);
    lock = stock_lock(5);
    CHECK(lock >= 0);
    stock_read_misc(before);
    if (!stock_trial_control_ok(before)) {
        if (stock_confirmed_control_ok(before)) {
            unsigned char normalized[8];

            if (before[0][HEADER + 9] >= 1 && before[0][HEADER + 9] <= 5) {
                stock_boot_id(boot);
                CHECK(!close(lock));
                if (!stock_wait_ready(stock_boot_seconds(), boot))
                    return;
                lock = stock_lock(5);
                CHECK(lock >= 0);
                stock_read_misc(current);
                if (!stock_confirmed_control_ok(current) ||
                    current[0][HEADER + 9] == 0 ||
                    current[0][HEADER + 9] > 5) {
                    CHECK(!close(lock));
                    return;
                }
                stock_bindings(&root_lebs, &data_lebs, later);
                if (stock_fs_state != '2' || !stock_boot_complete(boot) ||
                    memcmp(boot, later, 36)) {
                    CHECK(!close(lock));
                    return;
                }
                stock_read_misc(before);
                if (!stock_confirmed_control_ok(before) ||
                    before[0][HEADER + 9] == 0 ||
                    before[0][HEADER + 9] > 5) {
                    CHECK(!close(lock));
                    return;
                }
                memcpy(normalized, before[0] + HEADER + 8, 8);
                normalized[1] = 0;
                stock_write_control(before, normalized,
                                    "RG-STOCKTRIAL A retry normalized");
            }
            CHECK(!close(lock));
            return;
        }
        CHECK(0);
    }
    stock_bindings(&root_lebs, &data_lebs, boot);
    mark = open(STOCK_STARTED, O_WRONLY | O_CREAT | O_EXCL | SAFE, 0600);
    CHECK(mark >= 0 && !close(mark));
    CHECK(!close(lock));

    stock_wait(seconds);

    lock = stock_lock(5);
    CHECK(lock >= 0);
    stock_read_misc(current);
    if (!stock_trial_control_ok(current)) {
        if (stock_confirmed_control_ok(current)) {
            CHECK(!close(lock));
            return;
        }
        CHECK(0);
    }
    for (int i = 0; i < COPIES; i++)
        CHECK(!memcmp(before[i] + HEADER, current[i] + HEADER, 32));
    stock_bindings(&later_root, &later_data, later);
    CHECK(later_root == root_lebs && later_data == data_lebs &&
          !memcmp(boot, later, 36));

    stock_write_control(current, stock_fallback,
                        "RG-STOCKTRIAL A unconfirmed; B preferred");
    CHECK(!close(lock));
}

static void stock_confirm(const char *boot_arg)
{
    static image_t before, current;
    char boot[37], later[37];
    unsigned root_lebs, data_lebs, later_root, later_data;
    int lock;

    CHECK(stock_boot_valid(boot_arg));
    CHECK(signal(SIGHUP, SIG_IGN) != SIG_ERR);
    umask(077);
    lock = stock_lock(5);
    CHECK(lock >= 0);
    stock_read_misc(before);
    stock_trial_control(before);
    stock_bindings(&root_lebs, &data_lebs, boot);
    CHECK(stock_fs_state == '2' && stock_boot_complete(boot));
    CHECK(!memcmp(boot, boot_arg, 36));
    CHECK(stock_uptime() < 240);

    stock_read_misc(current);
    stock_trial_control(current);
    for (int i = 0; i < COPIES; i++)
        CHECK(!memcmp(before[i] + HEADER, current[i] + HEADER, 32));
    stock_bindings(&later_root, &later_data, later);
    CHECK(stock_fs_state == '2' && stock_boot_complete(later));
    CHECK(later_root == root_lebs && later_data == data_lebs &&
          !memcmp(boot, later, 36));
    CHECK(stock_uptime() < 240);

    stock_write_control(current, stock_confirmed,
                        "RG-STOCKTRIAL A confirmed");
    CHECK(!close(lock));
}

#ifdef TRIAL_TEST
static void stock_test_read(image_t image)
{
    struct stat st;
    int fd = open(TEST_MISC, O_RDONLY | SAFE);

    CHECK(fd >= 0 && !fstat(fd, &st) && S_ISREG(st.st_mode) &&
          st.st_size == (off_t)sizeof(image_t));
    for (int i = 0; i < COPIES; i++)
        CHECK(pread(fd, image[i], BLOCK, (off_t)i * BLOCK) == BLOCK);
    CHECK(!close(fd));
}

static void stock_test_commit(int index, image_t image)
{
    static const unsigned char blank[PAGE] = { [0 ... PAGE - 1] = 0xff };
    unsigned char block[BLOCK];
    int fd = open(TEST_MISC, O_RDWR | SAFE);

    CHECK(fd >= 0);
    CHECK(pread(fd, block, BLOCK, (off_t)index * BLOCK) == BLOCK);
    CHECK(!memcmp(block, image[index], BLOCK));
    stock_copy_target(image[index]);
    const char *write_fail = getenv("TRIAL_FAIL_WRITE");
    if (write_fail && atoi(write_fail) == index) {
        for (int j = 0; j < BLOCK; j += PAGE)
            CHECK(pwrite(fd, blank, PAGE, (off_t)index * BLOCK + j) == PAGE);
        CHECK(0);
    }
    for (int j = 0; j < BLOCK; j += PAGE)
        CHECK(pwrite(fd, blank, PAGE, (off_t)index * BLOCK + j) == PAGE);
    for (int j = 0; j < BLOCK; j += PAGE)
        if (memcmp(image[index] + j, blank, PAGE))
            CHECK(pwrite(fd, image[index] + j, PAGE,
                         (off_t)index * BLOCK + j) == PAGE);
    const char *sync_fail = getenv("TRIAL_FAIL_SYNC");
    if (sync_fail && atoi(sync_fail) == index)
        CHECK(0);
    CHECK(!fsync(fd));
    const char *corrupt = getenv("TRIAL_CORRUPT");
    if (corrupt && atoi(corrupt) == index) {
        unsigned char byte;
        CHECK(pread(fd, &byte, 1, (off_t)index * BLOCK + HEADER) == 1);
        byte ^= 1;
        CHECK(pwrite(fd, &byte, 1, (off_t)index * BLOCK + HEADER) == 1);
    }
    CHECK(!close(fd));
    fd = open(TEST_MISC, O_RDONLY | SAFE);
    CHECK(fd >= 0);
    for (int i = 0; i < COPIES; i++)
        CHECK(pread(fd, block, BLOCK, (off_t)i * BLOCK) == BLOCK &&
              !memcmp(block, image[i], BLOCK));
    CHECK(!close(fd));
}

int main(int argc, char **argv)
{
    char *end;

    if (argc == 3 && !strcmp(argv[1], "timer")) {
        unsigned long seconds = strtoul(argv[2], &end, 10);
        CHECK(end && !*end && seconds <= 10);
        stock_timer((unsigned)seconds);
        return 0;
    }
    if (argc == 3 && !strcmp(argv[1], "confirm")) {
        stock_confirm(argv[2]);
        return 0;
    }
    CHECK(0);
    return 0;
}
#else
int main(int argc, char **argv)
{
    CHECK(geteuid() == 0);
    /* Keep the proven slotio helpers available without executing their
     * legacy resident/returnb policies in this stock-root helper. */
    (void)check_boot;
    (void)check_mounts;
    (void)lock_slot;
    if (argc == 1) {
        stock_timer(STOCK_TRIAL_SECONDS);
    } else {
        CHECK(argc == 3 && !strcmp(argv[1], "--confirm"));
        stock_confirm(argv[2]);
    }
    return 0;
}
#endif
