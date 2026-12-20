// SPDX-License-Identifier: GPL-2.0-only
/* Fixed misc control updater for the one-time serial-15 B -> stock A trial.
 *
 * The only device it knows is /dev/mtd3, the four control copies live at
 * fixed block offsets, the old record must be the confirmed B control and the
 * new record is the fixed valid A trial.  No partition, address, size or
 * control value is accepted from the caller.  The caller must already hold
 * the inherited slot lock on fd 9; this helper reuses that lock instead of
 * opening a second one.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <mbedtls/sha256.h>
#include <mtd/mtd-user.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#define PAGE 4096
#define BLOCK 262144
#define COPIES 4
#define HEADER 2048
#define MISC "/dev/mtd3"
#define LOCK_FD 9
#define MISC_DEV makedev(90, 6)

static const unsigned char magic[8] = {0, 'A', 'B', '0', 255, 255, 255, 255};
static const unsigned char fallback[8] = {14, 6, 0, 0, 15, 0, 1, 0};
static const unsigned char try_a[8] = {15, 5, 0, 0, 14, 0, 1, 0};
typedef unsigned char block_t[BLOCK];
static block_t image[COPIES];
static block_t current[COPIES];
static block_t after[COPIES];

#define CHECK(expr) do { if (!(expr)) { \
    dprintf(2, "RG-STOCKINSTALL stopped at line %d; do not retry\n", __LINE__); \
    _exit(1); \
} } while (0)
#define SAFE (O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)

static void check_ecc(int fd)
{
    struct mtd_ecc_stats stats;

    CHECK(!ioctl(fd, ECCGETSTATS, &stats));
    CHECK(!stats.failed && !stats.corrected && !stats.badblocks);
}

static int open_misc(int flags)
{
    struct mtd_info_user info;
    struct stat st;
    int fd = open(MISC, flags | SAFE);

    CHECK(fd >= 0 && !fstat(fd, &st) && S_ISCHR(st.st_mode) &&
          st.st_rdev == MISC_DEV);
    CHECK(!ioctl(fd, MEMGETINFO, &info));
    CHECK(info.type == MTD_NANDFLASH && (info.flags & MTD_WRITEABLE) &&
          info.size == (unsigned)COPIES * BLOCK && info.writesize == PAGE &&
          info.erasesize == BLOCK);
    for (int i = 0; i < COPIES; i++) {
        int64_t pos = (int64_t)i * BLOCK;
        CHECK(!ioctl(fd, MEMGETBADBLOCK, &pos));
    }
    check_ecc(fd);
    return fd;
}

static void read_misc(block_t out[COPIES])
{
    int fd = open_misc(O_RDONLY);

    for (int i = 0; i < COPIES; i++)
        CHECK(pread(fd, out[i], BLOCK, (off_t)i * BLOCK) == BLOCK);
    check_ecc(fd);
    CHECK(!close(fd));
}

static void check_control(const block_t copy[COPIES],
                          const unsigned char expected[8])
{
    for (int i = 0; i < COPIES; i++) {
        CHECK(!memcmp(copy[i] + HEADER, magic, 8));
        CHECK(!memcmp(copy[i] + HEADER, copy[0] + HEADER, 32));
        CHECK(!memcmp(copy[i] + HEADER + 8, expected, 8));
    }
}

static void check_b_control(const block_t copy[COPIES])
{
    const unsigned char *value = copy[0] + HEADER + 8;

    CHECK(value[0] == 14 && value[1] == 0 && value[2] == 1 && value[3] == 0 &&
          value[4] == 15 && value[5] <= 6 && value[6] == 1 && value[7] == 0);
    check_control(copy, value);
}

static void check_fallback_control(const block_t copy[COPIES])
{
    const unsigned char *value = copy[0] + HEADER + 8;

    /* The protected B service does not clear its retry counter on reboot. */
    CHECK(value[0] == 14 && value[1] == 6 && value[2] == 0 && value[3] == 0 &&
          value[4] == 15 && value[5] <= 5 && value[6] == 1 && value[7] == 0);
    check_control(copy, value);
}

