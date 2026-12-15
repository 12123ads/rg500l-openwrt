// SPDX-License-Identifier: GPL-2.0-only
/* One-shot PID1 for the isolated A-slot UBIFS trial.
 *
 * The physical build runs only on an unconfirmed boot of mtd29 with
 * rg500l,action = seed|verify. The simulated build runs under QEMU virt and
 * takes the NAND dump from the first 256 MiB of /dev/vda plus an already
 * verified copy of the logical root in its tail. Both builds verify the
 * signed root straight from read-only MTD before a writable UBI attach, run
 * exactly one phase and reboot/power off. No root-volume program is started
 * and no network device is touched. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/watchdog.h>
#include <mbedtls/sha256.h>
#include <mtd/mtd-user.h>
#include <mtd/ubi-user.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <unistd.h>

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
    DATA_LEBS = 916,
    BAD_RESERVE = 80,
    TOTAL_PEBS = 1024,
    PARTITIONS = 50,
    SLOT_MTD = 29,
    SLOT_OFFSET = 0x13600000,
    SLOT_SIZE = 0x10000000,
};

_Static_assert(ROOT_BYTES == ROOT_LEBS * LEB, "ROOT_BYTES must be 24 LEBs");
_Static_assert(sizeof(ROOT_DIGEST) - 1 == 64, "ROOT_DIGEST must be 64 hex characters");
_Static_assert(ROOT_LEBS + DATA_LEBS + BAD_RESERVE + 4 == TOTAL_PEBS,
               "A-slot UBI layout");

static const char marker[] = "/data/.rg500l-ubi-probe";
static const char marker_text[] = "RG-UBI isolated UBIFS marker\n";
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

#ifdef SIMULATED
/* medium.h speaks for the shared RG-NAND harness. Its verdict must still be
 * the UBIFS trial verdict, so route that one line through our marker. */
static void verdict(const char *line)
{
    emit(!strcmp(line, "RG-NAND FAIL") ? "RG-UBI FAIL\n" : "%s\n", line);
}
#endif

static void ubicheck(int ok, int line);
static void fail(void) __attribute__((noreturn));
static void pass(const char *phase) __attribute__((noreturn));

#ifdef SIMULATED
#define puts(line) verdict(line)
#include "../sim/common.h"
#undef CHECK
#define CHECK(x) ubicheck(!!(x), __LINE__)
#include "../sim/medium.h"
#undef puts
#else
#define CHECK(x) ubicheck(!!(x), __LINE__)
enum { PAGE = 4096, PEB = 262144 };
#endif

static void ubicheck(int ok, int line)
{
    if (ok)
        return;
    emit("RG-UBI rejected line %d errno %d\n", line, errno);
    fail();
}

static void fail(void)
{
    emit("RG-UBI FAIL\n");
    sync();
    usleep(250000);
#ifdef SIMULATED
    reboot(RB_POWER_OFF);
#else
    reboot(RB_AUTOBOOT);
#endif
    _exit(1);
}

static void root_mismatch(void)
{
    emit("RG-UBI root mismatch\n");
    fail();
}

static void pass(const char *phase)
{
    emit("RG-UBI %s PASS\n", phase);
    sync();
    usleep(250000);
#ifdef SIMULATED
    reboot(RB_POWER_OFF);
#else
    reboot(RB_AUTOBOOT);
#endif
    _exit(0);
}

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
    char buf[128];

    text(path, buf, sizeof(buf));
    CHECK(!strcmp(buf, value));
}

static void expect_number(const char *path, unsigned long value)
{
    char buf[32];

    snprintf(buf, sizeof(buf), "%lu", value);
    expect(path, buf);
}

static void wait_path(const char *path)
{
    for (int i = 0; i < 100; i++) {
        if (!access(path, F_OK))
            return;
        usleep(100000);
    }
    emit("RG-UBI missing %s\n", path);
    fail();
}

static unsigned be32(const unsigned char *p)
{
    return ((unsigned)p[0] << 24) | ((unsigned)p[1] << 16) |
           ((unsigned)p[2] << 8) | (unsigned)p[3];
}

/* UBI header geometry: EC at 0, VID header at 4096, data at 8192. */
static void check_ec_header(int fd, unsigned peb)
{
    unsigned char hdr[64];
    ssize_t n;

    do {
        n = pread(fd, hdr, sizeof(hdr), (off_t)peb * PEB);
    } while (n < 0 && errno == EINTR);
    CHECK(n == (ssize_t)sizeof(hdr));
    CHECK(!memcmp(hdr, "UBI#", 4) && hdr[4] == 1);
    CHECK(be32(hdr + 16) == PAGE);
    CHECK(be32(hdr + 20) == 2 * PAGE);
}

