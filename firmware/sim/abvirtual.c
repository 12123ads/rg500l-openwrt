// SPDX-License-Identifier: GPL-2.0-only
/* This translation unit is linked only into the disposable virt initrd. */
#ifndef VIRTUAL_INIT
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <mbedtls/sha256.h>
#include <mtd/mtd-user.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>
struct piece { const char *path; unsigned bytes; const char *sha; };
#include "inputs.h"
enum { guest_slot=ACTIVE, guest_lebs=ROOT_LEBS };
#undef ACTIVE
#undef ROOT_LEBS
#include "abruntime.h"
static void virtual_guard(void);
static unsigned virtual_time(unsigned);
static void virtual_commit(int,unsigned char [4][262144],const char *);
static ssize_t virtual_page(int,const void *,off_t);
static int virtual_sync(void);
static int nand_open(unsigned,int,int);
static int virtual_pinned(int,const struct ab_region *);
static size_t read_small(const char *,char *,size_t);
#include "virtual-io.inc"
#undef exit
#define PERSIST_HOST_POLICY
#define ROOT_BYTES 6094848
#include "persistboot.c"
#endif
#include <dirent.h>
#include <linux/fs.h>
#include "disk-id.h"

static void virtual_disk(void)
{
    unsigned long long length;
    char token[sizeof(RG_TOKEN)];
    struct stat st;
    DIR *dir=opendir("/sys/block");
    CHECK(dir);
    struct dirent *d;
    unsigned disks=0;
    errno=0;
    while ((d=readdir(dir))) {
        const char *name=d->d_name;
        if (name[0]=='.' || !strncmp(name,"ram",3) || !strncmp(name,"loop",4) ||
            !strncmp(name,"mtdblock",8) || !strcmp(name,"ubiblock0_0")) continue;
        CHECK(!strcmp(name,"vda"));
        disks++;
    }
    CHECK(!errno && !closedir(dir) && disks==1);
    CHECK(access("/sys/bus/usb/devices/usb1",F_OK)<0 && errno==ENOENT);
    int fd=open("/dev/vda",O_RDONLY|O_NOFOLLOW);
    CHECK(fd>=0 && !fstat(fd,&st) && S_ISBLK(st.st_mode));
    CHECK(!ioctl(fd,BLKGETSIZE64,&length) && length==RG_META+4096+32768);
    CHECK(pread(fd,token,sizeof(token),RG_META)==sizeof(token) &&
          !memcmp(token,RG_TOKEN,sizeof(token)) && !close(fd));
}

static int virtual_range(unsigned off,unsigned len,unsigned *base,int mode)
{
    unsigned start=0;
    CHECK(len && !(len%BLOCK) && !(off%BLOCK));
    for (unsigned i=0;i<sizeof(sizes)/sizeof(*sizes);i++) {
        unsigned end=start+sizes[i]*BLOCK;
        if (off>=start && off<end && len<=end-off) {
            CHECK(i==4 || i==8 || i==12);
            *base=off-start;
            char path[64];
            struct stat st;
            struct mtd_info_user info;
            snprintf(path,sizeof(path),"/dev/mtd%u",i);
            int fd=open(path,mode|O_NOFOLLOW|O_CLOEXEC);
            CHECK(fd>=0 && !fstat(fd,&st) && S_ISCHR(st.st_mode) && st.st_rdev==makedev(90,2*i));
            CHECK(!ioctl(fd,MEMGETINFO,&info) && info.type==MTD_NANDFLASH &&
                  info.size==end-start && info.writesize==PAGE && info.erasesize==BLOCK);
            return fd;
        }
        start=end;
    }
    CHECK(0);
    return -1;
}

#ifndef VIRTUAL_INIT
static void virtual_guard(void)
{
    CHECK(!geteuid());
    expect("/proc/device-tree/model","linux,dummy-virt",sizeof("linux,dummy-virt"));
    char command[1024];
    CHECK(read_small("/proc/cmdline",command,sizeof(command))==sizeof(EXPECTED_CMD)-1 &&
          !strcmp(command,EXPECTED_CMD));
    TEXT("/mnt/token",RG_TOKEN);
    virtual_disk();
    unsigned start=0;
    for (unsigned i=0;i<sizeof(sizes)/sizeof(*sizes);i++) {
        char path[80],want[64];
        snprintf(path,sizeof(path),"/sys/class/mtd/mtd%u/name",i);
        snprintf(want,sizeof(want),"NAND simulator partition %u\n",i);
        expect(path,want,strlen(want));
        snprintf(path,sizeof(path),"/sys/class/mtd/mtd%u/offset",i);
        snprintf(want,sizeof(want),"%u\n",start);
        expect(path,want,strlen(want));
        start+=sizes[i]*BLOCK;
    }
    CHECK(start==4096u*BLOCK);
    char state[2];
    CHECK(readlink("/overlay/.fs_state",state,sizeof(state))==1 && state[0]=='2');
    expect("/sys/class/ubi/ubi0/mtd_num",guest_slot?"11\n":"7\n",guest_slot?3:2);
}