static void write_misc(const unsigned char target[8], int source)
{
    static const unsigned char blank[PAGE] = {[0 ... PAGE - 1] = 255};

    if (source == 0)
        check_b_control(image);
    else if (source == 1)
        check_control(image, fallback);
    else
        check_fallback_control(image);
    for (int i = COPIES - 1; i >= 0; i--) {
        int fd = open_misc(O_RDWR);

        CHECK(pread(fd, current[i], BLOCK, (off_t)i * BLOCK) == BLOCK);
        CHECK(!memcmp(current[i], image[i], BLOCK));
        memcpy(image[i] + HEADER + 8, target, 8);
        struct erase_info_user erase = {.start = (unsigned)i * BLOCK,
                                        .length = BLOCK};
        CHECK(!ioctl(fd, MEMERASE, &erase));
        for (int j = 0; j < BLOCK; j += PAGE)
            if (memcmp(image[i] + j, blank, PAGE))
                CHECK(pwrite(fd, image[i] + j, PAGE,
                             (off_t)i * BLOCK + j) == PAGE);
        check_ecc(fd);
        CHECK(!close(fd));
        CHECK(syscall(SYS_sync) == 0);
    }
    read_misc(after);
    CHECK(!memcmp(image, after, sizeof(image)));
    check_control(after, target);
}

static size_t read_text(const char *path, char *data, size_t capacity)
{
    char extra;
    size_t length = 0;
    int fd = open(path, O_RDONLY | SAFE);

    CHECK(fd >= 0);
    while (length < capacity) {
        ssize_t got = read(fd, data + length, capacity - length);
        CHECK(got >= 0);
        if (!got)
            break;
        length += (size_t)got;
    }
    CHECK(length && read(fd, &extra, 1) == 0 && !close(fd));
    return length;
}

static void check_boot_id(const char *expected)
{
    char data[40];

    CHECK(strlen(expected) == 36);
    CHECK(read_text("/proc/sys/kernel/random/boot_id", data, 37) == 37);
    CHECK(data[36] == '\n' && !memcmp(data, expected, 36));
}

static void check_release(void)
{
    char data[64];
    size_t length = 0;
    int fd = open("/rom/etc/rg500l/release", O_RDONLY | SAFE);
    char extra;

    CHECK(fd >= 0);
    while (length < sizeof(data)) {
        ssize_t got = read(fd, data + length, sizeof(data) - length);
        CHECK(got >= 0);
        if (!got)
            break;
        length += (size_t)got;
    }
    CHECK(read(fd, &extra, 1) == 0 && !close(fd));
    CHECK(length == 38 && data[0] == '1' && data[1] == '5' && data[2] == '\n' &&
          data[35] == '\n' && data[36] == 'b' && data[37] == '\n');
    for (int i = 3; i < 35; i++)
        CHECK((data[i] >= '0' && data[i] <= '9') ||
              (data[i] >= 'a' && data[i] <= 'f'));
}

static void check_cmdline(void)
{
    char data[4096];
    int slots = 0, attachments = 0;

    size_t length = read_text("/proc/cmdline", data, sizeof(data) - 1);
    CHECK(!memchr(data, 0, length));
    data[length] = 0;
    char *save = NULL;
    for (char *token = strtok_r(data, " \t\n", &save); token;
         token = strtok_r(NULL, " \t\n", &save)) {
        if (!strncmp(token, "bootslot=", 9)) {
            CHECK(!strcmp(token, "bootslot=b"));
            slots++;
        }
        if (!strncmp(token, "ubi.mtd=", 8)) {
            CHECK(!strcmp(token, "ubi.mtd=42"));
            attachments++;
        }
    }
    /* The resident initramfs may attach B without a kernel ubi.mtd option.
     * check_ubi() independently requires the actual mtd42 attachment. */
    CHECK(slots == 1 && attachments <= 1);
}

static void check_name(const char *path, const char *value)
{
    char data[128];

    CHECK(read_text(path, data, strlen(value) + 1) == strlen(value) + 1);
    CHECK(data[strlen(value)] == '\n' && !memcmp(data, value, strlen(value)));
}