static void hash_range(int fd, off_t offset, size_t length, unsigned char digest[32])
{
    static unsigned char buf[65536];
    mbedtls_sha256_context ctx;
    size_t done = 0;

    mbedtls_sha256_init(&ctx);
    CHECK(!mbedtls_sha256_starts(&ctx, 0));
    while (done < length) {
        size_t chunk = length - done > sizeof(buf) ? sizeof(buf) : length - done;
        ssize_t n;

        do {
            n = pread(fd, buf, chunk, offset + (off_t)done);
        } while (n < 0 && errno == EINTR);
        CHECK(n == (ssize_t)chunk);
        CHECK(!mbedtls_sha256_update(&ctx, buf, chunk));
        done += chunk;
    }
    CHECK(!mbedtls_sha256_finish(&ctx, digest));
    mbedtls_sha256_free(&ctx);
}

static void hash_root_lebs(int fd, unsigned char digest[32])
{
    static unsigned char buf[65536];
    mbedtls_sha256_context ctx;

    mbedtls_sha256_init(&ctx);
    CHECK(!mbedtls_sha256_starts(&ctx, 0));
    for (unsigned i = 0; i < ROOT_LEBS; i++) {
        off_t base = (off_t)(ROOT_START + i) * PEB + 2 * PAGE;

        for (size_t pos = 0; pos < LEB;) {
            size_t chunk = LEB - pos > sizeof(buf) ? sizeof(buf) : LEB - pos;
            ssize_t n;

            do {
                n = pread(fd, buf, chunk, base + (off_t)pos);
            } while (n < 0 && errno == EINTR);
            CHECK(n == (ssize_t)chunk);
            CHECK(!mbedtls_sha256_update(&ctx, buf, chunk));
            pos += chunk;
        }
    }
    CHECK(!mbedtls_sha256_finish(&ctx, digest));
    mbedtls_sha256_free(&ctx);
}

static int digest_matches(const unsigned char digest[32])
{
    char hex[65];

    for (int i = 0; i < 32; i++)
        snprintf(hex + i * 2, 3, "%02x", digest[i]);
    return !strcmp(hex, ROOT_DIGEST);
}

/* The signed root lives in physical PEBs 2..25, after the EC and VID headers. */
static void check_root_mtd(int fd)
{
    unsigned char digest[32];

    for (unsigned peb = 0; peb < ROOT_START + ROOT_LEBS; peb++)
        check_ec_header(fd, peb);
    hash_root_lebs(fd, digest);
    if (!digest_matches(digest))
        root_mismatch();
}

static int page_blank(int fd, unsigned peb, unsigned page)
{
    static unsigned char data[PAGE];
    ssize_t n;

    do {
        n = pread(fd, data, sizeof(data), (off_t)peb * PEB + page);
    } while (n < 0 && errno == EINTR);
    CHECK(n == (ssize_t)sizeof(data));
    for (unsigned i = 0; i < sizeof(data); i++)
        if (data[i] != 0xff)
            return 0;
    return 1;
}

static uint32_t crc32_ieee(const unsigned char *data, size_t length)
{
    uint32_t crc = 0xffffffffu;

    for (size_t i = 0; i < length; i++) {
        crc ^= data[i];
        for (int bit = 0; bit < 8; bit++)
            crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1)));
    }
    return crc ^ 0xffffffffu;
}

static void phase_mismatch(void)
{
    emit("RG-UBI phase mismatch\n");
    fail();
}

/* Both media use the same gate. seed must start from erased free PEBs; verify
 * must find a real rootfs_data mapping, so the freshly installed package can
 * never be attached by verify and auto-resized for the first time. */
static void check_phase(int fd, const char *phase)
{
    unsigned char vid[64];

    if (!strcmp(phase, "seed")) {
        /* First two pages only; the host checks every remaining byte. */
        for (unsigned peb = ROOT_START + ROOT_LEBS; peb < TOTAL_PEBS; peb++)
            if (!page_blank(fd, peb, 0) || !page_blank(fd, peb, PAGE))
                phase_mismatch();
        return;
    }
    for (unsigned peb = 0; peb < TOTAL_PEBS; peb++) {
        ssize_t n;

        do {
            n = pread(fd, vid, sizeof(vid), (off_t)peb * PEB + PAGE);
        } while (n < 0 && errno == EINTR);
        CHECK(n == (ssize_t)sizeof(vid));
        if (memcmp(vid, "UBI!\x01\x01", 6))
            continue;
        if ((crc32_ieee(vid, 60) ^ 0xffffffffu) != be32(vid + 60))
            continue;
        if (be32(vid + 8) == 1)
            return;
    }
    phase_mismatch();
}

