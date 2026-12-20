// SPDX-License-Identifier: GPL-2.0-only
/* Run the actual CLI, shared lock, boot writer and four-copy control commit.
 * Only the board, staged upload and NAND syscalls are virtual. */
#define _GNU_SOURCE
#include "abruntime.h"
#include "abparts.h"
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <linux/magic.h>
#include <mtd/mtd-user.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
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

#define BATCH "b60ac5f9a2b26ae495d6428d3f5c831b"
#define PIN "101ae81f43f68b43f68ed81a16628906d8ceb3f38ef5c8d8ccda314113fd1452"
#define IMAGE "709544c44550cdae6cfac1f867c232eafdc5a8100aa9cc7ae31f251a454b1d5d"
#define OLD "a70a41ed078a0017e6d276b3bc36fb29adaaa0f6a53f39708ce34b19615ce89f"
#define NEW "3e9289170f437a35c8ee3a28a7f91c54ebcb461acbd1e241dd89bb103e3fa4d3"
#define MARK "/tmp/rg-probetrial9.started"
#define BOOT1 "12345678-1234-4321-abcd-123456789abc"
#define BOOT2 "abcd0000-1234-4321-abcd-123456789abc"
enum { PAGE=4096, BLOCK=262144, BYTES=13813376, CAP=33554432, HEAD=2048 };
enum { STAGE=1000, LEASE, ATTR, UBIBLOCK, PMT, BOOT_A_R, BOOT_A_W, BOOT_B,
       SIG_B, ROOT_B, MISC_R, MISC_W };
enum fault { OK, WRONG_SLOT, WRONG_SERIAL, WRONG_BATCH, ROLLBACK, EARLY, CONFIRMED,
             MANIFEST, TRANSACTION, BAD_PMT, FALLBACK_TAIL, LOGICAL_ROOT, SERVICES,
             BAD_STAGE, LINKED_STAGE, UPLOADER_OPEN, UNKNOWN_A, BAD_BLOCK, ECC,
             BOOT_ERASE, BOOT_SHORT_WRITE, BOOT_SYNC,
             BREAK_LEASE, CHANGED_BOOT, MISC_ERASE, ATTACHED };

static struct {
    unsigned char misc[4][BLOCK];
    enum fault fault;
    const char *id;
    int reserved,installed,boot_opens,erases,data_pages,misc_erases,sys_syncs;
} *m;
static const unsigned char recovery_word[]={14,6,0,0,15,1,1,0};
static const unsigned char pending_word[]={15,5,0,0,14,0,1,0};
static int observer;
static char attr[64];
static const char hex[]="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

int __real_open(const char *,int,...);
int __real_fstat(int,struct stat *);
ssize_t __real_read(int,void *,size_t);
int __real_close(int);
int __real_fcntl(int,int,...);
int __real_main(int,char **);

static void locked(void)
{
    assert(flock(observer,LOCK_EX|LOCK_NB)<0 && errno==EWOULDBLOCK);
}

static const struct ab_region *region(int fd)
{
    switch (fd) {
    case BOOT_A_R: case BOOT_A_W: return &ab_expected[0][12];
    case BOOT_B: return &ab_expected[1][12];
    case SIG_B: return &ab_expected[1][13];
    case ROOT_B: return &ab_expected[1][14];
    default: return NULL;
    }
}

static void recovered(const char *id)
{
    m->id=id;
    m->reserved=0;
    memset(m->misc,255,sizeof(m->misc));
    for (int i=0;i<4;i++) {
        memcpy(m->misc[i]+HEAD,"\0AB0\xff\xff\xff\xff",8);
        memcpy(m->misc[i]+HEAD+8,recovery_word,8);
    }
}

