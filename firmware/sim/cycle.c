// SPDX-License-Identifier: GPL-2.0-only
/* Disposable QEMU virt only. No block-device paths from a user or package. */
#include "abmedium.h"
#include <linux/fs.h>
#include <linux/if.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/file.h>
#include <sys/statvfs.h>
#include "disk-id.h"

enum { CURRENT, PENDING, RECOVERY };
#define DEST "/tmp/rg-lab-migrate"

static void attach_flash(void)
{
    char token[sizeof(RG_TOKEN)];
    unsigned long long bytes;
    struct stat st;

    for (unsigned i = 0; i < 50 && access("/dev/vda", R_OK); ++i)
        usleep(100000);
    int fd = open("/dev/vda", O_RDONLY | O_NOFOLLOW);
    CHECK(fd >= 0 && !fstat(fd,&st) && S_ISBLK(st.st_mode));
    CHECK(!ioctl(fd, BLKGETSIZE64, &bytes) && bytes == RG_META + 4096 + 32768);
    CHECK(pread(fd,token,sizeof(token),RG_META) == sizeof(token));
    CHECK(!memcmp(token,RG_TOKEN,sizeof(token)) && !close(fd));
    CHECK(access("/dev/vdb",F_OK) < 0 && errno == ENOENT);
    CHECK(access("/sys/class/mtd/mtd0",F_OK) < 0 && errno == ENOENT);
    fd = open("/sim.ko",O_RDONLY|O_NOFOLLOW);
    CHECK(fd >= 0 && !syscall(SYS_finit_module, fd, NAND_ARGS, 0) && !close(fd));
}

static void readonly_bind(const char *src, const char *target)
{
    CHECK(!mount(src,target,NULL,MS_BIND,NULL));
    CHECK(!mount(NULL,target,NULL,MS_BIND|MS_REMOUNT|MS_RDONLY,NULL));
}

static void verify_boot(int slot)
{
    for (int i=1; i<3; i++) {
        int fd = nand(ids[slot][i], O_RDONLY);
        digest(fd, parts[slot][i].bytes, parts[slot][i].sha, 0);
        close_nand(fd);
    }
}

extern void scan_a(int fd);
extern void scan_b(int fd);

/* Bring up a UBI device only for its approved simulated root. */
static void attach_root(int slot, int unit)
{
    int raw = nand(ids[slot][0], O_RDONLY);
    if (slot)
        scan_b(raw);
    else
        scan_a(raw);
    close_nand(raw);
    printf("CYCLE pre-attach %c OK\n", slot ? 'b' : 'a');

    int ctrl = open("/dev/ubi_ctrl", O_RDWR|O_NOFOLLOW);
    struct ubi_attach_req req = { .mtd_num = ids[slot][0], .ubi_num = unit,
                                  .vid_hdr_offset = PAGE, .max_beb_per1024 = 20 };
    CHECK(ctrl>=0 && !ioctl(ctrl, UBI_IOCATT, &req) && !close(ctrl));
    char name[120];
#define ATTR(t, n) do { snprintf(name, sizeof(name), "/sys/class/ubi/ubi%d" t, unit); number(name,n); } while (0)
    ATTR("/mtd_num", ids[slot][0]);
    ATTR("/reserved_for_bad",80);
    ATTR("/bad_peb_count",0);
    ATTR("_0/reserved_ebs",24);
    ATTR("_1/reserved_ebs",916);
    ATTR("_0/corrupted",0);
    ATTR("_1/corrupted",0);
    ATTR("_0/upd_marker",0);
    ATTR("_1/upd_marker",0);
#undef ATTR
    snprintf(name, sizeof(name), "/dev/ubi%d_0", unit);
    int fd=open(name,O_RDONLY|O_NOFOLLOW);
    CHECK(fd>=0);
    digest(fd,24*LEB,roots[slot],1);
    if (!unit) {
        struct ubi_blkcreate_req create = {0};
        CHECK(!ioctl(fd,UBI_IOCVOLCRBLK,&create) || errno==EEXIST);
    }
    CHECK(!close(fd));
}