static void vol_expect(int vol, const char *key, const char *value)
{
    char path[128];

    snprintf(path, sizeof(path), "/sys/class/ubi/ubi0_%d/%s", vol, key);
    expect(path, value);
}

static void check_ubi(int mtd)
{
    char value[16];

    snprintf(value, sizeof(value), "%d", mtd);
    expect("/sys/class/ubi/ubi0/mtd_num", value);
    expect("/sys/class/ubi/ubi0/ro_mode", "0");
    expect("/sys/class/ubi/ubi0/eraseblock_size", "253952");
    expect("/sys/class/ubi/ubi0/min_io_size", "4096");
    expect("/sys/class/ubi/ubi0/reserved_for_bad", "80");
    expect("/sys/class/ubi/ubi0/bad_peb_count", "0");
    expect("/sys/class/ubi/ubi0/volumes_count", "2");
    expect("/sys/class/ubi/ubi0/avail_eraseblocks", "0");
    expect("/sys/class/ubi/ubi0/total_eraseblocks", "1024");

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

static void write_all(int fd, const void *data, size_t length)
{
    const unsigned char *p = data;

    while (length) {
        ssize_t n = write(fd, p, length);

        if (n < 0 && errno == EINTR)
            continue;
        CHECK(n > 0);
        p += n;
        length -= (size_t)n;
    }
}

static void sync_dir(const char *path)
{
    int fd = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC);

    CHECK(fd >= 0);
    CHECK(!fsync(fd));
    CHECK(!close(fd));
}

static void mount_data(int read_only)
{
    CHECK(!mount("ubi0:rootfs_data", "/data", "ubifs",
                 read_only ? MS_RDONLY : 0, NULL));
}

static void read_marker(void)
{
    char buf[sizeof(marker_text)];
    size_t length = strlen(marker_text);
    char extra;
    ssize_t n;
    int fd = open(marker, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);

    CHECK(fd >= 0);
    do {
        n = read(fd, buf, length);
    } while (n < 0 && errno == EINTR);
    CHECK(n == (ssize_t)length && !memcmp(buf, marker_text, length));
    do {
        n = read(fd, &extra, 1);
    } while (n < 0 && errno == EINTR);
    CHECK(n == 0);
    CHECK(!close(fd));
}

