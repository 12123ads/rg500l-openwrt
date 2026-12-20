/* Host-side fixture harness for firmware/stock/install.c.
 *
 * The real helper is included unchanged.  Absolute accesses are redirected
 * under RG_QA_ROOT; absolute /dev/mtd3 and /dev/mtd27/28/29 are sparse fixture
 * files with emulated MTD descriptors and ioctls.  Relative input names are
 * resolved in the fixture cwd, never in a real /tmp directory.  SHA-256 is
 * the real mbedtls implementation, not a fixture replacement.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <limits.h>
#include <mtd/mtd-user.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <sys/types.h>
#include <unistd.h>

#define QA_BLOCK 262144
#define QA_PAGE 4096
#define QA_COPIES 4
#define QA_BYTES (QA_BLOCK * QA_COPIES)
#define QA_MISC "/dev/mtd3"
#define QA_LOCK_PATH "/tmp/rg500l-slot.lock"
#define QA_CWD "/tmp/rg-stockinstall.QA0001"

static int qa_misc_fd = -1;
static int qa_target_fd = -1;
static int qa_target_number = -1;
static int qa_source_fds[8];
static int qa_source_count;
static unsigned long qa_pread_calls;
static int qa_block = -1;
static int qa_current_mtd = 3;
static dev_t qa_tmp_dev;
static int qa_tmp_dev_ready;

static const char *qa_root(void)
{
    const char *root = getenv("RG_QA_ROOT");

    if (!root || root[0] != '/')
        _exit(90);
    return root;
}

static void qa_map(const char *path, char *out, size_t size)
{
    const char *root = qa_root();
    int length;

    size_t root_length = strlen(root);

    if (path[0] != '/') {
        length = snprintf(out, size, "%s", path);
    } else if (!strncmp(path, root, root_length) &&
               (path[root_length] == '/' || path[root_length] == 0)) {
        length = snprintf(out, size, "%s", path);
    } else {
        length = snprintf(out, size, "%s%s", root, path);
    }
    if (length < 0 || (size_t)length >= size)
        _exit(92);
}

static const char *qa_fail(void)
{
    const char *value = getenv("RG_QA_FAIL");

    return value ? value : "";
}

static int qa_env_int(const char *name, int fallback)
{
    const char *value = getenv(name);

    return value ? atoi(value) : fallback;
}

static int qa_target(void)
{
    return qa_env_int("RG_QA_BLOCK", -1);
}

static int qa_fail_mtd(void)
{
    return qa_env_int("RG_QA_MTD", 3);
}

static int qa_fail_block(void)
{
    return qa_env_int("RG_QA_BLOCK", -1);
}

static unsigned qa_target_size(int number)
{
    switch (number) {
    case 27: return 32u << 20;
    case 28: return 1u << 20;
    case 29: return 256u << 20;
    default: return 0;
    }
}

static int qa_is_source(int fd)
{
    for (int i = 0; i < qa_source_count; i++)
        if (qa_source_fds[i] == fd)
            return 1;
    return 0;
}

static void qa_add_source(int fd)
{
    if (qa_source_count >= (int)(sizeof(qa_source_fds) / sizeof(qa_source_fds[0])))
        _exit(93);
    qa_source_fds[qa_source_count++] = fd;
}

static void qa_remove_source(int fd)
{
    for (int i = 0; i < qa_source_count; i++) {
        if (qa_source_fds[i] == fd) {
            qa_source_fds[i] = qa_source_fds[--qa_source_count];
            return;
        }
    }
}

static dev_t qa_tmp_device(void)
{
    char path[PATH_MAX];
    struct stat st;

    if (qa_tmp_dev_ready)
        return qa_tmp_dev;
    qa_map("/tmp", path, sizeof(path));
    if (stat(path, &st))
        _exit(94);
    qa_tmp_dev = st.st_dev;
    qa_tmp_dev_ready = 1;
    return qa_tmp_dev;
}

/* Constructor keeps the fixed slot-lock fd outside the included helper. */
__attribute__((constructor)) static void qa_init(void)
{
    char path[PATH_MAX];
    int fd;

    qa_map(QA_LOCK_PATH, path, sizeof(path));
    fd = open(path, O_RDWR | O_CLOEXEC);
    if (fd < 0)
        _exit(91);
    if (fd != 9) {
        if (dup2(fd, 9) != 9)
            _exit(91);
        close(fd);
    }
}