static void check_ubi(void)
{
    struct stat st;
    char pattern[] = "/sys/class/ubi/ubi*/mtd_num";
    glob_t found;

    check_name("/sys/class/ubi/ubi0/mtd_num", "42");
    check_name("/sys/class/ubi/ubi0/ro_mode", "0");
    check_name("/sys/class/ubi/ubi0_0/name", "rootfs");
    check_name("/sys/class/ubi/ubi0_1/name", "rootfs_data");
    CHECK(lstat("/sys/class/ubi/ubi1", &st) < 0 && errno == ENOENT);
    CHECK(!glob(pattern, 0, NULL, &found));
    CHECK(found.gl_pathc == 1);
    globfree(&found);
}

static void check_lock(void)
{
    char target[128];
    ssize_t length;

    CHECK(fcntl(LOCK_FD, F_GETFD) >= 0);
    length = readlink("/proc/self/fd/9", target, sizeof(target) - 1);
    CHECK(length > 0 && (size_t)length < sizeof(target));
    target[length] = 0;
    CHECK(!strcmp(target, "/tmp/rg500l-slot.lock"));
    CHECK(!flock(LOCK_FD, LOCK_EX | LOCK_NB));
}

struct source {
    const char *name;
    int fd;
    unsigned length;
    unsigned capacity;
};

static void check_sha_arg(const char *value)
{
    CHECK(strlen(value) == 64);
    for (int i = 0; i < 64; i++)
        CHECK((value[i] >= '0' && value[i] <= '9') ||
              (value[i] >= 'a' && value[i] <= 'f'));
}

static void sha_fd(int fd, unsigned length, const char *expected)
{
    mbedtls_sha256_context ctx;
    unsigned char buffer[PAGE], digest[32];
    char hex[65];

    mbedtls_sha256_init(&ctx);
    CHECK(!mbedtls_sha256_starts(&ctx, 0));
    for (unsigned off = 0; off < length; off += PAGE) {
        unsigned n = length - off > PAGE ? PAGE : length - off;
        CHECK(pread(fd, buffer, n, (off_t)off) == (ssize_t)n);
        CHECK(!mbedtls_sha256_update(&ctx, buffer, n));
    }
    CHECK(!mbedtls_sha256_finish(&ctx, digest));
    mbedtls_sha256_free(&ctx);
    for (int i = 0; i < 32; i++)
        snprintf(hex + i * 2, 3, "%02x", digest[i]);
    CHECK(!strcmp(hex, expected));
}

static struct source open_source(const char *name, unsigned capacity, unsigned fixed,
                                 const char *expected)
{
    struct stat st, tmp;
    struct source src = {.name = name, .capacity = capacity};

    src.fd = open(name, O_RDONLY | SAFE);
    CHECK(src.fd >= 0 && !fstat(src.fd, &st) && S_ISREG(st.st_mode) &&
          !st.st_uid && st.st_nlink == 1 && (st.st_mode & 0777) == 0600 &&
          st.st_size > 0 && st.st_size <= (off_t)capacity &&
          (!fixed || st.st_size == (off_t)fixed) &&
          !stat("/tmp", &tmp) && st.st_dev == tmp.st_dev &&
          !fcntl(src.fd, F_SETLEASE, F_RDLCK));
    src.length = (unsigned)st.st_size;
    sha_fd(src.fd, src.length, expected);
    return src;
}

struct target {
    int number;
    unsigned offset;
    unsigned size;
    const char *name;
    unsigned capacity;
};

static const struct target targets[3] = {
    {29, 0x13600000, 256u << 20, "rootfs_a", 256u << 20},
    {28, 0x13500000, 1u << 20, "rootfs_sig_a", 1u << 20},
    {27, 0x11500000, 32u << 20, "boot_a", 32u << 20},
};

