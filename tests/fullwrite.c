/* Host-side fault harness for firmware/full/write.c.
 *
 * Every device, UBI, MTD, mount and file operation used by the production file
 * is replaced at compile time with a deterministic simulated call.  Nothing
 * here opens a real /dev node or touches a real MTD device.  The production
 * rg_write source is compiled verbatim from firmware/full/write.c.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <mtd/mtd-user.h>
#include <mtd/ubi-user.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#include "rgfull.h"

#define HEX "0123456789abcdef"
#define MOUNT_POINT RG_DIR "/rootfs_data"
#define BACKUP_TMP MOUNT_POINT "/.sysupgrade.tgz.rgfull"
#define BACKUP_TOP MOUNT_POINT "/sysupgrade.tgz"

static const char *scenario = "ok";
static int image_fd = 10, backup_fd = 11;
static unsigned char *image_mem;
static size_t image_size;
static unsigned char *backup_mem;
static size_t backup_mem_size;
static char backup_expected[65];
static unsigned char *temp_mem;
static size_t temp_cap, temp_length;
static unsigned char *root_mem;
static size_t root_cap, root_written;
#define PART_COUNT (sizeof(rg_parts) / sizeof(rg_parts[0]))
static unsigned char *mtd_mem[PART_COUNT];
static unsigned char *mtd_written[PART_COUNT];
static unsigned char *mtd_erased[PART_COUNT];
static int image_ctime_extra, backup_ctime_extra;
static int media_calls, mount_calls, umount_calls, sync_calls, ecc_calls[PART_COUNT];
static int rmblk_calls, rmvol_calls, rsvol_calls, volup_calls, mkvol_calls;
static int root_released, root_updating, root_fsynced;
static int volume1, data_bytes, mounted, mountpoint, temp_exists, final_exists;
static int backup_copy_reads;

static const int old_root_lebs = 2;
static const int old_data_lebs = 100;
static const int new_root_lebs = 3;
static const int new_data_lebs = 1024 - RG_RESERVE - 4 - 3;
static const int available_lebs = 1024 - RG_RESERVE - 4 - 2 - 100;

enum kind {
    K_NONE, K_CTRL, K_ROOT, K_MTD, K_IMAGE, K_BACKUP, K_TEMP, K_DIR
};

struct fake_fd {
    int used, kind, index;
    mode_t mode;
    size_t size, cap, length;
    unsigned char *data;
    char path[96];
};

static struct fake_fd fds[64];
static struct rg_image seeded_image;

static _Noreturn void harness_fail(const char *where)
{
    printf("HARNESS FAIL %s\nRESULT FAIL harness\n", where);
    fflush(stdout);
    exit(2);
}

static void trace(const char *format, ...)
{
    va_list args;

    printf("OP ");
    va_start(args, format);
    vprintf(format, args);
    va_end(args);
    putchar('\n');
}

static const char *mtd_name(int index)
{
    return index == RG_SIG ? "signature" :
           index == RG_BOOT ? "boot" : "mtd";
}

/* Each named injection fires at most once per process. */
static char injected_once_name[40];

static int injected(const char *what)
{
    if (strcmp(scenario, what) || !strcmp(injected_once_name, what))
        return 0;
    snprintf(injected_once_name, sizeof(injected_once_name), "%s", what);
    return 1;
}

static int fd_alloc(int kind, int index, const char *path, mode_t mode,
                    size_t size, unsigned char *data, size_t cap)
{
    for (int fd = 12; fd < 64; fd++) {
        if (fds[fd].used)
            continue;
        memset(&fds[fd], 0, sizeof(fds[fd]));
        fds[fd].used = 1;
        fds[fd].kind = kind;
        fds[fd].index = index;
        fds[fd].mode = mode;
        fds[fd].size = size;
        fds[fd].data = data;
        fds[fd].cap = cap;
        snprintf(fds[fd].path, sizeof(fds[fd].path), "%s", path);
        return fd;
    }
    harness_fail("fd-table");
}

static int fd_used(int fd)
{
    return fd >= 0 && fd < 64 && fds[fd].used;
}

static struct fake_fd *fd_get(int fd, const char *where)
{
    if (!fd_used(fd))
        harness_fail(where);
    return &fds[fd];
}

