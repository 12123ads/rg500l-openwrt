// SPDX-License-Identifier: GPL-2.0-only
/* Shared QEMU-only AB256 target and image checks. */
#pragma once
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <mbedtls/sha256.h>
#include <mtd/mtd-user.h>
#include <mtd/ubi-user.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

struct piece { const char *path; unsigned bytes; const char *sha; };
#include "inputs.h"

enum { PAGE = 4096, BLOCK = 262144, LEB = 253952, MISC = 3, HEAD = 2048 };
#ifdef FACTORY_OTA
static const unsigned ids[2][3] = {{29,28,27}, {42,41,40}};
#else
static const unsigned ids[2][3] = {{7,6,5}, {11,10,9}};
#endif
static unsigned char buf[BLOCK];
static const unsigned char blank[PAGE] = { [0 ... PAGE-1] = 255 };
static const unsigned char prefix[8] = {0,'A','B','0',255,255,255,255};
#define N(a) (sizeof(a)/sizeof((a)[0]))
#define CHECK(x) do { if (!(x)) { printf("RG-AB STOP line %d errno %d\n", __LINE__, errno); \
    if (getpid() == 1) { reboot(RB_POWER_OFF); } _exit(1); } } while (0)

static void expect(const char *file, const char *want)
{
    char text[2048];
    int fd = open(file, O_RDONLY|O_NOFOLLOW);
    CHECK(fd >= 0);
    ssize_t size = read(fd, text, sizeof(text));
    size_t n = strlen(want) + !strcmp(file, "/proc/device-tree/model");
    if (size != (ssize_t)n || memcmp(text, want, n)) {
        printf("RG-AB mismatch %s\n", file);
        CHECK(0);
    }
    CHECK(!close(fd));
}

static void number(const char *name, unsigned value)
{
    char text[40];
    snprintf(text, sizeof(text), "%u\n", value);
    expect(name, text);
}

static int nand(unsigned id, int mode)
{
    char path[80];
    struct mtd_info_user info;
    struct stat st;
    CHECK(id == MISC || id == ids[0][0] || id == ids[0][1] || id == ids[0][2] ||
          id == ids[1][0] || id == ids[1][1] || id == ids[1][2]);
    snprintf(path, sizeof(path), "/dev/mtd%u", id);
    int fd = open(path, mode | O_NOFOLLOW);
    CHECK(fd >= 0 && !fstat(fd, &st) && S_ISCHR(st.st_mode) && st.st_rdev == makedev(90, 2*id));
    CHECK(!ioctl(fd, MEMGETINFO, &info) && info.size == sizes[id]*BLOCK &&
          info.erasesize == BLOCK && info.writesize == PAGE && info.type == MTD_NANDFLASH);
    return fd;
}

static void close_nand(int fd)
{
    struct mtd_ecc_stats s;
    CHECK(!ioctl(fd, ECCGETSTATS, &s) && !s.badblocks && !s.failed && !s.corrected);
    CHECK(!close(fd));
}

static void geometry(void)
{
    CHECK(!geteuid());
    expect("/proc/device-tree/model", "linux,dummy-virt");
    expect("/proc/cmdline", EXPECTED_CMD);
    unsigned start = 0;
    for (unsigned i=0; i<N(sizes); i++) {
        char path[80], name[80];
        snprintf(path, sizeof(path), "/sys/class/mtd/mtd%u/name", i);
        snprintf(name, sizeof(name), "NAND simulator partition %u\n", i);
        expect(path, name);
        snprintf(path, sizeof(path), "/sys/class/mtd/mtd%u/offset", i);
        number(path, start*BLOCK);
        snprintf(path, sizeof(path), "/sys/class/mtd/mtd%u/size", i);
        number(path, sizes[i]*BLOCK);
        start += sizes[i];
    }
    char next[64];
    snprintf(next,sizeof(next),"/sys/class/mtd/mtd%zu",N(sizes));
    CHECK(start == 4096 && access(next, F_OK) && errno == ENOENT);
}

