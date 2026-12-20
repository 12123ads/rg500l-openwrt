// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include "abmedium.h"
#include <linux/if.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#define VIRTUAL_INIT
#include "abvirtual.c"

static void attach_flash(void)
{
    for (int i=0;i<50 && access("/dev/vda",R_OK);i++) usleep(100000);
    virtual_disk();
    CHECK(access("/sys/class/mtd/mtd0",F_OK)<0 && errno==ENOENT);
    int fd=open("/sim.ko",O_RDONLY|O_NOFOLLOW);
    CHECK(fd>=0 && !syscall(SYS_finit_module,fd,NAND_ARGS,0) && !close(fd));
}

static void bind_ro(const char *src,const char *dst)
{
    CHECK(!mount(src,dst,NULL,MS_BIND,NULL));
    CHECK(!mount(NULL,dst,NULL,MS_BIND|MS_REMOUNT|MS_RDONLY,NULL));
}

static void attach_root(int create_block);

#if INITIAL
#define OLD_SYSTEM "/rw/upper/etc/config/system"
#define OLD_KEYS "/rw/upper/etc/dropbear/authorized_keys"
#define OLD_UCI "config system\n\toption hostname 'RG500L-OLD-SENTINEL'\n"
#define OLD_KEY "# OLD-KEY-SENTINEL\n"

static void marker(const char *path,const char *value)
{
    int fd=open(path,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600);
    CHECK(fd>=0 && write(fd,value,strlen(value))==(ssize_t)strlen(value) &&
          !fsync(fd) && !close(fd));
}

/* Populate only the disposable A overlay. No old user data, keys or
 * credentials enter the initrd. Read both files after an actual unmount. */
static void old_overlay(void)
{
    CHECK(ACTIVE==0);
    attach_root(0);
    CHECK(!mount("ubi0:rootfs_data","/rw","ubifs",MS_NODEV|MS_NOSUID,NULL));
    CHECK(!mkdir("/rw/upper/etc",0755));
    CHECK(!mkdir("/rw/upper/etc/config",0755));
    CHECK(!mkdir("/rw/upper/etc/dropbear",0700));
    marker(OLD_SYSTEM,OLD_UCI);
    marker(OLD_KEYS,OLD_KEY);
    CHECK(!umount("/rw"));
    CHECK(!mount("ubi0:rootfs_data","/rw","ubifs",MS_RDONLY|MS_NODEV|MS_NOSUID,NULL));
    expect(OLD_SYSTEM,OLD_UCI);
    expect(OLD_KEYS,OLD_KEY);
    CHECK(!umount("/rw"));
    int ctrl=open("/dev/ubi_ctrl",O_RDWR|O_NOFOLLOW);
    int32_t unit=0;
    CHECK(ctrl>=0 && !ioctl(ctrl,UBI_IOCDET,&unit) && !close(ctrl));
    CHECK(access("/sys/class/ubi/ubi0",F_OK)<0 && errno==ENOENT);
}

/* The authenticated B input is a factory-format template. Before testing
 * the new A, let Linux do the initial B autoresize with the old bad-block
 * reserve. Neither the release manager nor the boot verifier sees a
 * special case for an uninitialized B. */
static void prepare_old_b(void)
{
    unsigned slot=1,id=ids[slot][0];
    const struct piece *root=&parts[slot][0];
    CHECK(root->bytes==125*BLOCK && sizes[id]==1024);
    int fd=nand(id,O_RDWR);
    digest(fd,root->bytes,root->sha,0);
    /* Model the erased EC-only blocks left by formatting a physical MTD. */
    CHECK(pread(fd,buf,PAGE,0)==PAGE && !memcmp(buf,"UBI#\x01",5));
    for (unsigned pos=root->bytes;pos<1024*BLOCK;pos+=BLOCK)
        CHECK(pwrite(fd,buf,PAGE,pos)==PAGE);
    close_nand(fd);
    int ctrl=open("/dev/ubi_ctrl",O_RDWR|O_NOFOLLOW);
    struct ubi_attach_req req={.mtd_num=id,.ubi_num=0,.vid_hdr_offset=PAGE,.max_beb_per1024=2};
    CHECK(ctrl>=0 && !ioctl(ctrl,UBI_IOCATT,&req));
    number("/sys/class/ubi/ubi0/mtd_num",id);
    number("/sys/class/ubi/ubi0/reserved_for_bad",8);
    number("/sys/class/ubi/ubi0_0/reserved_ebs",123);
    number("/sys/class/ubi/ubi0_1/reserved_ebs",889);
    fd=open("/dev/ubi0_0",O_RDONLY|O_NOFOLLOW);
    CHECK(fd>=0);
    digest(fd,123*LEB,roots[slot],1);
    CHECK(!close(fd));
    sync();
    int32_t unit=0;
    CHECK(!ioctl(ctrl,UBI_IOCDET,&unit) && !close(ctrl));
    fd=nand(id,O_RDONLY);
    unsigned char sum[32];
    mbedtls_sha256_context ctx;
    mbedtls_sha256_init(&ctx);
    CHECK(!mbedtls_sha256_starts(&ctx,0));
    for (unsigned i=0;i<sizes[id];i++) {
        CHECK(read(fd,buf,BLOCK)==BLOCK);
        CHECK(!mbedtls_sha256_update(&ctx,buf,BLOCK));
    }
    CHECK(!mbedtls_sha256_finish(&ctx,sum));
    mbedtls_sha256_free(&ctx);
    close_nand(fd);
    printf("ABCYCLE OLD-B-MEDIA ");
    for (unsigned i=0;i<sizeof(sum);i++) printf("%02x",sum[i]);
    puts("");
}