static void fill_stat(int fd, struct stat *st)
{
    struct fake_fd *entry;

    memset(st, 0, sizeof(*st));
    if (fd == image_fd) {
        st->st_dev = 1;
        st->st_ino = 200;
        st->st_mode = S_IFREG | 0600;
        st->st_nlink = 1;
        st->st_size = (off_t)image_size;
        st->st_ctim.tv_sec = 1000 + image_ctime_extra;
        st->st_ctim.tv_nsec = 123;
        return;
    }
    if (fd == backup_fd && fds[backup_fd].kind == K_BACKUP) {
        entry = &fds[backup_fd];
        st->st_dev = 1;
        st->st_ino = 201;
        st->st_mode = S_IFREG | 0600;
        st->st_nlink = 1;
        st->st_size = (off_t)entry->size;
        st->st_ctim.tv_sec = 1001 + backup_ctime_extra;
        st->st_ctim.tv_nsec = 456;
        return;
    }
    entry = fd_get(fd, "fstat-fd");
    st->st_dev = 1;
    st->st_ino = (ino_t)(300 + fd);
    st->st_nlink = entry->kind == K_DIR ? 2 : 1;
    st->st_size = (off_t)entry->size;
    st->st_ctim.tv_sec = 1002 + fd;
    st->st_ctim.tv_nsec = 789;
    if (entry->kind == K_DIR)
        st->st_mode = S_IFDIR | 0700;
    else if (entry->kind == K_TEMP)
        st->st_mode = S_IFREG | 0600;
    else
        st->st_mode = S_IFCHR | 0600;
}

struct hash_state {
    unsigned char sum[32];
    size_t index;
};

static void hash_init(struct hash_state *hash)
{
    for (int i = 0; i < 32; i++)
        hash->sum[i] = (unsigned char)(i * 37 + 11);
    hash->index = 0;
}

static void hash_feed(struct hash_state *hash, const unsigned char *data, size_t length)
{
    for (size_t i = 0; i < length; i++) {
        hash->sum[hash->index % 32] = (unsigned char)
            (hash->sum[hash->index % 32] * 33 + data[i] + hash->index);
        hash->index++;
    }
}

static void hash_finish(struct hash_state *hash, char out[65])
{
    for (int i = 0; i < 32; i++) {
        out[2 * i] = HEX[hash->sum[i] >> 4];
        out[2 * i + 1] = HEX[hash->sum[i] & 15];
    }
    out[64] = 0;
}

void rg_hash(int fd, off_t offset, size_t length, size_t ff_padding, char digest[65])
{
    static const unsigned char erased[RG_PAGE] = { [0 ... RG_PAGE - 1] = 0xff };
    struct hash_state hash;
    const unsigned char *data;
    size_t size;
    char name[40];

    if (fd == backup_fd && fds[backup_fd].kind == K_BACKUP) {
        snprintf(name, sizeof(name), "hash backup");
        data = backup_mem;
        size = backup_mem_size;
    } else if (fd_used(fd) && fds[fd].kind == K_TEMP) {
        snprintf(name, sizeof(name), "hash temp");
        data = fds[fd].data;
        size = fds[fd].length;
    } else {
        snprintf(name, sizeof(name), "hash fd%d", fd);
        harness_fail("hash-device");
    }
    trace("%s", name);
    if (offset < 0 || (uint64_t)offset + length > size)
        harness_fail("hash-range");
    hash_init(&hash);
    hash_feed(&hash, data + offset, length);
    while (ff_padding) {
        size_t part = ff_padding > sizeof(erased) ? sizeof(erased) : ff_padding;

        hash_feed(&hash, erased, part);
        ff_padding -= part;
    }
    hash_finish(&hash, digest);
    if (injected("backup-verify") && fd_used(fd) && fds[fd].kind == K_TEMP)
        digest[0] = digest[0] == '0' ? '1' : '0';
}

void rg_media(int *old_root, int *old_data, int *available)
{
    media_calls++;
    trace("media");
    if (media_calls > 2)
        harness_fail("media-repeat");
    if (media_calls == 1) {
        *old_root = old_root_lebs + !strcmp(scenario, "media") +
                    !strcmp(scenario, "same-size");
        *old_data = old_data_lebs;
        *available = available_lebs - !strcmp(scenario, "same-size");
        return;
    }
    *old_root = new_root_lebs;
    *old_data = new_data_lebs + !strcmp(scenario, "media-after");
    *available = !strcmp(scenario, "media-after-avail");
    if (!strcmp(scenario, "image-change"))
        image_ctime_extra++;
}

