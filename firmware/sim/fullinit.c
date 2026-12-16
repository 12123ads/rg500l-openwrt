// SPDX-License-Identifier: GPL-2.0-only
/* QEMU only. The host supplies a logical root reference after the sentinel. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <mntent.h>
#include <mtd/mtd-user.h>
#include <mtd/ubi-user.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#ifdef RG_EXPAND
#include <endian.h>
#include <sys/reboot.h>
#endif
#include <sys/sysmacros.h>
#include <unistd.h>

#define REQUIRE(x) do { if (!(x)) { fprintf(stderr, "RG-FULL media STOP line %d\n", __LINE__); exit(1); } } while (0)

enum { PAGE = 4096, PEB = 262144, LEB = PEB - 2*PAGE,
       ROOT = 1024, REF = (ROOT + 4 + 128 + 1)*PEB };
static const int sizes[] = {ROOT, 4, 128, 4096-ROOT-4-128};
static unsigned char block[PEB], expected[PEB];

static int command_ok(char *cmd)
{
    static const char *const args[] = {
        "rgtest=full", "rdinit=/fullinit", "nandsim.overridesize=12",
        "nandsim.parts=1024,4,128"
    };
    unsigned seen = 0;
    for (char *s = strtok(cmd, " \t\n"); s; s = strtok(NULL, " \t\n")) {
        if (!strcmp(s, "--")) break;
        for (unsigned i = 0; i < 4; ++i) {
            size_t n = strcspn(args[i], "=");
            if (strncmp(s, args[i], n) || (s[n] && s[n] != '=')) continue;
            if (strcmp(s, args[i]) || (seen & (1u << i))) return 0;
            seen |= 1u << i;
        }
    }
    return seen == 15;
}

static void expect(const char *path, const char *value)
{
    char data[128];
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    size_t len = strlen(value);
    REQUIRE(fd >= 0 && read(fd, data, sizeof(data)) == (ssize_t)len + 1 &&
            !memcmp(data, value, len) && (data[len] == '\n' || !data[len]) && !close(fd));
}

static void number(const char *path, int value)
{
    char want[32];
    snprintf(want, sizeof(want), "%d", value);
    expect(path, want);
}

static int device(const char *path, const char *attr, int flags, mode_t type)
{
    struct stat st;
    char dev[48];
    int fd = open(path, flags | O_NOFOLLOW | O_CLOEXEC);
    REQUIRE(fd >= 0 && !fstat(fd, &st) && (st.st_mode & S_IFMT) == type);
    snprintf(dev, sizeof(dev), "%u:%u", major(st.st_rdev), minor(st.st_rdev));
    expect(attr, dev);
    return fd;
}

static int root_blocks(uint64_t bytes)
{
    if (bytes <= REF || bytes > REF + (ROOT-84-128)*LEB || (bytes-REF)%LEB) return 0;
    return (bytes-REF)/LEB;
}

static void verify_root(int disk, int blocks)
{
    expect("/sys/class/ubi/ubi0/mtd_num", "0");
    expect("/sys/class/ubi/ubi0/volumes_count", "2");
    expect("/sys/class/ubi/ubi0/avail_eraseblocks", "0");
    expect("/sys/class/ubi/ubi0/reserved_for_bad", "80");
    expect("/sys/class/ubi/ubi0/ro_mode", "0");
    number("/sys/class/ubi/ubi0/eraseblock_size", LEB);
    expect("/sys/class/ubi/ubi0_0/name", "rootfs");
    expect("/sys/class/ubi/ubi0_1/name", "rootfs_data");
    number("/sys/class/ubi/ubi0_0/reserved_ebs", blocks);
    number("/sys/class/ubi/ubi0_1/reserved_ebs", ROOT-84-blocks);
    for (int i = 0; i < 2; ++i) {
        char path[96];
        snprintf(path, sizeof(path), "/sys/class/ubi/ubi0_%d/type", i);
        expect(path, "dynamic");
        snprintf(path, sizeof(path), "/sys/class/ubi/ubi0_%d/corrupted", i);
        expect(path, "0");
        snprintf(path, sizeof(path), "/sys/class/ubi/ubi0_%d/upd_marker", i);
        expect(path, "0");
    }
    int fd = device("/dev/ubi0_0", "/sys/class/ubi/ubi0_0/dev", O_RDONLY, S_IFCHR);
    for (int pos = 0; pos < blocks*LEB; pos += LEB)
        REQUIRE(pread(disk, expected, LEB, REF+pos) == LEB &&
                read(fd, block, LEB) == LEB && !memcmp(block, expected, LEB));
    REQUIRE(read(fd, block, 1) == 0);
#if !defined(RG_SAVE) && !defined(RG_EXPAND)
    struct ubi_blkcreate_req req = {0};
    REQUIRE(!ioctl(fd, UBI_IOCVOLCRBLK, &req) || errno == EEXIST);
#endif
    REQUIRE(!close(fd));
}

#ifdef RG_SAVE
static void quiescent(void)
{
    FILE *file = setmntent("/proc/self/mounts", "r");
    REQUIRE(file);
    struct mntent *m;
    int rom = 0;
    while ((m = getmntent(file))) {
        if (!strcmp(m->mnt_type, "ubifs"))
            REQUIRE(hasmntopt(m, "ro"));
        if (!strcmp(m->mnt_dir, "/rom")) {
            REQUIRE(!strcmp(m->mnt_type, "squashfs") && hasmntopt(m, "ro"));
            rom++;
        }
    }
    REQUIRE(feof(file) && !ferror(file) && rom == 1);
    endmntent(file);
    struct stat st, dev;
    REQUIRE(!stat("/rom", &st) && !lstat("/dev/ubiblock0_0", &dev) &&
            S_ISBLK(dev.st_mode) && st.st_dev == dev.st_rdev);
}
#endif

#ifdef RG_EXPAND
/* No filesystem mounts. Return only the two atomic writes from the final
 * resize. Erase work for retired tables may still be queued on detach. */
