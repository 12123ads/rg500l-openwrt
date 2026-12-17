// SPDX-License-Identifier: GPL-2.0-only
/* One-shot bootstrap. The host owns signed image verification, transport,
 * upload/sync receipts and ordinary reboots. No firmware writer lives here.
 * Runtime pins are generated AFTER signing bridge and rollback (no self pin).
 * All boot/signature pins include erased padding to the partition boundary. */
#define _GNU_SOURCE
#include <string.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum { PAGE = 4096, BLOCK = 262144, COPIES = 4, HEADER = 2048 };
typedef unsigned char image_t[COPIES][BLOCK];
enum action { FROM_A, ISOLATE, TRY_A };
static unsigned char next[8];

static int transition(const image_t img, enum action op, int returned)
{
    const unsigned char *h = img[0] + HEADER;
    if (memcmp(h, "\0AB0\xff\xff\xff\xff", 8) || h[11] || h[15])
        return 0;
    for (int i = 1; i < COPIES; i++)
        if (memcmp(img[i]+HEADER, h, 32))
            return 0;
    if (op == FROM_A) {
        if (returned || h[8]!=15 || h[9]>2 || h[10]!=1 ||
            h[12]!=14 || h[13] || h[14]!=1)
            return 0;
        memcpy(next, (unsigned char[]){14,0,1,0,15,0,1,0}, 8);
        return 1;
    }
#ifndef AB_BRIDGE_INIT
    if (h[8]!=14 || h[12]!=15 || h[13]>1 || h[14]!=1 ||
        (returned && h[13]!=1))
        return 0;
    if (op == ISOLATE && !returned) {
        if (h[9] || h[10]!=1)
            return 0;
        memcpy(next,h+8,8);
        next[1]=6;
        next[2]=0;
        return 1;
    }
    if (h[9]!=6 || h[10])
        return 0;
    if (op == ISOLATE && returned) {
        memcpy(next,h+8,8); /* already isolated: no control write */
        return 1;
    }
    if (op == TRY_A) {
        memcpy(next,(unsigned char[]){15,5,0,0,14,0,1,0},8);
        return 1;
    }
#endif
    return 0;
}

static void mutate(unsigned char *block)
{
    memcpy(block+HEADER+8,next,8);
}

static int uuid_ok(const char *id)
{
    if (strlen(id)!=36)
        return 0;
    for (int i=0;i<36;i++)
        if ((i==8 || i==13 || i==18 || i==23) ? id[i]!='-' :
            !strchr("0123456789abcdef",id[i]))
            return 0;
    return 1;
}

#ifndef BRIDGE_POLICY_ONLY
#include "abmanifest.h"
#include "abparts.h"
#include "abrefs.h"
#include "abunit.h"
#include <mbedtls/sha256.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/utsname.h>
#include <dirent.h>
#define PERSIST_HOST_POLICY
#define ROOT_BYTES 6094848
#include "persistboot.c"
#define PREINIT "/rom/lib/preinit/02_default_set_state"
#define PREINIT_SIZE 2331
#define STARTED "/tmp/rg-abbridge.started"
#define SLOT_TAG "RG-BRIDGE"
#define BOOT_STATE() TEXT("/tmp/rg500l-resident-state","confirmed")
#define MUTATE_SLOT mutate
#ifdef AB_BRIDGE_INIT
/* slotio's CHECK exits on error. PID1 must never exit or restart on error. */
static _Noreturn void halt_bridge(int status);
#define exit halt_bridge
#endif
#include "slotio.h"
#ifdef AB_BRIDGE_INIT
#undef exit
static _Noreturn void halt_bridge(int status)
{
    if (getpid()!=1)
        _exit(status);
    for (;;)
        pause();
}
#undef CHECK
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"RG-BRIDGE stopped %d\n",__LINE__); halt_bridge(1); } } while (0)
#endif
#define UBI "/sys/class/ubi/"
#define MTD "/sys/class/mtd/"
#define NAND DT "nfi@11005000/nand@0/rg500l,"
#define CHOSEN DT "chosen/rg500l,"
#define PROC_ID "/proc/sys/kernel/random/boot_id"
#define HEX "0123456789abcdef"
_Static_assert(sizeof(regions)/sizeof(*regions)==50,"wrong geometry");
_Static_assert(sizeof(AB_RELEASE_PIN)==65 && sizeof(AB_UNIT_SHA256)==65,"missing pins");