_Noreturn void rg_fail(const char *phase)
{
    printf("RESULT FAIL %s\n", phase);
    fflush(stdout);
    exit(1);
}

static int sim_open(const char *path, int flags, ...)
{
    mode_t mode = 0;

    if (flags & O_CREAT) {
        va_list args;

        va_start(args, flags);
        mode = (mode_t)va_arg(args, int);
        va_end(args);
    }
    trace("open %s", path);
    if (!strcmp(path, "/dev/ubi0"))
        return fd_alloc(K_CTRL, 0, path, S_IFCHR | 0600, 0, NULL, 0);
    if (!strcmp(path, "/dev/ubi0_0"))
        return fd_alloc(K_ROOT, 0, path, S_IFCHR | 0600, 0, NULL, 0);
    if (!strcmp(path, "/dev/ubi0_1"))
        return fd_alloc(K_NONE, 0, path, S_IFCHR | 0600, 0, NULL, 0);
    if (!strncmp(path, "/dev/mtd", 8) && path[8] >= '0' && path[8] <= '9') {
        int index = atoi(path + 8);
        char want[40];

        if (index != RG_SIG && index != RG_BOOT)
            harness_fail("mtd-index");
        snprintf(want, sizeof(want), "%s-open", mtd_name(index));
        if (injected(want)) {
            errno = EIO;
            return -1;
        }
        if (!mtd_mem[index]) {
            size_t bytes = rg_parts[index].size;

            mtd_mem[index] = malloc(bytes);
            mtd_written[index] = calloc(bytes / RG_PAGE, 1);
            mtd_erased[index] = calloc(bytes / RG_PEB, 1);
            if (!mtd_mem[index] || !mtd_written[index] || !mtd_erased[index])
                harness_fail("mtd-alloc");
            memset(mtd_mem[index], 0x55, bytes);
        }
        return fd_alloc(K_MTD, index, path, S_IFCHR | 0600,
                        rg_parts[index].size, mtd_mem[index], 0);
    }
    if (!strcmp(path, MOUNT_POINT)) {
        if (!mounted)
            harness_fail("open-unmounted");
        return fd_alloc(K_DIR, 0, path, S_IFDIR | 0700, 0, NULL, 0);
    }
    if (!strcmp(path, BACKUP_TMP)) {
        char want[40] = "backup-create";

        if (!(flags & O_CREAT) || !(flags & O_EXCL) || temp_exists || final_exists)
            harness_fail("open-temp");
        if (injected(want)) {
            errno = EIO;
            return -1;
        }
        if (!backup_mem_size)
            harness_fail("open-empty-backup");
        temp_mem = malloc(backup_mem_size);
        if (!temp_mem)
            harness_fail("temp-alloc");
        temp_cap = backup_mem_size;
        temp_length = 0;
        temp_exists = 1;
        return fd_alloc(K_TEMP, 0, path, S_IFREG | mode, 0,
                        temp_mem, temp_cap);
    }
    harness_fail("open-path");
}

static int sim_close(int fd)
{
    struct fake_fd *entry;

    if (fd == image_fd || fd == backup_fd) {
        printf("HARNESS input-close %d\n", fd);
        harness_fail("input-close");
    }
    entry = fd_get(fd, "close-fd");
    trace("close %s", entry->path);
    if (entry->kind == K_MTD) {
        char want[40];

        snprintf(want, sizeof(want), "%s-sync", mtd_name(entry->index));
        if (injected(want)) {
            entry->used = 0;
            errno = EIO;
            return -1;
        }
    } else if (entry->kind == K_ROOT && root_updating) {
        if (injected("volume-close")) {
            entry->used = 0;
            errno = EIO;
            return -1;
        }
    } else if (entry->kind == K_TEMP) {
        if (injected("backup-close")) {
            entry->used = 0;
            errno = EIO;
            return -1;
        }
    }
    entry->used = 0;
    if (entry->kind == K_MTD && entry->index == RG_SIG &&
        !strcmp(scenario, "image-change-boot"))
        image_ctime_extra++;
    return 0;
}