static unsigned virtual_time(unsigned now)
{
    if (!strcmp(FAULT,"fast-timeout") || !strcmp(FAULT,"config")) return 300;
    if (!strcmp(FAULT,"timeout")) return now;
    char state[16]={0};
    int fd=open("/tmp/rg500l-resident-state",O_RDONLY|SAFE);
    CHECK(fd>=0 && read(fd,state,sizeof(state)-1)>0 && !close(fd));
    return !strcmp(state,"pending\n")?now:now+310;
}

static void event(const char *type,const char *value)
{
    int fd=open("/dev/console",O_WRONLY|O_NOFOLLOW);
    CHECK(fd>=0 && dprintf(fd,"ABCYCLE %s%s%s\n",type,*value?" ":"",value)>0 && !close(fd));
}

static void cut(const char *name)
{
    if (strcmp(FAULT,name)) return;
    event("CUT",name);
    CHECK(!reboot(RB_POWER_OFF));
    _exit(1);
}

static void virtual_commit(int i,image_t image,const char *next)
{
    commit_block(i,image);
    char name[]="copy0";
    name[4]+=(char)i;
    cut(name);
    if (!i) event("CONTROL",next);
}

static int writing_part;
static ssize_t virtual_page(int fd,const void *data,off_t off)
{
    if (!strcmp(FAULT,"io")) {
        event("CUT","io");
        errno=EIO;
        return -1;
    }
    ssize_t n=pwrite(fd,data,PAGE,off);
    const char *fault=writing_part==ROOT?"cut-root":writing_part==SIG?"cut-sig":"cut-boot";
    if (n==PAGE && !strcmp(FAULT,fault)) {
        /* nandsim uses buffered kernel_write for both data and its page map.
         * Drain only the backing block device. A global sync would also
         * commit pending UBIFS data and mask a missing fsync in the writer. */
        virtual_disk();
        int disk=open("/dev/vda",O_RDWR|SAFE);
        CHECK(!off && disk>=0 && !fsync(disk) && !close(disk));
        unsigned char hash[32];
        char hex[65];
        CHECK(!mbedtls_sha256(data,PAGE,hash,0));
        for (unsigned i=0;i<sizeof(hash);i++) snprintf(hex+2*i,3,"%02x",hash[i]);
        event("PAGE",hex);
        cut(fault);
    }
    return n;
}

static int virtual_sync(void)
{
    if (!strcmp(FAULT,"sync")) {
        event("CUT","sync");
        errno=EIO;
        return -1;
    }
    return syscall(SYS_sync);
}

int ab_restart(void)
{
    if (syscall(SYS_sync)) return -1;
    event("RESTART","");
    return reboot(RB_AUTOBOOT);
}

/* Hash exactly the authenticated absolute extent in its merged MTD. */
static int virtual_pinned(int fd,const struct ab_region *r)
{
    unsigned base;
    int raw=virtual_range(r->offset,r->capacity,&base,O_RDONLY);
    struct stat a,b;
    CHECK(!fstat(fd,&a) && !fstat(raw,&b) && a.st_rdev==b.st_rdev && !close(raw));
    mbedtls_sha256_context ctx;
    unsigned char sum[32];
    mbedtls_sha256_init(&ctx);
    CHECK(!mbedtls_sha256_starts(&ctx,0));
    for (unsigned k=0;k<r->capacity;k+=BLOCK) {
        int64_t pos=base+k;
        CHECK(!ioctl(fd,MEMGETBADBLOCK,&pos) && pread(fd,buf,BLOCK,pos)==BLOCK);
        CHECK(!mbedtls_sha256_update(&ctx,buf,BLOCK));
    }
    CHECK(!mbedtls_sha256_finish(&ctx,sum));
    mbedtls_sha256_free(&ctx);
    check_ecc(fd);
    return overlay_digest_hex(sum,r->sha256);
}