static void digest(const void *data,size_t size,char out[65])
{
    unsigned char sum[32];
    CHECK(!mbedtls_sha256(data,size,sum,0));
    for (unsigned i=0;i<32;i++)
        snprintf(out+2*i,3,"%02x",sum[i]);
}

static void unit(void)
{
    uint32_t words[200];
    char chip[33],sha[65];
    int fd=open("/sys/bus/nvmem/devices/mtk-devinfo0/nvmem",O_RDONLY|SAFE);
    if (fd<0 && errno==ENOENT) {
        /* The 6.18 board gets the same logical words from LK. */
        uint32_t count;
        fd=open(DT "chosen/atag,devinfo",O_RDONLY|SAFE);
        CHECK(fd>=0 && read(fd,&count,4)==4 && count==200);
    }
    CHECK(fd>=0 && read(fd,words,sizeof(words))==sizeof(words) &&
          read(fd,chip,1)==0 && !close(fd));
    for (int i=0;i<4;i++)
        snprintf(chip+8*i,9,"%08x",words[12+i]);
    digest(chip,32,sha);
    CHECK(!strcmp(sha,AB_UNIT_SHA256));
}

static void property(unsigned i,const char *key,const char *value)
{
    char path[96],line[64];
    snprintf(path,sizeof(path),MTD "mtd%u/%s",i,key);
    int n=snprintf(line,sizeof(line),"%s\n",value);
    CHECK(n>0 && n<(int)sizeof(line));
    expect(path,line,n);
}

static int mtd(unsigned i)
{
    char path[48];
    struct stat st;
    struct mtd_info_user info;
    snprintf(path,sizeof(path),"/dev/mtd%uro",i);
    int fd=open(path,O_RDONLY|SAFE);
    CHECK(fd>=0 && !fstat(fd,&st) && S_ISCHR(st.st_mode) && st.st_rdev==makedev(90,2*i+1));
    CHECK(!ioctl(fd,MEMGETINFO,&info) && info.type==MTD_NANDFLASH &&
          info.size==strtoul(regions[i].size,NULL,10) &&
          info.writesize==PAGE && info.erasesize==BLOCK);
    check_ecc(fd);
    return fd;
}

static void part(unsigned i,const char *pin,char out[65])
{
    int fd=mtd(i);
    CHECK(!ab_sha256_fd(fd,strtoul(regions[i].size,NULL,10),out));
    check_ecc(fd);
    CHECK(!close(fd) && (!pin || !strcmp(pin,out)));
}

/* Unattached roots only. Never attach the inactive UBI. Read whole PEBs
 * once, binding the raw pre-write snapshot separately from logical content. */
