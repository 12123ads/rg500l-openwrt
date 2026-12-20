// SPDX-License-Identifier: GPL-2.0-only
/* QEMU-only drill. No external block device, shared directory or network. */
#include "abmedium.h"

static void migrate_config(int write_config)
{
    CHECK(!mount("ubi0:rootfs_data","/data","ubifs",MS_NODEV|MS_NOSUID|MS_NOEXEC|
                 (write_config ? 0 : MS_RDONLY),NULL));
    if (write_config) {
        const char *dirs[] = {"/data/upper","/data/work","/data/upper/etc","/data/upper/etc/config"};
        for (unsigned i=0; i<N(dirs); i++)
            CHECK(!mkdir(dirs[i],0755));
    }
    for (unsigned i=0; i<N(configs); i++) {
        char name[96];
        const struct piece *p = &configs[i];
        snprintf(name,sizeof(name),"/data/upper/etc/config%s",p->path);
        if (write_config) {
            int in = input(p);
            int out = open(name,O_CREAT|O_WRONLY|O_EXCL|O_NOFOLLOW,0600);
            CHECK(p->bytes <= sizeof(buf) && read(in,buf,p->bytes)==p->bytes && !close(in));
            CHECK(out>=0 && write(out,buf,p->bytes)==p->bytes && !fsync(out) && !close(out));
        } else {
            int in = open(name,O_RDONLY|O_NOFOLLOW);
            CHECK(in>=0);
            digest(in,p->bytes,p->sha,1);
            CHECK(!close(in));
        }
    }
    CHECK(access("/data/upper/etc/config/not_migrated",F_OK) && errno==ENOENT);
    CHECK(!umount("/data"));
}

static void validate_slot(int slot, int migrate)
{
    for (int i=1; i<3; i++) {
        int fd = nand(ids[slot][i],O_RDONLY);
        digest(fd,parts[slot][i].bytes,parts[slot][i].sha,0);
        close_nand(fd);
    }
#ifdef PEER_TRIAL
    int factory = 0;
#else
    int factory = slot;
#endif
    int ctrl = open("/dev/ubi_ctrl",O_RDWR|O_NOFOLLOW);
    struct ubi_attach_req req = { .mtd_num=ids[slot][0], .ubi_num=0, .vid_hdr_offset=PAGE,
                                   .max_beb_per1024=factory ? 2 : 20 };
    CHECK(ctrl>=0 && !ioctl(ctrl,UBI_IOCATT,&req));
    number("/sys/class/ubi/ubi0/mtd_num",ids[slot][0]);
    number("/sys/class/ubi/ubi0/reserved_for_bad",factory ? 8 : 80);
    number("/sys/class/ubi/ubi0_0/reserved_ebs",factory ? 123 : 24);
    number("/sys/class/ubi/ubi0_1/reserved_ebs",factory ? 889 : 916);
    expect("/sys/class/ubi/ubi0_0/name","rootfs\n");
    expect("/sys/class/ubi/ubi0_1/name","rootfs_data\n");
    int root = open("/dev/ubi0_0",O_RDONLY|O_NOFOLLOW);
    CHECK(root>=0);
    digest(root,(factory ? 123 : 24)*LEB,roots[slot],1);
#ifdef PEER_TRIAL
    struct ubi_blkcreate_req req_block = {0};
    CHECK(!ioctl(root, UBI_IOCVOLCRBLK, &req_block) || errno == EEXIST);
    number("/sys/class/block/ubiblock0_0/size", 24 * LEB / 512);
    CHECK(!mount("/dev/ubiblock0_0", "/data", "squashfs", MS_RDONLY|MS_NODEV, NULL));
    expect("/data/etc/rg500l/model", "cellular\ngeneric\n7\n");
    CHECK(access("/data/sbin/rgfull", F_OK) && errno == ENOENT);
    CHECK(!access("/data/sbin/procd", X_OK) && !access("/data/sbin/init", X_OK));
    if (slot) {
        expect("/data/etc/rg500l/peer", "trial-b\n");
        CHECK(access("/data/lib/rg500l/download-check", F_OK) && errno == ENOENT);
    } else {
        CHECK(access("/data/etc/rg500l/peer", F_OK) && errno == ENOENT);
        CHECK(!access("/data/lib/rg500l/download-check", X_OK));
    }
    CHECK(!umount("/data") && !ioctl(root, UBI_IOCVOLRMBLK));
#endif
    CHECK(!close(root));
    migrate_config(migrate);
    int id=0;
    CHECK(!ioctl(ctrl,UBI_IOCDET,&id) && !close(ctrl));
}

int main(void)
{
    setvbuf(stdout,NULL,_IONBF,0);
    board(NULL);
    for (int slot=0; slot<2; slot++)
        for (int region=0; region<3; region++)
            CHECK(!close(input(&parts[slot][region])));
#ifdef PEER_TRIAL
    /* Only A can be the baseline. Never treat this trial B as confirmed. */
    int first = 1;
#else
    int first = 0;
#endif
    CHECK(program(-1,1-first,-1,parts[1-first]));
    validate_slot(1-first,1);
    control(NULL,transitions[first][0]);
    for (int target=first; target<2; target++) {
        const unsigned char (*t)[8] = transitions[target];
        int active=1-target;
        control(t[0],NULL);
        for (int failure=0; failure<3; failure++) {
            CHECK(!program(active,target,failure,parts[target]));
            control(t[0],NULL);
            validate_slot(active,0);
        }
        printf("RG-AB %c interrupted root/sig/boot, original still valid\n",'A'+target);
        CHECK(program(active,target,-1,parts[target]));
        validate_slot(target,1);
        validate_slot(target,0);
        control(t[0],t[1]);
        control(t[1],t[2]);
        control(t[2],t[3]);
        validate_slot(active,0);
        printf("RG-AB %c unconfirmed -> %c, signed root and configuration OK\n",
               'A'+target,'A'+active);
#ifdef PEER_TRIAL
        if (target) {
            control(t[3],NULL);
            puts("RG-AB B trial ended, no confirmation");
            continue;
        }
#endif
        /* Separate successful trial in the simulator, never a live confirmation. */
        control(t[3],t[1]);
        control(t[1],t[2]);
        validate_slot(target,0);
        control(t[2],t[4]);
        control(t[4],NULL);
        printf("RG-AB %c reattached, configuration preserved, confirmed in simulator\n",'A'+target);
    }
    puts("RG-AB PASS");
    reboot(RB_POWER_OFF);
    return 1;
}
