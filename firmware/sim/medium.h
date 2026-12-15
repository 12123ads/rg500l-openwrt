// SPDX-License-Identifier: GPL-2.0-only
#pragma once
/* Only used in nandsim. The host checks the appended reference before each boot. */
#include "common.h"
#include <linux/fs.h>
#include <mtd/mtd-user.h>
#include <stdint.h>

enum { PAGE = 4096, PEB = 262144, SIZE = 1024 * PEB };
static unsigned char block[PEB], reference[PEB], empty[PAGE];

static void restore(int disk, int nand)
{
    memset(empty, 0xff, sizeof(empty));
    for (int pos=0; pos<SIZE; pos+=PEB) {
        CHECK(pread(disk, block, PEB, pos)==PEB);
        for (int off=0; off<PEB; off+=PAGE)
            if (memcmp(block+off, empty, PAGE))
                CHECK(pwrite(nand, block+off, PAGE, pos+off)==PAGE);
    }
}

static void verify_root(int disk, uint64_t bytes)
{
    int root=open("/dev/ubi0_0",O_RDONLY);
    CHECK(root>=0 && bytes>0 && bytes<SIZE);
    for (uint64_t pos=0; pos<bytes;) {
        ssize_t n=bytes-pos>PEB ? PEB : bytes-pos;
        CHECK(pread(disk, reference, n, SIZE+pos)==n);
        CHECK(read(root, block, n)==n);
        if (memcmp(block, reference, n)) {
            puts("RG-NAND root volume content mismatch");
            done(0);
        }
        pos+=n;
    }
    CHECK(read(root, block, 1)==0);
    struct ubi_blkcreate_req req={0};
    CHECK(!ioctl(root,UBI_IOCVOLCRBLK,&req) || errno==EEXIST);
    CHECK(!close(root));
}

static void attach_image(int disk, int nand)
{
    CHECK(strstr(get("/sys/class/mtd/mtd0/name"),"NAND simulator"));
    CHECK(atoi(get("/sys/class/mtd/mtd0/size"))==SIZE);
    CHECK(atoi(get("/sys/class/mtd/mtd0/writesize"))==PAGE);
    CHECK(atoi(get("/sys/class/mtd/mtd0/erasesize"))==PEB);
    uint64_t bytes=0;
    CHECK(disk>=0 && nand>=0 && !ioctl(disk,BLKGETSIZE64,&bytes) && bytes>SIZE);
    restore(disk,nand);
    int ctrl=open("/dev/ubi_ctrl",O_RDWR);
    CHECK(ctrl>=0);
    attach(ctrl);
    CHECK(!strcmp(get("/sys/class/ubi/ubi0_1/name"),"rootfs_data\n"));
    CHECK(!strcmp(get("/sys/class/ubi/ubi0/avail_eraseblocks"),"0\n"));
    int data_lebs=atoi(get("/sys/class/ubi/ubi0_1/reserved_ebs"));
    int root_lebs=atoi(get("/sys/class/ubi/ubi0_0/reserved_ebs"));
    int reserved=atoi(get("/sys/class/ubi/ubi0/reserved_for_bad"));
    CHECK(root_lebs>0 && (uint64_t)root_lebs*(PEB-2*PAGE)==bytes-SIZE);
    /* Two volume tables, one wear-levelling block and one atomic change. */
    CHECK(data_lebs>=128 && root_lebs+data_lebs+reserved+4==SIZE/PEB);
    CHECK(!strcmp(get("/sys/class/ubi/ubi0_0/name"),"rootfs\n"));
    CHECK(!strcmp(get("/sys/class/ubi/ubi0/mtd_num"),"0\n"));
    CHECK(!strcmp(get("/sys/class/ubi/ubi0/ro_mode"),"0\n"));
    CHECK(!strcmp(get("/sys/class/ubi/ubi0/eraseblock_size"),"253952\n"));
    verify_root(disk,bytes-SIZE);
    CHECK(!close(ctrl));
}