static int sim_fstat(int fd, struct stat *st)
{
    char name[96];

    if (fd == image_fd)
        snprintf(name, sizeof(name), "fstat image");
    else if (fd == backup_fd && fds[backup_fd].kind == K_BACKUP)
        snprintf(name, sizeof(name), "fstat backup");
    else if (fd_used(fd))
        snprintf(name, sizeof(name), "fstat %s", fds[fd].path);
    else
        snprintf(name, sizeof(name), "fstat fd%d", fd);
    trace("%s", name);
    fill_stat(fd, st);
    return 0;
}

void rg_device_fd(int fd, const char *path)
{
    struct stat st;
    if (sim_fstat(fd, &st) || !S_ISCHR(st.st_mode) || strcmp(path, fds[fd].path))
        harness_fail("wrong-device");
    if (!strcmp(scenario, "wrong-device") && !strcmp(path, "/dev/ubi0"))
        rg_fail("dev-number");
}

static ssize_t sim_pread(int fd, void *buffer, size_t length, off_t offset)
{
    struct fake_fd *entry;
    const unsigned char *source;
    size_t size;

    if (fd == image_fd) {
        trace("pread image off=%lld len=%zu", (long long)offset, length);
        if (injected("image-read")) {
            errno = EIO;
            return -1;
        }
        source = image_mem;
        size = image_size;
    } else if (fd == backup_fd && fds[backup_fd].kind == K_BACKUP) {
        trace("pread backup off=%lld len=%zu", (long long)offset, length);
        source = backup_mem;
        size = backup_mem_size;
        backup_copy_reads++;
    } else {
        entry = fd_get(fd, "pread-fd");
        if (entry->kind == K_MTD || entry->kind == K_ROOT || entry->kind == K_CTRL)
            harness_fail("device-readback");
        if (entry->kind != K_TEMP)
            harness_fail("pread-device");
        trace("pread temp off=%lld len=%zu", (long long)offset, length);
        source = entry->data;
        size = entry->length;
    }
    if (offset < 0 || (uint64_t)offset >= size)
        return 0;
    if ((uint64_t)length > size - (uint64_t)offset)
        length = size - (uint64_t)offset;
    memcpy(buffer, source + offset, length);
    if (fd == backup_fd && !strcmp(scenario, "backup-change") &&
        backup_copy_reads == 1 && length)
        ((unsigned char *)buffer)[0] ^= 1;
    return (ssize_t)length;
}

static ssize_t sim_write(int fd, const void *buffer, size_t length)
{
    struct fake_fd *entry = fd_get(fd, "write-fd");

    if (entry->kind == K_ROOT) {
        trace("write root len=%zu", length);
        if (!root_updating)
            harness_fail("volume-not-updating");
        if (injected("volume-write")) {
            errno = EIO;
            return -1;
        }
        if (!strcmp(scenario, "volume-short"))
            return (ssize_t)(length - 1);
        if (root_written + length > root_cap)
            harness_fail("root-overflow");
        memcpy(root_mem + root_written, buffer, length);
        root_written += length;
        return (ssize_t)length;
    }
    if (entry->kind == K_TEMP) {
        trace("write temp len=%zu", length);
        if (injected("backup-copy")) {
            errno = EIO;
            return -1;
        }
        if (!strcmp(scenario, "backup-short"))
            return (ssize_t)(length - 1);
        if (entry->length + length > entry->cap)
            harness_fail("temp-overflow");
        memcpy(entry->data + entry->length, buffer, length);
        entry->length += length;
        if (!strcmp(scenario, "backup-stat"))
            backup_ctime_extra++;
        entry->size = entry->length;
        temp_length = entry->length;
        return (ssize_t)length;
    }
    harness_fail("write-device");
}

