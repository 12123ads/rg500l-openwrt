// SPDX-License-Identifier: GPL-2.0-only
/* Execute the field CLI under qemu-user. Only the simulated device boundary
 * and signed-fixture probes are substituted. No block/MTD device is opened. */
#define _GNU_SOURCE
#include "abruntime.h"
#include "abparts.h"
#include "abresident-input.h"
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <linux/magic.h>
#include <mtd/mtd-user.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <sys/vfs.h>
#include <sys/wait.h>
#include <unistd.h>

#define NINE "101ae81f43f68b43f68ed81a16628906d8ceb3f38ef5c8d8ccda314113fd1452"
#define BATCH "b60ac5f9a2b26ae495d6428d3f5c831b"
#define OLD_A "ebf3499e7c9e9a820699a5950b31c029d93dc832a55f371bad960c0c31fd77d7"
#define MARK "/tmp/rg-probetrial9.started"
enum { PAGE=4096, BLOCK=262144, CAP=2*BLOCK, HEAD=2048, FILES=1000, LEASE=1010,
       ATTR=1020, LOGICAL, DEV=1100 };
enum fault { OK, OLD_BOOT, FOREIGN_SOURCE, TARGET_PIN, ENDC, CLONE, OLD_ROOT, NEW_ROOT,
             OPEN_WRITER, MOUNTED, ERASE_ROOT, WRITE_SIG, SYNC_BOOT, LOST_LEASE, CUT_MISC };
static const unsigned char before[]={14,6,0,0,15,1,1,0}, next[]={15,5,0,0,14,0,1,0};
static const unsigned lengths[]={PAGE+17,3680,BLOCK};
static struct {
    unsigned char bank[3][CAP],misc[4][BLOCK];
    int reserved, opens, syncs, control;
    enum fault fault;
} *m;
static int observer;
static char attr[80];
static const char fill[]="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
static int rawfd(unsigned id,int rw) { return DEV+2*id+rw; }
static unsigned number(int fd) { assert(fd>=DEV && fd<=rawfd(49,1)); return (fd-DEV)/2; }
static const struct ab_region *region(unsigned id)
{
    for (int s=0;s<2;s++) for (int j=0;j<16;j++)
        if (ab_expected[s][j].mtd==id) return &ab_expected[s][j];
    return NULL;
}
int __real_main(int,char **);
int __real_open(const char *,int,...);
int __real_fstat(int,struct stat *);
int __real_close(int);
ssize_t __real_read(int,void *,size_t);
int __real_fcntl(int,int,...);

static void locked(void) { assert(flock(observer,LOCK_EX|LOCK_NB)<0 && errno==EWOULDBLOCK); }

