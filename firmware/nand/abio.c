// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include <string.h>
#include <stdlib.h>
#include <dirent.h>
#include <mbedtls/sha256.h>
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
        (a[3]>='3' && l->uptime>=310 && !memcmp(y,b,8));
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

int ab_control(const struct ab_live *l,const char *next)
{
    pid_t pid=fork();
    if (pid)
        return result(pid);
    static image_t image;
    struct ab_live now=fresh(l);
    CHECK(transition(&now,next));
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
    CHECK(transition(&now,next));
    for (int j=COPIES-1;j>=0;j--)
        commit_block(j,image);
    _exit(0);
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

static int nand_open(unsigned slot,int j,int mode)
{
    CHECK(slot<2 && j>=0 && j<16 && (mode==O_RDONLY || (j>=BOOT && j<=ROOT)));
    const struct ab_region *r=&ab_expected[slot][j];
    char path[80],value[48];
    snprintf(path,sizeof(path),"/dev/mtd%u",r->mtd);
    int fd=open(path,mode|SAFE);
    struct stat st;
    struct mtd_info_user info;
    CHECK(fd>=0 && !fstat(fd,&st) && S_ISCHR(st.st_mode) &&
          st.st_rdev==makedev(90,2*r->mtd));
    snprintf(path,sizeof(path),"/sys/class/mtd/mtd%u/name",r->mtd);
    snprintf(value,sizeof(value),"%s\n",r->label);
    expect(path,value,strlen(value));
    snprintf(path,sizeof(path),"/sys/class/mtd/mtd%u/offset",r->mtd);
    snprintf(value,sizeof(value),"%u\n",r->offset);
    expect(path,value,strlen(value));
    CHECK(!ioctl(fd,MEMGETINFO,&info) && info.type==MTD_NANDFLASH &&
          info.size==r->capacity && info.writesize==PAGE && info.erasesize==BLOCK &&
          !!(info.flags&MTD_WRITEABLE)==(j>=BOOT && j<=ROOT));
    for (int64_t off=0;off<info.size;off+=BLOCK)
        CHECK(!ioctl(fd,MEMGETBADBLOCK,&off));
    check_ecc(fd);
    return fd;
}

static const unsigned char blank[PAGE]={[0 ... PAGE-1]=255};
static unsigned char buf[BLOCK];

static int padded(int fd,const struct ab_region *r)
{
    char hash[65];
    CHECK(!ab_sha256_fd(fd,r->length,hash));
    int same=!strcmp(hash,r->sha256);
    for (unsigned off=r->length;off<r->capacity;) {
        unsigned n=r->capacity-off;
        if (n>BLOCK)
            n=BLOCK;
        CHECK(pread(fd,buf,n,off)==n);
        for (unsigned i=0;i<n;i+=PAGE)
            if (memcmp(buf+i,blank,n-i<PAGE?n-i:PAGE))
                same=0;
        off+=n;
    }
    return same;
}

static unsigned inspect(const struct ab_live *l,const struct ab_release *desired)
{
    fresh(l);
    CHECK(!l->rollback && (!strcmp(l->state,"confirmed") || !strcmp(l->state,"recovery")));
    unsigned slot=1-l->active, diff=0;
    detached(slot);
    const struct ab_slot *s=&desired->slots[slot];
    for (int j=0;j<16;j++) {
        const struct ab_region *r=&s->regions[j], *base=&ab_expected[slot][j];
        CHECK(r->mtd==base->mtd && r->offset==base->offset && r->capacity==base->capacity &&
              r->length && r->length<=base->capacity && !strcmp(r->label,base->label) &&
              !strcmp(r->name,base->name));
        int fd=nand_open(slot,j,O_RDONLY);
        if (base->length) {
            if (r->length!=base->length || strcmp(r->sha256,base->sha256) || !padded(fd,base)) {
                fprintf(stderr,"service-required: %s\n",base->label);
                _exit(1);
            }
        } else if (j==ROOT) {
            errno=0;
            if (ab_check_installed(s,fd)) {
                CHECK(!errno);
                diff|=1u<<ROOT;
            }
        } else if (!padded(fd,r))
            diff|=1u<<j;
        check_ecc(fd);
        CHECK(!close(fd));
    }
    return diff;
}

int ab_prepare_io(const struct ab_live *l,const struct ab_release *desired,unsigned *diff)
{
    pid_t pid=fork();
    if (!pid)
        _exit(16+(inspect(l,desired)>>BOOT));
    int status;
    if (pid<0)
        return -1;
    while (waitpid(pid,&status,0)<0)
        if (errno!=EINTR)
            return -1;
    if (!WIFEXITED(status) || WEXITSTATUS(status)<16 || WEXITSTATUS(status)>23)
        return -1;
    *diff=(WEXITSTATUS(status)-16)<<BOOT;
    return 0;
}

struct source {
    int fd;
    struct stat st;
};

static void unchanged(const struct source *src)
{
    struct stat st;
    CHECK(!fstat(src->fd,&st) && st.st_nlink==1 && st.st_size==src->st.st_size &&
          st.st_ctim.tv_sec==src->st.st_ctim.tv_sec &&
          st.st_ctim.tv_nsec==src->st.st_ctim.tv_nsec);
}

static void program(int fd,const struct source *src,unsigned capacity)
{
    unsigned length=src->st.st_size;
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

/* A checksum detects torn records. Authority still comes from the locked
 * manager's authenticated package, active system and configuration checks. */
struct proof {
    unsigned length;
    char binding[320];
    unsigned serial,mask;
    char batch[33];
    struct block_pair {
        unsigned char before[32],after[32];
    } blocks[3][1024];
    unsigned char root_pages[1024][BLOCK/PAGE][32];
    unsigned char checksum[32];
};

static void binding(char out[320],const struct ab_txn *t)
{
    memset(out,0,320);
    int n=snprintf(out,320,"root-v2 %u %s %s %c %c %s %s %s %s %s",
        t->serial,t->batch,t->boot_id,t->source,t->target,t->purpose,"writing",
        t->control,t->manifest_sha256,t->config_sha256);
    CHECK(n>0 && n<320);
}

static struct ab_txn writing(const struct ab_live *l,const struct ab_package *p,
                             const struct ab_txn *expected,int resume)
{
    struct ab_txn t;
    CHECK(l->active<2 && !l->rollback && !ab_txn_read(AB_STATE,&t) &&
          ab_txn_matches(&t,&p->r) && (!strcmp(t.phase,"writing") ||
          (resume && expected && !strcmp(t.phase,"syncing"))) &&
          t.source=='a'+l->active && t.target=='b'-l->active &&
          (!strcmp(t.purpose,"upgrade") || !strcmp(t.purpose,"mirror") ||
           !strcmp(t.purpose,"repair")) && !!strcmp(t.boot_id,l->id)==resume);
    struct ab_live normalized=*l;
    char *count=&normalized.control[8*l->active+3];
    CHECK(*count>='0' && *count<=(resume?'6':'0'));
    *count='0';
    CHECK(isolated(&normalized) && !strcmp(t.control,normalized.control));
    if (expected) {
        char a[320],b[320];
        binding(a,&t);
        binding(b,expected);
        CHECK(!strcmp(t.phase,expected->phase) && !memcmp(a,b,sizeof(a)));
    }
    return t;
}

/* Persist both sides of every erase block before the first erase. Only a
 * programmed prefix, one interrupted erase and the untouched suffix can
 * belong to this operation. Unknown bytes cannot authorize another erase. */
static void snapshot(const struct ab_live *l,struct source *sources,struct proof *r)
{
    unsigned slot=1-l->active;
    r->serial=l->serial;
    strcpy(r->batch,l->batch);
    for (int j=ROOT;j>=BOOT;j--) {
        unsigned size=ab_expected[slot][j].capacity;
        CHECK(!(size%BLOCK) && size/BLOCK<=1024);
        int fd=nand_open(slot,j,O_RDONLY);
        struct source *src=&sources[j-BOOT];
        for (unsigned off=0;off<size;off+=BLOCK) {
            struct block_pair *b=&r->blocks[j-BOOT][off/BLOCK];
            CHECK(pread(fd,buf,BLOCK,off)==BLOCK && !mbedtls_sha256(buf,BLOCK,b->before,0));
            if (r->mask&(1u<<j)) {
                unsigned n=src->st.st_size>off?src->st.st_size-off:0;
                if (n>BLOCK) n=BLOCK;
                memset(buf+n,255,BLOCK-n);
                CHECK(!n || pread(src->fd,buf,n,off)==n);
                if (j==ROOT && n)
                    for (unsigned k=0;k<n;k+=PAGE)
                        CHECK(!mbedtls_sha256(buf+k,PAGE,r->root_pages[off/BLOCK][k/PAGE],0));
            }
            CHECK(!mbedtls_sha256(buf,BLOCK,b->after,0));
        }
        unchanged(src);
        check_ecc(fd);
        CHECK(!close(fd));
    }
}

static void evidence(const struct ab_txn *t,struct proof *r,int create)
{
    char name[48],key[320];
    struct stat st;
    binding(key,t);
    snprintf(name,sizeof(name),"root-%s",t->boot_id);
    int dir=open(AB_STATE,O_RDONLY|O_DIRECTORY|SAFE);
    CHECK(dir>=0 && !fstat(dir,&st) && !st.st_uid && st.st_mode==(S_IFDIR|0700));
    int fd=openat(dir,name,SAFE|(create?O_WRONLY|O_CREAT|O_EXCL:O_RDONLY),0600);
    CHECK(fd>=0 && !fstat(fd,&st) && st.st_mode==(S_IFREG|0600) &&
          !st.st_uid && st.st_nlink==1);
    unsigned char sum[32];
    if (create)
        memcpy(r->binding,key,sizeof(key));
    else
        CHECK(st.st_size==sizeof(*r) && read(fd,r,sizeof(*r))==sizeof(*r) &&
              !memcmp(key,r->binding,sizeof(key)));
    CHECK(!mbedtls_sha256((const unsigned char *)r,offsetof(struct proof,checksum),sum,0));
    if (create) {
        memcpy(r->checksum,sum,sizeof(sum));
        CHECK(write(fd,r,sizeof(*r))==sizeof(*r) && !fsync(fd));
    } else
        CHECK(!memcmp(sum,r->checksum,sizeof(sum)));
    CHECK(!close(fd) && (!create || !fsync(dir)) && !close(dir));
}

/* A power cut between page writes leaves the rest of that block erased.
 * The generated UBIFS is not reproducible, so its page digests are saved.
 * Boot and signature pages are read from the authenticated package. */
static int interrupted(const struct proof *r,const struct ab_package *p,
                       unsigned slot,int j,unsigned off)
{
    unsigned n=BLOCK;
    while (n && !memcmp(buf+n-PAGE,blank,PAGE)) n-=PAGE;
    if (n==BLOCK) return 0;
    unsigned length=j==ROOT?r->length:p->r.slots[slot].regions[j].length;
    for (unsigned k=0;k<n;k+=PAGE) {
        if (off+k>=length) return 0;
        if (j==ROOT) {
            unsigned char sum[32];
            CHECK(!mbedtls_sha256(buf+k,PAGE,sum,0));
            if (memcmp(sum,r->root_pages[off/BLOCK][k/PAGE],32)) return 0;
        } else {
            unsigned char page[PAGE];
            unsigned bytes=length-off-k;
            if (bytes>PAGE) bytes=PAGE;
            memset(page+bytes,255,PAGE-bytes);
            CHECK(pread(p->f.fd[slot][j],page,bytes,off+k)==bytes);
            if (memcmp(page,buf+k,PAGE)) return 0;
        }
    }
    return 1;
}

static int complete_root(const struct ab_live *l,const struct ab_package *p,
                         const struct ab_txn *t,struct proof *r)
{
    unsigned slot=1-l->active;
    unsigned char actual[32];
    evidence(t,r,0);
    CHECK(r->serial==l->serial && !memcmp(r->batch,l->batch,33) &&
          !(r->mask&~0x7000U) && r->length && !(r->length%BLOCK) &&
          r->length<=ab_expected[slot][ROOT].capacity);
    fresh(l);
    detached(slot);
    int tail=0,same=1;
    for (int j=ROOT;j>=BOOT;j--) {
        unsigned size=ab_expected[slot][j].capacity;
        CHECK(!(size%BLOCK) && size/BLOCK<=1024);
        int fd=nand_open(slot,j,O_RDONLY);
        for (unsigned off=0;off<size;off+=BLOCK) {
            const struct block_pair *b=&r->blocks[j-BOOT][off/BLOCK];
            CHECK(pread(fd,buf,BLOCK,off)==BLOCK && !mbedtls_sha256(buf,BLOCK,actual,0));
            if (!memcmp(actual,b->after,32) && !tail) continue;
            CHECK(!memcmp(actual,b->before,32) ||
                  (!tail && (r->mask&(1u<<j)) && interrupted(r,p,slot,j,off)));
            tail=1;
            if (j==ROOT) same=0;
        }
        if (j==ROOT && same) CHECK(!ab_check_installed(&p->r.slots[slot],fd));
        check_ecc(fd);
        CHECK(!close(fd));
    }
    CHECK(!tail || strcmp(t->phase,"syncing"));
    writing(l,p,t,1);
    return same;
}

int ab_resume_root(const struct ab_live *l,const struct ab_package *p,const struct ab_txn *t)
{
    pid_t pid=fork();
    if (!pid) {
        CHECK(t);
        writing(l,p,t,1);
        CHECK(!ab_check_payloads(&p->r.slots[1-l->active],&p->f,1-l->active));
        static struct proof record;
        _exit(16+complete_root(l,p,t,&record));
    }
    int status;
    if (pid<0)
        return -1;
    while (waitpid(pid,&status,0)<0)
        if (errno!=EINTR)
            return -1;
    return WIFEXITED(status) && (WEXITSTATUS(status)==16 || WEXITSTATUS(status)==17)
        ? WEXITSTATUS(status)-16 : -1;
}

int ab_program(const struct ab_live *l,const struct ab_package *p,const char *media,
               const char *digest,unsigned diff)
{
    pid_t pid=fork();
    if (pid)
        return result(pid);
    static const char prefix[]="/tmp/rg-ab-cache.";
    CHECK(media && digest);
    int skip=!*media && !*digest;
    struct ab_txn t=writing(l,p,NULL,skip);
    if (skip)
        CHECK(!(diff&(1u<<ROOT)));
    else {
        CHECK(strlen(digest)==64 && !strncmp(media,prefix,sizeof(prefix)-1));
        const char *suffix=media+sizeof(prefix)-1;
        CHECK(strspn(suffix,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")==6 &&
              !strcmp(suffix+6,".ubi"));
    }
    unsigned slot=1-l->active;
    const struct ab_slot *s=&p->r.slots[slot];
    struct source sources[ROOT-BOOT+1];
    CHECK(!ab_check_payloads(s,&p->f,slot));
    int first=skip?SIG:ROOT;
    for (int j=first;j>=BOOT;j--) {
        const struct ab_region *r=&s->regions[j];
        struct source *src=&sources[j-BOOT];
        src->fd=j==ROOT?open(media,O_RDONLY|SAFE):p->f.fd[slot][j];
        struct stat *st=&src->st;
        char hash[65];
        CHECK(src->fd>=0 && !fstat(src->fd,st) && st->st_mode==(S_IFREG|0600) &&
              !st->st_uid && st->st_nlink==1 && st->st_size>0 && st->st_size<=r->capacity &&
              (fcntl(src->fd,F_GETFL)&O_ACCMODE)==O_RDONLY &&
              (j==ROOT ? !(st->st_size%BLOCK) : st->st_size==r->length) &&
              !ab_sha256_fd(src->fd,st->st_size,hash) &&
              !strcmp(hash,j==ROOT?digest:r->sha256));
        unchanged(src);
    }
    static struct proof record;
    if (!skip) {
        struct source *root=&sources[ROOT-BOOT];
        struct ab_slot staged=*s;
        record.length=root->st.st_size;
        staged.regions[ROOT].length=record.length;
        memcpy(staged.regions[ROOT].sha256,digest,65);
        CHECK(!ab_check_template(&staged,root->fd));
        record.mask=diff;
        unchanged(root);
    }
    unsigned required=inspect(l,&p->r);
    CHECK(diff==required || diff==(required|(1u<<ROOT)));
    if (skip) {
        CHECK(complete_root(l,p,&t,&record));
        CHECK(!(diff&~record.mask));
    }
    else {
        writing(l,p,&t,0);
        snapshot(l,sources,&record);
        evidence(&t,&record,1);
    }
    for (int j=first;j>=BOOT;j--) {
        struct source *src=&sources[j-BOOT];
        unchanged(src);
        if (!(diff&(1u<<j))) {
            CHECK(!close(src->fd));
            continue;
        }
        fresh(l);
        detached(slot);
        writing(l,p,&t,skip);
        static struct proof saved;
        evidence(&t,&saved,0);
        CHECK(!memcmp(&saved,&record,sizeof(saved)));
        unchanged(src);
        int fd=nand_open(slot,j,O_RDWR);
        program(fd,src,ab_expected[slot][j].capacity);
    }
    _exit(0);
}

int ab_restart(void)
{
    if (syscall(SYS_sync))
        return -1;
    return reboot(RB_AUTOBOOT);
}