static void board(void (*setup)(void))
{
    CHECK(getpid() == 1 && !geteuid());
    CHECK(!mount("devtmpfs", "/dev", "devtmpfs", 0, NULL));
    CHECK(!mount("proc", "/proc", "proc", 0, NULL));
    CHECK(!mount("sysfs", "/sys", "sysfs", 0, NULL));
    expect("/proc/device-tree/model", "linux,dummy-virt");
    expect("/proc/cmdline", EXPECTED_CMD);
    if (setup)
        setup();
    geometry();
}

static void digest(int fd, unsigned bytes, const char *sha, int exact)
{
    mbedtls_sha256_context ctx;
    unsigned char out[32];
    char text[65];
    mbedtls_sha256_init(&ctx);
    CHECK(!mbedtls_sha256_starts(&ctx, 0));
    while (bytes) {
        unsigned n = bytes > LEB ? LEB : bytes;
        CHECK(read(fd, buf, n) == n && !mbedtls_sha256_update(&ctx, buf, n));
        bytes -= n;
    }
    CHECK(!exact || read(fd, buf, 1) == 0);
    CHECK(!mbedtls_sha256_finish(&ctx, out));
    mbedtls_sha256_free(&ctx);
    for (int i=0; i<32; i++) snprintf(text+2*i, 3, "%02x", out[i]);
    CHECK(!strcmp(text, sha));
}

static int input(const struct piece *p)
{
    int fd = open(p->path, O_RDONLY|O_NOFOLLOW);
    struct stat st;
    CHECK(fd >= 0 && !fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_size == p->bytes);
    digest(fd, p->bytes, p->sha, 1);
    CHECK(lseek(fd,0,SEEK_SET)==0);
    return fd;
}

static void erase(int fd, unsigned start)
{
    struct erase_info_user erase = { .start=start, .length=BLOCK };
    long long at = start;
    CHECK(!ioctl(fd, MEMGETBADBLOCK, &at) && !ioctl(fd, MEMERASE, &erase));
}

static void control(const unsigned char *from, const unsigned char *to)
{
    int fd = nand(MISC, to ? O_RDWR : O_RDONLY);
    static unsigned char raw[4][BLOCK];
    for (int i=0; i<4; i++) {
        CHECK(pread(fd,raw[i],BLOCK,i*BLOCK)==BLOCK);
        if (from)
            CHECK(!memcmp(raw[i]+HEAD,prefix,8) && !memcmp(raw[i]+HEAD+8,from,8) &&
                  !memcmp(raw[i]+HEAD,raw[0]+HEAD,32));
        else
            CHECK(!memcmp(raw[i],blank,PAGE));
    }
    for (int i=3; to && i>=0; i--) {
        memcpy(raw[i]+HEAD,prefix,8);
        memcpy(raw[i]+HEAD+8,to,8);
        erase(fd,i*BLOCK);
        for (unsigned j=0; j<BLOCK; j+=PAGE)
            if (memcmp(raw[i]+j,blank,PAGE))
                CHECK(pwrite(fd,raw[i]+j,PAGE,i*BLOCK+j)==PAGE);
    }
    close_nand(fd);
    if (to) sync();
}

/* Stop after the first written page of the selected region. No later
 * region or control update may be reached on this attempt. */
static int program(int active, int target, int interrupt, const struct piece files[3])
{
    CHECK(target >= 0 && target < 2 && active != target);
    for (int j=0; j<3; j++) {
        const struct piece *p = &files[j];
        unsigned id = ids[target][j];
        CHECK(p->bytes > 0 && p->bytes <= sizes[id]*BLOCK);
        int in = input(p);
        int fd = nand(id,O_RDWR);
        for (unsigned off=0; off<sizes[id]*BLOCK; off+=BLOCK) {
            erase(fd,off);
            if (off >= p->bytes) continue;
            unsigned n = p->bytes - off < BLOCK ? p->bytes - off : BLOCK;
            memset(buf,255,BLOCK);
            CHECK(read(in,buf,n)==n);
            for (unsigned k=0; k<n; k+=PAGE) {
                if (!memcmp(buf+k,blank,PAGE)) continue;
                CHECK(pwrite(fd,buf+k,PAGE,off+k)==PAGE);
                if (interrupt == j) {
                    close_nand(fd);
                    CHECK(!close(in));
                    return 0;
                }
            }
        }
        close_nand(fd);
        CHECK(!close(in));
        sync();
    }
    return 1;
}