static void check_target(const struct target *target)
{
    struct mtd_info_user info;
    struct mtd_ecc_stats stats;
    struct stat st;
    char path[128], data[64];

    snprintf(path, sizeof(path), "/dev/mtd%d", target->number);
    int fd = open(path, O_RDWR | SAFE);
    CHECK(fd >= 0 && !fstat(fd, &st) && S_ISCHR(st.st_mode) &&
          st.st_rdev == makedev(90, 2 * target->number));
    CHECK(!ioctl(fd, MEMGETINFO, &info));
    CHECK(info.type == MTD_NANDFLASH && (info.flags & MTD_WRITEABLE) &&
          info.size == target->size && info.writesize == PAGE &&
          info.erasesize == BLOCK);
    for (unsigned off = 0; off < target->size; off += BLOCK) {
        int64_t pos = off;
        CHECK(!ioctl(fd, MEMGETBADBLOCK, &pos));
    }
    CHECK(!ioctl(fd, ECCGETSTATS, &stats) && !stats.failed &&
          !stats.corrected && !stats.badblocks);
    snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/name", target->number);
    CHECK((ssize_t)read_text(path, data, strlen(target->name) + 1) ==
          (ssize_t)(strlen(target->name) + 1) &&
          !memcmp(data, target->name, strlen(target->name)));
    snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/offset", target->number);
    CHECK(read_text(path, data, sizeof(data)) > 1);
    CHECK(strtoul(data, NULL, 10) == target->offset);
    snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/size", target->number);
    CHECK(read_text(path, data, sizeof(data)) > 1);
    CHECK(strtoul(data, NULL, 10) == target->size);
    snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/bad_blocks", target->number);
    CHECK(read_text(path, data, sizeof(data)) == 2 && data[0] == '0');
    snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/ecc_failures", target->number);
    CHECK(read_text(path, data, sizeof(data)) == 2 && data[0] == '0');
    snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/corrected_bits", target->number);
    CHECK(read_text(path, data, sizeof(data)) == 2 && data[0] == '0');
    CHECK(!close(fd));
}

static void check_a_absent(void)
{
    struct stat st;
    char pattern[] = "/sys/class/ubi/ubi*/mtd_num";
    glob_t found;

    CHECK(!glob(pattern, 0, NULL, &found));
    for (size_t i = 0; i < found.gl_pathc; i++) {
        char data[32];
        CHECK(read_text(found.gl_pathv[i], data, sizeof(data)) > 1);
        unsigned value = (unsigned)strtoul(data, NULL, 10);
        CHECK(value != 27 && value != 28 && value != 29);
    }
    globfree(&found);
    char mounts[4096];
    CHECK(read_text("/proc/self/mounts", mounts, sizeof(mounts) - 1) > 0);
    mounts[sizeof(mounts) - 1] = 0;
    CHECK(!strstr(mounts, "/dev/mtd27") && !strstr(mounts, "/dev/mtd28") &&
          !strstr(mounts, "/dev/mtd29") && !strstr(mounts, "boot_a") &&
          !strstr(mounts, "rootfs_sig_a") && !strstr(mounts, "rootfs_a"));
    CHECK(lstat("/sys/class/mtd/mtd50", &st) < 0 && errno == ENOENT);
}

static void write_target(const struct target *target, const struct source *src, int announce)
{
    static unsigned char buffer[PAGE], blank[PAGE] = {[0 ... PAGE - 1] = 255};
    char path[128];

    snprintf(path, sizeof(path), "/dev/mtd%d", target->number);
    int fd = open(path, O_RDWR | SAFE);
    CHECK(fd >= 0);
    for (unsigned off = 0; off < target->size; off += BLOCK) {
        struct erase_info_user erase = {.start = off, .length = BLOCK};
        if (ioctl(fd, MEMERASE, &erase)) {
            int error = errno;
            dprintf(2, "RG-STOCKINSTALL stopped: erase mtd%d offset=0x%x errno=%d; do not retry\n",
                    target->number, off, error);
            _exit(1);
        }
        for (unsigned page = 0; page < BLOCK; page += PAGE) {
            unsigned at = off + page, n = 0;
            memset(buffer, 255, PAGE);
            if (at < src->length) {
                n = src->length - at > PAGE ? PAGE : src->length - at;
                CHECK(pread(src->fd, buffer, n, (off_t)at) == (ssize_t)n);
            }
            if (memcmp(buffer, blank, PAGE)) {
                ssize_t written = pwrite(fd, buffer, PAGE, (off_t)at);
                if (written != PAGE) {
                    int error = written < 0 ? errno : EIO;
                    dprintf(2, "RG-STOCKINSTALL stopped: write mtd%d offset=0x%x errno=%d; do not retry\n",
                            target->number, at, error);
                    _exit(1);
                }
            }
        }
        struct mtd_ecc_stats stats;
        CHECK(!ioctl(fd, ECCGETSTATS, &stats) && !stats.failed &&
              !stats.corrected && !stats.badblocks);
    }
    CHECK(!close(fd));
    CHECK(syscall(SYS_sync) == 0);
    if (announce)
        printf("WROTE-%d\n", target->number);
}