int __wrap_ab_live_read(struct ab_live *l)
{
    locked();
    *l=(struct ab_live){.active=m->fault!=WRONG_SLOT,.serial=m->fault==WRONG_SERIAL?10:9,
                        .rollback=m->fault==ROLLBACK,.uptime=m->fault==EARLY?300:301};
    strcpy(l->id,m->fault==CHANGED_BOOT && m->boot_opens?BOOT2:m->id);
    strcpy(l->state,m->fault==CONFIRMED?"confirmed":"recovery");
    strcpy(l->batch,m->fault==WRONG_BATCH?"00000000000000000000000000000000":BATCH);
    for (int i=0;i<8;i++) snprintf(l->control+2*i,3,"%02x",m->misc[0][HEAD+8+i]);
    return 0;
}
int __wrap_ab_verify_cached_manifest(const char *dir,const char *key,struct ab_release *r)
{
    locked();
    assert(!strcmp(dir,AB_CURRENT) && !strcmp(key,AB_KEY));
    *r=(struct ab_release){.version=1,.serial=9};
    strcpy(r->batch,BATCH);
    strcpy(r->manifest_sha256,m->fault==MANIFEST?hex:PIN);
    struct ab_slot *b=&r->slots[1];
    b->root_lebs=26;
    strcpy(b->root_sha256,hex);
    for (int j=12;j<=13;j++) {
        b->regions[j]=ab_expected[1][j];
        b->regions[j].length=b->regions[j].capacity-PAGE;
        strcpy(b->regions[j].sha256,hex);
    }
    return 0;
}
int __wrap_ab_txn_read(const char *dir,struct ab_txn *t)
{
    assert(!strcmp(dir,AB_STATE));
    *t=(struct ab_txn){.serial=9};
    strcpy(t->batch,BATCH); strcpy(t->manifest_sha256,PIN);
    strcpy(t->phase,m->fault==TRANSACTION?"writing":"complete");
    return 0;
}
int __wrap_ab_applied(char batch[33],char hash[65]) { strcpy(batch,BATCH); strcpy(hash,hex); return 0; }
int __wrap_ab_check_seed(const struct ab_live *l,const struct ab_release *r)
{
    return strcmp(l->batch,r->batch) || l->serial!=r->serial;
}
int __wrap_ab_services(const struct ab_live *l) { return !l->active || m->fault==SERVICES; }

uid_t __wrap_geteuid(void) { return 0; }
int __wrap_statvfs(const char *path,struct statvfs *fs)
{
    assert(!strcmp(path,"/") || !strcmp(path,"/overlay"));
    *fs=(struct statvfs){.f_flag=ST_NOATIME};
    return 0;
}
int __wrap_statfs(const char *path,struct statfs *fs)
{
    assert(!strcmp(path,"/tmp"));
    *fs=(struct statfs){.f_type=TMPFS_MAGIC};
    return 0;
}
char *__wrap_getcwd(char *p,size_t n)
{
    assert(n>=sizeof("/tmp/rg-probetrial9.ab12CD"));
    return strcpy(p,"/tmp/rg-probetrial9.ab12CD");
}
int __wrap_stat(const char *path,struct stat *s)
{
    assert(!strcmp(path,".") || !strcmp(path,"/tmp") || !strcmp(path,"/rom"));
    *s=(struct stat){.st_mode=S_IFDIR|0700,.st_dev=!strcmp(path,"/rom")?199:198};
    return 0;
}
int __wrap_lstat(const char *path,struct stat *s)
{
    if (!strcmp(path,MARK) && m->reserved) { *s=(struct stat){.st_mode=S_IFREG|0600}; return 0; }
    errno=ENOENT;
    return -1;
}
DIR *__wrap_opendir(const char *path) { assert(!strcmp(path,"/sys/class/ubi")); return (DIR *)m; }
struct dirent *__wrap_readdir(DIR *d) { assert(d==(DIR *)m); errno=0; return NULL; }
int __wrap_closedir(DIR *d) { return d!=(DIR *)m; }
FILE *__wrap_fopen(const char *path,const char *mode)
{
    static char ordinary[]="1 2 0:5 / / rw - overlay overlay rw\n";
    static char mounted[]="3 2 31:27 / /other ro - x mtd:boot_a ro\n";
    assert(!strcmp(path,"/proc/self/mountinfo") && !strcmp(mode,"re"));
    char *data=m->fault==ATTACHED?mounted:ordinary;
    return fmemopen(data,strlen(data),"r");
}