static ssize_t sim_pwrite(int fd, const void *buffer, size_t length, off_t offset)
{
    struct fake_fd *entry = fd_get(fd, "pwrite-fd");
    char want[40];

    if (entry->kind != K_MTD)
        harness_fail("pwrite-device");
    trace("pwrite mtd%d off=%lld len=%zu", entry->index,
          (long long)offset, length);
    if (length != RG_PAGE || offset < 0 || offset % RG_PAGE ||
        (uint64_t)offset + length > rg_parts[entry->index].size)
        harness_fail("pwrite-align");
    snprintf(want, sizeof(want), "%s-write", mtd_name(entry->index));
    if (injected(want)) {
        errno = EIO;
        return -1;
    }
    if (!strcmp(scenario, "signature-short") && entry->index == RG_SIG)
        return RG_PAGE - 1;
    if (!strcmp(scenario, "boot-short") && entry->index == RG_BOOT)
        return RG_PAGE - 1;
    if (!mtd_erased[entry->index][offset / RG_PEB])
        harness_fail("pwrite-unerased");
    memcpy(mtd_mem[entry->index] + offset, buffer, length);
    mtd_written[entry->index][offset / RG_PAGE] = 1;
    return (ssize_t)length;
}

static void sim_sync(void)
{
    sync_calls++;
    trace("sync");
}

static int sim_fsync(int fd)
{
    struct fake_fd *entry = fd_get(fd, "fsync-fd");

    if (entry->kind == K_ROOT) {
        trace("fsync root");
        if (injected("volume-sync")) {
            errno = EIO;
            return -1;
        }
        if (root_written)
            root_fsynced = 1;
        return 0;
    }
    if (entry->kind == K_TEMP) {
        trace("fsync temp");
        if (injected("backup-sync")) {
            errno = EIO;
            return -1;
        }
        return 0;
    }
    if (entry->kind == K_DIR) {
        trace("fsync dir");
        if (injected("backup-sync") || injected("backup-dir-sync")) {
            errno = EIO;
            return -1;
        }
        return 0;
    }
    harness_fail("fsync-device");
}

static int sim_mount(const char *source, const char *target, const char *fstype,
                     unsigned long flags, const void *data)
{
    trace("mount %s %s %s", source, target, fstype);
    (void)flags;
    (void)data;
    if (strcmp(source, "ubi0:rootfs_data") || strcmp(target, MOUNT_POINT) ||
        strcmp(fstype, "ubifs") || mounted || !volume1 ||
        data_bytes != new_data_lebs * RG_LEB)
        harness_fail("mount-args");
    if (injected("volume-mount")) {
        errno = EIO;
        return -1;
    }
    mount_calls++;
    mounted = 1;
    return 0;
}

static int sim_umount2(const char *target, int flags)
{
    trace("umount %s", target);
    (void)flags;
    if (strcmp(target, MOUNT_POINT) || !mounted)
        harness_fail("umount-args");
    if (injected("volume-unmount")) {
        errno = EBUSY;
        return -1;
    }
    umount_calls++;
    mounted = 0;
    return 0;
}

static int sim_mkdir(const char *path, mode_t mode)
{
    (void)mode;
    trace("mkdir %s", path);
    if (strcmp(path, MOUNT_POINT))
        harness_fail("mkdir-path");
    if (injected("mount-point")) {
        errno = EIO;
        return -1;
    }
    if (mountpoint) {
        errno = EEXIST;
        return -1;
    }
    mountpoint = 1;
    return 0;
}

static int sim_rmdir(const char *path)
{
    trace("rmdir %s", path);
    if (strcmp(path, MOUNT_POINT) || mounted)
        harness_fail("rmdir-args");
    mountpoint = 0;
    return 0;
}

static int sim_lstat(const char *path, struct stat *st)
{
    trace("lstat %s", path);
    memset(st, 0, sizeof(*st));
    if (!strcmp(path, MOUNT_POINT) && mountpoint) {
        st->st_mode = S_IFDIR | 0700;
        return 0;
    }
    if (!strcmp(path, BACKUP_TOP) && final_exists) {
        st->st_mode = S_IFREG | 0600;
        st->st_size = (off_t)temp_length;
        return 0;
    }
    if (!strcmp(path, BACKUP_TMP) && temp_exists) {
        st->st_mode = S_IFREG | 0600;
        st->st_size = (off_t)temp_length;
        return 0;
    }
    errno = ENOENT;
    return -1;
}

static int sim_rename(const char *from, const char *to)
{
    trace("rename %s %s", from, to);
    if (strcmp(from, BACKUP_TMP) || strcmp(to, BACKUP_TOP) ||
        !temp_exists || final_exists)
        harness_fail("rename-args");
    if (injected("backup-rename")) {
        errno = EIO;
        return -1;
    }
    temp_exists = 0;
    final_exists = 1;
    return 0;
}