static void write_a(const char *boot_id, const char *sha29, const char *sha28,
                    const char *sha27)
{
    char cwd[64];

    CHECK(getcwd(cwd, sizeof(cwd)) && !strncmp(cwd, "/tmp/rg-stockinstall.",
                                               sizeof("/tmp/rg-stockinstall.") - 1) &&
          strlen(cwd) == sizeof("/tmp/rg-stockinstall.") - 1 + 6 &&
          strspn(cwd + sizeof("/tmp/rg-stockinstall.") - 1,
                 "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") == 6);
    check_boot_id(boot_id);
    check_release();
    check_cmdline();
    check_ubi();
    read_misc(image);
    check_control(image, fallback);
    check_lock();
    check_a_absent();
    for (int i = 0; i < 3; i++)
        check_target(&targets[i]);
    check_sha_arg(sha29);
    check_sha_arg(sha28);
    check_sha_arg(sha27);
    struct source sources[3] = {
        open_source("root.ubi", 256u << 20, 0, sha29),
        open_source("root_ro.sig", 1u << 20, 3680, sha28),
        open_source("boot.img", 32u << 20, 0, sha27),
    };
    for (int i = 0; i < 3; i++)
        write_target(&targets[i], &sources[i], 1);
    for (int i = 0; i < 3; i++)
        CHECK(!close(sources[i].fd));
}


static void replace_boot(const char *boot_id, const char *sha27)
{
    char cwd[64];

    CHECK(getcwd(cwd, sizeof(cwd)) && !strncmp(cwd, "/tmp/rg-stockinstall.",
                                               sizeof("/tmp/rg-stockinstall.") - 1) &&
          strlen(cwd) == sizeof("/tmp/rg-stockinstall.") - 1 + 6 &&
          strspn(cwd + sizeof("/tmp/rg-stockinstall.") - 1,
                 "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789") == 6);
    check_boot_id(boot_id);
    check_release();
    check_cmdline();
    check_ubi();
    read_misc(image);
    check_fallback_control(image);
    check_lock();
    check_a_absent();
    check_target(&targets[2]);
    check_sha_arg(sha27);
    struct source boot = open_source("boot.img", 32u << 20, 0, sha27);
    write_target(&targets[2], &boot, 0);
    CHECK(!close(boot.fd));
    puts("BOOT-WROTE-27");
}


int main(int argc, char **argv)
{
    int check, prepare, select, rearm;

    if (argc == 6 && !strcmp(argv[1], "--write-a")) {
        CHECK(geteuid() == 0 && getpid() != 1);
        umask(077);
        write_a(argv[2], argv[3], argv[4], argv[5]);
        return 0;
    }
    if (argc == 4 && !strcmp(argv[1], "--replace-boot")) {
        CHECK(geteuid() == 0 && getpid() != 1);
        umask(077);
        replace_boot(argv[2], argv[3]);
        return 0;
    }

    CHECK(argc == 3 && geteuid() == 0 && getpid() != 1);
    check = !strcmp(argv[1], "check");
    prepare = !strcmp(argv[1], "--prepare-target");
    select = !strcmp(argv[1], "--select-a");
    rearm = !strcmp(argv[1], "--rearm-a");
    CHECK(check || prepare || select || rearm);
    CHECK(strlen(argv[2]) == 36);
    umask(077);
    check_boot_id(argv[2]);
    check_release();
    check_cmdline();
    check_ubi();
    read_misc(image);
    check_lock();
    if (prepare)
        write_misc(fallback, 0);
    else if (select)
        write_misc(try_a, 1);
    else if (rearm)
        write_misc(try_a, 2);
    else
        check_b_control(image);
    printf("RG-STOCKINSTALL %s %s\n", prepare ? "PREPARED" :
           select ? "SELECTED" : rearm ? "REARMED" : "check", argv[2]);
    return 0;
}
