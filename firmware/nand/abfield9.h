// SPDX-License-Identifier: GPL-2.0-only
/* Shared by the two fixed serial-nine field helpers after abio.c. */
#ifndef RG_AB_FIELD9_H
#define RG_AB_FIELD9_H
#define FIELD9_BATCH "b60ac5f9a2b26ae495d6428d3f5c831b"
#define FIELD9_MANIFEST "101ae81f43f68b43f68ed81a16628906d8ceb3f38ef5c8d8ccda314113fd1452"
#define RECOVERY_B "0e0600000f010100"

static void recovery(const struct ab_live *l,const char *boot)
{
    CHECK(l->serial==9 && l->active==1 && !l->rollback && l->uptime>300 &&
          !strcmp(l->id,boot) && !strcmp(l->batch,FIELD9_BATCH) &&
          !strcmp(l->state,"recovery") && !strcmp(l->control,RECOVERY_B));
}

static void check_pmt(void)
{
    /* ab_check_seed has checked all 50 sysfs rows against the same map. */
    int fd=open("/dev/mtd49ro",O_RDONLY|SAFE);
    struct stat st;
    struct mtd_info_user info;
    const unsigned size=524288;
    char hash[65];
    CHECK(fd>=0 && !fstat(fd,&st) && S_ISCHR(st.st_mode) && st.st_rdev==makedev(90,99) &&
          !ioctl(fd,MEMGETINFO,&info) && info.type==MTD_NANDFLASH && !(info.flags&MTD_WRITEABLE) &&
          info.size==size && info.writesize==PAGE && info.erasesize==BLOCK && regions[49].sha);
    for (int64_t off=0;off<size;off+=BLOCK)
        CHECK(!ioctl(fd,MEMGETBADBLOCK,&off));
    CHECK(!ab_sha256_fd(fd,size,hash) && !strcmp(hash,regions[49].sha));
    check_ecc(fd);
    CHECK(!close(fd));
}

static void check_release(const struct ab_live *l,struct ab_release *r)
{
    struct ab_txn t;
    char batch[33],hash[65];
    CHECK(!ab_verify_cached_manifest(AB_CURRENT,AB_KEY,r) && r->version==1 &&
          r->serial==9 && !strcmp(r->batch,FIELD9_BATCH) && !strcmp(r->manifest_sha256,FIELD9_MANIFEST));
    CHECK(!ab_txn_read(AB_STATE,&t) && ab_txn_matches(&t,r) && !strcmp(t.phase,"complete") &&
          !ab_applied(batch,hash) && !strcmp(batch,r->batch));
    CHECK(!ab_check_seed(l,r) && !ab_services(l));
    check_pmt();

    /* Verify the actual fallback boot and signature to the NAND boundary.
     * Read the mounted, immutable logical root through ubiblock. The UBIFS
     * configuration volume is live and has no release-file digest. */
    const struct ab_slot *b=&r->slots[1];
    for (int row=BOOT;row<=SIG;row++) {
        struct source src=clone_source(l,row,&b->regions[row]);
        CHECK(!close(src.fd));
    }
    int backing=nand_open(l,1,ROOT,O_RDONLY);
    int fd=open("/dev/ubiblock0_0",O_RDONLY|SAFE);
    struct stat st,rom;
    uint64_t size;
    CHECK(fd>=0 && !fstat(fd,&st) && S_ISBLK(st.st_mode) && !stat("/rom",&rom) &&
          st.st_rdev==rom.st_dev && !ioctl(fd,BLKGETSIZE64,&size) &&
          size==(uint64_t)b->root_lebs*(BLOCK-2*PAGE) && !ab_sha256_fd(fd,size,hash) &&
          !strcmp(hash,b->root_sha256) && !close(fd));
    check_ecc(backing);
    CHECK(!close(backing));
}

#endif