static void scan_root(int fd,unsigned i,unsigned count,const char *pin,char raw[65],unsigned blocks)
{
    static unsigned char peb[BLOCK], table[2][TABLE_IO];
    static const unsigned char blank[BLOCK]={[0 ... BLOCK-1]=255};
    unsigned offsets[123]={0},copies=0,seq=0,tail=0,mapped=0;
    unsigned data=count==123 ? 889 : 940-count;
    uint64_t versions[TOTAL_PEBS]={0};
    unsigned char sum[32], *vid=peb+PAGE, *body=peb+2*PAGE;
    mbedtls_sha256_context ctx;
    CHECK((i==42 && count==123) || (i==29 && count>=24 && count<=32));
    mbedtls_sha256_init(&ctx);
    CHECK(!mbedtls_sha256_starts(&ctx,0));
    CHECK(blocks && blocks<=TOTAL_PEBS);
    for (unsigned p=0;p<blocks;p++) {
        CHECK(pread(fd,peb,BLOCK,p*BLOCK)==BLOCK && !mbedtls_sha256_update(&ctx,peb,BLOCK));
        if (!memcmp(peb,blank,BLOCK)) {
            tail=1;
            continue;
        }
        CHECK(!tail && !memcmp(peb,"UBI#\x01",5) && be32(peb+16)==PAGE &&
              be32(peb+20)==2*PAGE && (overlay_crc32(peb,60)^0xffffffffu)==be32(peb+60));
        if (!p)
            seq=be32(peb+24);
        CHECK(seq && seq==be32(peb+24));
        if (!memcmp(vid,blank,64)) {
            CHECK(!memcmp(body,blank,LEB));
            continue;
        }
        CHECK(overlay_vid_ok(vid) && vid[6]<=1 && !be32(vid+24) && !be32(vid+28));
        unsigned vol=be32(vid+8),n=be32(vid+12),bytes=be32(vid+20);
        uint64_t ver=be64(vid+40);
        CHECK(vid[7]==(vol==LAYOUT_VOLUME?5:0));
        if (ver) {
            for (unsigned j=0;j<p;j++)
                CHECK(versions[j]!=ver);
            versions[p]=ver;
        }
        if (vid[6]) {
            CHECK(ver && bytes && bytes<=LEB &&
                  (overlay_crc32(body,bytes)^0xffffffffu)==be32(vid+32));
        } else
            CHECK(!bytes && !be32(vid+32));
        if (vol==LAYOUT_VOLUME) {
            CHECK(n<2 && !(copies&(1u<<n)) && vid[6] && bytes==TABLE_IO &&
                  table_padding_ok(body) && !memcmp(body+TABLE_IO,blank,LEB-TABLE_IO));
            memcpy(table[n],body,TABLE_IO);
            copies|=1u<<n;
        } else if (!vol) {
            CHECK(n<count && !offsets[n]);
            offsets[n]=p*BLOCK+2*PAGE;
        } else {
            CHECK(vol==1 && n<data);
            mapped++;
        }
    }
    CHECK(copies==3 && !memcmp(table[0],table[1],TABLE_IO) && (mapped || i==42));
    for (unsigned j=0;j<TABLE_RECORDS;j++) {
        unsigned char *r=table[0]+j*TABLE_RECORD;
        unsigned size;
        if (j<2)
            CHECK(record_named(r,j?"rootfs_data":"rootfs",&size) &&
                  size==(j?data:count) && !r[13] && !r[144]);
        else
            CHECK(record_empty(r));
    }
    CHECK(!mbedtls_sha256_finish(&ctx,sum));
    for (unsigned j=0;j<32;j++)
        snprintf(raw+2*j,3,"%02x",sum[j]);
    CHECK(!mbedtls_sha256_starts(&ctx,0));
    for (unsigned j=0;j<count;j++)
        CHECK(offsets[j] && pread(fd,body,LEB,offsets[j])==LEB &&
              !mbedtls_sha256_update(&ctx,body,LEB));
    CHECK(!mbedtls_sha256_finish(&ctx,sum) && overlay_digest_hex(sum,pin));
    mbedtls_sha256_free(&ctx);
}

static void raw_root(unsigned i,unsigned count,const char *pin,char raw[65])
{
    int fd=mtd(i);
    scan_root(fd,i,count,pin,raw,TOTAL_PEBS);
    check_ecc(fd);
    CHECK(!close(fd));
}

static void geometry(int b,int init)
{
    for (unsigned i=0;i<50;i++) {
        char dev[32];
        snprintf(dev,sizeof(dev),"90:%u",2*i);
        property(i,"dev",dev);
        property(i,"name",regions[i].name);
        property(i,"offset",regions[i].offset);
        property(i,"size",regions[i].size);
        property(i,"flags",b ? "0x400" : init && i!=3 ? "0x0" : regions[i].flags);
        property(i,"writesize","4096");
        property(i,"erasesize","262144");
        property(i,"bad_blocks","0");
        property(i,"ecc_failures","0");
        property(i,"corrected_bits","0");
    }
    absent(MTD "mtd50");
    DIR *d=opendir(UBI);
    CHECK(d);
    for (;;) {
        errno=0;
        struct dirent *e=readdir(d);
        if (!e) {
            CHECK(!errno);
            break;
        }
        if (b && !init && (!strcmp(e->d_name,"ubi1") || !strcmp(e->d_name,"ubi1_0"))) {
            /* A separate user_data attachment on old B is never a target. */
            TEXT(UBI "ubi1/mtd_num","48");
            continue;
        }
        if (!strncmp(e->d_name,"ubi",3))
            CHECK(!init && (!strcmp(e->d_name,"ubi0") || !strcmp(e->d_name,"ubi0_0") ||
                            !strcmp(e->d_name,"ubi0_1")));
    }
    CHECK(!closedir(d));
    if (!init) {
        expect(UBI "ubi0/mtd_num",b?"42\n":"29\n",3);
        TEXT(UBI "ubi0/ro_mode","0");
        TEXT(UBI "ubi0/bad_peb_count","0");
        TEXT(UBI "ubi0_0/name","rootfs");
        TEXT(UBI "ubi0_1/name","rootfs_data");
        expect(UBI "ubi0_0/reserved_ebs",b?"123\n":"24\n",b?4:3);
        expect(UBI "ubi0_1/reserved_ebs",b?"889\n":"916\n",4);
        TEXT(UBI "ubi0_0/corrupted","0");
        TEXT(UBI "ubi0_1/corrupted","0");
        TEXT(UBI "ubi0_0/upd_marker","0");
        TEXT(UBI "ubi0_1/upd_marker","0");
    }
}