static __attribute__((unused)) int sim_reboot(int command)
{
    (void)command;
    trace("reboot");
    harness_fail("reboot");
}

static int sim_ioctl(int fd, unsigned long request, ...)
{
    struct fake_fd *entry = fd_get(fd, "ioctl-fd");
    va_list args;
    void *argument;

    va_start(args, request);
    argument = va_arg(args, void *);
    va_end(args);
    if (request == UBI_IOCVOLRMBLK) {
        trace("ioctl UBI_IOCVOLRMBLK");
        (void)argument;
        if (entry->kind != K_ROOT)
            harness_fail("rmblk-fd");
        if (injected("volume-readonly")) {
            errno = EIO;
            return -1;
        }
        rmblk_calls++;
        root_released = 1;
        return 0;
    }
    if (request == UBI_IOCRMVOL) {
        int volume = *(int *)argument;

        trace("ioctl UBI_IOCRMVOL %d", volume);
        if (entry->kind != K_CTRL || volume != 1)
            harness_fail("rmvol-args");
        if (injected("volume-delete")) {
            errno = EIO;
            return -1;
        }
        rmvol_calls++;
        volume1 = 0;
        data_bytes = 0;
        return 0;
    }
    if (request == UBI_IOCRSVOL) {
        struct ubi_rsvol_req *resize = argument;

        trace("ioctl UBI_IOCRSVOL %d %lld", resize->vol_id,
              (long long)resize->bytes);
        if (entry->kind != K_CTRL || resize->vol_id != 0 ||
            resize->bytes != (long long)new_root_lebs * RG_LEB)
            harness_fail("rsvol-args");
        if (injected("volume-resize")) {
            errno = EIO;
            return -1;
        }
        rsvol_calls++;
        return 0;
    }
    if (request == UBI_IOCVOLUP) {
        long long bytes = *(long long *)argument;

        trace("ioctl UBI_IOCVOLUP %lld", bytes);
        if (entry->kind != K_ROOT || bytes != (long long)seeded_image.root_len)
            harness_fail("volup-args");
        if (injected("volume-update")) {
            errno = EIO;
            return -1;
        }
        volup_calls++;
        root_updating = 1;
        return 0;
    }
    if (request == UBI_IOCMKVOL) {
        struct ubi_mkvol_req *create = argument;

        trace("ioctl UBI_IOCMKVOL %d %lld %s", create->vol_id,
              (long long)create->bytes, create->name);
        if (entry->kind != K_CTRL || create->vol_id != 1 ||
            create->alignment != 1 || create->vol_type != UBI_DYNAMIC_VOLUME ||
            create->bytes != (long long)new_data_lebs * RG_LEB ||
            create->name_len != 11 || memcmp(create->name, "rootfs_data", 11) ||
            volume1)
            harness_fail("mkvol-args");
        if (injected("volume-create")) {
            errno = EIO;
            return -1;
        }
        mkvol_calls++;
        volume1 = 1;
        data_bytes = (int)create->bytes;
        return 0;
    }
    if (request == MEMGETINFO) {
        struct mtd_info_user *info = argument;
        char want[40];

        trace("ioctl MEMGETINFO");
        if (entry->kind != K_MTD)
            harness_fail("meminfo-fd");
        memset(info, 0, sizeof(*info));
        info->type = MTD_NANDFLASH;
        info->flags = MTD_WRITEABLE;
        info->size = (uint32_t)rg_parts[entry->index].size;
        info->writesize = RG_PAGE;
        info->erasesize = RG_PEB;
        snprintf(want, sizeof(want), "%s-geometry", mtd_name(entry->index));
        if (injected(want)) {
            errno = EIO;
            return -1;
        }
        return 0;
    }
    if (request == MEMGETBADBLOCK) {
        long long at = *(long long *)argument;
        char want[40];

        trace("ioctl MEMGETBADBLOCK %lld", at);
        if (entry->kind != K_MTD || at < 0 || at % RG_PEB ||
            (uint64_t)at >= rg_parts[entry->index].size)
            harness_fail("badblock-args");
        snprintf(want, sizeof(want), "%s-bad-block", mtd_name(entry->index));
        if (injected(want))
            return 1;
        return 0;
    }
    if (request == ECCGETSTATS) {
        struct mtd_ecc_stats *stats = argument;
        char want[40];
        const char *suffix;

        trace("ioctl ECCGETSTATS");
        if (entry->kind != K_MTD)
            harness_fail("ecc-fd");
        memset(stats, 0, sizeof(*stats));
        ecc_calls[entry->index]++;
        suffix = ecc_calls[entry->index] == 1 ? "-ecc" : "-ecc-after";
        snprintf(want, sizeof(want), "%s%s", mtd_name(entry->index), suffix);
        if (injected(want))
            stats->corrected = 1;
        return 0;
    }
    if (request == MEMERASE) {
        struct erase_info_user *erase = argument;
        char want[40];

        trace("ioctl MEMERASE %u %u", erase->start, erase->length);
        if (entry->kind != K_MTD || erase->start % RG_PEB ||
            erase->length != RG_PEB ||
            (uint64_t)erase->start + erase->length > rg_parts[entry->index].size)
            harness_fail("erase-args");
        snprintf(want, sizeof(want), "%s-erase", mtd_name(entry->index));
        if (injected(want)) {
            errno = EIO;
            return -1;
        }
        if (erase->start == rg_parts[entry->index].size - RG_PEB &&
            entry->index == RG_SIG && injected("tail-erase"))
            return -1;
        if (mtd_erased[entry->index][erase->start / RG_PEB])
            harness_fail("duplicate-erase");
        memset(mtd_mem[entry->index] + erase->start, 0xff, RG_PEB);
        mtd_erased[entry->index][erase->start / RG_PEB] = 1;
        return 0;
    }
    harness_fail("ioctl-unknown");
}