static void provision(void)
{
    CHECK(N(pinned)==26 && N(offsets)==26);
    unsigned end=0;
    for (unsigned i=0;i<N(pinned);i++) {
        const struct piece *p=&pinned[i];
        unsigned pos=offsets[i],base;
        CHECK(pos>=end && !(pos%BLOCK) && p->bytes && !(p->bytes%BLOCK));
        int fd=virtual_range(pos,p->bytes,&base,O_RDWR);
        int in=input(p);
        for (unsigned k=0;k<p->bytes;k+=BLOCK) {
            erase(fd,base+k);
            CHECK(read(in,buf,BLOCK)==BLOCK);
            for (unsigned j=0;j<BLOCK;j+=PAGE)
                if (memcmp(buf+j,blank,PAGE))
                    CHECK(pwrite(fd,buf+j,PAGE,base+k+j)==PAGE);
        }
        close_nand(fd);
        CHECK(!close(in));
        end=pos+p->bytes;
    }
#ifndef FACTORY_OTA
    CHECK(program(-1,0,-1,parts[0]));
    old_overlay();
#endif
    for (int i=0;i<2;i++) CHECK(program(-1,i,-1,parts[i]));
#ifndef FACTORY_OTA
    prepare_old_b();
#endif
    control(NULL,transitions[0]);
}
#endif

static void select_slot(void)
{
    unsigned char h[4][32],next[8];
    int fd=nand(MISC,O_RDONLY);
    for (int i=0;i<4;i++) {
        CHECK(pread(fd,h[i],32,i*BLOCK+HEAD)==32);
        if (memcmp(h[i],prefix,8) || memcmp(h[i],h[0],32)) {
            puts("ABCYCLE CONFLICT");
            reboot(RB_POWER_OFF);
            _exit(1);
        }
    }
    close_nand(fd);
    memcpy(next,transitions[1],8);
    CHECK(next[4*ACTIVE]==15 && next[4*(1-ACTIVE)]==14);
    int inject_count=!strcmp(FAULT,"peer3") || !strcmp(FAULT,"peer4");
    if (inject_count)
        next[4*(1-ACTIVE)+1]=FAULT[4]-'0';
    if (memcmp(next,transitions[0],8)) control(transitions[0],next);
    control(next,NULL);
    if (inject_count) printf("ABCYCLE CUT %s\n",FAULT);
}

extern void scan_a(int fd);
extern void scan_b(int fd);

static void verify_piece(unsigned i)
{
    const struct piece *p=&parts[ACTIVE][i];
    unsigned id=ids[ACTIVE][i],capacity=sizes[id]*BLOCK;
    int fd=nand(id,O_RDONLY);
    CHECK(p->bytes && p->bytes<=capacity);
    digest(fd,p->bytes,p->sha,0);
    for (unsigned k=p->bytes;k<capacity;) {
        unsigned n=capacity-k<PAGE?capacity-k:PAGE;
        CHECK(read(fd,buf,n)==n && !memcmp(buf,blank,n));
        k+=n;
    }
    close_nand(fd);
}

static void attach_root(int create_block)
{
    unsigned id=ids[ACTIVE][0];
    int raw=nand(id,O_RDONLY);
    (ACTIVE?scan_b:scan_a)(raw);
    close_nand(raw);
    int ctrl=open("/dev/ubi_ctrl",O_RDWR|O_NOFOLLOW);
    struct ubi_attach_req req={.mtd_num=id,.ubi_num=0,.vid_hdr_offset=PAGE,.max_beb_per1024=20};
    CHECK(ctrl>=0 && !ioctl(ctrl,UBI_IOCATT,&req) && !close(ctrl));
    number("/sys/class/ubi/ubi0/mtd_num",id);
    number("/sys/class/ubi/ubi0/reserved_for_bad",80);
    number("/sys/class/ubi/ubi0/bad_peb_count",0);
    number("/sys/class/ubi/ubi0_0/reserved_ebs",ROOT_LEBS);
    number("/sys/class/ubi/ubi0_1/reserved_ebs",940-ROOT_LEBS);
    for (int i=0;i<2;i++) {
        char path[80];
        snprintf(path,sizeof(path),"/sys/class/ubi/ubi0_%d/corrupted",i);
        number(path,0);
        snprintf(path,sizeof(path),"/sys/class/ubi/ubi0_%d/upd_marker",i);
        number(path,0);
    }
    int fd=open("/dev/ubi0_0",O_RDONLY|O_NOFOLLOW);
    CHECK(fd>=0);
    digest(fd,ROOT_LEBS*LEB,roots[ACTIVE],1);
    struct ubi_blkcreate_req create={0};
    if (create_block)
        CHECK(!ioctl(fd,UBI_IOCVOLCRBLK,&create) || errno==EEXIST);
    CHECK(!close(fd));
}