static int qa_open(const char *path, int flags, ...)
{
    char mapped[PATH_MAX];
    mode_t mode = 0;
    int fd;

    if (flags & (O_CREAT | O_TMPFILE)) {
        va_list args;

        va_start(args, flags);
        mode = (mode_t)va_arg(args, int);
        va_end(args);
    }
    qa_map(path, mapped, sizeof(mapped));
    fd = (int)syscall(SYS_openat, AT_FDCWD, mapped, flags, mode);
    if (fd < 0)
        return fd;
    if (path[0] == '/') {
        if (!strcmp(path, QA_MISC)) {
            qa_misc_fd = fd;
        } else {
            int number;
            if (sscanf(path, "/dev/mtd%d", &number) == 1 &&
                (number == 27 || number == 28 || number == 29)) {
                qa_target_fd = fd;
                qa_target_number = number;
            }
        }
    } else {
        qa_add_source(fd);
    }
    return fd;
}

static int qa_close(int fd)
{
    int result = close(fd);

    if (fd == qa_misc_fd)
        qa_misc_fd = -1;
    if (fd == qa_target_fd) {
        qa_target_fd = -1;
        qa_target_number = -1;
    }
    qa_remove_source(fd);
    return result;
}

static int qa_fstat(int fd, struct stat *status)
{
    if (qa_is_source(fd)) {
        struct stat actual;

        if (fstat(fd, &actual))
            return -1;
        *status = actual;
        status->st_uid = 0;
        status->st_nlink = 1;
        status->st_mode = (actual.st_mode & S_IFMT) | 0600;
        status->st_dev = qa_tmp_device();
        return 0;
    }
    if (fd == qa_misc_fd && fd >= 0) {
        memset(status, 0, sizeof(*status));
        status->st_mode = S_IFCHR | 0600;
        status->st_rdev = makedev(90, 6);
        status->st_nlink = 1;
        status->st_size = QA_BYTES;
        return 0;
    }
    if (fd == qa_target_fd && fd >= 0) {
        memset(status, 0, sizeof(*status));
        status->st_mode = S_IFCHR | 0600;
        status->st_rdev = makedev(90, 2 * qa_target_number);
        status->st_nlink = 1;
        status->st_size = qa_target_size(qa_target_number);
        return 0;
    }
    return fstat(fd, status);
}

static int qa_stat(const char *path, struct stat *status)
{
    char mapped[PATH_MAX];

    qa_map(path, mapped, sizeof(mapped));
    return stat(mapped, status);
}

static int qa_erase_ff(int fd, off_t start, unsigned length)
{
    static unsigned char blank[QA_PAGE] = {[0 ... QA_PAGE - 1] = 255};

    for (unsigned off = 0; off < length; off += QA_PAGE)
        if (pwrite(fd, blank, QA_PAGE, start + (off_t)off) != QA_PAGE)
            return -1;
    return 0;
}

static int qa_ioctl(int fd, unsigned long request, ...)
{
    va_list args;
    void *argument;

    va_start(args, request);
    argument = va_arg(args, void *);
    va_end(args);
    if (fd == qa_misc_fd) {
        qa_current_mtd = 3;
        if (request == MEMGETINFO) {
            struct mtd_info_user *info = argument;

            memset(info, 0, sizeof(*info));
            info->type = MTD_NANDFLASH;
            info->flags = MTD_WRITEABLE;
            info->size = QA_BYTES;
            info->writesize = QA_PAGE;
            info->erasesize = QA_BLOCK;
            return 0;
        }
        if (request == MEMGETBADBLOCK)
            return 0;
        if (request == ECCGETSTATS) {
            memset(argument, 0, sizeof(struct mtd_ecc_stats));
            return 0;
        }
        if (request == MEMERASE) {
            struct erase_info_user *erase = argument;

            qa_block = (int)(erase->start / QA_BLOCK);
            if (!strcmp(qa_fail(), "erase") && qa_block == qa_target()) {
                errno = EIO;
                return -1;
            }
            return 0;
        }
        errno = EINVAL;
        return -1;
    }
    if (fd == qa_target_fd) {
        qa_current_mtd = qa_target_number;
        if (request == MEMGETINFO) {
            struct mtd_info_user *info = argument;

            memset(info, 0, sizeof(*info));
            info->type = MTD_NANDFLASH;
            info->flags = MTD_WRITEABLE;
            info->size = qa_target_size(qa_target_number);
            info->writesize = QA_PAGE;
            info->erasesize = QA_BLOCK;
            return 0;
        }
        if (request == MEMGETBADBLOCK) {
            int64_t *position = argument;
            int bad_mtd = qa_env_int("RG_QA_BADBLOCK_MTD", -1);
            int bad_block = qa_env_int("RG_QA_BADBLOCK_BLOCK", -1);

            if (bad_mtd == qa_target_number &&
                (int)(*position / QA_BLOCK) == bad_block)
                return 1;
            return 0;
        }
        if (request == ECCGETSTATS) {
            memset(argument, 0, sizeof(struct mtd_ecc_stats));
            return 0;
        }
        if (request == MEMERASE) {
            struct erase_info_user *erase = argument;

            qa_block = (int)(erase->start / QA_BLOCK);
            if (!strcmp(qa_fail(), "erase") && qa_fail_mtd() == qa_target_number &&
                qa_block == qa_fail_block()) {
                errno = EIO;
                return -1;
            }
            if (qa_erase_ff(fd, (off_t)erase->start, erase->length)) {
                errno = EIO;
                return -1;
            }
            return 0;
        }
        errno = EINVAL;
        return -1;
    }
    return ioctl(fd, request, argument);
}

