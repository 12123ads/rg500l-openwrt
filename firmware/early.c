// SPDX-License-Identifier: GPL-2.0-only
/* Boot only an authenticated squashfs. The expected digest resides inside
 * the LK-signed kernel, independent of the detached MediaTek signature. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <mbedtls/sha256.h>
#include <mtd/ubi-user.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <unistd.h>

static void halt_boot(const char *why)
{
    dprintf(2,"RG500L-ROOT rejected %s (errno %d)\n",why,errno);
    sleep(2);
    reboot(RB_AUTOBOOT);
    _exit(1);
}

#define CHECK(expr) do { if (!(expr)) halt_boot(#expr); } while (0)
static void read_text(const char *path, char *buf, size_t len)
{
    int fd = open(path,O_RDONLY | O_CLOEXEC);
    CHECK(fd >= 0);
    ssize_t n = read(fd,buf,len-1);
    CHECK(n>0 && n<(ssize_t)len-1);
    buf[n]=0;
    buf[strcspn(buf,"\n")]=0;
    close(fd);
}
static void expect(const char *path,const char *value)
{
    char buf[256];
    read_text(path,buf,sizeof(buf));
    if (strcmp(buf,value)) halt_boot(path);
}
static void wait_path(const char *path)
{
    for (int i=0;i<80;i++) {
        if (!access(path,F_OK)) return;
        usleep(50000);
    }
    halt_boot(path);
}
static void hash_volume(const char *path)
{
    unsigned char digest[32];
    char hex[65];
    static unsigned char buf[65536];
    mbedtls_sha256_context ctx;
    int fd=open(path,O_RDONLY|O_CLOEXEC);
    CHECK(fd>=0);
    mbedtls_sha256_init(&ctx);
    CHECK(!mbedtls_sha256_starts(&ctx,0));
    size_t bytes=0;
    for (;;) {
        ssize_t r=read(fd,buf,sizeof(buf));
        if (r<0 && errno==EINTR) continue;
        CHECK(r>=0);
        if (!r) break;
        bytes+=r;
        CHECK(bytes<=ROOT_BYTES);
        CHECK(!mbedtls_sha256_update(&ctx,buf,r));
    }
    CHECK(bytes==ROOT_BYTES);
    CHECK(!mbedtls_sha256_finish(&ctx,digest));
    mbedtls_sha256_free(&ctx);
    close(fd);
    for (int i=0;i<32;i++) sprintf(hex+i*2,"%02x",digest[i]);
    CHECK(!strcmp(hex,ROOT_DIGEST));
}

static void attach_readonly(int slot)
{
    const int index=slot=='a'?29:42;
    char path[128];
    snprintf(path,sizeof(path),"/sys/class/mtd/mtd%d/name",index);
    wait_path(path);
    expect(path,slot=='a'?"rootfs_a":"rootfs_b");
    snprintf(path,sizeof(path),"/sys/class/mtd/mtd%d/offset",index);
    expect(path,slot=='a'?"325058560":"734003200");
    snprintf(path,sizeof(path),"/sys/class/mtd/mtd%d/size",index);
    expect(path,"268435456");
    snprintf(path,sizeof(path),"/sys/class/mtd/mtd%d/flags",index);
    char flags[64];
    read_text(path,flags,sizeof(flags));
    CHECK(!(strtoul(flags,NULL,0)&0x400)); /* MTD_WRITEABLE */
    if (access("/sys/class/ubi/ubi0/mtd_num",F_OK)) {
        struct ubi_attach_req req={.mtd_num=index,.ubi_num=0,.vid_hdr_offset=4096};
        wait_path("/dev/ubi_ctrl");
        int ctrl=open("/dev/ubi_ctrl",O_RDWR|O_CLOEXEC);
        CHECK(ctrl>=0);
        CHECK(!ioctl(ctrl,UBI_IOCATT,&req));
        close(ctrl);
    }
    expect("/sys/class/ubi/ubi0/mtd_num",slot=='a'?"29":"42");
    expect("/sys/class/ubi/ubi0/ro_mode","1");
    expect("/sys/class/ubi/ubi0_0/name","rootfs");
    expect("/sys/class/ubi/ubi0/eraseblock_size","253952");
    if (access("/dev/ubiblock0_0",F_OK)) {
        struct ubi_blkcreate_req create={0};
        wait_path("/dev/ubi0_0");
        int vol=open("/dev/ubi0_0",O_RDONLY|O_CLOEXEC);
        CHECK(vol>=0);
        CHECK(!ioctl(vol,UBI_IOCVOLCRBLK,&create));
        close(vol);
    }
}
int main(void)
{
    if (getpid()!=1) return 1;
    CHECK(!mount("devtmpfs","/dev","devtmpfs",0,NULL));
    CHECK(!mount("proc","/proc","proc",0,NULL));
    CHECK(!mount("sysfs","/sys","sysfs",0,NULL));
    char cmd[4096],model[256];
    read_text("/proc/cmdline",cmd,sizeof(cmd));
    read_text("/proc/device-tree/model",model,sizeof(model));
    int qemu=0,slot=0,ubi=-1;
    for (char *p=strtok(cmd," ");p;p=strtok(NULL," ")) {
        if (!strcmp(p,"rgtest=qemu")) qemu=1;
        if (!strncmp(p,"bootslot=",9)) {
            CHECK(!slot && (p[9]=='a'||p[9]=='b') && !p[10]);
            slot=p[9];
        }
        if (!strncmp(p,"ubi.mtd=",8)) {
            CHECK(ubi==-1);
            if (!strcmp(p+8,"29")) ubi=29;
            else if (!strcmp(p+8,"42")) ubi=42;
            else halt_boot("invalid UBI root");
        }
    }
    const char *device="/dev/ubiblock0_0";
    if (qemu) {
        CHECK(!strcmp(model,"linux,dummy-virt"));
        device="/dev/vda";
    } else {
        expect("/proc/device-tree/compatible","cyber,rg500l-eu-aa");
        CHECK(slot=='a'); /* Read-only first install stays unconfirmed. */
        CHECK(ubi==-1 || ubi==29);
        attach_readonly(slot);
    }
    wait_path(device);
    hash_volume(device);
    if (!qemu) expect("/sys/class/mtd/mtd29/ecc_failures","0");
    CHECK(!mount(device,"/rom","squashfs",MS_RDONLY|MS_NODEV,NULL));
    CHECK(!mount("tmpfs","/ram","tmpfs",MS_NOSUID,"size=96m"));
    CHECK(!mkdir("/ram/upper",0755) && !mkdir("/ram/work",0755));
    CHECK(!mount("overlay","/new","overlay",0,"lowerdir=/rom,upperdir=/ram/upper,workdir=/ram/work"));
    CHECK(!access("/new/sbin/init",X_OK));
    CHECK(!access("/new/etc/rg500l-trial",F_OK));
    if (mkdir("/new/rom",0755)) CHECK(errno==EEXIST);
    if (mkdir("/new/overlay",0755)) CHECK(errno==EEXIST);
    CHECK(!mount("/rom","/new/rom",NULL,MS_MOVE,NULL));
    CHECK(!mount("/ram","/new/overlay",NULL,MS_MOVE,NULL));
    puts("RG500L-ROOT verified squashfs, RAM overlay");
    fflush(stdout);
    CHECK(!umount("/proc") && !umount("/sys") && !umount("/dev"));
    setenv("INITRAMFS","1",1);
    setenv("PATH","/sbin:/bin:/usr/sbin:/usr/bin",1);
    execl("/bin/busybox","busybox","switch_root","/new","/sbin/init",(char *)NULL);
    halt_boot("switch_root");
}