int main(void)
{
    setvbuf(stdout,NULL,_IONBF,0);
    CHECK(ACTIVE==0 || ACTIVE==1);
    board(attach_flash);
#if INITIAL
    provision();
#endif
    select_slot();
    verify_piece(1);
    verify_piece(2);
    printf("ABCYCLE BOOT %c\n",'a'+ACTIVE);
    if (ROOT_LEBS==123) {
        CHECK(ACTIVE==1);
        verify_piece(0);
        puts("ABCYCLE OLD-B");
        reboot(RB_POWER_OFF);
        _exit(1);
    }
    CHECK(ROOT_LEBS>=24 && ROOT_LEBS<=32);
    if (!strcmp(FAULT,"table")) {
        CHECK(!transitions[1][ACTIVE*4+2]);
        int fd=nand(ids[ACTIVE][0],O_RDWR);
        erase(fd,BLOCK);
        close_nand(fd);
        sync();
        puts("ABCYCLE CUT table");
    }
    attach_root(1);
    CHECK(strcmp(FAULT,"table"));
    CHECK(!mount("/dev/ubiblock0_0","/base","squashfs",MS_RDONLY|MS_NODEV,NULL));
    /* Match fstools' noatime mounts for the persistent upper and overlay. */
    CHECK(!mount("ubi0:rootfs_data","/rw","ubifs",MS_NODEV|MS_NOSUID|MS_NOATIME,NULL));
    char fs_state[2];
    CHECK(readlink("/rw/.fs_state",fs_state,sizeof(fs_state))==1 && fs_state[0]=='2');
#if INITIAL && !defined(FACTORY_OTA)
    struct stat st;
    CHECK(lstat(OLD_SYSTEM,&st)<0 && errno==ENOENT);
    CHECK(lstat(OLD_KEYS,&st)<0 && errno==ENOENT);
    puts("ABCYCLE RESET");
#endif
    if (!strcmp(FAULT,"config")) {
        CHECK(!transitions[1][ACTIVE*4+2]);
        int fd=open("/rw/rg-ab/config/SHA256SUMS",O_WRONLY|O_NOFOLLOW|O_APPEND);
        CHECK(fd>=0 && write(fd,"#",1)==1 && !fsync(fd) && !close(fd));
        puts("ABCYCLE CUT config");
    }
    CHECK(!mount("overlay","/new","overlay",MS_NOATIME,"lowerdir=/base,upperdir=/rw/upper,workdir=/rw/work"));
    bind_ro("/base","/new/rom");
    CHECK(!mount("/rw","/new/overlay",NULL,MS_MOVE,NULL));
    bind_ro("/mnt","/new/mnt");
    bind_ro("/mnt/manager","/new/rom/usr/sbin/rg-ab");
    bind_ro("/hook","/new/lib/preinit/02_default_set_state");
#ifdef FACTORY_OTA
    /* S95 starts the observer. The signed S99 service and sysupgrade script
     * run unmodified. Only the absent hardware AT client is a fixture. */
    bind_ro("/probe","/new/etc/rc.local");
    bind_ro("/mnt/modem-cli","/new/rom/opt/rg500l/vendor/usr/bin/mipc_wan_cli");
    CHECK(!mkdir("/new/modemroot",0755) || errno==EEXIST);
#else
    bind_ro("/probe","/new/rom/lib/rg500l/download-check");
#endif
    expect("/new/rom/etc/rg500l/model","cellular\ngeneric\n8\n");
    int sock=socket(AF_INET,SOCK_DGRAM,0);
    struct ifreq req={.ifr_name="eth0"};
    const char usb_mac[]="\x02\x00\x00\x00\x77\x01";
    CHECK(sock>=0 && !ioctl(sock,SIOCGIFHWADDR,&req));
    int usb_first=!memcmp(req.ifr_hwaddr.sa_data,usb_mac,6);
    if (!usb_first) {
        strcpy(req.ifr_name,"eth1");
        CHECK(!ioctl(sock,SIOCGIFHWADDR,&req) && !memcmp(req.ifr_hwaddr.sa_data,usb_mac,6));
    }
    strcpy(req.ifr_newname,"usb0");
    CHECK(!ioctl(sock,SIOCSIFNAME,&req));
    if (usb_first) {
        strcpy(req.ifr_name,"eth1");
        strcpy(req.ifr_newname,"eth0");
        CHECK(!ioctl(sock,SIOCSIFNAME,&req));
    }
    CHECK(!close(sock));
    CHECK(!chdir("/new") && !chroot(".") && !setenv("INITRAMFS","1",1));
    execl("/sbin/init","/sbin/init",(char *)NULL);
    CHECK(0);
}
