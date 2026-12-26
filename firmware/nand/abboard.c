// SPDX-License-Identifier: GPL-2.0-only
/* Physical AB256 probes only. The parent retains the slot lock. Run each
 * fail-closed probe in a child so even a failed NAND check releases all fds. */
#define _GNU_SOURCE
#include "abruntime.h"
#include "abrefs.h"
#include <string.h>
#include "abunit.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <mbedtls/sha256.h>
#include <mntent.h>
#include <mtd/mtd-user.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>


#define CHECK(x) do { if (!(x)) { dprintf(2,"AB board check failed at %d\n",__LINE__); _exit(1); } } while (0)
#define SAFE (O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK)
#define DT "/proc/device-tree/"
#define NAND DT "nfi@11005000/nand@0/"
#define CHOSEN DT "chosen/"
#define UBI "/sys/class/ubi/"
#define MTD "/sys/class/mtd/"
#define PREINIT "/rom/lib/preinit/02_default_set_state"
#define MODE "/sys/bus/platform/drivers/syscon-reboot-mode/10007000.watchdog:reboot-mode/of_node/"
enum { PAGE=4096, BLOCK=262144 };
_Static_assert(sizeof(regions)/sizeof(*regions)==50,"AB256 geometry");

static size_t read_small(const char *path,char *buf,size_t cap)
{
    int fd=open(path,O_RDONLY|SAFE);
    CHECK(fd>=0);
    size_t used=0;
    for (;;) {
        ssize_t n=read(fd,buf+used,cap-used);
        CHECK(n>=0);
        if (!n) break;
        used+=n;
        CHECK(used<cap);
    }
    CHECK(!close(fd));
    buf[used]=0;
    return used;
}

static void expect(const char *path,const char *value,size_t n)
{
    char buf[256];
    CHECK(read_small(path,buf,sizeof(buf))==n && !memcmp(buf,value,n));
}
#define TEXT(path,value) expect(path,value "\n",sizeof(value))
#define PROP(path,value) expect(path,value,strlen(value)+1)

static void line(const char *path,char *buf,size_t cap)
{
    size_t n=read_small(path,buf,cap);
    CHECK(n && buf[n-1]=='\n' && !memchr(buf,0,n));
    buf[n-1]=0;
}

static void check_ecc(int fd)
{
    struct mtd_ecc_stats stats;
    CHECK(!ioctl(fd,ECCGETSTATS,&stats) && !stats.failed && !stats.corrected && !stats.badblocks);
}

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

static void check_mounts(void)
{
    int fd = open("/proc/self/mounts", O_RDONLY | SAFE);
    int root = 0, upper = 0, rom = 0, bound = 0;
    struct mntent *m;
    struct stat st;
    struct statvfs fs;
    char state[2];

    CHECK(fd >= 0);
    FILE *file = fdopen(fd, "r");
    CHECK(file);
    while ((m = getmntent(file))) {
        if (!strcmp(m->mnt_dir, "/")) {
            CHECK(!strcmp(m->mnt_type, "overlay") && hasmntopt(m, "rw") &&
                  (!strcmp(m->mnt_fsname, "overlayfs:/overlay") || !strcmp(m->mnt_fsname, "overlay")) &&
                  (hasmntopt(m, "lowerdir=/") || hasmntopt(m, "lowerdir=/rom")) &&
                  hasmntopt(m, "upperdir=/overlay/upper") && hasmntopt(m, "workdir=/overlay/work"));
            root++;
        } else if (!strcmp(m->mnt_dir, "/overlay")) {
            CHECK(!strcmp(m->mnt_type, "ubifs") && hasmntopt(m, "rw") &&
                  (!strcmp(m->mnt_fsname, "/dev/ubi0_1") || !strcmp(m->mnt_fsname, "ubi0:rootfs_data")));
            upper++;
        } else if (!strcmp(m->mnt_dir, "/rom")) {
            CHECK(!strcmp(m->mnt_type, "squashfs") && hasmntopt(m, "ro") &&
                  !strcmp(m->mnt_fsname, "/dev/ubiblock0_0"));
            rom++;
        } else if (!strcmp(m->mnt_dir, PREINIT)) {
            CHECK(hasmntopt(m, "ro"));
            bound++;
        } else {
            CHECK(strncmp(m->mnt_dir,"/rom/",5) && strncmp(m->mnt_dir,"/overlay/",9) &&
                  strncmp(m->mnt_fsname,"/dev/mtd",8) && strcmp(m->mnt_type,"ubifs"));
        }
    }
    CHECK(feof(file) && !ferror(file) && !fclose(file));
    CHECK(root == 1 && upper == 1 && rom == 1 && bound == 1);
    CHECK(!lstat(PREINIT,&st) && S_ISREG(st.st_mode) && st.st_size>0 && st.st_size<=32768);
    CHECK(!statvfs(PREINIT,&fs) && (fs.f_flag & ST_RDONLY));
    CHECK(readlink("/overlay/.fs_state",state,sizeof(state))==1 && state[0]=='2');
}