static void expand(int disk)
{
    int data = device("/dev/ubi0_1", "/sys/class/ubi/ubi0_1/dev", O_RDONLY, S_IFCHR);
    int last = 915;
    REQUIRE(!ioctl(data, UBI_IOCEBISMAP, &last) && !close(data));
    int ubi = device("/dev/ubi0", "/sys/class/ubi/ubi0/dev", O_RDWR, S_IFCHR);
    struct ubi_rsvol_req resize = {.vol_id=1, .bytes=915*LEB};
    REQUIRE(!ioctl(ubi, UBI_IOCRSVOL, &resize));
    number("/sys/class/ubi/ubi0_1/reserved_ebs", 915);
    resize.bytes += LEB;
    REQUIRE(!ioctl(ubi, UBI_IOCRSVOL, &resize) && !close(ubi));
    verify_root(disk, 24);
    int ctrl = open("/dev/ubi_ctrl", O_RDWR | O_NOFOLLOW);
    int id = 0;
    REQUIRE(ctrl >= 0 && !ioctl(ctrl, UBI_IOCDET, &id) && !close(ctrl));

    int nand = device("/dev/mtd0", "/sys/class/mtd/mtd0/dev", O_RDONLY, S_IFCHR);
    uint64_t newest[2] = {0};
    for (int off = 0; off < ROOT*PEB; off += PEB) {
        REQUIRE(pread(nand, block, PAGE, off+PAGE) == PAGE);
        if (memcmp(block, "UBI!", 4) || memcmp(block+8, "\x7f\xff\xef\xff", 4)) continue;
        uint32_t n;
        uint64_t seq;
        memcpy(&n, block+12, sizeof(n));
        memcpy(&seq, block+40, sizeof(seq));
        n = be32toh(n);
        seq = be64toh(seq);
        REQUIRE(n < 2);
        if (seq <= newest[n]) continue;
        newest[n] = seq;
        REQUIRE(pread(nand, block, PEB, off) == PEB &&
                pwrite(disk, block, PEB, n*PEB) == PEB);
    }
    REQUIRE(newest[0] && newest[1] > newest[0] && !close(nand));
    REQUIRE(!fsync(disk) && !close(disk));
    puts("RG-EXPAND saved");
    fflush(stdout);
    reboot(RB_POWER_OFF);
    REQUIRE(0);
}
#endif

