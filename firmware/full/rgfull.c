// SPDX-License-Identifier: GPL-2.0-only
/* Admission for signed A-only upgrades and the separately built simulator. */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <linux/magic.h>
#include <mbedtls/sha256.h>
#include <mtd/mtd-user.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/sysmacros.h>
#include <unistd.h>
#include "rgfull.h"

#define DT "/proc/device-tree/"
#define CHOSEN DT "chosen/rg500l,"
static int bridge;
#if !RG_SIMULATED
static char kernel_hash[66], root_hash[66];
static int current_root, current_data;
#endif

#define COUNT(a) (sizeof(a) / sizeof((a)[0]))
#define MIB (1024ULL * 1024)
#define CHECK RG_CHECK
static unsigned char buffer[RG_PEB];

_Noreturn void rg_fail(const char *phase)
{
    fprintf(stderr, "RG-FULL STOP %s\n", phase);
    exit(1);
}

static void finish_hash(mbedtls_sha256_context *ctx, char digest[65])
{
    unsigned char bytes[32];
    CHECK(!mbedtls_sha256_finish(ctx, bytes), "hash");
    mbedtls_sha256_free(ctx);
    for (int i = 0; i < 32; i++)
        sprintf(digest + 2*i, "%02x", bytes[i]);
}

void rg_hash(int fd, off_t offset, size_t length, size_t ff_padding, char digest[65])
{
    mbedtls_sha256_context ctx;
    mbedtls_sha256_init(&ctx);
    CHECK(!mbedtls_sha256_starts(&ctx, 0), "hash");
    while (length) {
        size_t n = length > sizeof(buffer) ? sizeof(buffer) : length;
        CHECK(pread(fd, buffer, n, offset) == (ssize_t)n, "read");
        CHECK(!mbedtls_sha256_update(&ctx, buffer, n), "hash");
        offset += n;
        length -= n;
    }
    CHECK(ff_padding <= sizeof(buffer), "padding");
    memset(buffer, 0xff, ff_padding);
    CHECK(!mbedtls_sha256_update(&ctx, buffer, ff_padding), "hash");
    finish_hash(&ctx, digest);
}

static void line(const char *path, char *out, size_t len)
{
    int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    CHECK(fd >= 0, "open-state");
    ssize_t n = read(fd, out, len);
    CHECK(n > 0 && n < (ssize_t)len && !close(fd), "read-state");
    if (out[n-1] == '\n' || !out[n-1])
        n--;
    CHECK(!memchr(out, 0, n) && !memchr(out, '\n', n), "state");
    out[n] = 0;
}

static void expect(const char *path, const char *value)
{
    char data[512];
    line(path, data, sizeof(data));
    CHECK(!strcmp(data, value), "identity");
}

static const char *attribute(const char *node, const char *key)
{
    static char data[128];
    char path[192];
    snprintf(path, sizeof(path), "/sys/class/%s/%s", node, key);
    line(path, data, sizeof(data));
    return data;
}

static long number(const char *node, const char *key)
{
    const char *s = attribute(node, key);
    char *end;
    errno = 0;
    long value = strtol(s, &end, 0);
    CHECK(!errno && end != s && !*end && value >= 0 && value <= (1L << 30), "sysfs");
    return value;
}

static void device(const char *node)
{
    char path[64], dev[64];
    struct stat st;
    snprintf(path, sizeof(path), "/dev/%s", strchr(node, '/') + 1);
    CHECK(!lstat(path, &st) && S_ISCHR(st.st_mode), "device");
    snprintf(dev, sizeof(dev), "%u:%u", major(st.st_rdev), minor(st.st_rdev));
    CHECK(!strcmp(dev, attribute(node, "dev")), "dev-number");
}

void rg_device_fd(int fd, const char *path)
{
    struct stat st;
    char node[64], dev[64];
    CHECK(!fstat(fd, &st) && S_ISCHR(st.st_mode), "device");
    snprintf(node, sizeof(node), "%s/%s", !strncmp(path, "/dev/mtd", 8) ? "mtd" : "ubi", path + 5);
    snprintf(dev, sizeof(dev), "%u:%u", major(st.st_rdev), minor(st.st_rdev));
    CHECK(!strcmp(dev, attribute(node, "dev")), "dev-number");
}