static int record_ok(const unsigned char h[4][32], unsigned serial, unsigned active)
{
    if (memcmp(h[0],"\0AB0\xff\xff\xff\xff",8)) return 0;
    for (unsigned i=1;i<4;i++)
        if (memcmp(h[i],h[0],32)) return 0;
    const unsigned char *p=h[0]+8;
    if (!((p[0]==15 && p[4]==14) || (p[0]==14 && p[4]==15)) ||
        p[1]>6 || p[5]>6 || p[2]>1 || p[6]>1)
        return 0;
    if (!p[3] && !p[7])
        return 1;
    const unsigned char *source=p+4*active, *peer=p+4*(1-active);
    return serial>=10 && source[0]==15 && source[2]==1 && source[3]==2 &&
           !peer[2] && !peer[3];
}

static void layout(unsigned i,const struct ab_live *l)
{
    char dev[32];
    int writable=ab_partition_writable(i,regions[i].name,l->active);
    snprintf(dev,sizeof(dev),"90:%u",2*i);
    property(i,"dev",dev);
    property(i,"name",regions[i].name);
    property(i,"offset",regions[i].offset);
    property(i,"size",regions[i].size);
    property(i,"flags",writable?"0x400":"0x0");
    property(i,"writesize","4096");
    property(i,"erasesize","262144");
    if (i!=3) return;
    property(i,"bad_blocks","0");
    property(i,"ecc_failures","0");
    property(i,"corrected_bits","0");
}

static void control(struct ab_live *l)
{
    unsigned char h[4][32];
    layout(3,l);
    int fd=mtd(3);
    for (int i=0;i<4;i++) {
        int64_t pos=i*BLOCK;
        CHECK(!ioctl(fd,MEMGETBADBLOCK,&pos) && pread(fd,h[i],32,pos+2048)==32);
    }
    check_ecc(fd);
    CHECK(!close(fd) && record_ok(h,l->serial,l->active));
    for (int i=0;i<8;i++) snprintf(l->control+2*i,3,"%02x",h[0][8+i]);
}

static int release_info(struct ab_live *l,const char *s)
{
    char buf[64],slot;
    if (sscanf(s,"%10u\n%32[0123456789abcdef]\n%c",&l->serial,l->batch,&slot)!=3 ||
        l->serial<10 || l->serial>INT_MAX || strlen(l->batch)!=32 ||
        (slot!='a' && slot!='b')) return 0;
    l->active=slot=='b';
    snprintf(buf,sizeof(buf),"%u\n%s\n%c\n",l->serial,l->batch,slot);
    return !strcmp(s,buf);
}

static int command_ok(char *s,unsigned b)
{
    int slots=0;
    for (char *p=strtok(s," \t");p;p=strtok(NULL," \t")) {
        if (!strncmp(p,"init=",5) || !strncmp(p,"rdinit=",7) || !strncmp(p,"rgtest",6) ||
            !strncmp(p,"mtdparts=",9) || !strncmp(p,"ubi.",4)) return 0;
        if (!strncmp(p,"bootslot=",9)) {
            if (strcmp(p,b?"bootslot=b":"bootslot=a")) return 0;
            slots++;
        }
    }
    return slots==1;
}

