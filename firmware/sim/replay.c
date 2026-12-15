// SPDX-License-Identifier: GPL-2.0-only
/* QEMU only. The virtio disk contains a simulated NAND dump and a copy
 * of the authenticated logical root. Never run programs from that root. */
#include "medium.h"

static const char config[] = "/merged/etc/config/replay";
static const char staging[] = "/merged/etc/config/.replay.tmp";

/* Save the data area of programmed pages; the next nandsim regenerates ECC.
 * Deliberately no sync, UBIFS unmount or UBI detach before the dirty dump. */
static void snapshot(int disk, int nand)
{
    for (int pos=0; pos<SIZE; pos+=PEB) {
        CHECK(pread(nand, block, PEB, pos)==PEB);
        CHECK(pwrite(disk, block, PEB, pos)==PEB);
    }
    CHECK(!fsync(disk));
    struct mtd_ecc_stats ecc;
    CHECK(!ioctl(nand, ECCGETSTATS, &ecc) && !ecc.failed && !ecc.corrected);
}

static void update(const char *value, int commit)
{
    int fd=open(staging,O_WRONLY|O_CREAT|O_TRUNC|O_NOFOLLOW,0600);
    CHECK(fd>=0 && write(fd,value,strlen(value))==(ssize_t)strlen(value));
    CHECK(!fsync(fd) && !close(fd));
    if (commit) CHECK(!rename(staging,config));
    fd=open("/merged/etc/config",O_DIRECTORY|O_RDONLY);
    CHECK(fd>=0 && !fsync(fd) && !close(fd));
}

int main(void)
{
    setvbuf(stdout,NULL,_IONBF,0);
    if (getpid()!=1) return 1;
    CHECK(!mount("devtmpfs","/dev","devtmpfs",0,NULL));
    CHECK(!mount("proc","/proc","proc",0,NULL));
    CHECK(!mount("sysfs","/sys","sysfs",0,NULL));
    CHECK(!strcmp(get("/proc/device-tree/model"),"linux,dummy-virt"));
    const char *phase=strstr(get("/proc/cmdline")," rgtest=replay");
    int step=0;
    CHECK(phase && sscanf(phase," rgtest=replay%d",&step)==1 && step>=1 && step<=4);
    int disk=open("/dev/vda",O_RDWR), nand=open("/dev/mtd0",O_RDWR);
    attach_image(disk,nand);
    CHECK(!mount("/dev/ubiblock0_0","/base","squashfs",MS_RDONLY|MS_NODEV|MS_NOEXEC,NULL));
    CHECK(!strcmp(get("/base/etc/rg500l-trial"),"RAM\n"));
    CHECK(access("/base/etc/config/replay",F_OK)<0 && errno==ENOENT);
    mount_config();
    if (step==1 || step==4) {
        CHECK(access(config,F_OK)<0 && errno==ENOENT);
        CHECK(access(staging,F_OK)<0 && errno==ENOENT);
    }
    if (step==1) {
        update("committed\n",1);
        update("incomplete\n",0);
    } else if (step==2) {
        CHECK(!strcmp(get(config),"committed\n"));
        CHECK(!strcmp(get(staging),"incomplete\n"));
        update("updated\n",1);
    } else if (step==3) {
        CHECK(!strcmp(get(config),"updated\n"));
        CHECK(access(staging,F_OK)<0 && errno==ENOENT);
        unmount_config();
        int vol=open("/dev/ubi0_1",O_RDWR);
        int64_t zero=0;
        CHECK(vol>=0 && !ioctl(vol,UBI_IOCVOLUP,&zero) && !close(vol));
    }
    if (step!=4) snapshot(disk,nand);
    printf("RG-REPLAY %d verified\n",step);
    done(1);
}
