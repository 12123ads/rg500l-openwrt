// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include <string.h>
#include <stdlib.h>
#include <dirent.h>
#include <sys/reboot.h>
#include <sys/wait.h>
#include "abruntime.h"
#include "abparts.h"
#include "abrefs.h"

enum { PAGE=4096, BLOCK=262144, COPIES=4, HEAD=2048, BOOT=12, SIG=13, ROOT=14 };
typedef unsigned char image_t[COPIES][BLOCK];
static unsigned char replacement[8];
#define MUTATE_SLOT(block) memcpy((block)+HEAD+8,replacement,8)
#define SLOT_TAG "RG-AB IO"
#define PREINIT "/rom/lib/preinit/02_default_set_state"
#define PREINIT_SIZE 2331
#define STARTED "/tmp/rg-ab-started"
#define BOOT_STATE() ((void)0)
/* slotio fails closed by exiting. Confine that behaviour to a child while
 * the manager retains its exclusive lock and can record a failed attempt. */
#define exit _exit
#include "slotio.h"

static int result(pid_t pid)
{
    int status;
    if (pid<=0)
        return -1;
    while (waitpid(pid,&status,0)<0)
        if (errno!=EINTR)
            return -1;
    return WIFEXITED(status) && !WEXITSTATUS(status) ? 0 : -1;
}

static int isolated(const struct ab_live *l)
{
    return (!strcmp(l->state,"recovery") || !strcmp(l->state,"confirmed")) &&
        !strcmp(l->control,l->active?"0e0600000f000100":"0f0001000e060000");
}

static int transition(const struct ab_live *l,const char *next)
{
    if (l->active>1 || strlen(next)!=16 || strlen(l->control)!=16 ||
        !strcmp(next,l->control))
        return 0;
    unsigned i=8*l->active;
    const char *a=l->control+i, *b=l->control+8-i;
    const char *x=next+i, *y=next+8-i;
    if (!strcmp(l->state,"pending"))
        return (!memcmp(a,"0f050000",8) || !memcmp(a,"0f060000",8)) &&
            !memcmp(b,"0e000100",8) &&
            ((!memcmp(y,b,8) &&
              ((!l->rollback && l->uptime<240 && !memcmp(x,"0f000100",8)) ||
               (l->uptime>=300 && !memcmp(x,"0f060000",8)))) ||
             (l->uptime>=300 && !memcmp(x,"0e060000",8) && !memcmp(y,"0f000100",8)));
    if (l->rollback)
        return 0;
    if (memcmp(a,"0f0",3) || a[3]<'0' || a[3]>'6' || memcmp(a+4,"0100",4))
        return 0;
    /* A reboot between syncing and selection may increment the healthy
     * source count. The pending commit resets that count in the same block. */
    if (isolated(l) || (!strcmp(l->state,"recovery") && !memcmp(b,"0e060000",8) &&
                        !memcmp(x,"0e000100",8)))
        return !memcmp(x,"0e000100",8) && !memcmp(y,"0f050000",8);
    if (memcmp(x,"0f000100",8))
        return 0;
    if (!strcmp(l->state,"recovery"))
        return !memcmp(b,"0e060000",8) && !memcmp(y,b,8);
    if (strcmp(l->state,"confirmed") || memcmp(b,"0e0",3) ||
        b[3]<'0' || b[3]>'6' || memcmp(b+4,"0100",4))
        return 0;
    return !memcmp(y,"0e060000",8) ||
        (a[3]!='0' && b[3]<='3' && !memcmp(y,b,8));
}

static int factory_live(const struct ab_live *l)
{
    if (l->active>1 || l->rollback || l->serial<10 || !ab_factory_slots(l->control,'a'+l->active))
        return 0;
    return l->control[8*l->active+5]=='0' ? !strcmp(l->state,"pending") :
        (!strcmp(l->state,"confirmed") || !strcmp(l->state,"recovery"));
}