static void secret_copy(const char *source, const char *target, unsigned limit)
{
    struct stat st, after;
    int fd=open(source,O_RDONLY|O_NOFOLLOW|O_NONBLOCK);
    CHECK(fd>=0 && !fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_uid==0 &&
          st.st_size>0 && st.st_size<=limit && st.st_size<=(off_t)sizeof(buf));
    CHECK(read(fd,buf,st.st_size)==st.st_size && !fstat(fd,&after) &&
          st.st_size==after.st_size && st.st_mtim.tv_sec==after.st_mtim.tv_sec &&
          st.st_mtim.tv_nsec==after.st_mtim.tv_nsec && !close(fd));
    int out=open(target,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600);
    CHECK(out>=0 && write(out,buf,st.st_size)==st.st_size && !fsync(out) && !close(out));
}

/* The installer runs with umask 077. UBIFS upper and upper/etc become
 * the root and /etc directories of the merged system. They must remain
 * traversable by the unprivileged ubus account. Only the stage is private. */
static void check_directories(const char *root, const char *etc)
{
    struct stat st;
    const char *dirs[] = {root,etc};
    for (int i=0; i<2; i++) {
        CHECK(!lstat(dirs[i],&st) && S_ISDIR(st.st_mode) && st.st_uid==0);
        if ((st.st_mode & 07777) != 0755)
            printf("CYCLE rejected permissions %s %04o\n",dirs[i],st.st_mode&07777);
        CHECK((st.st_mode & 07777)==0755);
    }
}

static void stage_config(void)
{
    CHECK(!mkdir(DEST,0700));
    CHECK(!mount("ubi1:rootfs_data", DEST, "ubifs", MS_NODEV|MS_NOSUID|MS_NOEXEC, NULL));
    CHECK(!mkdir(DEST "/upper",0700) && !mkdir(DEST "/work",0700));
    CHECK(!mkdir(DEST "/upper/etc",0700) && !mkdir(DEST "/upper/etc/rg-trial",0700));
    CHECK(!chmod(DEST "/upper",0755) && !chmod(DEST "/upper/etc",0755));
    check_directories(DEST "/upper",DEST "/upper/etc");
    for (int i=0; i<(int)N(selected); i++) {
        char from[100], to[150];
        snprintf(from,sizeof(from),"/etc/config/%s",selected[i]);
        snprintf(to,sizeof(to),DEST "/upper/etc/rg-trial/%s", selected[i]);
        secret_copy(from,to,BLOCK);
    }
    secret_copy("/etc/rg500l/macs", DEST "/upper/etc/rg-trial/macs",72);
    secret_copy("/tmp/rg-cycle-files", DEST "/upper/etc/rg-trial/manifest",2048);
    secret_copy("/tmp/rg-cycle-proof", DEST "/upper/etc/rg-trial/identity",2048);
    int mounted=open(DEST,O_DIRECTORY|O_RDONLY);
    CHECK(mounted>=0 && !syncfs(mounted) && !close(mounted));
    CHECK(!umount(DEST));
    int ctrl=open("/dev/ubi_ctrl",O_RDWR|O_NOFOLLOW), index=1;
    CHECK(ctrl>=0 && !ioctl(ctrl, UBI_IOCDET, &index) && !close(ctrl));
}

/* The only in-system operation is from the already running simulated A. */
static void install_trial(void)
{
    const unsigned char (*t)[8] = transitions;
    struct statvfs fs;
    CHECK(STAGE==CURRENT && getpid()!=1);
    geometry();
    expect("/tmp/rg500l-resident-state", "confirmed\n");
    expect("/rom/etc/rg500l/model","cellular\ngeneric\n7\n");
    expect("/tmp/rg-cycle-phase", RG_TOKEN "\n");
    CHECK(!access("/tmp/rg500l/management-ready",F_OK));
    CHECK(!statvfs("/mnt",&fs) && (fs.f_flag & ST_RDONLY));
    CHECK(!statvfs("/rom",&fs) && (fs.f_flag & ST_RDONLY));
    CHECK(!statvfs("/overlay",&fs) && !(fs.f_flag & ST_RDONLY));
    int lock=open("/tmp/rg500l-slot.lock",O_RDONLY|O_NOFOLLOW);
    CHECK(lock>=0 && !flock(lock,LOCK_EX|LOCK_NB));
    number("/sys/class/ubi/ubi0/mtd_num",ids[0][0]);
    CHECK(access("/sys/class/ubi/ubi1",F_OK)<0 && errno==ENOENT);
    int once=open("/tmp/rg-cycle-started",O_CREAT|O_EXCL|O_WRONLY|O_NOFOLLOW,0600);
    CHECK(once>=0 && !close(once));
    int root=open("/dev/ubiblock0_0",O_RDONLY|O_NOFOLLOW);
    CHECK(root>=0);
    digest(root,24*LEB,roots[0],1);
    CHECK(!close(root));
    verify_boot(0);
    control(t[0],NULL);
    CHECK(!close(input(&manifest)));
    for (unsigned i=0; i<3; i++) CHECK(!close(input(&parts[1][i])));
    CHECK(program(0,1,-1,parts[1]));
    attach_root(1,1);
    stage_config();
    control(t[0],t[1]);
    control(t[1],NULL);
    CHECK(!close(lock));
    puts("CYCLE B staged after signed pair and whitelist checks");
}