int __wrap_ab_live_read(struct ab_live *l)
{
    locked();
    *l=(struct ab_live){.active=1,.serial=9,.uptime=330};
    strcpy(l->id,AB_RESIDENT_SOURCE);
    strcpy(l->batch,BATCH);
    strcpy(l->state,"recovery");
    for (int i=0;i<8;i++) snprintf(l->control+2*i,3,"%02x",m->misc[0][HEAD+8+i]);
    return 0;
}
static void manifest(struct ab_release *r,int target)
{
    *r=(struct ab_release){.version=target?2:1,.serial=target?13:9};
    strcpy(r->batch,target?"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa":BATCH);
    strcpy(r->manifest_sha256,target?(m->fault==TARGET_PIN?NINE:AB_RESIDENT_PIN):NINE);
    strcpy(r->endc,"ENDC_A");
    for (int s=0;s<2;s++) {
        struct ab_slot *slot=&r->slots[s];
        slot->root_lebs=target?28:26;
        slot->data_lebs=940-slot->root_lebs;
        strcpy(slot->root_sha256,fill);
        for (int j=0;j<16;j++) {
            struct ab_region *row=&slot->regions[j];
            *row=ab_expected[s][j];
            if (row->kind==AB_SYSTEM) {
                row->length=lengths[j-12];
                strcpy(row->sha256,fill);
            } else if (target) row->kind=AB_CLONE;
        }
    }
}
int __wrap_ab_verify_cached_manifest(const char *dir,const char *key,struct ab_release *r)
{
    locked();
    assert(!strcmp(dir,AB_CURRENT) && !strcmp(key,AB_KEY));
    manifest(r,0);
    return m->fault==FOREIGN_SOURCE;
}
int __wrap_ab_verify_manifest(const char *dir,const char *key,struct ab_release *r)
{
    locked();
    assert(!strcmp(dir,"target") && !strcmp(key,AB_KEY));
    manifest(r,1);
    return 0;
}
int __wrap_ab_txn_read(const char *dir,struct ab_txn *t)
{
    assert(!strcmp(dir,AB_STATE));
    *t=(struct ab_txn){.serial=9};
    strcpy(t->batch,BATCH); strcpy(t->manifest_sha256,NINE); strcpy(t->phase,"complete");
    return 0;
}
int __wrap_ab_applied(char batch[33],char hash[65]) { strcpy(batch,BATCH); strcpy(hash,fill); return 0; }
int __wrap_ab_check_seed(const struct ab_live *l,const struct ab_release *r)
{ return !l->active || l->serial!=r->serial; }
int __wrap_ab_services(const struct ab_live *l) { return !l->active; }
int __wrap_ab_check_endc(const char *value) { return strcmp(value,"ENDC_A") || m->fault==ENDC; }
int __wrap_ab_check_installed(const struct ab_slot *s,int fd)
{
    assert(fd==rawfd(29,0) && s->root_lebs==26 && s->data_lebs==914 && !m->opens);
    return m->fault==OLD_ROOT;
}
int __wrap_ab_check_template(const struct ab_slot *s,int fd)
{
    assert(fd==FILES+2 && s->root_lebs==28 && s->data_lebs==912 &&
           s->regions[14].length==BLOCK && !strcmp(s->regions[14].sha256,AB_RESIDENT_MEDIA));
    return m->fault==NEW_ROOT;
}
uid_t __wrap_geteuid(void) { return 0; }
int __wrap_statvfs(const char *p,struct statvfs *s)
{ assert(!strcmp(p,"/") || !strcmp(p,"/overlay")); *s=(struct statvfs){.f_flag=ST_NOATIME}; return 0; }
int __wrap_statfs(const char *p,struct statfs *s)
{ assert(!strcmp(p,"/tmp")); *s=(struct statfs){.f_type=TMPFS_MAGIC}; return 0; }
char *__wrap_getcwd(char *p,size_t n)
{ assert(n>=sizeof("/tmp/rg-resident9.Abc123")); return strcpy(p,"/tmp/rg-resident9.Abc123"); }
int __wrap_stat(const char *p,struct stat *s)
{
    assert(!strcmp(p,".") || !strcmp(p,"/tmp") || !strcmp(p,"/rom"));
    *s=(struct stat){.st_mode=S_IFDIR|0700,.st_dev=!strcmp(p,"/rom")?199:198}; return 0;
}
int __wrap_lstat(const char *p,struct stat *s)
{
    if (!strcmp(p,MARK) && m->reserved) { *s=(struct stat){.st_mode=S_IFREG|0600}; return 0; }
    errno=ENOENT; return -1;
}
DIR *__wrap_opendir(const char *p) { assert(!strcmp(p,"/sys/class/ubi")); return (DIR *)m; }
struct dirent *__wrap_readdir(DIR *d) { assert(d==(DIR *)m); errno=0; return NULL; }
int __wrap_closedir(DIR *d) { return d!=(DIR *)m; }
FILE *__wrap_fopen(const char *p,const char *mode)
{
    static char mounted[]="1 2 31:29 / /other ro - mtd:rootfs_a ro\n";
    static char clean[]="1 2 0:5 / / rw - overlay overlay rw\n";
    assert(!strcmp(p,"/proc/self/mountinfo") && !strcmp(mode,"re"));
    char *data=m->fault==MOUNTED?mounted:clean;
    return fmemopen(data,strlen(data),"r");
}