static int factory_transition(const struct ab_live *l,const char *next)
{
    if (!factory_live(l) || strlen(next)!=16 || !strcmp(l->control,next))
        return 0;
    unsigned i=8*l->active;
    const char *a=l->control+i,*b=l->control+8-i,*x=next+i,*y=next+8-i;
    /* change_slot_info keeps the outgoing retry and success. */
    if (x[1]=='e')
        return ab_factory_slots(next,'b'-l->active) && a[5]=='1' && a[7]=='2' &&
            b[5]=='0' && b[7]=='0' && !memcmp(x+2,a+2,4) && x[7]=='0' &&
            !memcmp(y,"0f030000",8);
    if (!ab_factory_slots(next,'a'+l->active))
        return 0;
    /* S99 clears the current retry before synchronizing the peer. */
    if (x[3]=='0' && !memcmp(x+4,a+4,4) && !memcmp(y,b,8))
        return 1;
    if (a[5]=='0') {
        if (memcmp(a,"0f000000",8) || y[3]!='0' || y[5]!=b[5])
            return 0;
        if (!memcmp(x,a,8))
            return y[7]==b[7]; /* Clear the peer retry first. */
        return b[3]=='0' && !memcmp(x,"0f000100",8) && y[7]=='0';
    }
    /* Mark an outgoing OTA, or finish repairing an exhausted peer. */
    return (x[3]==a[3] && x[5]=='1' && x[7]=='2' &&
            y[3]==b[3] && y[5]=='0' && y[7]=='0' && b[7]=='0') ||
        (a[3]=='0' && !memcmp(x,a,8) && b[3]>'3' &&
         y[3]=='0' && !memcmp(y+4,b+4,4));
}

/* The caller holds AB_LOCK across inspection, erase and final commit.
 * Use the model-8 probe, never the resident-only boot/mount/lock policy. */
static struct ab_live fresh(const struct ab_live *l)
{
    (void)check_boot;
    (void)lock_slot;
    struct ab_live now;
    CHECK(!ab_live_read(&now) && now.active<2 && now.active==l->active &&
          now.serial==l->serial && now.rollback==l->rollback && ab_uuid(now.id) &&
          !strcmp(now.id,l->id) && !strcmp(now.control,l->control) &&
          !strcmp(now.batch,l->batch) && !strcmp(now.state,l->state));
    return now;
}

static int commit_control(const struct ab_live *l,const char *next,
                          int (*allowed)(const struct ab_live *,const char *))
{
    pid_t pid=fork();
    if (pid)
        return result(pid);
    static image_t image;
    struct ab_live now=fresh(l);
    CHECK(allowed(&now,next));
    TEXT(ATTR "name","misc");
    int fd=open_misc(O_RDONLY);
    CHECK(pread(fd,image,sizeof(image),0)==sizeof(image));
    check_ecc(fd);
    CHECK(!close(fd));
    const unsigned char *h=image[0]+HEAD;
    CHECK(!memcmp(h,"\0AB0\xff\xff\xff\xff",8));
    for (int j=1;j<COPIES;j++)
        CHECK(!memcmp(h,image[j]+HEAD,32));
    char actual[17];
    for (int j=0;j<8;j++) {
        snprintf(actual+2*j,3,"%02x",h[8+j]);
        char pair[3]={next[2*j],next[2*j+1],0};
        replacement[j]=strtoul(pair,NULL,16);
    }
    CHECK(!strcmp(actual,l->control));
    struct timespec ts;
    CHECK(!clock_gettime(CLOCK_BOOTTIME,&ts));
    now.uptime=ts.tv_sec;
    CHECK(allowed(&now,next));
    for (int j=COPIES-1;j>=0;j--)
        commit_block(j,image);
    _exit(0);
}

int ab_control(const struct ab_live *l,const char *next)
{
    return commit_control(l,next,transition);
}

int ab_factory_control(const struct ab_live *l,const char *next)
{
    return commit_control(l,next,factory_transition);
}