static void absent(const char *path)
{
    struct stat st;
    CHECK(lstat(path, &st) < 0 && errno == ENOENT, "unexpected-file");
}

#if !RG_SIMULATED
static void dt_string(const char *path, char *value, size_t cap)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    CHECK(fd >= 0, "dt");
    ssize_t n = read(fd, value, cap);
    CHECK(n > 1 && (size_t)n < cap && !value[n-1] &&
          !memchr(value, 0, n-1) && !close(fd), "dt");
}

static int dt_count(const char *path)
{
    char s[6];
    dt_string(path, s, sizeof(s));
    CHECK(*s != '0' && strspn(s, "0123456789") == strlen(s), "dt-count");
    return atoi(s);
}

static void physical(void)
{
    char value[256], cmd[4096], *save;
    int slots = 0;
    int fd = open(DT "compatible", O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    CHECK(fd >= 0 && read(fd, value, sizeof(RG_BOARD)) == sizeof(RG_BOARD) &&
          !memcmp(value, RG_BOARD, sizeof(RG_BOARD)) && !close(fd) &&
          !strcmp(RG_BOARD, "cyber,rg500l-eu-aa") && !strcmp(RG_TARGET, "mediatek/mt6890"), "board");
    dt_string(DT "model", value, sizeof(value));
    CHECK(!strcmp(value, "MediaTek evb6890v1_64_cpe"), "board");
    line("/proc/cmdline", cmd, sizeof(cmd));
    for (char *p = strtok_r(cmd, " \t", &save); p; p = strtok_r(NULL, " \t", &save)) {
        if (!strncmp(p, "bootslot=", 9)) {
            CHECK(!strcmp(p, "bootslot=a"), "slot");
            slots++;
        }
        CHECK(strncmp(p, "ubi.", 4) && strncmp(p, "rgtest=", 7) &&
              strncmp(p, "init=", 5) && strncmp(p, "rdinit=", 7) &&
              strncmp(p, "mtdparts=", 9), "cmdline");
    }
    CHECK(slots == 1, "slot");
    fd = open(DT "nfi@11005000/nand@0/rg500l,aonly", O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    CHECK(fd >= 0 && !read(fd, value, 1) && !close(fd), "aonly");
    dt_string(CHOSEN "action", value, sizeof(value));
    bridge = !strcmp(value, "aonly-bridge");
    CHECK(bridge || !strcmp(value, "aonly"), "action");
#ifdef RG_MODEL_PROFILE
    CHECK(!bridge, "action");
#endif
    dt_string(CHOSEN "layout-sha256", value, sizeof(value));
    CHECK(!strcmp(value, RG_LAYOUT), "layout");
    dt_string(CHOSEN "kernel-sha256", kernel_hash, sizeof(kernel_hash));
    dt_string(CHOSEN "root-sha256", root_hash, sizeof(root_hash));
    CHECK(strspn(kernel_hash, "0123456789abcdef") == 64 &&
          strspn(root_hash, "0123456789abcdef") == 64, "dt-hash");
    current_root = dt_count(CHOSEN "root-lebs");
    current_data = dt_count(CHOSEN "data-lebs");
    CHECK(current_data >= RG_MIN_DATA, "dt-count");
}
#endif

static void board(void)
{
#if RG_SIMULATED
    char cmd[2048];
    expect("/proc/device-tree/model", "linux,dummy-virt");
    line("/proc/cmdline", cmd, sizeof(cmd));
    CHECK(strstr(cmd, " rgtest=full ") && strstr(cmd, " rdinit=/fullinit ") &&
          strstr(cmd, " nandsim.overridesize=12 ") &&
          strstr(cmd, " nandsim.parts=1024,4,128 "), "simulator");
#else
    physical();
#endif
}

static unsigned health(int index, int control)
{
    char path[48];
    snprintf(path, sizeof(path), "/dev/mtd%d", index);
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    struct mtd_info_user info;
    struct mtd_ecc_stats stats;
    CHECK(fd >= 0, "raw-open");
    rg_device_fd(fd, path);
    CHECK(!ioctl(fd, MEMGETINFO, &info) && info.size == rg_parts[index].size &&
          info.erasesize == RG_PEB && info.writesize == RG_PAGE &&
          info.type == MTD_NANDFLASH && !!(info.flags & MTD_WRITEABLE) == !control,
          "raw-geometry");
    unsigned char confirmed[32] = {
        0, 'A', 'B', '0', 255, 255, 255, 255, 15, 0, 1, 0, 14, 0, 1, 0
    };
    for (long long off = 0; off < info.size; off += RG_PEB) {
        CHECK(!ioctl(fd, MEMGETBADBLOCK, &off), "raw-bad-block");
        if (control) {
            unsigned char head[sizeof(confirmed)];
            CHECK(info.size == 4 * RG_PEB &&
                  pread(fd, head, sizeof(head), off + 2048) == sizeof(head), "control");
            /* Preserve the historical diagnostic range. Admission is stricter
             * because the preloader can choose a different slot above five. */
            if (!off) {
                CHECK(head[9] <= 6, "control");
                confirmed[9] = head[9];
                if (head[12] == 0) {
                    /* Cold reconstruction leaves the entire tail erased. */
                    confirmed[12] = 0;
                    memset(confirmed + 16, 0xff, sizeof(confirmed) - 16);
                } else {
                    /* Historical 15/14 tails are opaque but must agree. */
                    memcpy(confirmed + 16, head + 16, sizeof(confirmed) - 16);
                }
            }
            CHECK(!memcmp(head, confirmed, sizeof(head)), "control");
        }
    }
    CHECK(!ioctl(fd, ECCGETSTATS, &stats) && !stats.failed && !stats.corrected &&
          !stats.badblocks, "raw-ecc");
    CHECK(!close(fd), "raw-close");
    return confirmed[9];
}

static unsigned check_partitions(void)
{
#if !RG_SIMULATED
    CHECK(COUNT(rg_parts) == 50 && !strcmp(rg_parts[RG_BOOT].name, "boot_a") &&
          !strcmp(rg_parts[RG_SIG].name, "rootfs_sig_a") &&
          !strcmp(rg_parts[RG_UBI].name, "rootfs_a"), "roles");
    int misc = -1;
#endif
    FILE *table = fopen("/proc/mtd", "r");
    char row[192], node[48], want[192];
    CHECK(table && fgets(row, sizeof(row), table), "mtd-table");
    for (unsigned i = 0; i < COUNT(rg_parts); i++) {
        const struct rg_part *p = &rg_parts[i];
        snprintf(node, sizeof(node), "mtd/mtd%u", i);
        snprintf(want, sizeof(want), "mtd%u: %08llx %08x \"%s\"\n", i, p->size, RG_PEB, p->name);
        CHECK(fgets(row, sizeof(row), table) && !strcmp(row, want), "mtd-table");
        CHECK(!strcmp(attribute(node, "name"), p->name) &&
              !strcmp(attribute(node, "type"), "nand") &&
              number(node, "offset") == (long)p->start && number(node, "size") == (long)p->size &&
              !!(number(node, "flags") & MTD_WRITEABLE) == p->writable &&
              number(node, "erasesize") == RG_PEB && number(node, "writesize") == RG_PAGE,
              "mtd-geometry");
        device(node);
        int target = i == RG_BOOT || i == RG_SIG || i == RG_UBI;
#if !RG_SIMULATED
        CHECK(p->writable == target, "permissions");
        if (!strcmp(p->name, "misc"))
            misc = i;
#endif
        if (target || !strcmp(p->name, "misc"))
            CHECK(!number(node, "ecc_failures") && !number(node, "corrected_bits") &&
                  !number(node, "bad_blocks"), "ecc");
    }
    CHECK(!fgets(row, sizeof(row), table) && feof(table) && !fclose(table), "mtd-count");
#if !RG_SIMULATED
    CHECK(misc >= 0, "misc");
    return health(misc, 1);
#else
    return 0;
#endif
}

static void check_restart_budget(unsigned restarts)
{
    /* A WDT reboot can add one after slot selection. Never start a planned
     * reboot that can leave the next selection at the switch threshold. */
    CHECK(check_partitions() + restarts <= 5, "boot-count-limit");
}

void rg_media(int *old_root, int *old_data, int *available)
{
    check_restart_budget(1);
    char node[48];
    health(RG_UBI, 0);
    health(RG_SIG, 0);
    health(RG_BOOT, 0);
    const char *ubi = "ubi/ubi0";
    device(ubi);
    absent("/sys/class/ubi/ubi1");
    CHECK(number(ubi, "mtd_num") == RG_UBI && number(ubi, "eraseblock_size") == RG_LEB &&
          number(ubi, "min_io_size") == RG_PAGE && !number(ubi, "ro_mode") &&
          number(ubi, "volumes_count") == 2 && number(ubi, "reserved_for_bad") == RG_RESERVE &&
          !number(ubi, "bad_peb_count") &&
          number(ubi, "total_eraseblocks") == (long)rg_parts[RG_UBI].size / RG_PEB, "ubi");
    for (int i = 0; i < 2; i++) {
        snprintf(node, sizeof(node), "ubi/ubi0_%d", i);
        device(node);
        CHECK(!strcmp(attribute(node, "name"), i ? "rootfs_data" : "rootfs") &&
              !strcmp(attribute(node, "type"), "dynamic") && number(node, "alignment") == 1 &&
              number(node, "usable_eb_size") == RG_LEB && !number(node, "corrupted") &&
              !number(node, "upd_marker"), "volume");
        int blocks = number(node, "reserved_ebs");
        CHECK(blocks > 0 && blocks <= 4096 && number(node, "data_bytes") == blocks * RG_LEB,
              "volume-length");
        *(i ? old_data : old_root) = blocks;
    }
    *available = number(ubi, "avail_eraseblocks");
    CHECK(*old_root + *old_data + *available + RG_RESERVE + 4 == number(ubi, "total_eraseblocks"),
          "reserve");
}

/* kdevtmpfs owns a private mount namespace even after stage2 has stopped
 * user space. Allow only its single devtmpfs root, never a bind of the old
 * overlay (including a single file held by a jailed service). */
static void check_device_namespace(const char *pid)
{
    char path[320], row[4096], mountpoint[16];
    snprintf(path, sizeof(path), "/proc/%s/mountinfo", pid);
    FILE *f = fopen(path, "r");
    CHECK(f && fgets(row, sizeof(row), f) && strchr(row, '\n') &&
          sscanf(row, "%*s %*s %*s %*s %15s", mountpoint) == 1 &&
          !strcmp(mountpoint, "/") && strstr(row, " - devtmpfs ") &&
          fgetc(f) == EOF && feof(f) && !ferror(f) && !fclose(f), "namespace-busy");
}

static void mounts(int ram)
{
    FILE *f = fopen("/proc/mounts", "r");
    char row[4096];
    int rom = 0, overlay = 0, root = 0, tmp = 0;
    CHECK(f, "mounts");
    while (fgets(row, sizeof(row), f)) {
        CHECK(strchr(row, '\n'), "mount-line");
        if (ram)
            CHECK(!strstr(row, " ubifs ") && !strstr(row, " squashfs ") &&
                  !strstr(row, " overlay ") && !strstr(row, " /rom "), "busy");
        if (strstr(row, " /rom ")) {
            const char *prefix = bridge ? "/dev/loop0 /rom squashfs ro," :
                                          "/dev/ubiblock0_0 /rom squashfs ro,";
            CHECK(strstr(row, prefix) == row, "rom");
            rom++;
        }
        if (strstr(row, " /overlay ")) {
            CHECK(strstr(row, "/dev/ubi0_1 /overlay ubifs rw,") == row, "overlay");
            overlay++;
        }
        if (strstr(row, " / ")) {
            CHECK(ram ? strstr(row, " / tmpfs rw,") != NULL :
                  strstr(row, "overlayfs:/overlay / overlay rw,") == row, "root");
            root++;
        }
        if (strstr(row, " /tmp ")) {
            CHECK(strstr(row, " /tmp tmpfs rw,"), "tmp");
            tmp++;
        }
    }
    CHECK(feof(f) && !fclose(f) && tmp == 1 && root == 1 &&
          rom == !ram && overlay == !ram, "mounts");
    if (!ram) {
        char state[8];
        CHECK(readlink("/overlay/.fs_state", state, sizeof(state)) == 1 && state[0] == '2',
              "overlay-state");
#if RG_SIMULATED
        expect("/tmp/sysinfo/board_name", "linux,dummy-virt");
#ifndef RG_MODEL_PROFILE
        expect("/rom/etc/rg500l-test-version", "old");
#endif
#else
        expect("/tmp/sysinfo/board_name", RG_BOARD);
        struct stat block, romdev;
        CHECK(!lstat("/dev/ubiblock0_0", &block) && S_ISBLK(block.st_mode), "ubiblock");
        char dev[64];
        snprintf(dev, sizeof(dev), "%u:%u", major(block.st_rdev), minor(block.st_rdev));
        CHECK(!strcmp(dev, attribute("block/ubiblock0_0", "dev")), "ubiblock-device");
        if (bridge)
            CHECK(!lstat("/dev/loop0", &block) && S_ISBLK(block.st_mode) &&
                  major(block.st_rdev) == 7 && !minor(block.st_rdev) &&
                  number("block/loop0", "ro") == 1 &&
                  number("block/loop0/loop", "autoclear") == 1, "loop");
        CHECK(!stat("/rom", &romdev) && romdev.st_dev == block.st_rdev, "rom-device");
#endif
        return;
    }
    expect("/proc/1/comm", "upgraded");
    CHECK(getppid() == 1, "parent");
    struct stat own, other;
    DIR *proc = opendir("/proc");
    CHECK(proc && !stat("/proc/self/ns/mnt", &own), "namespace");
    struct dirent *entry;
    for (;;) {
        errno = 0;
        entry = readdir(proc);
        if (!entry) {
            CHECK(!errno, "namespace-list");
            break;
        }
        if (*entry->d_name < '0' || *entry->d_name > '9')
            continue;
        char path[320];
        snprintf(path, sizeof(path), "/proc/%s/ns/mnt", entry->d_name);
        if (stat(path, &other) < 0) {
            CHECK(errno == ENOENT, "namespace");
            continue;
        }
        if (own.st_ino != other.st_ino || own.st_dev != other.st_dev)
            check_device_namespace(entry->d_name);
    }
    CHECK(!closedir(proc), "namespace");
}

static void space(size_t size, int private, int ram)
{
    struct statfs fs;
    FILE *f = fopen("/proc/meminfo", "r");
    char row[256];
    unsigned long long kb = 0;
    CHECK(f && !statfs("/tmp", &fs) && fs.f_type == TMPFS_MAGIC, "tmpfs");
    while (fgets(row, sizeof(row), f))
        if (sscanf(row, "MemAvailable: %llu kB", &kb) == 1)
            break;
    unsigned long long need = 16 * MIB + (ram ? 0 : 24 * MIB) + (private ? 0 : size);
    CHECK(!fclose(f) && kb * 1024 >= need + size &&
          (unsigned long long)fs.f_bavail * fs.f_bsize >= need, "memory");
}

static int regular(const char *path, size_t max, struct stat *st, int private)
{
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    CHECK(fd >= 0 && !fstat(fd, st) && S_ISREG(st->st_mode) && st->st_nlink == 1 &&
          st->st_size > 0 && (size_t)st->st_size <= max, "input");
    if (private)
        CHECK(!st->st_uid && (st->st_mode & 0777) == 0600, "permissions");
    return fd;
}

static void stable(const char *path, int fd, const struct stat *st)
{
    struct stat now, name;
    CHECK(!fstat(fd, &now) && !lstat(path, &name) && name.st_dev == st->st_dev &&
          name.st_ino == st->st_ino && now.st_nlink == 1 && now.st_size == st->st_size &&
          now.st_ctim.tv_sec == st->st_ctim.tv_sec &&
          now.st_ctim.tv_nsec == st->st_ctim.tv_nsec, "changed");
}

static void copy_image(int src, size_t bytes)
{
    int out = open(RG_IMAGE, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC | O_NOFOLLOW, 0600);
    CHECK(out >= 0, "copy");
    while (bytes) {
        size_t n = bytes > sizeof(buffer) ? sizeof(buffer) : bytes;
        CHECK(read(src, buffer, n) == (ssize_t)n && write(out, buffer, n) == (ssize_t)n, "copy");
        bytes -= n;
    }
    CHECK(!fsync(out) && !close(out), "copy-sync");
}

static void identity(char digest[65])
{
#ifdef RG_MODEL_PROFILE
    static const char generic[] = RG_MODEL_PROFILE "\ngeneric\n" RG_STR(RG_MODEL_VERSION) "\n";
    static const char migrate[] = RG_MODEL_PROFILE "\nmigrate\n" RG_STR(RG_MODEL_VERSION) "\n";
    struct stat st;
    int fd = regular("/rom/etc/rg500l/model", sizeof(generic)-1, &st, 0);
    CHECK(st.st_size == sizeof(generic)-1 && read(fd, buffer, st.st_size) == st.st_size &&
          (!memcmp(buffer, generic, st.st_size) || !memcmp(buffer, migrate, st.st_size)),
          "model");
    rg_hash(fd, 0, st.st_size, 0, digest);
    CHECK(!close(fd), "model");
#else
    const char *paths[] = {"/rom/etc/rg500l/usb0", "/rom/etc/rg500l/host"};
    mbedtls_sha256_context ctx;
    mbedtls_sha256_init(&ctx);
    CHECK(!mbedtls_sha256_starts(&ctx, 0), "identity");
    for (unsigned i = 0; i < COUNT(paths); i++) {
        struct stat st;
        int fd = regular(paths[i], 18, &st, 0);
        CHECK(st.st_size == 18 && read(fd, buffer, 18) == 18 && !close(fd) &&
              !mbedtls_sha256_update(&ctx, buffer, 18), "identity");
    }
    finish_hash(&ctx, digest);
#endif
}

static void record(const char *path, const char *data)
{
    int fd = open(path, O_WRONLY | O_CLOEXEC | O_NOFOLLOW | O_CREAT | O_EXCL, 0600);
    CHECK(fd >= 0 && write(fd, data, strlen(data)) == (ssize_t)strlen(data) &&
          !fsync(fd) && !close(fd), "record");
}

static void lock_dir(void)
{
    struct stat st;
    CHECK(!lstat(RG_DIR, &st) && S_ISDIR(st.st_mode) && !st.st_uid &&
          (st.st_mode & 07777) == 0700, "lock");
}

#if RG_SIMULATED
/* Store the simulated NAND data pages only after all three writes closed.
 * The external trusted root follows this region and is never overwritten. */
static void snapshot(void)
{
    int disk = open("/dev/vda", O_WRONLY | O_CLOEXEC | O_NOFOLLOW);
    uint64_t size;
    CHECK(disk >= 0 && !ioctl(disk, BLKGETSIZE64, &size) &&
          size > rg_parts[3].start + RG_PEB && size <= rg_parts[3].start + RG_PEB +
          rg_parts[RG_UBI].size, "sim-disk");
    for (unsigned i = 0; i < COUNT(rg_parts); i++) {
        char path[48];
        snprintf(path, sizeof(path), "/dev/mtd%uro", i);
        int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
        CHECK(fd >= 0, "sim-export");
        size_t bytes = i == 3 ? RG_PEB : rg_parts[i].size;
        for (size_t pos = 0; pos < bytes; pos += RG_PEB)
            CHECK(pread(fd, buffer, RG_PEB, pos) == RG_PEB &&
                  pwrite(disk, buffer, RG_PEB, rg_parts[i].start + pos) == RG_PEB, "sim-export");
        CHECK(!close(fd), "sim-export");
    }
    CHECK(!fsync(disk) && !close(disk), "sim-sync");
}

#endif

int main(int argc, char **argv)
{
#if !RG_SIMULATED
    if (argc == 2 && !geteuid() && !strcmp(argv[1], "check-download")) {
        board();
        absent(RG_DIR);
        check_restart_budget(2);
        return 0;
    }
    if (argc == 2 && !geteuid() && !strcmp(argv[1], "boot-count")) {
        board();
        unsigned count = check_partitions();
        printf("slot=a confirmed=1 copies=4 count=%u\n", count);
        return 0;
    }
#endif
    if (argc != 3 || geteuid() || !*argv[2])
        return 1;
    int prepare = !strcmp(argv[1], "prepare"), ram = !strcmp(argv[1], "write");
    const char *path = argv[2];
    int private = !strcmp(path, RG_IMAGE);
    CHECK((prepare && !private) || (ram && private) || !strcmp(argv[1], "check"), "command");
    umask(077);
    board();
    mounts(ram);
    if (prepare || private)
        lock_dir();

    char unit[65], boot_id[64], digest[65], mode[4], backup_sha[65] = "-";
    line("/proc/sys/kernel/random/boot_id", boot_id, sizeof(boot_id));
    CHECK(strlen(boot_id) == 36, "boot-id");
    if (ram)
        line(RG_DIR "/unit", unit, sizeof(unit));
    else
        identity(unit);
    CHECK(strlen(unit) == 64 && strspn(unit, "0123456789abcdef") == 64, "unit");

    struct stat st, backup = {0};
    int fd = regular(path, 300 * MIB, &st, private);
    space(st.st_size, private, ram);
    if (prepare) {
        copy_image(fd, st.st_size);
        stable(path, fd, &st);
        CHECK(!close(fd), "copy-close");
        path = RG_IMAGE;
        fd = regular(path, 300 * MIB, &st, 1);
    }
    rg_hash(fd, 0, st.st_size, 0, digest);
    struct rg_image img = {0};
    rg_verify(fd, st.st_size, unit, &img);
    stable(path, fd, &st);
    int r, d, avail;
    rg_media(&r, &d, &avail);
#if !RG_SIMULATED
    CHECK(r == current_root && d == current_data, "current-volumes");
#endif
    CHECK(img.root_len && img.root_len <= rg_parts[RG_UBI].size &&
          img.root_lebs == (int)((img.root_len + RG_LEB - 1) / RG_LEB) &&
          img.data_lebs == r + d + avail - img.root_lebs && img.data_lebs >= RG_MIN_DATA,
          "capacity");

    int config = -1;
    if (prepare || private) {
        expect(RG_DIR "/expected", digest);
        line(RG_DIR "/mode", mode, sizeof(mode));
        CHECK(!strcmp(mode, "0") || !strcmp(mode, "1"), "mode");
        if (mode[0] == '1') {
            config = regular(RG_BACKUP, 8 * MIB, &backup, 1);
            rg_hash(config, 0, backup.st_size, 0, backup_sha);
            stable(RG_BACKUP, config, &backup);
        } else {
            absent(RG_BACKUP);
        }
        char state[448];
        snprintf(state, sizeof(state), "%s %s %s %s %s %d %d %d %llu %llu",
                 boot_id, digest, mode, backup_sha, unit, r, d, avail,
                 (unsigned long long)st.st_dev, (unsigned long long)st.st_ino);
#if !RG_SIMULATED
        size_t used = strlen(state);
        int n = snprintf(state + used, sizeof(state) - used, " %d %s %s", bridge, kernel_hash, root_hash);
        CHECK(n > 0 && (size_t)n < sizeof(state) - used, "state-size");
#endif
        if (prepare) {
            record(RG_DIR "/unit", unit);
            record(RG_DIR "/state", state);
        } else {
            expect(RG_DIR "/unit", unit);
            expect(RG_DIR "/state", state);
        }
    }
    if (ram) {
        const char *passed = getenv("UPGRADE_BACKUP");
        CHECK(config >= 0 ? passed && !strcmp(passed, RG_BACKUP) : !passed, "backup");
        stable(path, fd, &st);
        if (config >= 0)
            stable(RG_BACKUP, config, &backup);
        dprintf(2, "RG-FULL RAM verified\n");
        rg_write(fd, &img, r, config, backup.st_size, backup_sha);
#if RG_SIMULATED
        snapshot();
        dprintf(2, "RG-FULL media exported\n");
#endif
    } else if (!prepare) {
        puts(digest);
    }
    CHECK((config < 0 || !close(config)) && !close(fd), "input-close");
    return 0;
}
