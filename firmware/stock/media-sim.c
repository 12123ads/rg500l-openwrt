// SPDX-License-Identifier: GPL-2.0-only
/* QEMU-only acceptance of an AB256 image. The input virtio disk is read-only. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <mtd/mtd-user.h>
#include <mtd/ubi-user.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <unistd.h>

#define CHECK(c) do { if (!(c)) { dprintf(2,"STOCK-MEDIA STOP %d errno=%d\n",__LINE__,errno); _exit(1); } } while (0)
enum { PAGE=4096, PEB=262144, LEB=253952, PEBS=1024 };
static unsigned char block[PEB], erased[PAGE];

static int value(const char *path)
{
    char buf[64], *end;
    int fd=open(path,O_RDONLY|O_NOFOLLOW);
    CHECK(fd>=0);
    ssize_t n=read(fd,buf,sizeof(buf)-1);
    CHECK(n>0 && !close(fd));
    buf[n]=0;
    long v=strtol(buf,&end,10);
    CHECK(end==buf+n-1 && *end=='\n' && v>=0 && v<=0x7fffffff);
    return (int)v;
}

static void text_length(const char *path,const char *expected,size_t size)
{
    char buf[96];
    int fd=open(path,O_RDONLY|O_NOFOLLOW);
    CHECK(fd>=0);
    ssize_t n=read(fd,buf,sizeof(buf));
    CHECK(n==(ssize_t)size && !memcmp(buf,expected,size) && !close(fd));
}
#define text(path,literal) text_length(path,literal,sizeof(literal)-1)

static void root_filesystem(void)
{
    struct ubi_blkcreate_req request = {0};
    struct statvfs fs;
    int volume = open("/dev/ubi0_0", O_RDONLY | O_NOFOLLOW);
    CHECK(volume >= 0);
    CHECK(!ioctl(volume, UBI_IOCVOLCRBLK, &request) || errno == EEXIST);
    CHECK(!mount("/dev/ubiblock0_0", "/stock-root", "squashfs", MS_RDONLY | MS_NODEV, NULL));
    CHECK(!statvfs("/stock-root", &fs) && (fs.f_flag & ST_RDONLY));
    text("/stock-root/etc/rg500l-stock/slot", RG_SLOT "\n");
    pid_t child = fork();
    CHECK(child >= 0);
    if (!child) {
        CHECK(!chroot("/stock-root") && !chdir("/"));
        execl("/bin/sh", "sh", "-c",
              "test -x /sbin/init && test -x /usr/libexec/rg-stock-trial", (char *)NULL);
        _exit(127);
    }
    int status;
    CHECK(waitpid(child, &status, 0) == child && WIFEXITED(status) && !WEXITSTATUS(status));
    CHECK(!umount("/stock-root") && !ioctl(volume, UBI_IOCVOLRMBLK) && !close(volume));
    puts("STOCK-MEDIA root PASS");
}

static void configuration(void)
{
    CHECK(!mount("ubi0:rootfs_data","/overlay","ubifs",MS_NODEV|MS_NOSUID,NULL));
    struct statvfs fs;
    CHECK(!statvfs("/overlay",&fs) && fs.f_blocks>0 && fs.f_bavail>0);
    CHECK((uint64_t)fs.f_blocks*fs.f_frsize <= (uint64_t)value("/sys/class/ubi/ubi0_1/reserved_ebs")*LEB);
    int fd=open("/overlay/stock-probe",O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600);
    CHECK(fd>=0 && write(fd,"stock618\n",9)==9 && !fsync(fd) && !close(fd));
    CHECK(!umount("/overlay"));
    CHECK(!mount("ubi0:rootfs_data","/overlay","ubifs",MS_NODEV|MS_NOSUID,NULL));
    text("/overlay/stock-probe","stock618\n");
    CHECK(!unlink("/overlay/stock-probe"));
    fd=open("/overlay",O_RDONLY|O_DIRECTORY);
    CHECK(fd>=0 && !fsync(fd) && !close(fd));
    printf("STOCK-MEDIA config_bytes=%llu available_bytes=%llu\n",
           (unsigned long long)fs.f_blocks*fs.f_frsize,
           (unsigned long long)fs.f_bavail*fs.f_frsize);
    CHECK(!umount("/overlay"));
}

int main(void)
{
    CHECK(getpid()==1 && geteuid()==0);
    CHECK(!mount("devtmpfs","/dev","devtmpfs",0,NULL));
    CHECK(!mount("proc","/proc","proc",0,NULL));
    CHECK(!mount("sysfs","/sys","sysfs",0,NULL));
    text("/proc/device-tree/model","linux,dummy-virt\0");
    char cmd[2048];
    int fd=open("/proc/cmdline",O_RDONLY);
    CHECK(fd>=0);
    ssize_t n=read(fd,cmd,sizeof(cmd)-1);
    CHECK(n>0 && !close(fd));
    cmd[n]=0;
    CHECK(strstr(cmd,"rgtest=stockmedia") && strstr(cmd,"nandsim.parts=1024"));
    text("/sys/class/mtd/mtd0/name","NAND simulator partition 0\n");
    CHECK(value("/sys/class/mtd/mtd0/size")==PEBS*PEB);
    CHECK(value("/sys/class/mtd/mtd0/writesize")==PAGE);
    CHECK(value("/sys/class/mtd/mtd0/erasesize")==PEB);
    int disk=open("/dev/vda",O_RDONLY|O_NOFOLLOW);
    uint64_t bytes;
    CHECK(disk>=0 && !ioctl(disk,BLKGETSIZE64,&bytes) && bytes==(uint64_t)PEBS*PEB);
    int nand=open("/dev/mtd0",O_RDWR|O_NOFOLLOW);
    CHECK(nand>=0);
    memset(erased,255,sizeof(erased));
    for (int off=0;off<PEBS*PEB;off+=PEB) {
        CHECK(pread(disk,block,PEB,off)==PEB);
        for (int page=0;page<PEB;page+=PAGE)
            if (memcmp(block+page,erased,PAGE))
                CHECK(pwrite(nand,block+page,PAGE,off+page)==PAGE);
    }
    CHECK(!close(nand) && !close(disk));
    CHECK(!mkdir("/overlay",0700));
    CHECK(!mkdir("/stock-root",0700));
    struct utsname version;
    CHECK(!uname(&version));
    printf("STOCK-MEDIA kernel=%s\n",version.release);
    const int limits[]={2,20};
    for (unsigned i=0;i<2;i++) {
        int ctrl=open("/dev/ubi_ctrl",O_RDWR|O_NOFOLLOW);
        struct ubi_attach_req req={.mtd_num=0,.ubi_num=0,.vid_hdr_offset=PAGE,
                                   .max_beb_per1024=limits[i]};
        CHECK(ctrl>=0 && !ioctl(ctrl,UBI_IOCATT,&req));
        text("/sys/class/ubi/ubi0_0/name","rootfs\n");
        text("/sys/class/ubi/ubi0_1/name","rootfs_data\n");
        CHECK(value("/sys/class/ubi/ubi0/mtd_num")==0);
        CHECK(value("/sys/class/ubi/ubi0/volumes_count")==2);
        CHECK(value("/sys/class/ubi/ubi0_0/reserved_ebs")==RG_ROOT_LEBS);
        CHECK(value("/sys/class/ubi/ubi0_1/reserved_ebs")==RG_DATA_LEBS);
        CHECK(value("/sys/class/ubi/ubi0/reserved_for_bad")==4*limits[i]);
        CHECK(value("/sys/class/ubi/ubi0/ro_mode")==0);
        CHECK(value("/sys/class/ubi/ubi0_0/corrupted")==0);
        root_filesystem();
        configuration();
        int number=0;
        CHECK(!ioctl(ctrl,UBI_IOCDET,&number) && !close(ctrl));
        printf("STOCK-MEDIA BEB=%d PASS\n",limits[i]);
    }
    puts("STOCK-MEDIA PASS");
    fflush(stdout);
    CHECK(!reboot(RB_POWER_OFF));
    return 0;
}