static void selectors(const char *path,const char *allowed,unsigned serial)
{
    DIR *d=opendir(path);
    CHECK(d);
    int found=0, med=0;
    for (;;) {
        errno=0;
        struct dirent *e=readdir(d);
        if (!e) { CHECK(!errno); break; }
        if (strncmp(e->d_name,"rg500l,",7)) continue;
        const char *key=e->d_name+7;
        if (allowed) {
            CHECK(!strcmp(key,allowed));
            found++;
        } else if (!strcmp(key,"med-resident")) {
            char file[PATH_MAX];
            CHECK(serial>=39 && !med++);
            int n=snprintf(file,sizeof(file),"%s%s",path,e->d_name);
            CHECK(n>0 && (size_t)n<sizeof(file));
            expect(file,"",0);
        } else {
            CHECK(!strcmp(key,"action") || !strcmp(key,"kernel-sha256") ||
                  !strcmp(key,"release") || !strcmp(key,"preinit-sha256") ||
                  !strcmp(key,"root-sha256") || !strcmp(key,"root-lebs") || !strcmp(key,"data-lebs"));
        }
    }
    CHECK(!closedir(d) && found==(allowed!=NULL));
    if (!allowed && serial==39) CHECK(med);
}

static void live_read(struct ab_live *l)
{
    char buf[4096],action[32],path[128];
    struct timespec now;
    struct statvfs fs;
    struct stat dev,root;
    CHECK(!lstat("/dev/ubiblock0_0",&dev) && S_ISBLK(dev.st_mode));
    CHECK(!lstat("/rom",&root) && S_ISDIR(root.st_mode) && root.st_dev==dev.st_rdev &&
          !statvfs("/rom",&fs) && (fs.f_flag & ST_RDONLY));
    TEXT("/tmp/sysinfo/board_name","cyber,rg500l-eu-aa");
    PROP(DT "model","MediaTek evb6890v1_64_cpe");
    unit();
    TEXT("/rom/etc/rg500l/model","cellular\ngeneric\n8");
    size_t n=read_small("/rom/etc/rg500l/release",buf,sizeof(buf));
    CHECK(n==strlen(buf) && release_info(l,buf));
    line("/proc/cmdline",buf,sizeof(buf));
    CHECK(command_ok(buf,l->active));
    n=read_small(CHOSEN "rg500l,action",action,sizeof(action));
    CHECK(n==strlen(action)+1);
    CHECK(!strcmp(action,l->active?"ab-b":"ab-a"));
    selectors(CHOSEN,NULL,l->serial);
    selectors(NAND,action,l->serial);
    snprintf(path,sizeof(path),NAND "rg500l,%s",action);
    expect(path,"",0);
    line("/proc/sys/kernel/random/boot_id",buf,sizeof(buf));
    CHECK(ab_uuid(buf));
    memcpy(l->id,buf,37);
    line("/tmp/rg500l-resident-state",buf,sizeof(buf));
    CHECK(!strcmp(buf,"pending") || !strcmp(buf,"confirmed") || !strcmp(buf,"recovery"));
    strcpy(l->state,buf);
    CHECK(!clock_gettime(CLOCK_BOOTTIME,&now) && now.tv_sec>=0 && now.tv_sec<=UINT_MAX);
    l->uptime=now.tv_sec;
    expect(UBI "ubi0/mtd_num",l->active?"42\n":"29\n",3);
    control(l);
}

static void absent(const char *path)
{
    struct stat st;
    CHECK(lstat(path,&st)<0 && errno==ENOENT);
}