int main(int argc, char **argv)
{
    (void)argv;
    REQUIRE(argc == 1 && !geteuid());
#ifndef RG_SAVE
    REQUIRE(getpid() == 1);
    REQUIRE(!mount("devtmpfs", "/dev", "devtmpfs", 0, NULL));
    REQUIRE(!mount("proc", "/proc", "proc", 0, NULL));
    REQUIRE(!mount("sysfs", "/sys", "sysfs", 0, NULL));
#endif
    expect("/proc/device-tree/model", "linux,dummy-virt");
    char cmd[2048];
    int fd = open("/proc/cmdline", O_RDONLY);
    REQUIRE(fd >= 0);
    ssize_t len = read(fd, cmd, sizeof(cmd));
    REQUIRE(len > 0 && len < (ssize_t)sizeof(cmd) && !close(fd));
    cmd[len] = 0;
    REQUIRE(command_ok(cmd));
    REQUIRE(access("/sys/class/mtd/mtd4", F_OK) < 0 && errno == ENOENT);
    int nand[4];
    for (int i = 0, start = 0; i < 4; start += sizes[i++]) {
        char path[96], name[64];
        snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/name", i);
        snprintf(name, sizeof(name), "NAND simulator partition %d", i);
        expect(path, name);
        snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/offset", i);
        number(path, start*PEB);
        snprintf(path, sizeof(path), "/sys/class/mtd/mtd%d/dev", i);
        snprintf(name, sizeof(name), "/dev/mtd%d", i);
#ifdef RG_SAVE
        nand[i] = device(name, path, O_RDONLY, S_IFCHR);
#else
        nand[i] = device(name, path, O_RDWR, S_IFCHR);
#endif
        struct mtd_info_user info;
        REQUIRE(!ioctl(nand[i], MEMGETINFO, &info) && info.type == MTD_NANDFLASH &&
                info.size == (unsigned)sizes[i]*PEB && info.writesize == PAGE && info.erasesize == PEB);
    }
#ifdef RG_SAVE
    quiescent();
    sync();
#endif
#if defined(RG_SAVE) || defined(RG_EXPAND)
    int disk = device("/dev/vda", "/sys/class/block/vda/dev", O_RDWR, S_IFBLK);
#else
    int disk = device("/dev/vda", "/sys/class/block/vda/dev", O_RDONLY, S_IFBLK);
#endif
    uint64_t bytes;
    REQUIRE(!ioctl(disk, BLKGETSIZE64, &bytes));
    int blocks = root_blocks(bytes);
    REQUIRE(blocks);
#ifdef RG_SAVE
    verify_root(disk, blocks);
    /* The ordinary reboot may change UBI only. Compare immutable areas first. */
    for (int pos = REF, i = 3; i >= 0; --i) {
        int size = (i == 3 ? 1 : sizes[i])*PEB;
        pos -= size;
        for (int off = 0; off < size; off += PEB) {
            REQUIRE(pread(nand[i], block, PEB, off) == PEB);
            REQUIRE(pread(disk, expected, PEB, pos+off) == PEB);
            if (!memcmp(block, expected, PEB)) continue;
            REQUIRE(!i && pwrite(disk, block, PEB, off) == PEB);
        }
        REQUIRE(!close(nand[i]));
    }
    REQUIRE(!fsync(disk) && !close(disk));
    quiescent();
    puts("RG-FULL media saved");
#else
    memset(expected, 0xff, PAGE);
    for (int i = 0, pos = 0; i < 4; ++i) {
        int size = (i == 3 ? 1 : sizes[i])*PEB;
        for (int off = 0; off < size; off += PEB, pos += PEB) {
            REQUIRE(pread(disk, block, PEB, pos) == PEB);
            for (int p = 0; p < PEB; p += PAGE)
                if (memcmp(block+p, expected, PAGE))
                    REQUIRE(pwrite(nand[i], block+p, PAGE, off+p) == PAGE);
        }
        REQUIRE(!close(nand[i]));
    }
    int ctrl = open("/dev/ubi_ctrl", O_RDWR | O_NOFOLLOW);
    struct ubi_attach_req req = {.mtd_num=0, .ubi_num=0, .vid_hdr_offset=PAGE, .max_beb_per1024=20};
    REQUIRE(ctrl >= 0 && !ioctl(ctrl, UBI_IOCATT, &req) && !close(ctrl));
    verify_root(disk, blocks);
#ifdef RG_EXPAND
    REQUIRE(blocks == 24);
    expand(disk);
#else
    REQUIRE(!close(disk));
    REQUIRE(!mount("/dev/ubiblock0_0", "/new", "squashfs", MS_RDONLY | MS_NODEV, NULL));
    REQUIRE(!access("/new/sbin/init", X_OK) && !access("/new/sbin/mount_root", X_OK));
    REQUIRE(!umount("/proc") && !umount("/sys") && !umount("/dev"));
    REQUIRE(!unsetenv("INITRAMFS") && !setenv("PATH", "/sbin:/bin:/usr/sbin:/usr/bin", 1));
    puts("RG-FULL verified logical root, starting OpenWrt preinit");
    fflush(stdout);
    execl("/bin/busybox", "busybox", "switch_root", "/new", "/sbin/init", (char *)NULL);
    REQUIRE(0);
#endif
#endif
    return 0;
}
