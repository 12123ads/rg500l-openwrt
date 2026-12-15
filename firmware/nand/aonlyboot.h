/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG_AONLYBOOT_H
#define RG_AONLYBOOT_H

#include <fcntl.h>
#include <linux/loop.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <unistd.h>

/* Caller waits for /dev/loop0. The mount pins the read-only backing inode
 * across switch_root, then releases it automatically at the final unmount. */
static int mount_bridge_root(const char *source, const char *target)
{
    struct loop_config config = {0};
    int backing = open(source, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (backing < 0)
        return -1;
    int loop = open("/dev/loop0", O_RDONLY | O_CLOEXEC);
    if (loop < 0) {
        close(backing);
        return -1;
    }
    config.fd = backing;
    config.info.lo_flags = LO_FLAGS_READ_ONLY | LO_FLAGS_AUTOCLEAR;
    int result = ioctl(loop, LOOP_CONFIGURE, &config);
    if (!result)
        result = mount("/dev/loop0", target, "squashfs", MS_RDONLY | MS_NODEV, NULL);
    int closed = close(loop);
    if (close(backing) || closed)
        return -1;
    return result;
}

#endif