int __wrap_open(const char *path,int flags,...)
{
    int mode=flags&O_ACCMODE;
    if (!strcmp(path,AB_LOCK)) {
        assert(mode==O_RDWR && (flags&O_NOFOLLOW));
        return __real_open("slot.lock",flags);
    }
    locked();
    if (!strcmp(path,MARK)) {
        assert(mode==O_WRONLY && (flags&O_EXCL) && (flags&O_CREAT) && (flags&O_NOFOLLOW));
        if (m->reserved) { errno=EEXIST; return -1; }
        m->reserved=1;
        return memfd_create("attempt",MFD_CLOEXEC);
    }
    if (!strcmp(path,"/dev/mtd27")) {
        assert(mode==O_RDWR && !m->installed && !m->boot_opens++);
        return BOOT_A_W;
    }
    if (!strcmp(path,"/dev/mtd3")) {
        if (mode==O_RDWR) { assert(m->reserved && m->installed); return MISC_W; }
        assert(mode==O_RDONLY);
        return MISC_R;
    }
    assert(mode==O_RDONLY && (flags&O_NOFOLLOW));
    if (!strcmp(path,"boot-verified.img")) return STAGE;
    if (!strcmp(path,"/dev/mtd27ro")) return BOOT_A_R;
    if (!strcmp(path,"/dev/mtd40ro")) return BOOT_B;
    if (!strcmp(path,"/dev/mtd41ro")) return SIG_B;
    if (!strcmp(path,"/dev/mtd42ro")) return ROOT_B;
    if (!strcmp(path,"/dev/mtd49ro")) return PMT;
    if (!strcmp(path,"/dev/ubiblock0_0")) return UBIBLOCK;
    if (!strcmp(path,"/sys/class/ubi/ubi0/mtd_num")) { strcpy(attr,"42\n"); return ATTR; }
    unsigned id;
    char key[20];
    assert(sscanf(path,"/sys/class/mtd/mtd%u/%19s",&id,key)==2);
    if (id==3) {
        if (!strcmp(key,"name")) strcpy(attr,"misc\n");
        else if (!strcmp(key,"dev")) strcpy(attr,"90:6\n");
        else { assert(!strcmp(key,"offset")); strcpy(attr,"7340032\n"); }
        return ATTR;
    }
    for (int fd=BOOT_A_R;fd<=ROOT_B;fd++) {
        const struct ab_region *r=region(fd);
        if (!r || r->mtd!=id) continue;
        if (!strcmp(key,"name")) snprintf(attr,sizeof(attr),"%s\n",r->label);
        else { assert(!strcmp(key,"offset")); snprintf(attr,sizeof(attr),"%u\n",r->offset); }
        return ATTR;
    }
    abort();
}
ssize_t __wrap_read(int fd,void *p,size_t n)
{
    if (fd<STAGE) return __real_read(fd,p,n);
    assert(fd==ATTR && n>strlen(attr));
    memcpy(p,attr,strlen(attr));
    return strlen(attr);
}
int __wrap_fstat(int fd,struct stat *s)
{
    if (fd<STAGE) {
        int rc=__real_fstat(fd,s);
        s->st_uid=0;
        return rc;
    }
    *s=(struct stat){0};
    if (fd==STAGE) {
        s->st_mode=S_IFREG|0600; s->st_dev=198; s->st_size=BYTES;
        s->st_nlink=m->fault==LINKED_STAGE?2:1;
    } else if (fd==UBIBLOCK) {
        s->st_mode=S_IFBLK; s->st_rdev=199;
    } else {
        const struct ab_region *r=region(fd);
        unsigned id=r?r->mtd:fd==PMT?49:3;
        s->st_mode=S_IFCHR;
        s->st_rdev=makedev(90,2*id+(fd!=BOOT_A_W && id!=3));
    }
    return 0;
}
int __wrap_close(int fd) { return fd<STAGE?__real_close(fd):0; }
int __wrap_fcntl(int fd,int cmd,...)
{
    va_list ap;
    va_start(ap,cmd);
    int rc=0;
    if (fd<STAGE) {
        assert(cmd==F_SETLK);
        rc=__real_fcntl(fd,cmd,va_arg(ap,struct flock *));
    } else {
        assert(fd==STAGE || fd==LEASE);
        switch (cmd) {
        case F_SETLEASE: assert(va_arg(ap,int)==F_RDLCK); rc=m->fault==UPLOADER_OPEN?-1:0; break;
        case F_GETLEASE: rc=m->fault==BREAK_LEASE && m->boot_opens?F_UNLCK:F_RDLCK; break;
        case F_GETFL: rc=O_RDONLY; break;
        case F_DUPFD_CLOEXEC: rc=LEASE; break;
        default: abort();
        }
    }
    va_end(ap);
    return rc;
}