static void geometry(const struct ab_live *l)
{
    check_mounts();
    for (unsigned i=0;i<50;i++) layout(i,l);
    absent(MTD "mtd50");
    DIR *d=opendir(UBI);
    CHECK(d);
    for (;;) {
        errno=0;
        struct dirent *e=readdir(d);
        if (!e) { CHECK(!errno); break; }
        CHECK(strncmp(e->d_name,"ubi",3) || !strcmp(e->d_name,"ubi0") ||
              !strcmp(e->d_name,"ubi0_0") || !strcmp(e->d_name,"ubi0_1"));
    }
    CHECK(!closedir(d));
    TEXT(UBI "ubi0/ro_mode","0");
    TEXT(UBI "ubi0_0/name","rootfs");
    TEXT(UBI "ubi0_1/name","rootfs_data");
    expect(UBI "ubi0/mtd_num",l->active?"42\n":"29\n",3);
    TEXT(UBI "ubi0/bad_peb_count","0");
    TEXT(UBI "ubi0_0/corrupted","0");
    TEXT(UBI "ubi0_1/corrupted","0");
    TEXT(UBI "ubi0_0/upd_marker","0");
    TEXT(UBI "ubi0_1/upd_marker","0");
}

enum probe { LIVE, SEED, SERVICES, DOWNLOAD };

static void verify_seed(const struct ab_live *l,const struct ab_release *r)
{
    CHECK(l->active<2 && r->version==2 && l->serial==r->serial && !strcmp(l->batch,r->batch));
    geometry(l);
    const struct ab_slot *s=&r->slots[l->active];
    char buf[32],identity[64];
    snprintf(identity,sizeof(identity),"%u\n%s\n%c\n",l->serial,l->batch,l->active?'b':'a');
    PROP(CHOSEN "rg500l,release",identity);
    PROP(CHOSEN "rg500l,preinit-sha256",s->preinit);
    PROP(CHOSEN "rg500l,kernel-sha256",s->kernel);
    PROP(CHOSEN "rg500l,root-sha256",s->root_sha256);
    snprintf(buf,sizeof(buf),"%u",s->root_lebs);
    PROP(CHOSEN "rg500l,root-lebs",buf);
    snprintf(buf,sizeof(buf),"%u",s->data_lebs);
    PROP(CHOSEN "rg500l,data-lebs",buf);
    snprintf(buf,sizeof(buf),"%u\n",s->root_lebs);
    expect(UBI "ubi0_0/reserved_ebs",buf,strlen(buf));
    snprintf(buf,sizeof(buf),"%u\n",s->data_lebs);
    expect(UBI "ubi0_1/reserved_ebs",buf,strlen(buf));
    snprintf(buf,sizeof(buf),"%u\n",s->root_lebs*(BLOCK-2*PAGE));
    expect(UBI "ubi0_0/data_bytes",buf,strlen(buf));
}

static int download_ok(const struct ab_live *l)
{
    const char *a=l->control+8*l->active,*b=l->control+8*(1-l->active);
    return l->serial>=10 && !strcmp(l->state,"confirmed") && l->uptime>300 &&
           !memcmp(a,"0f0",3) && a[3]>='0' && a[3]<='4' && !memcmp(a+4,"0100",4) &&
           !memcmp(b,"0e0",3) && b[3]>='0' && b[3]<='3' && !memcmp(b+4,"0100",4);
}

static void download(const struct ab_live *l)
{
    CHECK(download_ok(l));
    expect(MODE "offset","\0\0\0\x24",4);
    expect(MODE "mask","\0\0\0\x0f",4);
    expect(MODE "mode-download","\0\0\0\x09",4);
    absent("/rom/sbin/rgfull");
    absent("/sbin/rgfull");
}

static int listener(const char *row,unsigned *ports)
{
    unsigned port,state;
    if (sscanf(row," %*u: %*[0-9A-Fa-f]:%x %*s %x",&port,&state)!=2) return 0;
    if (state!=10) return 1;
    if (port==5555) return 0;
    if (port==22) *ports|=1;
    if (port==80) *ports|=2;
    if (port==443) *ports|=4;
    return 1;
}

