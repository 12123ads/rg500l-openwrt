// SPDX-License-Identifier: GPL-2.0-only
/* Destructive to simulated NAND only. Never included in device images. */
#include "common.h"

static void detach(int ctrl)
{
    int id=0;
    sync();
    CHECK(!ioctl(ctrl,UBI_IOCDET,&id));
}

static void create(int id,const char *name,int blocks)
{
    struct ubi_mkvol_req req={.vol_id=id,.alignment=1,.bytes=(long long)blocks*253952,
        .vol_type=UBI_DYNAMIC_VOLUME,.name_len=strlen(name)};
    strcpy(req.name,name);
    int fd=open("/dev/ubi0",O_RDWR);
    CHECK(fd>=0);
    CHECK(!ioctl(fd,UBI_IOCMKVOL,&req));
    close(fd);
}
static void check_config(const char *want)
{
    CHECK(!strcmp(get("/merged/network"),want));
    CHECK(!strcmp(get("/base/network"),"factory\n"));
}
/* Interrupt an atomic LEB replacement by closing the writer between pages.
 * This covers a dying updater, not a power cut on the physical controller. */
static void check_interruption(int ctrl)
{
    static unsigned char original[8192], replacement[8192], actual[8192];
    struct ubi_leb_change_req req = { .lnum = 0, .bytes = sizeof(original), .dtype = 3 };
    memset(original, 0x35, sizeof(original));
    memset(replacement, 0x68, sizeof(replacement));
    for (int i=0; i<3; i++) {
        const unsigned char *data = i ? replacement : original;
        size_t length = i == 1 ? 4096 : sizeof(original);
        int fd = open("/dev/ubi0_0", O_RDWR);
        CHECK(fd>=0 && !ioctl(fd, UBI_IOCEBCH, &req));
        CHECK(write(fd,data,length)==(ssize_t)length);
        CHECK(!close(fd));
        detach(ctrl);
        attach(ctrl);
        fd = open("/dev/ubi0_0", O_RDONLY);
        CHECK(fd>=0 && read(fd,actual,sizeof(actual))==(ssize_t)sizeof(actual));
        CHECK(!memcmp(actual, i==2 ? replacement : original, sizeof(actual)));
        CHECK(!close(fd));
        mount_config();
        check_config("changed\n");
        unmount_config();
    }
    puts("RG-NAND interrupted LEB replacement and retry OK");
}

int main(void)
{
    setvbuf(stdout,NULL,_IONBF,0);
    if (getpid()!=1) return 1;
    CHECK(!mount("devtmpfs","/dev","devtmpfs",0,NULL));
    CHECK(!mount("proc","/proc","proc",0,NULL));
    CHECK(!mount("sysfs","/sys","sysfs",0,NULL));
    CHECK(!strcmp(get("/proc/device-tree/model"),"linux,dummy-virt"));
    CHECK(strstr(get("/proc/cmdline"),"rgtest=nandsim"));
    printf("RG-NAND device %s",get("/sys/class/mtd/mtd0/name"));
    CHECK(strstr(get("/sys/class/mtd/mtd0/name"),"NAND simulator"));
    CHECK(atoi(get("/sys/class/mtd/mtd0/writesize"))==4096);
    CHECK(atoi(get("/sys/class/mtd/mtd0/erasesize"))==262144);
    int ctrl=open("/dev/ubi_ctrl",O_RDWR);
    CHECK(ctrl>=0);
    attach(ctrl);
    CHECK(atoi(get("/sys/class/ubi/ubi0/eraseblock_size"))==253952);
    create(0,"rootfs",16);
    create(1,"rootfs_data",84);
    mount_config();
    check_config("factory\n");
    int fd=open("/merged/network",O_WRONLY|O_TRUNC);
    CHECK(fd>=0);
    CHECK(write(fd,"changed\n",8)==8);
    CHECK(!fsync(fd));
    close(fd);
    unmount_config();
    detach(ctrl);
    attach(ctrl);
    mount_config();
    check_config("changed\n");
    puts("RG-NAND copy-up and reattach OK");
    fd=open("/merged/full",O_CREAT|O_TRUNC|O_WRONLY,0600);
    CHECK(fd>=0);
    unsigned char page[4096];
    unsigned int x=1;
    int full=0;
    for (int i=0; i<6144; i++) {
        for (size_t j=0; j<sizeof(page); j++) {
            x ^= x << 13; x ^= x >> 17; x ^= x << 5;
            page[j]=(unsigned char)x;
        }
        if (write(fd,page,sizeof(page))<0 || (!(i%256) && fsync(fd))) {
            CHECK(errno==ENOSPC);
            full=1;
            break;
        }
    }
    close(fd);
    CHECK(full);
    check_config("changed\n");
    CHECK(!unlink("/merged/full"));
    unmount_config();
    detach(ctrl);
    attach(ctrl);
    mount_config();
    check_config("changed\n");
    puts("RG-NAND ENOSPC recovery OK");
    unmount_config();
    check_interruption(ctrl);
    int dev=open("/dev/ubi0",O_RDWR),id=1;
    CHECK(dev>=0 && !ioctl(dev,UBI_IOCRMVOL,&id));
    close(dev);
    create(1,"rootfs_data",84);
    mount_config();
    check_config("factory\n");
    puts("RG-NAND overlay reset OK");
    unmount_config();
    detach(ctrl);
    done(1);
}