#define open sim_open
#define close sim_close
#define fstat sim_fstat
#define pread sim_pread
#define pwrite sim_pwrite
#define write sim_write
#define ioctl sim_ioctl
#define mount sim_mount
#define umount2 sim_umount2
#define mkdir sim_mkdir
#define rmdir sim_rmdir
#define rename sim_rename
#define lstat sim_lstat
#define fsync sim_fsync
#define sync sim_sync
#define reboot sim_reboot

#include "../firmware/full/write.c"

#undef open
#undef close
#undef fstat
#undef pread
#undef pwrite
#undef write
#undef ioctl
#undef mount
#undef umount2
#undef mkdir
#undef rmdir
#undef rename
#undef lstat
#undef fsync
#undef sync
#undef reboot

static void seed_backup(void)
{
    struct hash_state hash;

    backup_mem_size = 20000;
    backup_mem = malloc(backup_mem_size);
    if (!backup_mem)
        harness_fail("backup-alloc");
    for (size_t i = 0; i < backup_mem_size; i++)
        backup_mem[i] = (unsigned char)(i * 7 + 3);
    hash_init(&hash);
    hash_feed(&hash, backup_mem, backup_mem_size);
    hash_finish(&hash, backup_expected);
    memset(&fds[backup_fd], 0, sizeof(fds[backup_fd]));
    fds[backup_fd].used = 1;
    fds[backup_fd].kind = K_BACKUP;
    fds[backup_fd].size = backup_mem_size;
    fds[backup_fd].data = backup_mem;
    fds[backup_fd].cap = backup_mem_size;
    snprintf(fds[backup_fd].path, sizeof(fds[backup_fd].path), "backup");
}

static void seed_image(void)
{
    size_t sig_off = 0, sig_len = 3680;
    size_t root_off = RG_PAGE, root_len = 600000;
    size_t boot_off = (root_off + root_len + RG_PAGE - 1) & ~(size_t)(RG_PAGE - 1);
    size_t boot_len = (RG_SIMULATED ? 3 * RG_PAGE : RG_PEB) + 321;
    unsigned int state = 0x12345678;

    image_size = boot_off + boot_len;
    image_mem = malloc(image_size);
    if (!image_mem)
        harness_fail("image-alloc");
    for (size_t i = 0; i < image_size; i++) {
        state ^= state << 13;
        state ^= state >> 17;
        state ^= state << 5;
        image_mem[i] = (unsigned char)state;
    }
    memset(&fds[image_fd], 0, sizeof(fds[image_fd]));
    fds[image_fd].used = 1;
    fds[image_fd].kind = K_IMAGE;
    fds[image_fd].size = image_size;
    fds[image_fd].data = image_mem;
    snprintf(fds[image_fd].path, sizeof(fds[image_fd].path), "image");
    memset(&seeded_image, 0, sizeof(seeded_image));
    seeded_image.sig_off = (off_t)sig_off;
    seeded_image.sig_len = sig_len;
    seeded_image.root_off = (off_t)root_off;
    seeded_image.root_len = root_len;
    seeded_image.boot_off = (off_t)boot_off;
    seeded_image.boot_len = boot_len;
    seeded_image.root_lebs = new_root_lebs;
    seeded_image.data_lebs = new_data_lebs;
}