int main(int argc, char **argv)
{
    const unsigned char (*t)[8] = transitions;
    const int slot=STAGE==PENDING;
    setvbuf(stdout,NULL,_IONBF,0);
    if (argc==2 && !strcmp(argv[1],"install-in-simulator")) {
        install_trial();
        return 0;
    }
    CHECK(argc==1 && STAGE>=CURRENT && STAGE<=RECOVERY);
    board(attach_flash);
    if (STAGE==CURRENT) {
        for (int i=0; i<3; i++) {
            CHECK(!close(input(&parts[0][i])));
            CHECK(!close(input(&factory[i])));
        }
        CHECK(program(-1,0,-1,parts[0]) && program(-1,1,-1,factory));
        control(NULL,t[0]);
        control(t[0],NULL);
    } else {
        unsigned i=slot ? 1 : 2;
        control(t[i],NULL);
        control(t[i],t[i+1]);
        control(t[i+1],NULL);
    }
    verify_boot(slot);
    attach_root(slot,0);
    CHECK(!mount("/dev/ubiblock0_0","/base","squashfs",MS_RDONLY|MS_NODEV,NULL));
    CHECK(!mount("ubi0:rootfs_data","/rw","ubifs",MS_NODEV|MS_NOSUID,NULL));
    if (STAGE==CURRENT) {
        CHECK(!mkdir("/rw/upper",0755) && !mkdir("/rw/work",0755));
    }
    CHECK(!mount("overlay","/new","overlay",0,"lowerdir=/base,upperdir=/rw/upper,workdir=/rw/work"));
    check_directories("/new","/new/etc");
    readonly_bind("/base","/new/rom");
    CHECK(!mount("/rw","/new/overlay",NULL,MS_MOVE,NULL));
    readonly_bind("/mnt","/new/mnt");
    readonly_bind("/hook","/new/lib/preinit/02_default_set_state");
    readonly_bind("/probe","/new/etc/rc.local");
    if (slot) {
        expect("/new/rom/etc/rg500l/peer","trial-b\n");
        const char *target="/new/etc/rc.d/S10rg-ab-migrate";
        int fd=open(target,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0700);
        CHECK(fd>=0 && !close(fd));
        readonly_bind("/migrate",target);
        if (DAMAGED_CONFIG) {
            /* Virtual B only, after mounting its fresh upper. Keep both
             * signed roots and the manifest untouched. */
            struct stat st;
            fd = open("/new/etc/rg-trial/network", O_WRONLY|O_NOFOLLOW|O_APPEND);
            CHECK(fd >= 0 && !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_nlink == 1);
            CHECK(write(fd, "#", 1) == 1 && !fsync(fd) && !close(fd));
        }
    } else {
        CHECK(access("/new/rom/etc/rg500l/peer",F_OK)<0 && errno==ENOENT);
    }
    expect("/new/rom/etc/rg500l/model","cellular\ngeneric\n7\n");
    struct ifreq req={.ifr_name="eth1"};
    strcpy(req.ifr_newname,"usb0");
    int sock=socket(AF_INET,SOCK_DGRAM,0);
    CHECK(sock>=0 && !ioctl(sock,SIOCSIFNAME,&req) && !close(sock));
    printf("CYCLE selected %c, ubiblock0_0 and UBIFS mtd%u\n",'A'+slot,ids[slot][0]);
    CHECK(!chdir("/new") && !chroot(".") && !setenv("INITRAMFS","1",1));

    if (slot) {
        pid_t watcher = fork();
        CHECK(watcher >= 0);
        if (!watcher) {
            execl("/bin/sh", "sh", "/mnt/diagnose", (char *)NULL);
            _exit(1);
        }
    }
    execl("/sbin/init","/sbin/init",(char *)NULL);
    CHECK(0);
}