static void chain(void)
{
    char sha[65];
    CHECK(regions[0].sha && regions[49].sha && regions[40].sha && regions[41].sha);
    for (unsigned i=0;i<50;i++) {
        if (i>=27 && i<=29)
            continue;
        const char *pin=regions[i].sha;
        for (int s=0;s<2;s++)
            for (int j=0;j<16;j++) {
                const struct ab_region *r=&ab_expected[s][j];
                if (r->mtd==i && r->length) {
                    CHECK(r->capacity==r->length && r->capacity==strtoul(regions[i].size,NULL,10)
                          && r->offset==strtoul(regions[i].offset,NULL,10)
                          && !strcmp(r->label,regions[i].name) && (!pin || !strcmp(pin,r->sha256)));
                    pin=r->sha256;
                }
            }
        if (pin)
            part(i,pin,sha);
    }
}

static void command_line(int b)
{
    char line[4096];
    int slots=0,owners=0,fd=open("/proc/cmdline",O_RDONLY|SAFE);
#ifndef AB_BRIDGE_INIT
    int preinit=0;
#endif
#line 343
    CHECK(fd>=0);
    ssize_t n=read(fd,line,sizeof(line));
    CHECK(n>0 && n<(ssize_t)sizeof(line) && line[n-1]=='\n' && !memchr(line,0,n) && !close(fd));
    line[n-1]=0;
    for (char *p=strtok(line," \t");p;p=strtok(NULL," \t")) {
#ifndef AB_BRIDGE_INIT
        /* Only the original B uses this OpenWrt entry point. Preserve the
         * signed standalone bridge's original checks and line numbers. */
        if (b && !strcmp(p,"init=/etc/preinit")) {
            CHECK(!preinit);
            preinit=1;
            continue;
        }
#endif
#line 348
        CHECK(strncmp(p,"init=",5) && strncmp(p,"rdinit=",7) && strncmp(p,"rgtest",6)
              && strncmp(p,"mtdparts=",9));
        if (!strncmp(p,"bootslot=",9)) {
            CHECK(!strcmp(p,b?"bootslot=b":"bootslot=a"));
            slots++;
        }
        if (!strncmp(p,"ubi.",4)) {
            CHECK(b && !strcmp(p,"ubi.mtd=42"));
            owners++;
        }
    }
    CHECK(slots==1 && owners==b);
}

static image_t image;
static void snapshot(char sha[65])
{
    int fd=open_misc(O_RDONLY);
    CHECK(pread(fd,image,sizeof(image),0)==sizeof(image));
    check_ecc(fd);
    CHECK(!close(fd));
    digest(image,sizeof(image),sha);
}

static void commit(void)
{
    CHECK(signal(SIGHUP,SIG_IGN)!=SIG_ERR && signal(SIGINT,SIG_IGN)!=SIG_ERR &&
          signal(SIGTERM,SIG_IGN)!=SIG_ERR);
    for (int i=COPIES-1;i>=0;i--)
        commit_block(i,image);
}

static int take_lock(void)
{
    int fd=open(SLOT_LOCK,O_CREAT|O_RDONLY|SAFE,0600);
    CHECK(fd>=0 && !close(fd));
    return lock_slot();
}

