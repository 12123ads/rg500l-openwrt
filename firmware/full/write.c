// SPDX-License-Identifier: GPL-2.0-only
/* Commit a verified single-slot image.
 *
 * The caller has already verified the signed package, this boot, the RAM
 * handoff, the MTD/UBI table and the free-space arithmetic.  Every destructive
 * step below repeats the checks it depends on.  Nothing here reboots, reads
 * back firmware or modifies the control records.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <mtd/mtd-user.h>
#include <mtd/ubi-user.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#include "rgfull.h"


#define UBI_CTRL "/dev/ubi0"
#define UBI_ROOT "/dev/ubi0_0"
#define MOUNT_POINT RG_DIR "/rootfs_data"
#define BACKUP_TMP MOUNT_POINT "/.sysupgrade.tgz.rgfull"
#define BACKUP_TOP MOUNT_POINT "/sysupgrade.tgz"
#define HEX "0123456789abcdef"

struct raw_phase {
    const char *open, *geometry, *bad, *ecc, *erase, *write, *sync;
};

static const struct raw_phase signature_phase = {
    "signature-open", "signature-geometry", "signature-bad-block",
    "signature-ecc", "signature-erase", "signature-write", "signature-sync",
};

static const struct raw_phase boot_phase = {
    "boot-open", "boot-geometry", "boot-bad-block",
    "boot-ecc", "boot-erase", "boot-write", "boot-sync",
};

static size_t page_up(size_t length)
{
    return (length + RG_PAGE - 1) & ~(size_t)(RG_PAGE - 1);
}

static int fits(off_t offset, size_t length, off_t size)
{
    return offset >= 0 && size >= 0 && (uint64_t)offset <= (uint64_t)size &&
           (uint64_t)length <= (uint64_t)size - (uint64_t)offset;
}

static int open_node(const char *path, int flags, const char *phase)
{
    int fd = open(path, flags | O_CLOEXEC | O_NOFOLLOW);

    RG_CHECK(fd >= 0, phase);
    rg_device_fd(fd, path);
    return fd;
}

/* The caller holds an immutable private copy; prove that before each target. */
static void check_image(int fd, const struct rg_image *image,
                        const struct stat *before)
{
    struct stat st;
    uint64_t root, total;

    RG_CHECK(fd >= 0 && image && !fstat(fd, &st) && S_ISREG(st.st_mode) &&
             st.st_nlink == 1 && st.st_size > 0, "input");
    if (before)
        RG_CHECK(st.st_dev == before->st_dev && st.st_ino == before->st_ino &&
                 st.st_nlink == 1 && st.st_size == before->st_size &&
                 st.st_ctim.tv_sec == before->st_ctim.tv_sec &&
                 st.st_ctim.tv_nsec == before->st_ctim.tv_nsec, "image-changed");
    RG_CHECK(image->root_len > 0 && image->boot_len > 0 && image->sig_len > 0 &&
             image->root_lebs > 0 && image->data_lebs >= RG_MIN_DATA, "input");
    RG_CHECK(fits(image->root_off, image->root_len, st.st_size) &&
             fits(image->boot_off, image->boot_len, st.st_size) &&
             fits(image->sig_off, image->sig_len, st.st_size), "input");
    root = (uint64_t)RG_LEB * (uint64_t)image->root_lebs;
    total = rg_parts[RG_UBI].size / RG_PEB;
    RG_CHECK((uint64_t)image->root_len <= root && image->root_len > root - RG_LEB &&
             (uint64_t)image->data_lebs + (uint64_t)image->root_lebs +
             RG_RESERVE + 4 == total &&
             (uint64_t)image->boot_len < rg_parts[RG_BOOT].size &&
             page_up(image->sig_len) <= rg_parts[RG_SIG].size, "capacity");
}

static void check_media_before(const struct rg_image *image, int old_root)
{
    int root, data, available;

    rg_media(&root, &data, &available);
    RG_CHECK(root == old_root && root > 0 && data > 0 && available >= 0, "media");
    RG_CHECK((int64_t)image->data_lebs ==
             (int64_t)root + data + available - image->root_lebs &&
             image->data_lebs >= RG_MIN_DATA, "capacity");
}

static void check_backup(int fd, size_t size, const char *sha, struct stat *before)
{
    char digest[65];

    RG_CHECK(fd >= 0 && size > 0 && sha && strlen(sha) == 64 &&
             strspn(sha, HEX) == 64, "backup-input");
    RG_CHECK(!fstat(fd, before) && S_ISREG(before->st_mode) &&
             before->st_nlink == 1 && before->st_size > 0 &&
             (before->st_mode & 0777) == 0600 &&
             (uint64_t)before->st_size == (uint64_t)size, "backup-input");
    rg_hash(fd, 0, size, 0, digest);
    RG_CHECK(digest[64] == 0 && !memcmp(digest, sha, 64), "backup-digest");
}

/* Write the already validated archive under a private name, prove the bytes
 * that actually reached UBIFS, then publish it atomically. */