static void seed_marker(void)
{
    size_t length = strlen(marker_text);
    int fd;

    mount_data(0);
    fd = open(marker, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
    CHECK(fd >= 0);
    write_all(fd, marker_text, length);
    CHECK(!fsync(fd));
    CHECK(!close(fd));
    sync_dir("/data");
    CHECK(!umount("/data"));

    mount_data(0);
    read_marker();
    CHECK(!umount("/data"));
}

static void verify_marker(void)
{
    mount_data(MS_RDONLY);
    read_marker();
    CHECK(!umount("/data"));

    mount_data(0);
    CHECK(!unlink(marker));
    sync_dir("/data");
    CHECK(!umount("/data"));

    mount_data(0);
    CHECK(access(marker, F_OK) < 0 && errno == ENOENT);
    CHECK(!umount("/data"));
}

static void run_phase(const char *phase)
{
    if (!strcmp(phase, "seed"))
        seed_marker();
    else
        verify_marker();
}

static void detach_ubi(int ctrl)
{
    int id = 0;

    sync();
    CHECK(!ioctl(ctrl, UBI_IOCDET, &id));
    CHECK(!close(ctrl));
}

#ifdef SIMULATED
static void sim_phase_text(char *out, size_t size)
{
    char cmd[4096];
    unsigned seed = 0, verify = 0;

    text("/proc/cmdline", cmd, sizeof(cmd));
    for (char *arg = strtok(cmd, " "); arg; arg = strtok(NULL, " ")) {
        if (!strcmp(arg, "rgtest=seed"))
            seed++;
        else if (!strcmp(arg, "rgtest=verify"))
            verify++;
        else
            CHECK(strncmp(arg, "rgtest=", 7));
    }
    CHECK(seed + verify == 1);
    snprintf(out, size, "%s", seed ? "seed" : "verify");
}

static void check_sim_mtd(void)
{
    char name[64];

    text("/sys/class/mtd/mtd0/name", name, sizeof(name));
    CHECK(!strncmp(name, "NAND simulator", strlen("NAND simulator")));
    expect_number("/sys/class/mtd/mtd0/size", (unsigned long)TOTAL_PEBS * PEB);
    expect_number("/sys/class/mtd/mtd0/writesize", PAGE);
    expect_number("/sys/class/mtd/mtd0/erasesize", PEB);
}

/* Save only the NAND data area; nandsim regenerates ECC on the next restore. */
static void snapshot(int disk, int nand)
{
    struct mtd_ecc_stats stats;

    for (unsigned pos = 0; pos < (unsigned)TOTAL_PEBS * PEB; pos += PEB) {
        ssize_t n;

        do {
            n = pread(nand, block, PEB, pos);
        } while (n < 0 && errno == EINTR);
        CHECK(n == PEB);
        do {
            n = pwrite(disk, block, PEB, pos);
        } while (n < 0 && errno == EINTR);
        CHECK(n == PEB);
    }
    CHECK(!fsync(disk));
    CHECK(!ioctl(nand, ECCGETSTATS, &stats));
    CHECK(!stats.failed && !stats.corrected);
}

static void check_tail(int disk)
{
    unsigned char digest[32];

    hash_range(disk, (off_t)TOTAL_PEBS * PEB, ROOT_BYTES, digest);
    if (!digest_matches(digest)) {
        emit("RG-UBI simulated reference changed\n");
        root_mismatch();
    }
}

int main(void)
{
    char model[128], phase[8];
    int disk, nand, ctrl, raw;

    if (getpid() != 1)
        return 1;
    setvbuf(stdout, NULL, _IONBF, 0);
    log_fd = 1;
    CHECK(!mount("devtmpfs", "/dev", "devtmpfs", 0, NULL));
    CHECK(!mount("proc", "/proc", "proc", 0, NULL));
    CHECK(!mount("sysfs", "/sys", "sysfs", 0, NULL));

    text("/proc/device-tree/model", model, sizeof(model));
    CHECK(!strcmp(model, "linux,dummy-virt"));
    sim_phase_text(phase, sizeof(phase));
    /* Only the simulator may load the dump; the rewrite below needs vda and
     * mtd0. The other medium.h helpers would restore, attach or create a
     * ubiblock before the raw root check and still block the later detach. */
    (void)attach_image;
    (void)verify_root;
    (void)reference;

    wait_path("/dev/vda");
    wait_path("/dev/mtd0");
    disk = open("/dev/vda", O_RDWR | O_CLOEXEC);
    nand = open("/dev/mtd0", O_RDWR | O_CLOEXEC);
    CHECK(disk >= 0 && nand >= 0);
    CHECK(lseek(disk, 0, SEEK_END) == (off_t)TOTAL_PEBS * PEB + ROOT_BYTES);
    check_sim_mtd();

    restore(disk, nand);
    raw = open("/dev/mtd0", O_RDONLY | O_CLOEXEC);
    CHECK(raw >= 0);
    check_root_mtd(raw);
    check_phase(raw, phase);
    CHECK(!close(raw));

    ctrl = open("/dev/ubi_ctrl", O_RDWR | O_CLOEXEC);
    CHECK(ctrl >= 0);
    attach(ctrl);
    wait_path("/dev/ubi0_1");
    check_ubi(0);
    check_root_volume();

    run_phase(phase);
    detach_ubi(ctrl);
    snapshot(disk, nand);
    check_tail(disk);
    /* The dump is complete; both descriptors stay open until the power-off. */
    pass(phase);
}

#else /* physical board */

static unsigned long number(const char *path)
{
    char buf[64], *end;
    unsigned long value;

    text(path, buf, sizeof(buf));
    errno = 0;
    value = strtoul(buf, &end, 0);
    CHECK(!errno && end != buf && !*end);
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
    char cmd[4096];
    unsigned slots = 0;

    text("/proc/cmdline", cmd, sizeof(cmd));
    for (char *arg = strtok(cmd, " "); arg; arg = strtok(NULL, " ")) {
        if (!strncmp(arg, "bootslot=", 9)) {
            CHECK(!strcmp(arg, "bootslot=a"));
            slots++;
        }
        CHECK(strncmp(arg, "ubi.", 4));
        CHECK(strncmp(arg, "rgtest=", 7));
    }
    CHECK(slots == 1);
}

static void check_no_ubi(void)
{
    static char mounts[8192];
    ssize_t n;
    int fd;

    CHECK(access("/sys/class/ubi/ubi0", F_OK) < 0 && errno == ENOENT);
    fd = open("/proc/mounts", O_RDONLY | O_CLOEXEC);
    CHECK(fd >= 0);
    do {
        n = read(fd, mounts, sizeof(mounts) - 1);
    } while (n < 0 && errno == EINTR);
    CHECK(n > 0);
    mounts[n] = 0;
    CHECK(!close(fd));
    CHECK(!strstr(mounts, " ubifs ") && !strstr(mounts, "ubi0:"));
}

static void check_layout(void)
{
    char name[64];

    for (int i = 0; i < PARTITIONS; i++) {
        mtd_attr(i, "name", name, sizeof(name));
        CHECK(name[0]);
        if (i == SLOT_MTD)
            CHECK(mtd_number(i, "flags") & MTD_WRITEABLE);
        else
            CHECK(!(mtd_number(i, "flags") & MTD_WRITEABLE));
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
    CHECK(mtd_number(28, "offset") + mtd_number(28, "size") ==
          (unsigned long)SLOT_OFFSET);
    CHECK((unsigned long)SLOT_OFFSET + SLOT_SIZE == mtd_number(30, "offset"));
}

static int wd_fd = -1;

/* Boot leaves state=inactive even while WDOG_HW_RUNNING, so activation has to
 * be explicit. Keep one descriptor until reboot and kick only at the phase
 * boundaries below; never close it or write 'V'. */
static void keepalive(void)
{
    const char byte = 0;

    CHECK(wd_fd >= 0 && write(wd_fd, &byte, 1) == 1);
}

static void watchdog_start(void)
{
    char value[256], buf[32], *end;
    unsigned long timeout;
    int ioctl_timeout = 0;

    text("/sys/class/watchdog/watchdog0/device/of_node/compatible",
         value, sizeof(value));
    CHECK(!strcmp(value, "mediatek,mt6880-wdt"));
    text("/sys/class/watchdog/watchdog0/timeout", buf, sizeof(buf));
    errno = 0;
    timeout = strtoul(buf, &end, 10);
    CHECK(!errno && end != buf && !*end && timeout == 31);

    wait_path("/dev/watchdog0");
    wd_fd = open("/dev/watchdog0", O_WRONLY | O_CLOEXEC | O_NOFOLLOW);
    CHECK(wd_fd >= 0);
    expect("/sys/class/watchdog/watchdog0/state", "active");
    CHECK(!ioctl(wd_fd, WDIOC_GETTIMEOUT, &ioctl_timeout) && ioctl_timeout == 31);
}

int main(void)
{
    char action[32];
    struct ubi_attach_req req = {
        .ubi_num = 0,
        .mtd_num = SLOT_MTD,
        .vid_hdr_offset = PAGE,
        /* UBI derives the reserve from the 1 GiB master: 20/1024 -> 80. */
        .max_beb_per1024 = 20,
    };
    int raw, ctrl;

    if (getpid() != 1)
        return 1;
    CHECK(!mount("devtmpfs", "/dev", "devtmpfs", 0, NULL));
    {
        int kmsg = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);

        CHECK(kmsg >= 0);
        CHECK(dup2(kmsg, 1) == 1 && dup2(kmsg, 2) == 2);
        if (kmsg > 2)
            CHECK(!close(kmsg));
        log_fd = 1;
    }
    CHECK(!mount("proc", "/proc", "proc", 0, NULL));
    CHECK(!mount("sysfs", "/sys", "sysfs", 0, NULL));

    text("/proc/device-tree/chosen/rg500l,action", action, sizeof(action));
    CHECK(!strcmp(action, "seed") || !strcmp(action, "verify"));
    check_board();
    check_cmdline();
    check_no_ubi();
    check_layout();
    watchdog_start();

    wait_path("/dev/mtd29ro");
    raw = open("/dev/mtd29ro", O_RDONLY | O_CLOEXEC);
    CHECK(raw >= 0);
    check_root_mtd(raw);
    check_phase(raw, action);
    CHECK(!close(raw));

    wait_path("/dev/ubi_ctrl");
    ctrl = open("/dev/ubi_ctrl", O_RDWR | O_CLOEXEC);
    CHECK(ctrl >= 0);
    keepalive();
    CHECK(!ioctl(ctrl, UBI_IOCATT, &req));
    keepalive();
    wait_path("/dev/ubi0_1");
    check_ubi(SLOT_MTD);
    check_root_volume();

    run_phase(action);
    keepalive();
    expect_number("/sys/class/mtd/mtd29/ecc_failures", 0);
    expect_number("/sys/class/mtd/mtd29/corrected_bits", 0);
    expect_number("/sys/class/mtd/mtd29/bad_blocks", 0);
    keepalive();
    detach_ubi(ctrl);
    pass(action);
}
#endif
