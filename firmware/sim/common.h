// SPDX-License-Identifier: GPL-2.0-only
#pragma once
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <mtd/ubi-user.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <unistd.h>

static void done(int ok)
{
    puts(ok ? "RG-NAND PASS" : "RG-NAND FAIL");
    reboot(RB_POWER_OFF);
    _exit(1);
}
#define CHECK(x) do { if (!(x)) { perror(#x); done(0); } } while (0)

static const char *get(const char *path)
{
    static char buf[512];
    int fd=open(path,O_RDONLY);
    CHECK(fd>=0);
    ssize_t len=read(fd,buf,sizeof(buf)-1);
    CHECK(len>0);
    buf[len]=0;
    close(fd);
    return buf;
}
static void attach(int ctrl)
{
    /* UBI computes the reserve on the master. Our simulator has only the
     * 1024 PEBs of one slot, while the board has 4096 PEBs at 20 per 1024. */
    enum { reserve = 4 * 20 };
    struct ubi_attach_req req={.mtd_num=0,.ubi_num=0,.vid_hdr_offset=4096,
                               .max_beb_per1024=reserve};
    CHECK(ioctl(ctrl,UBI_IOCATT,&req)==0);
    CHECK(atoi(get("/sys/class/ubi/ubi0/reserved_for_bad"))==reserve);
}
static inline void mount_config(void)
{
    CHECK(!mount("ubi0:rootfs_data","/data","ubifs",0,NULL));
    if (mkdir("/data/upper",0755)) CHECK(errno==EEXIST);
    if (mkdir("/data/work",0755)) CHECK(errno==EEXIST);
    CHECK(!mount("overlay","/merged","overlay",0,
        "lowerdir=/base,upperdir=/data/upper,workdir=/data/work"));
}
static inline void unmount_config(void)
{
    CHECK(!umount("/merged"));
    CHECK(!umount("/data"));
}