#ifdef AB_BRIDGE_INIT
int main(int argc,char **argv)
{
    char before[65],after[65],raw[65],key[66];
    (void)check_boot;
    (void)uuid_ok;
    CHECK(getpid()==1 && !geteuid() && argc==1 && !strcmp(argv[0],"/init"));
    CHECK(!mount("devtmpfs","/dev","devtmpfs",0,NULL) &&
          !mount("proc","/proc","proc",0,NULL) && !mount("sysfs","/sys","sysfs",0,NULL));
    for (int i=0;i<100 && access("/dev/mtd49ro",F_OK);i++)
        usleep(100000);
    int lock=take_lock();
    expect(DT "model","MediaTek evb6890v1_64_cpe",sizeof("MediaTek evb6890v1_64_cpe"));
    expect(CHOSEN "action","ab-bridge",sizeof("ab-bridge"));
    expect(NAND "ab-bridge","",0);
    int fd=open(CHOSEN "kernel-sha256",O_RDONLY|SAFE);
    CHECK(fd>=0 && read(fd,key,sizeof(key))==65 && !key[64] &&
          strspn(key,HEX)==64 && !close(fd));
    command_line(0);
    unit();
    geometry(0,1);
    snapshot(before);
    CHECK(transition(image,FROM_A,0));
    chain();
    /* boot_a now contains this signed ramdisk. It cannot pin itself. */
    part(28,regions[28].sha,raw);
    raw_root(29,24,ROOT_DIGEST,raw);
    raw_root(42,123,B_DIGEST,raw);
    geometry(0,1);
    snapshot(after);
    CHECK(!strcmp(before,after) && transition(image,FROM_A,0));
    commit();
    CHECK(!close(lock));
    reboot(RB_AUTOBOOT);
    halt_bridge(1);
}
#else
/* Supplied by the authenticated bootstrap builder. No path, key or
 * destination supplied by an upload is used as a trust anchor. */
_Static_assert(sizeof(AB_BRIDGE_BOOT_SHA256)==65 && sizeof(AB_ROLLBACK_BOOT_SHA256)==65 &&
               sizeof(AB_NORMAL_BOOT_SHA256)==65 && sizeof(AB_NORMAL_SIG_SHA256)==65 &&
               sizeof(AB_NORMAL_ROOT_SHA256)==65 && AB_NORMAL_LEBS>=24 && AB_NORMAL_LEBS<=32,
               "bootstrap image pins required");
#define PREFIX "/tmp/rg-abbridge."
#define ISOLATED PREFIX "isolated"
#define RETURNED PREFIX "returned"
#define WRITTEN PREFIX "written"
#define BUSY PREFIX "isolating"

static void boot_id(const char *id)
{
    char line[38];
    CHECK(uuid_ok(id));
    snprintf(line,sizeof(line),"%s\n",id);
    expect(PROC_ID,line,37);
}

static void busy(void)
{
    absent("/tmp/rg500l-upgrade");
    absent("/tmp/rg500l-full");
    absent("/tmp/rgfull");
    absent("/tmp/rg500l-returnb-started");
    absent("/tmp/rg500l-download-started");
    absent("/tmp/rg500l-visit-started");
    absent("/tmp/rg500l-abhealth-started");
    absent("/tmp/rg500l-confirm-failed");
    absent("/tmp/sysupgrade");
    absent("/tmp/sysupgrade.tgz");
    absent(STARTED);
}

static void mounts(int b)
{
    FILE *f=fopen("/proc/self/mountinfo","re");
    char line[8192];
    int tmp=0,overlay=0;
    CHECK(f);
    while (fgets(line,sizeof(line),f)) {
        unsigned major_id,minor_id;
        char dir[512],type[64],src[512],opts[512];
        char *sep=strstr(line," - ");
        CHECK(sep && strchr(line,'\n') &&
              sscanf(line,"%*u %*u %u:%u %*s %511s %511s",&major_id,&minor_id,dir,opts)==4 &&
              sscanf(sep," - %63s %511s",type,src)==2);
        unsigned first=b?27:40;
        CHECK(major_id!=31 || minor_id<first || minor_id>first+2);
        const char *name=strrchr(src,'/');
        name=name?name+1:src;
        if (!strncmp(name,"mtd",3)) {
            name+=3;
            if (!strncmp(name,"block",5))
                name+=5;
            if (*name==':' || *name=='@')
                name++;
            unsigned num=strtoul(name,NULL,10);
            CHECK(num<first || num>first+2);
        }
        for (unsigned i=first;i<=first+2;i++)
            CHECK(strcmp(name,regions[i].name));
        if (!strcmp(dir,"/tmp")) {
            CHECK(!strcmp(type,"tmpfs"));
            tmp++;
        }
        if (!strcmp(dir,"/overlay")) {
            CHECK(!strcmp(type,"ubifs") && !strncmp(opts,"rw,",3) &&
                  (!strcmp(src,"ubi0:rootfs_data") || !strcmp(src,"/dev/ubi0_1")));
            overlay++;
        }
    }
    CHECK(feof(f) && !ferror(f) && !fclose(f) && tmp==1 && overlay==1);
}