int __wrap_open(const char *p,int flags,...)
{
    if (!strcmp(p,AB_LOCK)) return __real_open("slot.lock",flags);
    locked();
    if (!strcmp(p,MARK)) {
        assert((flags&(O_CREAT|O_EXCL))==(O_CREAT|O_EXCL) && !m->reserved);
        m->reserved=1;
        return memfd_create("attempt",MFD_CLOEXEC);
    }
    for (int j=0;j<3;j++)
        if (!strcmp(p,ab_expected[0][12+j].name)) return FILES+j;
    if (!strcmp(p,"/dev/ubiblock0_0")) return LOGICAL;
    if (!strcmp(p,"/sys/class/ubi/ubi0/mtd_num")) { strcpy(attr,"42\n"); return ATTR; }
    unsigned id;
    char key[20],path[64];
    if (sscanf(p,"/sys/class/mtd/mtd%u/%19s",&id,key)==2) {
        const struct ab_region *r=region(id);
        if (!strcmp(key,"name")) snprintf(attr,sizeof(attr),"%s\n",id==3?"misc":r->label);
        else if (!strcmp(key,"offset")) snprintf(attr,sizeof(attr),"%u\n",id==3?7340032:r->offset);
        else { assert(id==3 && !strcmp(key,"dev")); strcpy(attr,"90:6\n"); }
        return ATTR;
    }
    assert(sscanf(p,"/dev/mtd%u",&id)==1);
    int rw=(flags&O_ACCMODE)==O_RDWR;
    snprintf(path,sizeof(path),"/dev/mtd%u%s",id,rw || id==3?"":"ro");
    assert(!strcmp(p,path) && (flags&O_NOFOLLOW));
    if (rw && id!=3) {
        assert(m->reserved && m->opens<3 && id==(unsigned)(29-m->opens) && m->opens==m->syncs);
        m->opens++;
    }
    if (m->opens) assert(rw || id==3); /* no post-write flash readback */
    return rawfd(id,rw);
}
ssize_t __wrap_read(int fd,void *p,size_t n)
{
    if (fd<FILES) return __real_read(fd,p,n);
    assert(fd==ATTR && n>strlen(attr)); memcpy(p,attr,strlen(attr)); return strlen(attr);
}
int __wrap_fstat(int fd,struct stat *s)
{
    if (fd<FILES) { int rc=__real_fstat(fd,s); s->st_uid=0; return rc; }
    *s=(struct stat){0};
    if (fd>=FILES && fd<FILES+3)
        *s=(struct stat){.st_mode=S_IFREG|0600,.st_dev=198,.st_size=lengths[fd-FILES],.st_nlink=1};
    else if (fd==LOGICAL) { s->st_mode=S_IFBLK; s->st_rdev=199; }
    else {
        unsigned id=number(fd);
        s->st_mode=S_IFCHR; s->st_rdev=makedev(90,2*id+(!(fd&1) && id!=3));
    }
    return 0;
}
int __wrap_close(int fd) { return fd<FILES?__real_close(fd):0; }
int __wrap_fcntl(int fd,int cmd,...)
{
    va_list ap;
    va_start(ap,cmd);
    int rc;
    if (fd<FILES) { assert(cmd==F_SETLK); rc=__real_fcntl(fd,cmd,va_arg(ap,struct flock *)); }
    else {
        assert((fd>=FILES && fd<FILES+3) || (fd>=LEASE && fd<LEASE+3));
        switch (cmd) {
        case F_SETLEASE: assert(va_arg(ap,int)==F_RDLCK); rc=m->fault==OPEN_WRITER?-1:0; break;
        case F_GETFL: rc=O_RDONLY; break;
        case F_DUPFD_CLOEXEC: rc=LEASE+(fd-FILES); break;
        default: assert(cmd==F_GETLEASE); rc=m->fault==LOST_LEASE && m->syncs==3?F_UNLCK:F_RDLCK;
        }
    }
    va_end(ap); return rc;
}
int __wrap_ab_sha256_fd(int fd,size_t n,char hash[65])
{
    const char *out=fill;
    if (fd>=FILES && fd<FILES+3) {
        assert(n==lengths[fd-FILES]);
        if (fd==FILES+2) out=AB_RESIDENT_MEDIA;
    } else if (fd>=DEV) {
        unsigned id=number(fd);
        if (id==27) { assert(n==CAP); out=m->fault==OLD_BOOT?fill:OLD_A; }
        else if (id==10 && m->fault==CLONE) out=OLD_A;
    } else assert(fd==LOGICAL);
    strcpy(hash,out); return 0;
}
ssize_t __wrap_pread(int fd,void *p,size_t n,off_t off)
{
    if (fd>=FILES && fd<FILES+3) {
        assert(off>=0 && off+n<=lengths[fd-FILES]); memset(p,50+(fd-FILES),n);
    } else if (number(fd)==3) {
        assert(off>=0 && off+n<=sizeof(m->misc)); memcpy(p,(unsigned char *)m->misc+off,n);
    } else {
        unsigned id=number(fd);
        assert(!m->opens && (id==28 || id==40 || id==41)); memset(p,255,n);
    }
    return n;
}
ssize_t __wrap_pwrite(int fd,const void *p,size_t n,off_t off)
{
    unsigned id=number(fd);
    assert((fd&1) && m->reserved && n==PAGE && off>=0 && off%PAGE==0);
    if (id==3) { assert(off+n<=sizeof(m->misc)); memcpy((unsigned char *)m->misc+off,p,n); }
    else {
        assert(id>=27 && id<=29 && off+n<=CAP);
        if (m->fault==WRITE_SIG && id==28) return n-1;
        memcpy(m->bank[id-27]+off,p,n);
    }
    return n;
}
int __wrap_ioctl(int fd,int op,...)
{
    va_list ap;
    va_start(ap,op);
    void *p=va_arg(ap,void *);
    va_end(ap);
    if (fd==LOGICAL) {
        assert((unsigned)op==BLKGETSIZE64); *(uint64_t *)p=26*(BLOCK-2*PAGE); return 0;
    }
    unsigned id=number(fd);
    switch ((unsigned)op) {
    case MEMGETINFO:
        *(struct mtd_info_user *)p=(struct mtd_info_user){.type=MTD_NANDFLASH,
            .size=id==3?4*BLOCK:CAP,.writesize=PAGE,.erasesize=BLOCK,
            .flags=(id==3 || (id>=27 && id<=29) || id==42)?MTD_WRITEABLE:0};
        break;
    case MEMGETBADBLOCK: break;
    case ECCGETSTATS: *(struct mtd_ecc_stats *)p=(struct mtd_ecc_stats){0}; break;
    case MEMERASE: {
        struct erase_info_user *e=p;
        assert(m->reserved && (fd&1) && e->length==BLOCK);
        if (id==3) {
            assert(m->syncs>=3 && e->start==(unsigned)(3-m->control)*BLOCK);
            if (m->fault==CUT_MISC && m->control==1) return -1;
            memset(m->misc[3-m->control++],255,BLOCK);
        } else {
            assert(id>=27 && id<=29 && e->start<CAP);
            if (m->fault==ERASE_ROOT && id==29 && e->start==BLOCK) return -1;
            memset(m->bank[id-27]+e->start,255,BLOCK);
        }
        break;
    }
    default: assert(0);
    }
    return 0;
}
long __wrap_syscall(long n,...)
{
    assert(n==SYS_sync && m->reserved);
    m->syncs++;
    return m->fault==SYNC_BOOT && m->syncs==3?-1:0;
}