static ssize_t qa_pread(int fd, void *buffer, size_t length, off_t offset)
{
    if (fd == qa_target_fd) {
        /* The write path must never read back A firmware. */
        errno = EIO;
        return -1;
    }
    if (fd == qa_misc_fd) {
        qa_pread_calls++;
        if ((!strcmp(qa_fail(), "read") && qa_pread_calls > QA_COPIES) ||
            (!strcmp(qa_fail(), "readback") &&
             qa_pread_calls > QA_COPIES * 2)) {
            if ((int)(offset / QA_BLOCK) == qa_target()) {
                errno = EIO;
                return -1;
            }
        }
    }
    return pread(fd, buffer, length, offset);
}

static ssize_t qa_pwrite(int fd, const void *buffer, size_t length, off_t offset)
{
    if (fd == qa_target_fd) {
        qa_current_mtd = qa_target_number;
        qa_block = (int)(offset / QA_BLOCK);
        if (!strcmp(qa_fail(), "pwrite") && qa_fail_mtd() == qa_target_number &&
            qa_block == qa_fail_block()) {
            errno = EIO;
            return -1;
        }
    } else if (fd == qa_misc_fd) {
        qa_current_mtd = 3;
        qa_block = (int)(offset / QA_BLOCK);
        if (!strcmp(qa_fail(), "pwrite") && qa_block == qa_target()) {
            errno = EIO;
            return -1;
        }
    }
    return pwrite(fd, buffer, length, offset);
}

static long qa_syscall(long number, ...)
{
    if (number == SYS_sync) {
        if (!strcmp(qa_fail(), "sync")) {
            int fail = qa_current_mtd == 3 ? qa_block == qa_target() :
                                               qa_current_mtd == qa_fail_mtd();
            if (fail) {
                errno = EIO;
                return -1;
            }
        }
        return syscall(number);
    }
    errno = ENOSYS;
    return -1;
}

static int qa_glob(const char *pattern, int flags,
                   int (*error)(const char *, int), glob_t *result)
{
    char mapped[PATH_MAX];

    qa_map(pattern, mapped, sizeof(mapped));
    return glob(mapped, flags, error, result);
}

static int qa_lstat(const char *path, struct stat *status)
{
    char mapped[PATH_MAX];

    qa_map(path, mapped, sizeof(mapped));
    return lstat(mapped, status);
}

static ssize_t qa_readlink(const char *path, char *buffer, size_t size)
{
    static const char target[] = QA_LOCK_PATH;

    if (!strcmp(path, "/proc/self/fd/9")) {
        if (size == 0)
            return -1;
        if (sizeof(target) > size) {
            memcpy(buffer, target, size);
            return (ssize_t)size;
        }
        memcpy(buffer, target, sizeof(target));
        return (ssize_t)(sizeof(target) - 1);
    }
    return readlink(path, buffer, size);
}

static uid_t qa_geteuid(void)
{
    return 0;
}

static char *qa_getcwd(char *buffer, size_t size)
{
    if (size < sizeof(QA_CWD)) {
        errno = ERANGE;
        return NULL;
    }
    memcpy(buffer, QA_CWD, sizeof(QA_CWD));
    return buffer;
}

static int qa_fcntl(int fd, int command, ...)
{
    va_list args;
    int argument = 0;

    va_start(args, command);
    argument = va_arg(args, int);
    va_end(args);
    if (command == F_SETLEASE && qa_is_source(fd))
        return 0;
    return fcntl(fd, command, argument);
}

#define open qa_open
#define close qa_close
#define fstat qa_fstat
#define stat(path, result) qa_stat((path), (result))
#define ioctl qa_ioctl
#define pread qa_pread
#define pwrite qa_pwrite
#define syscall qa_syscall
#define glob qa_glob
#define lstat qa_lstat
#define readlink qa_readlink
#define geteuid qa_geteuid
#define getcwd qa_getcwd
#define fcntl qa_fcntl

#include "../firmware/stock/install.c"
