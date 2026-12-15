// SPDX-License-Identifier: GPL-2.0-only
/* Standalone test init. No shell, network, UBI or slot confirmation. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <mtd/mtd-user.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

enum { PAGE = 4096, BLOCK = 262144, SCRATCH = 0x235c0000 };

static void finish(int success)
{
    dprintf(2, "RG-NFI %s\n", success ? "PASS" : "FAIL");
    usleep(250000);
#ifdef SIMULATED
    reboot(RB_POWER_OFF);
#else
    reboot(RB_AUTOBOOT);
#endif
    _exit(1);
}

#define CHECK(cond) do { if (!(cond)) { dprintf(2, "RG-NFI rejected line %d errno %d\n", \
        __LINE__, errno); finish(0); } } while (0)

static void text(const char *path, char *out, size_t size)
{
    int fd = open(path,O_RDONLY|O_CLOEXEC);
    CHECK(fd>=0);
    ssize_t n = read(fd,out,size-1);
    CHECK(n>0 && n<(ssize_t)size-1);
    out[n] = 0;
    out[strcspn(out,"\n")] = 0;
    CHECK(!close(fd));
}

static const char *attr(int id, const char *key)
{
    char path[128];
    static char value[128];
    snprintf(path,sizeof(path),"/sys/class/mtd/mtd%d/%s",id,key);
    text(path,value,sizeof(value));
    return value;
}

static unsigned number(int id, const char *key)
{
    char *end;
    const char *value = attr(id,key);
    errno = 0;
    unsigned long n = strtoul(value,&end,0);
    CHECK(!errno && value!=end && !*end && n<=UINT32_MAX);
    return n;
}

static void check_ecc(int fd)
{
    struct mtd_ecc_stats s;
    CHECK(!ioctl(fd,ECCGETSTATS,&s));
    CHECK(!s.failed && !s.corrected && !s.badblocks && !s.bbtblocks);
}

static void pattern(uint8_t *buf, unsigned offset)
{
    uint32_t x = 0x6890500u + offset / PAGE;
    for (unsigned i=0; i<PAGE; i++) {
        x ^= x << 13;
        x ^= x >> 17;
        x ^= x << 5;
        buf[i] = (uint8_t)x;
    }
}

static void compare(int fd, int programmed)
{
    uint8_t actual[PAGE], expected[PAGE];
    memset(expected,0xff,PAGE);
    for (unsigned i=0; i<BLOCK; i+=PAGE) {
        if (programmed) pattern(expected,i);
        CHECK(pread(fd,actual,PAGE,i)==PAGE);
        CHECK(!memcmp(actual,expected,PAGE));
    }
    check_ecc(fd);
}

static void run(int fd, int clean)
{
    struct erase_info_user erase = { .start=0, .length=BLOCK };
    long long offset = 0;
    CHECK(!ioctl(fd,MEMGETBADBLOCK,&offset));
    compare(fd, clean);
    dprintf(2, "RG-NFI verified %s, erasing one block\n", clean ? "pattern" : "blank");
    CHECK(!ioctl(fd,MEMERASE,&erase));
    compare(fd,0);
    if (!clean) {
        uint8_t data[PAGE];
        for (unsigned i=0; i<BLOCK; i+=PAGE) {
            pattern(data,i);
            CHECK(pwrite(fd,data,PAGE,i)==PAGE);
        }
        compare(fd,1);
    }
    CHECK(!ioctl(fd,MEMGETBADBLOCK,&offset));
    dprintf(2, "RG-NFI %s verified all 64 pages, zero ECC errors\n",
            clean ? "erase" : "program");
}

int main(void)
{
    if (getpid()!=1) return 1;
    CHECK(!mount("devtmpfs","/dev","devtmpfs",0,NULL));
    CHECK(!mount("proc","/proc","proc",0,NULL));
    CHECK(!mount("sysfs","/sys","sysfs",0,NULL));
#ifndef SIMULATED
    /* Write to the kernel log so the following B boot can verify results. */
    int logfd = open("/dev/kmsg",O_WRONLY|O_CLOEXEC);
    CHECK(logfd>=0 && dup2(logfd,2)==2);
    if (logfd!=2) close(logfd);
#endif
    char cmd[4096], model[128];
    text("/proc/device-tree/model",model,sizeof(model));
    text("/proc/cmdline",cmd,sizeof(cmd));
#ifdef SIMULATED
    const int id = 0;
    CHECK(!strcmp(model,"linux,dummy-virt") && strstr(cmd,"rgtest=nandsim"));
    CHECK(!strcmp(attr(id,"name"),"NAND simulator partition 0"));
#else
    const int id = 30;
    char board[256], action[32];
    text("/proc/device-tree/compatible",board,sizeof(board));
    CHECK(!strcmp(board,"cyber,rg500l-eu-aa") && !strcmp(model,"MediaTek evb6890v1_64_cpe"));
    text("/proc/device-tree/chosen/rg500l,action",action,sizeof(action));
    CHECK(!strcmp(action,"program") || !strcmp(action,"erase"));
    int slot = 0;
    for (char *arg=strtok(cmd," "); arg; arg=strtok(NULL," ")) {
        if (!strncmp(arg,"bootslot=",9)) CHECK(!slot++ && !strcmp(arg,"bootslot=a"));
        CHECK(strncmp(arg,"ubi.",4) && strncmp(arg,"rgtest=",7));
    }
    CHECK(slot==1 && access("/sys/class/ubi/ubi0",F_OK)<0 && errno==ENOENT);
    CHECK(!strcmp(attr(id,"name"),"rg_scratch") && number(id,"offset")==SCRATCH);
    CHECK(!strcmp(attr(29,"name"),"rootfs_a") && number(29,"offset")==0x13600000);
    CHECK(number(29,"size")==0x10000000-BLOCK && !strcmp(attr(31,"name"),"md1img_b"));
    CHECK(number(31,"offset")==SCRATCH+BLOCK && !strcmp(attr(50,"name"),"pmt"));
    for (int i=0; i<=50; i++)
        CHECK(!!(number(i,"flags") & MTD_WRITEABLE)==(i==id));
    CHECK(access("/sys/class/mtd/mtd51",F_OK)<0 && errno==ENOENT);
#endif
    CHECK(number(id,"size")==BLOCK && number(id,"erasesize")==BLOCK);
    CHECK(number(id,"writesize")==PAGE && number(id,"oobsize")==256);
    CHECK(number(id,"ecc_step_size")==512 && number(id,"ecc_strength")==12);
    char path[32];
    snprintf(path,sizeof(path),"/dev/mtd%d",id);
    int fd = open(path,O_RDWR|O_SYNC|O_NOFOLLOW|O_CLOEXEC);
    struct stat st;
    struct mtd_info_user info;
    CHECK(fd>=0 && !fstat(fd,&st) && S_ISCHR(st.st_mode));
    CHECK(major(st.st_rdev)==90 && minor(st.st_rdev)==(unsigned)id*2);
    CHECK(!ioctl(fd,MEMGETINFO,&info) && info.type==MTD_NANDFLASH);
    CHECK(info.size==BLOCK && info.writesize==PAGE && info.erasesize==BLOCK);
#ifdef SIMULATED
    run(fd,0);
    run(fd,1);
#else
    run(fd,!strcmp(action,"erase"));
#endif
    CHECK(!close(fd));
    finish(1);
}