int __wrap_ab_sha256_fd(int fd,size_t n,char hash[65])
{
    locked();
    const char *value=hex;
    switch (fd) {
    case BOOT_A_R:
        assert(n==CAP && !m->boot_opens); /* no post-write boot readback */
        if (m->fault!=UNKNOWN_A) value=m->installed?NEW:OLD;
        break;
    case STAGE: assert(n==BYTES); if (m->fault!=BAD_STAGE) value=IMAGE; break;
    case BOOT_B: case SIG_B: assert(n==region(fd)->capacity-PAGE); break;
    case UBIBLOCK: assert(n==26*(BLOCK-2*PAGE)); if (m->fault==LOGICAL_ROOT) value=OLD; break;
    case PMT: assert(n==2*BLOCK); if (m->fault==BAD_PMT) value=OLD; break;
    default: abort();
    }
    strcpy(hash,value);
    return 0;
}
ssize_t __wrap_pread(int fd,void *p,size_t n,off_t off)
{
    assert(off>=0);
    if (fd==MISC_R || fd==MISC_W) {
        assert(off+n<=sizeof(m->misc));
        memcpy(p,(unsigned char *)m->misc+off,n);
    } else {
        memset(p,255,n);
        if (fd==STAGE) {
            assert(m->boot_opens && off%BLOCK==0 && off+n<=BYTES);
            ((unsigned char *)p)[0]=33;
            ((unsigned char *)p)[n-1]=44;
        } else {
            assert((fd==BOOT_B || fd==SIG_B) && n==PAGE && off+n==region(fd)->capacity);
            if (m->fault==FALLBACK_TAIL) ((unsigned char *)p)[n-1]=0;
        }
    }
    return n;
}
ssize_t __wrap_pwrite(int fd,const void *p,size_t n,off_t off)
{
    assert(n==PAGE && off>=0 && off%PAGE==0);
    if (fd==MISC_W) {
        assert(off+n<=sizeof(m->misc));
        memcpy((unsigned char *)m->misc+off,p,n);
    } else {
        assert(fd==BOOT_A_W && off<BYTES && m->erases==off/BLOCK+1);
        if (m->fault==BOOT_SHORT_WRITE && off==BLOCK) return n-1;
        const unsigned char *page=p;
        if (off%BLOCK==0) assert(page[0]==33);
        else {
            int end=(off/BLOCK+1)*BLOCK;
            if (end>BYTES) end=BYTES;
            assert(off<end && off+PAGE>=end && page[end-off-1]==44);
            for (unsigned i=end-off;i<PAGE;i++) assert(page[i]==255);
        }
        m->data_pages++;
    }
    return n;
}
int __wrap_ioctl(int fd,int request,...)
{
    va_list ap;
    va_start(ap,request);
    void *p=va_arg(ap,void *);
    va_end(ap);
    const struct ab_region *r=region(fd);
    switch ((unsigned)request) {
    case BLKGETSIZE64: assert(fd==UBIBLOCK); *(uint64_t *)p=26*(BLOCK-2*PAGE); return 0;
    case MEMGETINFO:
        *(struct mtd_info_user *)p=(struct mtd_info_user){
            .type=MTD_NANDFLASH,.size=r?r->capacity:fd==PMT?2*BLOCK:4*BLOCK,
            .writesize=PAGE,.erasesize=BLOCK,.flags=(fd==BOOT_B || fd==SIG_B || fd==PMT)?0:MTD_WRITEABLE};
        return 0;
    case MEMGETBADBLOCK: return m->fault==BAD_BLOCK && fd==BOOT_A_R && *(int64_t *)p==CAP-BLOCK;
    case ECCGETSTATS: *(struct mtd_ecc_stats *)p=(struct mtd_ecc_stats){.corrected=m->fault==ECC && fd==BOOT_A_R}; return 0;
    case MEMERASE: {
        struct erase_info_user *e=p;
        assert(e->length==BLOCK && m->reserved);
        if (fd==BOOT_A_W) {
            assert(e->start==(unsigned)m->erases*BLOCK && e->start<CAP);
            if (m->fault==BOOT_ERASE && e->start==BLOCK) return -1;
            m->erases++;
        } else {
            assert(fd==MISC_W && m->installed && m->misc_erases<4 &&
                   e->start==(unsigned)(3-m->misc_erases)*BLOCK);
            if (m->fault==MISC_ERASE && m->misc_erases==1) return -1;
            memset(m->misc[3-m->misc_erases++],255,BLOCK);
        }
        return 0;
    }
    default: abort();
    }
}
long __wrap_syscall(long n,...)
{
    assert(n==SYS_sync && m->reserved);
    m->sys_syncs++;
    if (!m->installed) {
        assert(m->erases==CAP/BLOCK && m->data_pages==2*((BYTES+BLOCK-1)/BLOCK));
        if (m->fault==BOOT_SYNC) return -1;
        m->installed=1;
    }
    return 0;
}