static void running(int b,const char *id)
{
    struct timespec t;
    boot_id(id);
    CHECK(!clock_gettime(CLOCK_BOOTTIME,&t) && t.tv_sec>300);
    busy();
    command_line(b);
    mounts(b);
    geometry(b,0);
    if (b) {
        struct utsname u;
        struct stat st;
        CHECK(!uname(&u) && !strcmp(u.release,"5.15.150"));
        CHECK(!lstat("/tmp/rg500l-boot-complete",&st) && S_ISREG(st.st_mode) && !st.st_uid);
        char buf[4096];
        int fd=open("/etc/openwrt_release",O_RDONLY|SAFE);
        CHECK(fd>=0);
        ssize_t n=read(fd,buf,sizeof(buf));
        CHECK(n>0 && n<(ssize_t)sizeof(buf) && !close(fd));
        buf[n]=0;
        CHECK(strstr(buf,"r39359-16caa1fe55"));
        for (unsigned i=27;i<=29;i++) {
            char path[32];
            snprintf(path,sizeof(path),"/dev/mtd%u",i);
            CHECK(!lstat(path,&st) && S_ISCHR(st.st_mode) && st.st_rdev==makedev(90,2*i));
            fd=mtd(i);
            CHECK(!close(fd));
        }
    } else {
        check_boot(id);
        expect(CHOSEN "root-sha256",ROOT_DIGEST,sizeof(ROOT_DIGEST));
        expect(CHOSEN "root-lebs","24",3);
        expect(CHOSEN "data-lebs","916",4);
        expect(NAND "resident","",0);
        absent(NAND "aonly");
        absent(NAND "ubi-test");
        absent(NAND "scratch-test");
        TEXT("/rom/etc/rg500l/model","cellular\ngeneric\n6");
        TEXT("/etc/rg500l/model","cellular\ngeneric\n6");
        expect("/tmp/rg500l/management-ready","",0);
        absent("/etc/rg500l-restore.failed");
    }
}

static void verify_file(const char *path,const char *pin,unsigned size)
{
    char sha[65],extra;
    int fd=open(path,O_RDONLY|SAFE);
    CHECK(fd>=0 && !ab_sha256_fd(fd,size,sha) && !strcmp(sha,pin) &&
          pread(fd,&extra,1,size)==0 && !close(fd));
}

static void save(const char *path,const char *line)
{
    int fd=open(path,O_WRONLY|O_CREAT|O_EXCL|SAFE,0600);
    CHECK(fd>=0 && write(fd,line,strlen(line))==(ssize_t)strlen(line) && !fsync(fd) && !close(fd));
}

static void receipt(const char *path,char line[1024])
{
    struct stat st;
    int fd=open(path,O_RDONLY|SAFE);
    CHECK(fd>=0 && !fstat(fd,&st) && st.st_mode==(S_IFREG|0600) && !st.st_uid &&
          st.st_nlink==1 && st.st_size>0 && st.st_size<1024 &&
          read(fd,line,1024)==st.st_size && !close(fd));
    line[st.st_size]=0;
    CHECK(strlen(line)==(size_t)st.st_size && line[st.st_size-1]=='\n');
}

/* The host preserves the pending receipt across reboot and appends the
 * observed rollback boot_id. Require three independent boots and the exact
 * rollback image, current control and release. No elapsed time is inferred
 * from a control counter. */
static void returned_boot(const char *id,const char *misc)
{
    char line[1024],expected[1024],old[37],trial[37];
    receipt(RETURNED,line);
    CHECK(sscanf(line,"%36s %36s",old,trial)==2 && uuid_ok(old) && uuid_ok(trial) &&
          strcmp(old,id) && strcmp(trial,id) && strcmp(old,trial));
    snprintf(expected,sizeof(expected),"%s %s %s %s %s %s timeout-300\n",
             old,trial,id,AB_RELEASE_PIN,AB_ROLLBACK_BOOT_SHA256,misc);
    CHECK(!strcmp(expected,line));
}