static int nand_open(unsigned slot,int j,int mode)
{
    CHECK(slot<2 && j>=0 && j<16);
    if (slot!=guest_slot && !strcmp(FAULT,"ecc")) {
        char args[256];
        size_t n=read_small("/proc/self/cmdline",args,sizeof(args));
        size_t first=strlen(args)+1;
        if (first<n && !strcmp(args+first,"apply")) {
            event("CUT","ecc");
            errno=EBADMSG;
            CHECK(0);
        }
    }
    const struct ab_region *r=&ab_expected[slot][j];
    if (r->length) {
        CHECK(mode==O_RDONLY && r->length==r->capacity);
        unsigned base;
        return virtual_range(r->offset,r->capacity,&base,O_RDONLY);
    }
    CHECK(j>=BOOT && j<=ROOT && (mode==O_RDONLY || (mode==O_RDWR && slot!=guest_slot)));
    unsigned id=(slot?9:5)+j-BOOT,start=0;
    for (unsigned i=0;i<id;i++) start+=sizes[i]*BLOCK;
    CHECK(start==r->offset && sizes[id]*BLOCK==r->capacity);
    char path[48];
    snprintf(path,sizeof(path),"/dev/mtd%u",id);
    int fd=open(path,mode|SAFE);
    struct stat st;
    struct mtd_info_user info;
    CHECK(fd>=0 && !fstat(fd,&st) && S_ISCHR(st.st_mode) && st.st_rdev==makedev(90,2*id));
    CHECK(!ioctl(fd,MEMGETINFO,&info) && info.type==MTD_NANDFLASH &&
          info.size==r->capacity && info.writesize==PAGE && info.erasesize==BLOCK);
    check_ecc(fd);
    if (mode==O_RDWR) {
        writing_part=j;
        event("WRITE",j==ROOT?"root":j==SIG?"sig":"boot");
    }
    return fd;
}

enum probe { LIVE, SEED, ACTIVE, PEER, OLD_B, SERVICES, DOWNLOAD };
static void live_read(struct ab_live *);
static void verify_slot(enum probe,const struct ab_live *,const struct ab_release *,int);
static void download(const struct ab_live *);
#include "virtual-board.inc"

static void live_read(struct ab_live *l)
{
    virtual_guard();
    char text[128];
    size_t length=read_small("/rom/etc/rg500l/release",text,sizeof(text));
    CHECK(length==strlen(text));
    CHECK(release_info(l,text) && l->active==guest_slot);
    line("/proc/sys/kernel/random/boot_id",text,sizeof(text));
    CHECK(ab_uuid(text));
    memcpy(l->id,text,sizeof(l->id));
    line("/tmp/rg500l-resident-state",l->state,sizeof(l->state));
    CHECK(!strcmp(l->state,"pending") || !strcmp(l->state,"confirmed") || !strcmp(l->state,"recovery"));
    struct timespec ts;
    CHECK(!clock_gettime(CLOCK_BOOTTIME,&ts));
    l->uptime=virtual_time(ts.tv_sec);
    CHECK(read_small("/proc/device-tree/chosen/rg500l,action",text,sizeof(text))>0);
    l->rollback=!strcmp(text,"ab-rollback");
    CHECK(l->rollback?!guest_slot:!strcmp(text,guest_slot?"ab-b":"ab-a"));
    int fd=open_misc(O_RDONLY);
    unsigned char h[4][32];
    for (int i=0;i<4;i++) CHECK(pread(fd,h[i],32,i*BLOCK+HEAD)==32);
    check_ecc(fd);
    CHECK(!close(fd) && record_ok(h));
    for (int i=0;i<8;i++) snprintf(l->control+2*i,3,"%02x",h[0][8+i]);
}

static void verify_slot(enum probe op,const struct ab_live *l,const struct ab_release *r,int template)
{
    int local=op==ACTIVE || op==SEED;
    unsigned b=l->active^!local;
    CHECK(l->active==guest_slot && !l->rollback && (op!=OLD_B || b) && b<2);
    const struct ab_slot *s=op==OLD_B?NULL:&r->slots[b];
    if (local) {
        CHECK(s->root_lebs==guest_lebs && !strcmp(s->root_sha256,roots[guest_slot]));
        int fd=open("/dev/ubiblock0_0",O_RDONLY|SAFE);
        char hash[65];
        CHECK(fd>=0 && !ab_sha256_fd(fd,s->root_lebs*LEB,hash) &&
              !strcmp(hash,s->root_sha256) && !close(fd));
    }
    for (int j=op==SEED?12:0;j<(op==SEED?14:16);j++) {
        int fd=nand_open(b,j,O_RDONLY);
        const struct ab_region *base=&ab_expected[b][j];
        if (base->length) CHECK(virtual_pinned(fd,base));
        else if (j==ROOT) {
            if (!s) verify_b(fd);
            else if (ab_check_installed(s,fd)) {
                CHECK(op==PEER && template>=0);
                failed_root(fd,template,s);
            }
        } else if (s) CHECK(padded(fd,&s->regions[j]));
        else {
            char hash[65];
            CHECK(!ab_sha256_fd(fd,base->capacity,hash) && !strcmp(hash,regions[base->mtd].sha));
        }
        if (!base->length) check_ecc(fd);
        CHECK(!close(fd));
    }
}

static void download(const struct ab_live *l)
{
    CHECK(download_ok(l));
}
#endif