static void restore_backup(int fd, size_t size, const char *sha,
                           const struct stat *source)
{
    static unsigned char buffer[RG_PEB];
    struct stat st, now;
    char digest[65];
    size_t done = 0;
    int out;
    int dir;

    out = open(BACKUP_TMP, O_RDWR | O_CREAT | O_EXCL | O_CLOEXEC |
               O_NOFOLLOW, 0600);
    RG_CHECK(out >= 0 && !fstat(out, &st) && S_ISREG(st.st_mode) &&
             (st.st_mode & 0777) == 0600, "backup-create");
    while (done < size) {
        size_t chunk = size - done > sizeof(buffer) ? sizeof(buffer) : size - done;

        RG_CHECK(pread(fd, buffer, chunk, done) == (ssize_t)chunk, "backup-copy");
        RG_CHECK(write(out, buffer, chunk) == (ssize_t)chunk, "backup-copy");
        done += chunk;
    }
    RG_CHECK(!fstat(out, &st) && S_ISREG(st.st_mode) &&
             (uint64_t)st.st_size == (uint64_t)size &&
             (st.st_mode & 0777) == 0600, "backup-copy");
    rg_hash(out, 0, size, 0, digest);
    RG_CHECK(digest[64] == 0 && !memcmp(digest, sha, 64), "backup-verify");
    RG_CHECK(!fsync(out), "backup-sync");
    RG_CHECK(!close(out), "backup-close");
    RG_CHECK(!fstat(fd, &now) && now.st_dev == source->st_dev &&
             now.st_ino == source->st_ino && now.st_nlink == 1 &&
             now.st_size == source->st_size &&
             now.st_ctim.tv_sec == source->st_ctim.tv_sec &&
             now.st_ctim.tv_nsec == source->st_ctim.tv_nsec, "backup-copy");
    RG_CHECK(lstat(BACKUP_TOP, &st) < 0 && errno == ENOENT, "backup-rename");
    RG_CHECK(!rename(BACKUP_TMP, BACKUP_TOP), "backup-rename");
    dir = open(MOUNT_POINT, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    RG_CHECK(dir >= 0 && !fstat(dir, &st) && S_ISDIR(st.st_mode), "backup-sync");
    RG_CHECK(!fsync(dir), "backup-sync");
    RG_CHECK(!close(dir), "backup-sync");
}

static void start_data_volume(int fd, const struct rg_image *image,
                              int old_root_lebs, int keep,
                              int backup_fd, size_t backup_size,
                              const char *backup_sha,
                              const struct stat *backup)
{
    struct ubi_rsvol_req resize = {
        .bytes = (long long)image->root_lebs * RG_LEB,
        .vol_id = 0,
    };
    struct ubi_mkvol_req create;
    struct stat st;
    size_t done = 0;
    int ctrl, root, id = 1, dir;

    root = open_node(UBI_ROOT, O_RDWR, "volume-readonly");
    RG_CHECK(!ioctl(root, UBI_IOCVOLRMBLK, 0), "volume-readonly");
    RG_CHECK(!close(root), "volume-readonly");

    ctrl = open_node(UBI_CTRL, O_RDWR, "volume-delete");
    RG_CHECK(!ioctl(ctrl, UBI_IOCRMVOL, &id), "volume-delete");
    if (old_root_lebs != image->root_lebs)
        RG_CHECK(!ioctl(ctrl, UBI_IOCRSVOL, &resize), "volume-resize");

    root = open_node(UBI_ROOT, O_RDWR, "volume-update");
    {
        long long bytes = (long long)image->root_len;

        RG_CHECK(!ioctl(root, UBI_IOCVOLUP, &bytes), "volume-update");
    }
    while (done < image->root_len) {
        static unsigned char buffer[RG_PEB];
        size_t chunk = image->root_len - done > sizeof(buffer) ?
                       sizeof(buffer) : image->root_len - done;

        RG_CHECK(pread(fd, buffer, chunk, image->root_off + (off_t)done) ==
                 (ssize_t)chunk, "volume-write");
        RG_CHECK(write(root, buffer, chunk) == (ssize_t)chunk, "volume-write");
        done += chunk;
    }
    RG_CHECK(!fsync(root), "volume-sync");
    RG_CHECK(!close(root), "volume-close");
    dprintf(2, "RG-FULL root ready\n");

    memset(&create, 0, sizeof(create));
    create.vol_id = 1;
    create.alignment = 1;
    create.bytes = (long long)image->data_lebs * RG_LEB;
    create.vol_type = UBI_DYNAMIC_VOLUME;
    create.name_len = sizeof("rootfs_data") - 1;
    memcpy(create.name, "rootfs_data", create.name_len);
    RG_CHECK(!ioctl(ctrl, UBI_IOCMKVOL, &create), "volume-create");
    RG_CHECK(!close(ctrl), "volume-create");

    RG_CHECK(!mkdir(MOUNT_POINT, 0700), "mount-point");
    RG_CHECK(!lstat(MOUNT_POINT, &st) && S_ISDIR(st.st_mode), "mount-point");
    /* Mount by the fixed UBI name, independent of device node recreation. */
    RG_CHECK(!mount("ubi0:rootfs_data", MOUNT_POINT, "ubifs", 0, NULL), "volume-mount");

    if (keep) {
        restore_backup(backup_fd, backup_size, backup_sha, backup);
    } else {
        dir = open(MOUNT_POINT, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
        RG_CHECK(dir >= 0 && !fstat(dir, &st) && S_ISDIR(st.st_mode), "backup-sync");
        RG_CHECK(!fsync(dir), "backup-sync");
        RG_CHECK(!close(dir), "backup-sync");
    }
    RG_CHECK(!umount2(MOUNT_POINT, 0), "volume-unmount");
    RG_CHECK(!rmdir(MOUNT_POINT), "volume-unmount");

    rg_media(&root, &id, &dir);
    RG_CHECK(root == image->root_lebs && id == image->data_lebs && dir == 0 &&
             root > 0 && id >= RG_MIN_DATA, "volume-state");
}

static void check_ecc(int fd, const char *phase)
{
    struct mtd_ecc_stats stats;

    RG_CHECK(!ioctl(fd, ECCGETSTATS, &stats), phase);
    RG_CHECK(!stats.failed && !stats.corrected && !stats.badblocks, phase);
}

/* Raw partitions are never read back: erase a block, then program complete
 * pages and let mtdchar close perform the device sync. */
static void raw_write(int image, int index, off_t offset, size_t length,
                      const struct raw_phase *phase)
{
    static unsigned char page[RG_PAGE];
    struct mtd_info_user info;
    struct erase_info_user erase;
    char path[24];
    size_t done = 0, span;
    int fd;

    RG_CHECK(index == RG_SIG || index == RG_BOOT, phase->geometry);
    snprintf(path, sizeof(path), "/dev/mtd%d", index);
    fd = open_node(path, O_RDWR, phase->open);
    RG_CHECK(!ioctl(fd, MEMGETINFO, &info), phase->geometry);
    RG_CHECK(info.type == MTD_NANDFLASH && (info.flags & MTD_WRITEABLE) &&
             info.size == rg_parts[index].size &&
             info.writesize == RG_PAGE && info.erasesize == RG_PEB &&
             rg_parts[index].writable, phase->geometry);
    RG_CHECK(length > 0 && length <= info.size &&
             page_up(length) <= info.size, phase->geometry);

    for (uint64_t at = 0; at < info.size; at += RG_PEB) {
        long long block_at = (long long)at;

        RG_CHECK(!ioctl(fd, MEMGETBADBLOCK, &block_at), phase->bad);
    }
    check_ecc(fd, phase->ecc);

    span = page_up(length);
    /* Erase the unused suffix too, including every stale upload block. */
    for (uint64_t base = 0; base < info.size; base += RG_PEB) {
        size_t end = base + RG_PEB < span ? base + RG_PEB : span;

        erase.start = (uint32_t)base;
        erase.length = RG_PEB;
        RG_CHECK(!ioctl(fd, MEMERASE, &erase), phase->erase);
        for (uint64_t at = base; at < end; at += RG_PAGE) {
            size_t chunk = length - done > RG_PAGE ? RG_PAGE : length - done;

            RG_CHECK(pread(image, page, chunk, offset + (off_t)done) ==
                     (ssize_t)chunk, phase->write);
            memset(page + chunk, 0xff, RG_PAGE - chunk);
            RG_CHECK(pwrite(fd, page, RG_PAGE, (off_t)at) == (ssize_t)RG_PAGE,
                     phase->write);
            done += chunk;
        }
    }
    RG_CHECK(done == length, phase->write);
    check_ecc(fd, phase->ecc);
    /* mtdchar has no fsync callback: closing the writable descriptor performs
     * the device sync.  sync() is the best-effort global flush and cannot
     * report an error, so the checked close below is the real barrier. */
    sync();
    RG_CHECK(!close(fd), phase->sync);
    dprintf(2, "RG-FULL %s ready\n",
            index == RG_SIG ? "signature" : "boot");
}

void rg_write(int fd, const struct rg_image *image, int old_root_lebs,
              int backup_fd, size_t backup_size, const char *backup_sha)
{
    struct stat frozen, backup = {0};
    int keep = backup_fd >= 0;

    check_image(fd, image, NULL);
    RG_CHECK(!fstat(fd, &frozen), "input");
    check_media_before(image, old_root_lebs);
    if (keep)
        check_backup(backup_fd, backup_size, backup_sha, &backup);
    else
        RG_CHECK(backup_size == 0, "backup-input");

    start_data_volume(fd, image, old_root_lebs, keep, backup_fd, backup_size,
                      backup_sha, &backup);

    check_image(fd, image, &frozen);
    raw_write(fd, RG_SIG, image->sig_off, image->sig_len, &signature_phase);
    check_image(fd, image, &frozen);
    raw_write(fd, RG_BOOT, image->boot_off, image->boot_len, &boot_phase);
}