static void run(const char *op,const char *id,const char *mode,int success)
{
    int pipefd[2],status;
    assert(!pipe(pipefd));
    pid_t pid=fork();
    assert(pid>=0);
    if (!pid) {
        assert(dup2(pipefd[1],1)==1);
        close(pipefd[0]); close(pipefd[1]);
        char *argv[]={"rg-abprobe9",(char *)op,(char *)id,(char *)mode,NULL};
        _exit(__real_main(4,argv));
    }
    close(pipefd[1]);
    assert(waitpid(pid,&status,0)==pid && WIFEXITED(status) && WEXITSTATUS(status)==!success);
    char out[256]={0},want[256]={0};
    ssize_t got=read(pipefd[0],out,sizeof(out));
    close(pipefd[0]);
    if (success)
        snprintf(want,sizeof(want),"RG-ABPROBE9 %s %s %s 0e0600000f010100 %s\n",op,id,mode,
                 !strcmp(op,"commit")?"0f0500000e000100":"0e0600000f010100");
    assert(got==(ssize_t)strlen(want) && !memcmp(out,want,got));
}

int __wrap_main(void)
{
    observer=__real_open("slot.lock",O_CREAT|O_EXCL|O_RDWR,0600);
    assert(observer>=0);
    m=mmap(NULL,sizeof(*m),PROT_READ|PROT_WRITE,MAP_SHARED|MAP_ANONYMOUS,-1,0);
    assert(m!=MAP_FAILED);
    recovered(BOOT1);
    assert(!flock(observer,LOCK_EX));
    run("commit",BOOT1,"install",0);
    assert(!flock(observer,LOCK_UN) && !m->reserved);
    run("commit",BOOT2,"install",0);
    run("try-a",BOOT1,"install",0);
    run("commit",BOOT1,"0f0001000e000100",0);
    for (int i=0;i<4;i++) m->misc[i][HEAD+13]=0;
    run("commit",BOOT1,"install",0);
    assert(!m->reserved);
    recovered(BOOT1);
    for (enum fault f=WRONG_SLOT;f<=ECC;f++) {
        m->fault=f;
        run("commit",BOOT1,"install",0);
        assert(!m->boot_opens && !m->misc_erases);
        assert(!m->reserved);
        recovered(BOOT1);
    }
    m->fault=ATTACHED;
    run("commit",BOOT1,"install",0);
    assert(!m->reserved && !m->boot_opens && !m->misc_erases);
    for (enum fault f=BOOT_ERASE;f<=MISC_ERASE;f++) {
        memset(m,0,sizeof(*m)); recovered(BOOT1); m->fault=f;
        run("commit",BOOT1,"install",0);
        assert(m->reserved && m->boot_opens==1 && m->misc_erases==(f==MISC_ERASE));
        if (f==BOOT_ERASE || f==BOOT_SHORT_WRITE)
            assert(!m->sys_syncs && m->erases==(f==BOOT_ERASE?1:2));
        int erases=m->erases, controls=m->misc_erases;
        m->fault=OK;
        run("commit",BOOT1,"install",0);
        assert(m->erases==erases && m->misc_erases==controls);
    }
    memset(m,0,sizeof(*m)); recovered(BOOT1);
    run("check",BOOT1,"install",1);
    run("check",BOOT1,"reuse",0);
    assert(!m->reserved && !m->boot_opens && !m->sys_syncs);
    run("commit",BOOT1,"install",1);
    assert(m->reserved && m->installed && m->sys_syncs==5);
    for (int i=0;i<4;i++) assert(!memcmp(m->misc[i]+HEAD+8,pending_word,8));
    run("commit",BOOT1,"reuse",0);
    recovered(BOOT2); /* LK returned to B. Only tmpfs and misc change. */
    m->boot_opens=0; m->misc_erases=0;
    run("check",BOOT2,"install",0);
    run("check",BOOT2,"reuse",1);
    run("commit",BOOT1,"reuse",0);
    assert(!m->reserved);
    run("commit",BOOT2,"reuse",1);
    assert(!m->boot_opens && m->erases==CAP/BLOCK && m->sys_syncs==9);
    for (int i=0;i<4;i++) assert(!memcmp(m->misc[i]+HEAD+8,pending_word,8));
    run("commit",BOOT2,"reuse",0);
    return 0;
}