static void reset(enum fault fault)
{
    memset(m,0,sizeof(*m)); m->fault=fault;
    memset(m->bank,93,sizeof(m->bank)); memset(m->misc,255,sizeof(m->misc));
    for (int i=0;i<4;i++) {
        memcpy(m->misc[i]+HEAD,"\0AB0\xff\xff\xff\xff",8);
        memcpy(m->misc[i]+HEAD+8,before,8);
    }
}
static void run(const char *op,const char *id,int ok)
{
    int status;
    pid_t pid=fork();
    assert(pid>=0);
    if (!pid) {
        char *args[]={"rg-resident9",(char *)op,(char *)id,NULL};
        _exit(__real_main(3,args));
    }
    assert(waitpid(pid,&status,0)==pid && WIFEXITED(status) && WEXITSTATUS(status)==!ok);
}
int __wrap_main(void)
{
    observer=__real_open("slot.lock",O_CREAT|O_EXCL|O_RDWR,0600);
    assert(observer>=0);
    m=mmap(NULL,sizeof(*m),PROT_READ|PROT_WRITE,MAP_SHARED|MAP_ANONYMOUS,-1,0);
    assert(m!=MAP_FAILED);
    reset(OK);
    run("commit","adcd0000-1234-4321-abcd-123456789abc",0);
    assert(!m->reserved && !m->opens);
    run("check",AB_RESIDENT_SOURCE,1);
    assert(!m->reserved && !m->opens && !m->syncs && !m->control);
    for (enum fault f=OLD_BOOT; f<=CUT_MISC; f++) {
        reset(f); run("commit",AB_RESIDENT_SOURCE,0);
        assert(m->reserved==(f>=ERASE_ROOT) && m->control==(f==CUT_MISC));
        if (f<ERASE_ROOT) assert(!m->opens && !m->syncs);
        for (int i=0;i<4;i++)
            assert(!memcmp(m->misc[i]+HEAD+8,(f==CUT_MISC && i==3)?next:before,8));
        if (m->reserved) {
            int opens=m->opens,syncs=m->syncs;
            m->fault=OK; run("commit",AB_RESIDENT_SOURCE,0);
            assert(m->opens==opens && m->syncs==syncs);
        }
    }
    reset(OK); run("commit",AB_RESIDENT_SOURCE,1);
    assert(m->opens==3 && m->syncs==7 && m->control==4);
    for (int i=0;i<4;i++) assert(!memcmp(m->misc[i]+HEAD+8,next,8));
    for (unsigned i=0;i<3;i++)
        for (unsigned j=0;j<CAP;j++) assert(m->bank[i][j]==(j<lengths[i]?50+i:255));
    return 0;
}
