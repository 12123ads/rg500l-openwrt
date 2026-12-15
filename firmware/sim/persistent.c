// SPDX-License-Identifier: GPL-2.0-only
/* Auxiliary rdinit for QEMU only. Leave mounting /overlay to OpenWrt. */
#include "medium.h"

int main(void)
{
    if (getpid()!=1) return 1;
    setvbuf(stdout,NULL,_IONBF,0);
    CHECK(!mount("devtmpfs","/dev","devtmpfs",0,NULL));
    CHECK(!mount("proc","/proc","proc",0,NULL));
    CHECK(!mount("sysfs","/sys","sysfs",0,NULL));
    CHECK(!strcmp(get("/proc/device-tree/model"),"linux,dummy-virt"));
    CHECK(strstr(get("/proc/cmdline")," rgtest=qemu rdinit=/persist "));
    CHECK(!strcmp(get("/sys/class/mtd/mtd0/name"),"NAND simulator partition 0\n"));
    CHECK(access("/sys/class/mtd/mtd1",F_OK)<0 && errno==ENOENT);
    int disk=open("/dev/vda",O_RDONLY), nand=open("/dev/mtd0",O_RDWR);
    attach_image(disk,nand);
    CHECK(!close(disk) && !close(nand));
    CHECK(!mount("/dev/ubiblock0_0","/new","squashfs",MS_RDONLY|MS_NODEV,NULL));
    CHECK(!strcmp(get("/new/etc/rg500l-trial"),"RAM\n"));
    CHECK(!access("/new/sbin/init",X_OK) && !access("/new/sbin/mount_root",X_OK));
    CHECK(!umount("/proc") && !umount("/sys") && !umount("/dev"));
    /* Setting INITRAMFS would bypass the standard 80_mount_root hook. */
    CHECK(!unsetenv("INITRAMFS") && !setenv("PATH","/sbin:/bin:/usr/sbin:/usr/bin",1));
    puts("RG-PERSIST verified logical root, starting OpenWrt preinit");
    execl("/bin/busybox","busybox","switch_root","/new","/sbin/init",(char *)NULL);
    CHECK(0);
}