static void sockets(const char *path,unsigned *ports)
{
    char row[1024];
    FILE *f=fopen(path,"re");
    CHECK(f && fgets(row,sizeof(row),f) && strstr(row,"local_address"));
    while (fgets(row,sizeof(row),f)) CHECK(listener(row,ports));
    CHECK(feof(f) && !ferror(f) && !fclose(f));
}

static void adb(void)
{
    char pid[32],path[80],buf[4096];
    line("/tmp/rg500l/adbd.pid",pid,sizeof(pid));
    CHECK(pid[0] && pid[0]!='0' && strspn(pid,"0123456789")==strlen(pid));
    snprintf(path,sizeof(path),"/proc/%s/cmdline",pid);
    static const char cmd[]="/lib/ld-musl-aarch64.so.1\0--library-path\0/usr/lib/rg-adb:/lib\0/sbin/adbd_usb";
    size_t n=read_small(path,buf,sizeof(buf));
    CHECK((n==sizeof(cmd) && !memcmp(buf,cmd,n)) ||
          (n==sizeof("/sbin/adbd_usb") && !memcmp(buf,"/sbin/adbd_usb",n)));
    FILE *f=setmntent("/proc/self/mounts","r");
    CHECK(f);
    struct mntent *m;
    int count=0;
    while ((m=getmntent(f)))
        if (!strcmp(m->mnt_dir,"/dev/usb-ffs/adb")) {
            CHECK(!strcmp(m->mnt_type,"functionfs") && !strcmp(m->mnt_fsname,"adb"));
            count++;
        }
    CHECK(feof(f) && !ferror(f) && !fclose(f) && count==1);
    for (int i=0;i<=2;i++) {
        struct stat st;
        snprintf(path,sizeof(path),"/dev/usb-ffs/adb/ep%d",i);
        CHECK(!lstat(path,&st) && S_ISREG(st.st_mode));
    }
}

static const char *checked_adb(void)
{
    struct stat st;
    if (!lstat("/tmp/rg500l/adbd.pid",&st)) {
        adb();
        return "1";
    }
    CHECK(errno==ENOENT);
    return "0";
}