static void setup(void)
{
    memset(fds, 0, sizeof(fds));
    memset(injected_once_name, 0, sizeof(injected_once_name));
    seed_backup();
    seed_image();
    root_cap = (size_t)new_root_lebs * RG_LEB;
    root_mem = calloc(root_cap, 1);
    if (!root_mem)
        harness_fail("root-alloc");
    volume1 = 1;
    data_bytes = old_data_lebs * RG_LEB;
}

static void compare_mtd(int index, off_t offset, size_t length)
{
    size_t span = (length + RG_PAGE - 1) & ~(size_t)(RG_PAGE - 1);
    unsigned char expected[RG_PAGE];

    for (size_t at = span; at < rg_parts[index].size; at++)
        if (mtd_mem[index][at] != 0xff)
            harness_fail("stale-tail");

    for (size_t at = 0; at < span; at += RG_PAGE) {
        size_t part = length - at > RG_PAGE ? RG_PAGE : length - at;

        memcpy(expected, image_mem + offset + at, part);
        memset(expected + part, 0xff, RG_PAGE - part);
        if (memcmp(expected, mtd_mem[index] + at, RG_PAGE))
            harness_fail("mtd-content");
        if (!mtd_written[index][at / RG_PAGE])
            harness_fail("mtd-missing-page");
    }
}

static void finish_ok(int keep)
{
    if (!fds[image_fd].used || (keep && !fds[backup_fd].used))
        harness_fail("input-closed");
    if (media_calls != 2 || rmblk_calls != 1)
        harness_fail("volume-ops");
    if (rmvol_calls != 1 || volup_calls != 1 || mkvol_calls != 1 ||
        rsvol_calls != (!strcmp(scenario, "same-size") ? 0 : 1))
        harness_fail("volume-count");
    if (root_written != seeded_image.root_len || !root_fsynced ||
        memcmp(root_mem, image_mem + seeded_image.root_off, root_written))
        harness_fail("root-content");
    if (mount_calls != 1 || umount_calls != 1 || mounted || mountpoint)
        harness_fail("mount-state");
    if (volume1 != 1 || data_bytes != new_data_lebs * RG_LEB)
        harness_fail("data-volume");
    if (keep) {
        if (!final_exists || temp_exists || temp_length != backup_mem_size ||
            memcmp(temp_mem, backup_mem, backup_mem_size))
            harness_fail("backup-content");
    } else if (temp_exists || final_exists) {
        harness_fail("reset-backup");
    }
    compare_mtd(RG_SIG, seeded_image.sig_off, seeded_image.sig_len);
    compare_mtd(RG_BOOT, seeded_image.boot_off, seeded_image.boot_len);
    if (sync_calls != 2)
        harness_fail("sync-count");
    printf("RESULT OK\n");
}

int main(int argc, char **argv)
{
    int keep = 1;

    if (argc != 2)
        return 2;
    scenario = argv[1];
    setvbuf(stdout, NULL, _IONBF, 0);
    setup();
    if (!strcmp(scenario, "reset")) {
        keep = 0;
        fds[backup_fd].used = 0;
    }
    if (!strcmp(scenario, "capacity"))
        seeded_image.data_lebs++;
    if (!strcmp(scenario, "digest"))
        memset(backup_expected, '0', 64);
    rg_write(image_fd, &seeded_image,
             !strcmp(scenario, "same-size") ? 3 : old_root_lebs,
             keep ? backup_fd : -1, keep ? backup_mem_size : 0,
             keep ? backup_expected : "-");
    finish_ok(keep);
    return 0;
}