static void isolated(const char *id,const char *misc,int returned,int check)
{
    char boot[65],sig[65],root[65],line[1024],after[65];
    absent(BUSY);
    absent(ISOLATED);
    absent(WRITTEN);
    if (returned)
        returned_boot(id,misc);
    else
        absent(RETURNED);
    part(27,NULL,boot);
    CHECK(returned ? !strcmp(boot,AB_ROLLBACK_BOOT_SHA256) :
          (!strcmp(boot,regions[27].sha) || !strcmp(boot,AB_BRIDGE_BOOT_SHA256)));
    part(28,returned?AB_NORMAL_SIG_SHA256:regions[28].sha,sig);
    raw_root(29,returned?AB_NORMAL_LEBS:24,returned?AB_NORMAL_ROOT_SHA256:ROOT_DIGEST,root);
    running(1,id);
    snapshot(after);
    CHECK(!strcmp(after,misc) && transition(image,ISOLATE,returned));
    if (check)
        return;
    save(BUSY,id);
    if (!returned)
        commit();
    digest(image,sizeof(image),after);
    snprintf(line,sizeof(line),"%s %s %s %s %s %s %s %s\n",id,AB_RELEASE_PIN,
             returned?"bootstrap":"rollback",misc,after,boot,sig,root);
    save(ISOLATED,line);
}

/* A write receipt is an assertion by the trusted, root-only host installer,
 * not readback. Bind it to the exact isolation and upload plan. The host
 * must verify the signed artifacts, seed and sync before publishing it. */
static void verify_isolation(const char *id,const char *misc,const char *line,
                             char hash[65],char root[65],char phase[10])
{
    char expected[1024],before[65],boot[65],sig[65];
    digest(line,strlen(line),hash);
    CHECK(sscanf(line,"%*s %*s %9s %64[0-9a-f] %*s %64[0-9a-f] %64[0-9a-f] %64[0-9a-f]",
                 phase,before,boot,sig,root)==5 && strlen(before)==64 && strlen(root)==64);
    int returned=!strcmp(phase,"bootstrap");
    CHECK(returned || !strcmp(phase,"rollback"));
    snprintf(expected,sizeof(expected),"%s %s %s %s %s %s %s %s\n",id,AB_RELEASE_PIN,
             phase,before,misc,boot,sig,root);
    CHECK(!strcmp(line,expected) && transition(image,TRY_A,returned));
    if (returned) {
        CHECK(!strcmp(misc,before) && !strcmp(boot,AB_ROLLBACK_BOOT_SHA256) &&
              !strcmp(sig,AB_NORMAL_SIG_SHA256));
        returned_boot(id,misc);
    } else {
        absent(RETURNED);
        CHECK((!strcmp(boot,regions[27].sha) || !strcmp(boot,AB_BRIDGE_BOOT_SHA256)) &&
              !strcmp(sig,regions[28].sha));
        /* Recreate the pre-isolation digest, never write it back. Only
         * these two fields could have changed since isolate-a. */
        char previous[65];
        for (int j=0;j<COPIES;j++) {
            image[j][HEADER+9]=0;
            image[j][HEADER+10]=1;
        }
        digest(image,sizeof(image),previous);
        CHECK(!strcmp(previous,before));
        for (int j=0;j<COPIES;j++) {
            image[j][HEADER+9]=6;
            image[j][HEADER+10]=0;
        }
    }
}

static void verify_written(const char *id,const char *hash,const char *root,
                           const char *phase,const char *line)
{
    char media[65],expected[1024];
    int returned=!strcmp(phase,"bootstrap");
    CHECK(sscanf(line,"%64[0-9a-f]",media)==1 && strlen(media)==64 && strcmp(media,root));
    snprintf(expected,sizeof(expected),"%s %s %s %s %s %s %s %s synced\n",media,hash,id,
             AB_RELEASE_PIN,phase,returned?"29,27":"29,28,27",AB_NORMAL_SIG_SHA256,
             returned?AB_NORMAL_BOOT_SHA256:AB_ROLLBACK_BOOT_SHA256);
    CHECK(!strcmp(line,expected));
}

/* The installer retains the actual upload files until try-a finishes.
 * Recheck the staged bytes, never the newly programmed raw partitions. */
static int upload(const char *path,unsigned limit,unsigned *size)
{
    struct stat st;
    int fd=open(path,O_RDONLY|SAFE);
    CHECK(fd>=0 && !fstat(fd,&st) && st.st_mode==(S_IFREG|0600) && !st.st_uid &&
          st.st_nlink==1 && st.st_size>0 && st.st_size<=limit);
    *size=st.st_size;
    return fd;
}

