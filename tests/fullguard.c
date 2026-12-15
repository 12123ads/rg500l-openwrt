// SPDX-License-Identifier: GPL-2.0-only
/* Linked only into the ARM user-mode guard test in a disposable mount namespace.
 * No writer or export code is reachable, even when all checks accept. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/magic.h>
#include <mtd/mtd-user.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/statfs.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>
#include "rgfull.h"

int __real_lstat(const char *, struct stat *);
int __wrap_lstat(const char *path, struct stat *st)
{
    int ret = __real_lstat(path, st);
    if (!ret && (!strcmp(path, "/dev/loop0") || !strcmp(path, "/dev/ubiblock0_0"))) {
        st->st_mode = S_IFBLK | 0600;
        st->st_rdev = makedev(path[5] == 'l' ? 7 : 250, 0);
    } else if (!ret && (!strncmp(path, "/dev/mtd", 8) || !strncmp(path, "/dev/ubi", 8))) {
        st->st_mode = S_IFCHR | 0600;
        st->st_rdev = makedev(240, 1);
    }
    return ret;
}

int __real_stat(const char *, struct stat *);
int __wrap_stat(const char *path, struct stat *st)
{
    int ret = __real_stat(path, st);
    if (!ret && !strcmp(path, "/rom"))
        st->st_dev = makedev(getenv("RG_LOOP") ? 7 : 250, 0);
    return ret;
}

int __real_fstat(int, struct stat *);
int __wrap_fstat(int fd, struct stat *st)
{
    int ret = __real_fstat(fd, st);
    if (!ret && st->st_size >= RG_PEB) {
        st->st_mode = S_IFCHR | 0600;
        st->st_rdev = makedev(240, getenv("RG_SWAP") ? 2 : 1);
    }
    return ret;
}

int __wrap_statfs(const char *path, struct statfs *fs)
{
    if (strcmp(path, "/tmp"))
        return -1;
    fs->f_type = TMPFS_MAGIC;
    fs->f_bavail = 65536;
    fs->f_bsize = 4096;
    return 0;
}

int __wrap_ioctl(int fd, unsigned long request, ...)
{
    if (request == MEMGETBADBLOCK)
        return getenv("RG_BAD_BLOCK") != NULL;
    va_list ap;
    va_start(ap, request);
    if (request == ECCGETSTATS) {
        struct mtd_ecc_stats *stats = va_arg(ap, struct mtd_ecc_stats *);
        va_end(ap);
        *stats = (struct mtd_ecc_stats){.failed = getenv("RG_ECC") != NULL};
        return 0;
    }
    if (request != MEMGETINFO)
        _exit(91);
    struct mtd_info_user *info = va_arg(ap, struct mtd_info_user *);
    va_end(ap);
    struct stat st;
    if (fstat(fd, &st))
        return -1;
    *info = (struct mtd_info_user){.type = MTD_NANDFLASH, .flags = MTD_WRITEABLE,
        .size = st.st_size, .erasesize = RG_PEB, .writesize = RG_PAGE};
#if !RG_SIMULATED
    struct stat misc;
    if (__real_stat("/dev/mtd3", &misc))
        _exit(94);
    if (st.st_ino == misc.st_ino) {
        int flags = fcntl(fd, F_GETFL);
        if (flags < 0 || (flags & O_ACCMODE) != O_RDONLY || (flags & O_TRUNC))
            _exit(95);
        info->flags = 0;
    }
#endif
    return 0;
}

pid_t __wrap_getppid(void) { return 1; }

void rg_verify(int fd, size_t length, const char *unit, struct rg_image *image)
{
    /* Verification itself runs against signed packages in test_fullverify. */
    if (fd < 0 || !length || strlen(unit) != 64)
        _exit(92);
    int root = getenv("RG_TOO_LARGE") ? 813 : 812;
    image->root_len = root * RG_LEB;
    image->root_lebs = root;
    image->data_lebs = 940 - root;
}

void rg_write(int fd, const struct rg_image *image, int r, int backup,
              size_t size, const char *sha)
{
    if (fd < 0 || image->data_lebs != 128 || r != 30 ||
        (backup < 0 ? size || strcmp(sha, "-") : !size || strlen(sha) != 64))
        _exit(93);
    _exit(76);
}