static void detached(unsigned slot)
{
    DIR *dir=opendir("/sys/class/ubi");
    CHECK(dir);
    for (;;) {
        errno=0;
        struct dirent *d=readdir(dir);
        if (!d) {
            CHECK(!errno && !closedir(dir));
            break;
        }
        if (!strncmp(d->d_name,"ubi",3) && d->d_name[3]>='0' && d->d_name[3]<='9')
            CHECK(!strcmp(d->d_name,"ubi0") || !strcmp(d->d_name,"ubi0_0") ||
                  !strcmp(d->d_name,"ubi0_1"));
    }
    if (slot)
        TEXT("/sys/class/ubi/ubi0/mtd_num","29");
    else
        TEXT("/sys/class/ubi/ubi0/mtd_num","42");
    FILE *f=fopen("/proc/self/mountinfo","re");
    CHECK(f);
    char *line=NULL;
    size_t size=0;
    while (getline(&line,&size,f)>0) {
        unsigned major_id,minor_id;
        CHECK(sscanf(line,"%*u %*u %u:%u",&major_id,&minor_id)==2);
        for (int j=0;j<16;j++) {
            unsigned id=ab_expected[slot][j].mtd;
            char name[48];
            snprintf(name,sizeof(name),"mtd:%s",ab_expected[slot][j].label);
            CHECK(!(major_id==31 && minor_id==id) && !strstr(line,name));
            snprintf(name,sizeof(name),"mtd%u ",id);
            CHECK(!strstr(line,name));
        }
    }
    free(line);
    CHECK(feof(f) && !ferror(f) && !fclose(f));
}

static int nand_open(const struct ab_live *l,unsigned slot,int j,int mode)
{
    CHECK(l->active<2 && slot<2 && j>=0 && j<16);
    int writable=slot==l->active ? j==ROOT :
        !l->rollback && (l->serial>=10 || (j>=BOOT && j<=ROOT));
    CHECK(mode==O_RDONLY || (mode==O_RDWR && slot!=l->active && writable));
    const struct ab_region *r=&ab_expected[slot][j];
    char path[80],value[48];
    snprintf(path,sizeof(path),"/dev/mtd%u%s",r->mtd,mode==O_RDONLY?"ro":"");
    int fd=open(path,mode|SAFE);
    struct stat st;
    struct mtd_info_user info;
    CHECK(fd>=0 && !fstat(fd,&st) && S_ISCHR(st.st_mode) &&
          st.st_rdev==makedev(90,2*r->mtd+(mode==O_RDONLY)));
    snprintf(path,sizeof(path),"/sys/class/mtd/mtd%u/name",r->mtd);
    snprintf(value,sizeof(value),"%s\n",r->label);
    expect(path,value,strlen(value));
    snprintf(path,sizeof(path),"/sys/class/mtd/mtd%u/offset",r->mtd);
    snprintf(value,sizeof(value),"%u\n",r->offset);
    expect(path,value,strlen(value));
    CHECK(!ioctl(fd,MEMGETINFO,&info) && info.type==MTD_NANDFLASH &&
          info.size==r->capacity && info.writesize==PAGE && info.erasesize==BLOCK &&
          !!(info.flags&MTD_WRITEABLE)==writable);
    for (int64_t off=0;off<info.size;off+=BLOCK)
        CHECK(!ioctl(fd,MEMGETBADBLOCK,&off));
    check_ecc(fd);
    return fd;
}

static const unsigned char blank[PAGE]={[0 ... PAGE-1]=255};
static unsigned char buf[BLOCK];

struct source {
    int fd,clone;
    unsigned length;
    struct timespec ctime;
};

static void unchanged(const struct source *src)
{
    if (src->clone) {
        check_ecc(src->fd);
        return;
    }
    struct stat st;
    CHECK(!fstat(src->fd,&st) && st.st_nlink==1 && st.st_size==src->length &&
          st.st_ctim.tv_sec==src->ctime.tv_sec && st.st_ctim.tv_nsec==src->ctime.tv_nsec);
}

/* A raw clone has no filesystem size or ctime. The running kernel keeps
 * active raw rows read-only. Authenticate the entire region before erasing
 * any peer block, including erased padding after a signed payload. */
static struct source clone_source(const struct ab_live *l,int j,const struct ab_region *r)
{
    CHECK(r->capacity==ab_expected[l->active][j].capacity);
    struct source src={.fd=nand_open(l,l->active,j,O_RDONLY),.clone=1,.length=r->capacity};
    char hash[65];
    CHECK(!ab_sha256_fd(src.fd,r->length,hash) && !strcmp(hash,r->sha256));
    for (unsigned off=r->length;off<r->capacity;) {
        unsigned n=r->capacity-off;
        if (n>BLOCK) n=BLOCK;
        CHECK(pread(src.fd,buf,n,off)==n && buf[0]==255 && !memcmp(buf,buf+1,n-1));
        off+=n;
    }
    unchanged(&src);
    return src;
}