static void padded_upload(const char *path,unsigned limit,const char *pin)
{
    static unsigned char buf[BLOCK];
    unsigned size;
    int fd=upload(path,limit,&size);
    CHECK(limit!=1048576 || size==3680);
    mbedtls_sha256_context ctx;
    unsigned char sum[32];
    mbedtls_sha256_init(&ctx);
    CHECK(!mbedtls_sha256_starts(&ctx,0));
    for (unsigned off=0;off<limit;off+=BLOCK) {
        unsigned n=size>off ? size-off : 0;
        if (n>BLOCK)
            n=BLOCK;
        if (n)
            CHECK(pread(fd,buf,n,off)==(ssize_t)n);
        memset(buf+n,255,BLOCK-n);
        CHECK(!mbedtls_sha256_update(&ctx,buf,BLOCK));
    }
    CHECK(!mbedtls_sha256_finish(&ctx,sum) && overlay_digest_hex(sum,pin) && !close(fd));
    mbedtls_sha256_free(&ctx);
}

static void written(const char *id,const char *misc)
{
    char line[1024],hash[65],root[65],phase[10];
    expect(BUSY,id,36);
    receipt(ISOLATED,line);
    verify_isolation(id,misc,line,hash,root,phase);
    receipt(WRITTEN,line);
    verify_written(id,hash,root,phase,line);
    unsigned size;
    int fd=upload(PREFIX "rootfs.ubi",SLOT_SIZE,&size);
    CHECK(!(size%BLOCK));
    scan_root(fd,29,AB_NORMAL_LEBS,AB_NORMAL_ROOT_SHA256,hash,size/BLOCK);
    CHECK(!close(fd) && !memcmp(hash,line,64));
    padded_upload(PREFIX "boot.img",32u<<20,!strcmp(phase,"rollback") ?
                  AB_ROLLBACK_BOOT_SHA256:AB_NORMAL_BOOT_SHA256);
    if (!strcmp(phase,"rollback"))
        padded_upload(PREFIX "root_ro.sig",1u<<20,AB_NORMAL_SIG_SHA256);
    else
        absent(PREFIX "root_ro.sig");
}

int main(int argc,char **argv)
{
    CHECK((argc==4 || (argc==5 && !strcmp(argv[4],"--check"))) && !geteuid() && getpid()!=1);
    enum action op;
    if (!strcmp(argv[1],"from-a"))
        op=FROM_A;
    else if (!strcmp(argv[1],"isolate-a"))
        op=ISOLATE;
    else {
        CHECK(!strcmp(argv[1],"try-a"));
        op=TRY_A;
    }
    int b=op!=FROM_A,check=argc==5;
    const char *id=argv[2],*misc=argv[3];
    CHECK(uuid_ok(id) && strlen(misc)==64 && strspn(misc,HEX)==64);
    boot_id(id);
    int lock=take_lock();
    char sha[65];
    running(b,id);
    unit();
    snapshot(sha);
    int returned=op==ISOLATE && image[0][HEADER+9]==6;
    CHECK(!strcmp(sha,misc) && transition(image,op,returned));
    chain();
    if (b)
        verify_file("/dev/ubi0_0",B_DIGEST,123*LEB);
    else {
        verify_file(PREINIT,PREINIT_DIGEST,PREINIT_SIZE);
        verify_file("/dev/ubiblock0_0",ROOT_DIGEST,ROOT_BYTES);
        part(27,regions[27].sha,sha);
        part(28,regions[28].sha,sha);
        raw_root(42,123,B_DIGEST,sha);
    }
    if (op==ISOLATE)
        isolated(id,misc,returned,check);
    else {
        running(b,id);
        snapshot(sha);
        CHECK(!strcmp(sha,misc) && transition(image,op,0));
        if (op==TRY_A) {
            written(id,misc);
            running(1,id);
            snapshot(sha);
            CHECK(!strcmp(sha,misc) && transition(image,op,0));
        }
        if (!check) {
            save(STARTED,id);
            commit();
        }
    }
    CHECK(!close(lock));
    puts(check?"RG-BRIDGE checked":"RG-BRIDGE complete");
    return 0;
}
#endif
#endif