static void services(const struct ab_live *l)
{
    char sha[65];
    CHECK(l->serial>=10);
    expect("/tmp/rg500l/management-ready","",0);
    absent("/etc/rg500l-restore");
    absent("/etc/rg500l-restore.running");
    absent("/etc/rg500l-restore.failed");
    absent("/tmp/sysupgrade.tgz");
    absent("/tmp/rg500l-confirm-failed");
    CHECK(!ab_capture(sha));
    const char *adb_on=checked_adb();
    unsigned ports=0;
    sockets("/proc/net/tcp",&ports);
    sockets("/proc/net/tcp6",&ports);
    CHECK(ports==7);

    /* The UDC need only be bound. A cable, USB enumeration and WAN are
     * deliberately outside the local health contract. */
    static const char script[]=
        "set -eu\n"
        "exec >/dev/null\n"
        "cd /sys/kernel/config/usb_gadget/rg\n"
        "read -r udc < UDC\n"
        "test -n \"$udc\" && test -d \"/sys/class/udc/$udc\" || exit 1\n"
        "want_adb=$(uci -q get rg_ports.usb.adb || echo 1)\n"
        "test \"$want_adb\" = \"$1\"\n"
        "case \"$want_adb\" in\n"
        "  1) test -L configs/c.1/ffs.adb && test -s /tmp/rg500l/adbd.pid || exit 1;;\n"
        "  0) test ! -d functions/ffs.adb && test ! -e /tmp/rg500l/adbd.pid || exit 1\n"
        "     if grep -q ' /dev/usb-ffs/adb functionfs ' /proc/mounts || pidof adbd adbd_usb; then exit 1; fi;;\n"
        "  *) exit 1;;\n"
        "esac\n"
        "mode=$(uci -q get rg_ports.usb.mode || echo ecm)\n"
        "case \"$mode\" in ecm|ncm|rndis) ;; *) exit 1;; esac\n"
        "for net in ecm ncm rndis; do\n"
        "  if test \"$net\" = \"$mode\"; then\n"
        "    test \"$(readlink -f configs/c.1/$net.usb0)\" = \"$PWD/functions/$net.usb0\"\n"
        "    test \"$(cat functions/$net.usb0/ifname)\" = usb0\n"
        "  else test ! -L configs/c.1/$net.usb0; fi\n"
        "done\n"
        "test \"$(uci -q get network.usb.device)\" = usb0\n"
        "ip link show dev usb0\n"
        "if test \"$(cat /sys/class/udc/$udc/state)\" = configured; then\n"
        "  state=$(ubus -t 3 call network.interface.usb status)\n"
        "  test \"$(jsonfilter -s \"$state\" -e '@.l3_device')\" = usb0\n"
        "  test -n \"$(jsonfilter -s \"$state\" -e '@[\"ipv4-address\"][0].address')\"\n"
        "fi\n"
        "ubus -t 3 call system board\n"
        "for name in dropbear uhttpd; do\n"
        "  reply=$(ubus -t 3 call service list \"{\\\"name\\\":\\\"$name\\\"}\")\n"
        "  echo \"$reply\" | grep -Eq '\"running\":[[:space:]]*true'\n"
        "done\n"
        "rules=$(nft -nn list chain inet rg_management input)\n"
        "actual=$(echo \"$rules\" | awk 'NF { $1=$1; print }')\n"
        "expected=$(cat <<'END'\n"
        "table inet rg_management {\n"
        "chain input {\n"
        "type filter hook input priority -10; policy accept;\n"
        "iifname \"lo\" accept\n"
        "iifname \"usb0\" accept\n"
        "iifname \"br-lan\" accept\n"
        "tcp dport { 22, 80, 443 } drop\n"
        "}\n"
        "}\n"
        "END\n)\n"
        "test \"$actual\" = \"$expected\"\n"
        "log=$(dmesg)\n"
        "if echo \"$log\" | grep -Ei 'kernel panic|(^|[^[:alnum:]_])Oops:|BUG:|UBIFS error|UBI error|I/O error|uncorrectable ECC'; then exit 1; fi\n";
    execle("/rom/bin/sh","sh","-c",script,"rg-services",adb_on,(char *)NULL,
           (char *[]){"PATH=/rom/bin:/rom/sbin:/rom/usr/bin:/rom/usr/sbin","LC_ALL=C",NULL});
    _exit(1);
}

static int probe(enum probe op,const struct ab_live *l,const struct ab_release *r,
                 struct ab_live *out)
{
    int p[2];
    if (op==LIVE && pipe2(p,O_CLOEXEC)) return -1;
    pid_t pid=fork();
    if (!pid) {
        if (op==LIVE) {
            struct ab_live live={0};
            close(p[0]);
            live_read(&live);
            CHECK(write(p[1],&live,sizeof(live))==sizeof(live));
        } else if (op==SERVICES) services(l);
        else if (op==DOWNLOAD) download(l);
        else verify_seed(l,r);
        _exit(0);
    }
    int ok=1,status;
    if (op==LIVE) {
        close(p[1]);
        ssize_t n;
        do n=read(p[0],out,sizeof(*out)); while (n<0 && errno==EINTR);
        ok=n==sizeof(*out);
        close(p[0]);
    }
    if (pid<0) return -1;
    while (waitpid(pid,&status,0)<0)
        if (errno!=EINTR) return -1;
    return ok && WIFEXITED(status) && !WEXITSTATUS(status) ? 0 : -1;
}

int ab_live_read(struct ab_live *l)
{
    return probe(LIVE,NULL,NULL,l);
}

int ab_check_seed(const struct ab_live *l,const struct ab_release *r)
{
    return probe(SEED,l,r,NULL);
}

int ab_services(const struct ab_live *l)
{
    return probe(SERVICES,l,NULL,NULL);
}

int ab_download_ready(const struct ab_live *l)
{
    return probe(DOWNLOAD,l,NULL,NULL);
}