static void inspect(const struct ab_live *l,const struct ab_release *desired,
                    int sync_raw,struct source *sources)
{
    fresh(l);
    if (desired->version==1)
        CHECK(!l->rollback && (!strcmp(l->state,"confirmed") || !strcmp(l->state,"recovery")));
    else {
        CHECK(desired->version==2 && factory_live(l));
        if (sync_raw)
            CHECK(l->serial==desired->serial && !strcmp(l->batch,desired->batch));
        else
            CHECK(l->control[8*l->active+5]=='1');
    }
    unsigned slot=1-l->active;
    detached(slot);
    const struct ab_slot *s=&desired->slots[slot];
    for (int j=0;j<16;j++) {
        const struct ab_region *r=&s->regions[j], *base=&ab_expected[slot][j];
        CHECK(r->mtd==base->mtd && r->offset==base->offset && r->capacity==base->capacity &&
              !(r->capacity%BLOCK) && r->length && r->length<=r->capacity &&
              !strcmp(r->label,base->label));
        if (j>=BOOT && j<=ROOT)
            CHECK(r->kind==AB_SYSTEM && !strcmp(r->name,base->name));
        else if (desired->version==1)
            CHECK(r->kind==AB_PINNED && !strcmp(r->name,base->name) &&
                  r->length==base->length && !strcmp(r->sha256,base->sha256));
        else
            CHECK(r->kind==AB_PAYLOAD || (r->kind==AB_CLONE && r->length==r->capacity &&
                                          !strcmp(r->name,base->name)));
        int fd=nand_open(l,slot,j,O_RDONLY);
        CHECK(!close(fd));
        if (r->kind==AB_CLONE || (sync_raw && r->kind==AB_PAYLOAD)) {
            struct source src=clone_source(l,j,r);
            if (sources) sources[j]=src;
            else CHECK(!close(src.fd));
        }
    }
}

int ab_prepare_io(const struct ab_live *l,const struct ab_release *desired,int sync_peer,
                  unsigned *diff)
{
    pid_t pid=fork();
    if (!pid) {
        inspect(l,desired,sync_peer,NULL);
        _exit(0);
    }
    if (result(pid))
        return -1;
    *diff=ab_full_mask(desired);
    return 0;
}

static struct source file_source(int fd,const struct ab_region *r,int root,const char *digest)
{
    struct stat st;
    char hash[65];
    CHECK(fd>=0 && !fstat(fd,&st) && st.st_mode==(S_IFREG|0600) &&
          !st.st_uid && st.st_nlink==1 && st.st_size>0 && st.st_size<=r->capacity &&
          (fcntl(fd,F_GETFL)&O_ACCMODE)==O_RDONLY &&
          (root ? !(st.st_size%BLOCK) : st.st_size==r->length) &&
          !ab_sha256_fd(fd,st.st_size,hash) && !strcmp(hash,digest));
    struct source src={.fd=fd,.length=st.st_size,.ctime=st.st_ctim};
    unchanged(&src);
    return src;
}

static void program(int fd,const struct source *src,unsigned capacity)
{
    unsigned length=src->length;
    for (unsigned off=0;off<capacity;off+=BLOCK) {
        unsigned n=length>off?length-off:0;
        if (n>BLOCK)
            n=BLOCK;
        if (n) {
            memset(buf+n,255,(PAGE-n%PAGE)%PAGE);
            CHECK(pread(src->fd,buf,n,off)==n);
            unchanged(src);
        }
        struct erase_info_user erase={off,BLOCK};
        int64_t pos=off;
        CHECK(!ioctl(fd,MEMGETBADBLOCK,&pos) && !ioctl(fd,MEMERASE,&erase));
        for (unsigned k=0;k<n;k+=PAGE)
            if (memcmp(buf+k,blank,PAGE))
                CHECK(pwrite(fd,buf+k,PAGE,off+k)==PAGE);
    }
    check_ecc(fd);
    CHECK(!close(fd) && !syscall(SYS_sync));
    unchanged(src);
    CHECK(!close(src->fd));
}

static struct ab_txn writing(const struct ab_live *l,const struct ab_package *p,
                             const struct ab_txn *intent,const struct ab_txn *expected)
{
    struct ab_txn t;
    CHECK(l->active<2 && !l->rollback);
    if (p->r.version==2) {
        CHECK(intent && factory_live(l));
        t=*intent;
        const char *a=l->control+8*l->active,*b=l->control+8*(1-l->active);
        CHECK(strspn(t.config_sha256,"0123456789abcdef")==64 && !t.config_sha256[64]);
        if (!strcmp(t.purpose,"upgrade"))
            CHECK(a[5]=='1' && a[7]=='2' && b[5]=='0' && b[7]=='0');
        else {
            CHECK(a[3]=='0');
            if (!strcmp(t.purpose,"mirror"))
                CHECK(a[5]=='0' && a[7]=='0');
            else
                CHECK(!strcmp(t.purpose,"repair") && a[5]=='1' && b[3]>'3');
        }
    } else
        CHECK(p->r.version==1 && !intent && isolated(l) && !ab_txn_read(AB_STATE,&t));
    CHECK(ab_txn_matches(&t,&p->r) && !strcmp(t.phase,"writing") &&
          t.source=='a'+l->active && t.target=='b'-l->active &&
          (!strcmp(t.purpose,"upgrade") || !strcmp(t.purpose,"mirror") ||
           !strcmp(t.purpose,"repair")) && !strcmp(t.boot_id,l->id) &&
          !strcmp(t.control,l->control));
    if (expected)
        CHECK(!strcmp(t.purpose,expected->purpose) &&
              !strcmp(t.config_sha256,expected->config_sha256));
    return t;
}

int ab_program(const struct ab_live *l,const struct ab_package *p,const char *media,
               const char *digest,unsigned diff,const struct ab_txn *intent)
{
    pid_t pid=fork();
    if (pid)
        return result(pid);
    static const char prefix[]="/tmp/rg-ab-cache.";
    CHECK(diff==ab_full_mask(&p->r) && media && digest && strlen(digest)==64 &&
          !strncmp(media,prefix,sizeof(prefix)-1));
    const char *suffix=media+sizeof(prefix)-1;
    CHECK(strspn(suffix,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")==6 &&
          !strcmp(suffix+6,".ubi"));
    struct ab_txn t=writing(l,p,intent,NULL);
    unsigned slot=1-l->active;
    const struct ab_slot *s=&p->r.slots[slot];
    struct source sources[16]={0};
    inspect(l,&p->r,strcmp(t.purpose,"upgrade")!=0,sources);
    CHECK(!ab_check_payloads(s,&p->f,slot));
    for (int j=0;j<16;j++) {
        const struct ab_region *r=&s->regions[j];
        if (!(diff & (1u<<j)) || sources[j].clone)
            continue;
        int fd=j==ROOT ? open(media,O_RDONLY|SAFE) : p->f.fd[slot][j];
        sources[j]=file_source(fd,r,j==ROOT,j==ROOT?digest:r->sha256);
    }
    struct ab_slot staged=*s;
    staged.regions[ROOT].length=sources[ROOT].length;
    memcpy(staged.regions[ROOT].sha256,digest,65);
    CHECK(!ab_check_template(&staged,sources[ROOT].fd));
    /* Install supplied images before filling omitted rows from the active
     * bank. The slot-specific triplet keeps its root, signature, boot order. */
    static const unsigned char order[]={ROOT,SIG,BOOT,0,1,2,3,4,5,6,7,8,9,10,11,15};
    for (int clone=0;clone<=1;clone++) {
        for (unsigned i=0;i<sizeof(order);i++) {
            int j=order[i];
            struct source *src=&sources[j];
            if (!(diff & (1u<<j)) || src->clone!=clone)
                continue;
            fresh(l);
            detached(slot);
            if (!intent)
                writing(l,p,NULL,&t);
            unchanged(src);
            int fd=nand_open(l,slot,j,O_RDWR);
            program(fd,src,ab_expected[slot][j].capacity);
        }
    }
    _exit(0);
}

int ab_restart(void)
{
    if (syscall(SYS_sync))
        return -1;
    return reboot(RB_AUTOBOOT);
}
