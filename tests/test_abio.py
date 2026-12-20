"""Run the physical writer with all device and reboot operations intercepted."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import abbuild, abhealth, abrelease


HARNESS = r"""
#include "abio.c"
#include <assert.h>
#include <stdarg.h>
#include <sys/mman.h>

enum { MEDIA_FD=14, FILE_FD=20, RAW_FD=64 };
static int file_fd(unsigned slot,int j) { return FILE_FD+16*slot+j; }
static int raw_fd(unsigned slot,int j) { return RAW_FD+16*slot+j; }

static struct ab_live live;
static struct ab_txn txn;
int __wrap_ab_txn_read(const char *dir,struct ab_txn *t) {
    assert(!strcmp(dir,AB_STATE));
    *t=txn;
    return 0;
}
int __real_fstat(int,struct stat *);
int __real_close(int);
ssize_t __real_read(int,void *,size_t);
static struct {
    image_t misc;
    int order[8], writes, erases, syncs, fault, stop;
    unsigned targets[16], opened, unsafe_writes, blocks[16], pages[16], read_bytes[16];
} *m;
static int mode, attr;
static char value[80], hash[65];
static const struct ab_region *part;
static int full;
static const struct ab_slot *fixture;
static int copy_raw,write_row;
static int expected_fd(int j)
{
    const struct ab_region *r=&fixture->regions[j];
    if (r->kind==AB_CLONE || (r->kind==AB_PAYLOAD && copy_raw))
        return raw_fd(live.active,j);
    return j==ROOT ? MEDIA_FD : file_fd(1-live.active,j);
}

/* Regular payloads stop at length. An active raw device also exposes
 * the erased tail. Each raw partition and slot-specific file is distinct. */
static void input_bytes(int fd,void *ptr,size_t n,unsigned off)
{
    unsigned length=BLOCK;
    int tag=42;
    if (fd!=MEDIA_FD) {
        int raw=fd>=RAW_FD, base=raw?RAW_FD:FILE_FD;
        unsigned slot=(fd-base)/16;
        int j=(fd-base)%16;
        assert(slot<2 && fixture);
        const struct ab_region *r=&fixture->regions[j];
        length=r->length;
        if (full==2) tag=20+j+(r->kind==AB_SYSTEM?16*slot:0);
    }
    unsigned char *p=ptr;
    while (n) {
        size_t k=BLOCK-off%BLOCK;
        if (k>n) k=n;
        if (off<length && k>length-off) k=length-off;
        memset(p,off<length?tag+off/BLOCK:255,k);
        p+=k;
        off+=k;
        n-=k;
    }
}
DIR *__wrap_opendir(const char *path) {
    assert(!strcmp(path,"/sys/class/ubi"));
    return (DIR *)m;
}
struct dirent *__wrap_readdir(DIR *d) {
    assert(d==(DIR *)m);
    errno=0;
    return NULL;
}
int __wrap_closedir(DIR *d) { return d!=(DIR *)m; }
FILE *__wrap_fopen(const char *path,const char *flags) {
    static char mounts[]="1 2 0:5 / / rw - overlay overlay rw\n";
    assert(!strcmp(path,"/proc/self/mountinfo") && !strcmp(flags,"re"));
    return fmemopen(mounts,sizeof(mounts)-1,"r");
}
int ab_check_payloads(const struct ab_slot *s,const struct ab_payloads *p,unsigned i) {
    return !s || !p || i==live.active;
}
int ab_check_template(const struct ab_slot *s,int fd) {
    return fd!=MEDIA_FD || s->regions[ROOT].length!=BLOCK || m->fault==11;
}
int __wrap_fcntl(int fd,int cmd,...) {
    assert((fd==MEDIA_FD || (fd>=FILE_FD && fd<FILE_FD+32)) && cmd==F_GETFL);
    return O_RDONLY;
}
static const char *const values[]={"misc\n","90:6\n","7340032\n"};
int ab_live_read(struct ab_live *out) { *out=live; return 0; }
int __wrap_clock_gettime(clockid_t id,struct timespec *ts) {
    assert(id==CLOCK_BOOTTIME);
    ts->tv_sec=live.uptime;
    return 0;
}
int __wrap_open(const char *path,int flags,...) {
    if (full) {
        unsigned id;
        if (!strcmp(path,"/tmp/rg-ab-cache.abcdef.ubi")) {
            assert(flags==(O_RDONLY|SAFE));
            return MEDIA_FD;
        }
        if (sscanf(path,"/dev/mtd%u",&id)==1) {
            for (unsigned slot=0;slot<2;slot++) for (int j=0;j<16;j++) {
                part=&ab_expected[slot][j];
                if (part->mtd!=id) continue;
                char device[32];
                if ((flags&O_ACCMODE)==O_RDWR) {
                    snprintf(device,sizeof(device),"/dev/mtd%u",id);
                    if (slot==live.active) m->unsafe_writes++;
                    assert(!strcmp(path,device) && slot!=live.active && flags==(O_RDWR|SAFE));
                    assert(m->opened<(full==2?16u:3u));
                    m->targets[m->opened++]=id;
                    write_row=j;
                    return 13;
                }
                snprintf(device,sizeof(device),"/dev/mtd%uro",id);
                assert(!strcmp(path,device) && flags==(O_RDONLY|SAFE) && !m->opened);
                if (slot==live.active)
                    assert(full==2 && expected_fd(j)==raw_fd(slot,j));
                return raw_fd(slot,j);
            }
            if ((flags&O_ACCMODE)!=O_RDONLY) m->unsafe_writes++;
            abort();
        }
        if (!strcmp(path,"/sys/class/ubi/ubi0/mtd_num"))
            strcpy(value,live.active?"42\n":"29\n");
        else if (strstr(path,"/offset"))
            snprintf(value,sizeof(value),"%u\n",part->offset);
        else
            snprintf(value,sizeof(value),"%s\n",part->label);
        return 11;
    }
    if (!strcmp(path,"/dev/mtd3")) {
        mode=flags&O_ACCMODE;
        return 10;
    }
    attr=!strcmp(path,ATTR "name")?0:!strcmp(path,ATTR "dev")?1:2;
    assert(attr!=2 || !strcmp(path,ATTR "offset"));
    return 11;
}
ssize_t __wrap_read(int fd,void *p,size_t n) {
    if (fd<10) return __real_read(fd,p,n);
    if (full) {
        assert(fd==11 && n>strlen(value));
        strcpy(p,value);
        return strlen(value);
    }
    assert(fd==11 && n>strlen(values[attr]));
    strcpy(p,values[attr]);
    return strlen(p);
}
int __wrap_fstat(int fd,struct stat *st) {
    if (fd<10) {
        int rc=__real_fstat(fd,st);
        st->st_uid=0;
        return rc;
    }
    memset(st,0,sizeof(*st));
    if (full && (fd==13 || fd>=RAW_FD)) {
        unsigned id=fd==13 ? part->mtd : ab_expected[(fd-RAW_FD)/16][(fd-RAW_FD)%16].mtd;
        st->st_mode=S_IFCHR;
        st->st_rdev=makedev(90,2*id+(fd!=13));
        return 0;
    }
    if (full && fd>=MEDIA_FD) {
        st->st_mode=S_IFREG|0600;
        st->st_nlink=1;
        st->st_size=fd==MEDIA_FD?BLOCK:fixture->regions[(fd-FILE_FD)%16].length;
        if (m->fault==12 && fd==m->stop && m->opened) st->st_ctim.tv_nsec++;
        return 0;
    }
    if (fd==10) {
        st->st_mode=S_IFCHR;
        st->st_rdev=makedev(90,6);
    } else {
        assert(fd==12);
        st->st_nlink=1;
        st->st_size=PAGE+1;
    }
    return 0;
}
ssize_t __wrap_pread(int fd,void *p,size_t n,off_t pos) {
    if (full) {
        assert(pos>=0 && (fd==MEDIA_FD || (fd>=FILE_FD && fd<FILE_FD+32) ||
                          (fd>=RAW_FD && fd<RAW_FD+32)));
        if (m->opened) {
            assert(fd==expected_fd(write_row) && pos==m->read_bytes[write_row]);
            m->read_bytes[write_row]+=n;
        }
        input_bytes(fd,p,n,pos);
        if ((m->fault==7 && fd==m->stop && !pos) ||
            (m->fault==13 && fd==m->stop && pos==fixture->regions[(fd-RAW_FD)%16].length))
            ((unsigned char *)p)[0]^=1;
        return n;
    }
    if (fd==12) {
        assert(!pos && n==PAGE+1);
        memset(p,42,n);
    } else {
        assert(fd==10 && pos>=0 && pos+n<=sizeof(image_t));
        memcpy(p,(unsigned char *)m->misc+pos,n);
    }
    return n;
}
int __wrap_ioctl(int fd,int req,...) {
    va_list args;
    va_start(args,req);
    void *p=va_arg(args,void *);
    va_end(args);
    assert(fd==10 || fd==13 || (full && fd>=RAW_FD && fd<RAW_FD+32));
    switch ((unsigned)req) {
    case MEMGETINFO:
        if (full) {
            unsigned slot=fd==13?1-live.active:(unsigned)(fd-RAW_FD)/16;
            int j=fd==13?write_row:(fd-RAW_FD)%16;
            const struct ab_region *r=&ab_expected[slot][j];
            int writable=slot==live.active ? j==ROOT : live.serial>=10 || (j>=BOOT && j<=ROOT);
            if (m->fault==8 && (int)r->mtd==m->stop) writable=!writable;
            *(struct mtd_info_user *)p=(struct mtd_info_user){
                .type=MTD_NANDFLASH,.flags=writable?MTD_WRITEABLE:0,
                .size=r->capacity-(m->fault==9 && (int)r->mtd==m->stop?BLOCK:0),
                .writesize=PAGE,.erasesize=BLOCK};
            return 0;
        }
        *(struct mtd_info_user *)p=(struct mtd_info_user){
            .type=MTD_NANDFLASH,.flags=MTD_WRITEABLE,.size=sizeof(image_t),
            .writesize=PAGE,.erasesize=BLOCK};
        return 0;
    case MEMGETBADBLOCK: return m->fault==5 ||
        (m->fault==10 && fd==m->stop && *(int64_t *)p==BLOCK);
    case ECCGETSTATS:
        *(struct mtd_ecc_stats *)p=(struct mtd_ecc_stats){.corrected=m->fault==6};
        return 0;
    case MEMERASE: {
        struct erase_info_user *e=p;
        if (full) {
            assert(fd==13 && m->opened && e->start<part->capacity && e->length==BLOCK &&
                   e->start==m->blocks[write_row]++*BLOCK);
            m->erases++;
            return m->fault==1 && m->opened==(unsigned)m->stop?-1:0;
        }
        assert((fd!=10 || mode==O_RDWR) && e->length==BLOCK &&
               !(e->start%BLOCK) && e->start<sizeof(image_t));
        m->order[m->erases++]=e->start/BLOCK;
        if (m->fault==1 && m->erases==m->stop) return -1;
        memset(m->misc[e->start/BLOCK],255,BLOCK);
        return 0;
    }
    default: abort();
    }
}
ssize_t __wrap_pwrite(int fd,const void *p,size_t n,off_t pos) {
    assert((fd==10 || fd==13) && n==PAGE && pos>=0 &&
           !(pos%PAGE) && pos+n<=sizeof(image_t));
    m->writes++;
    if (m->fault==2 && (!full || m->opened==(unsigned)m->stop)) return n-1;
    if (full) {
        unsigned char expected[PAGE];
        input_bytes(expected_fd(write_row),expected,PAGE,pos);
        assert(!memcmp(p,expected,PAGE) && memcmp(p,blank,PAGE));
        assert((unsigned)pos==m->pages[write_row]++*PAGE);
    } else
        memcpy((unsigned char *)m->misc+pos,p,n);
    return n;
}
int __wrap_close(int fd) {
    if (fd<10) return __real_close(fd);
    return m->fault==3 && ((fd==13 && (!full || m->opened==(unsigned)m->stop)) ||
                           (fd==10 && mode==O_RDWR))?-1:0;
}
long __wrap_syscall(long nr,...) {
    assert(nr==SYS_sync);
    m->syncs++;
    return m->fault==4 && (!full || m->syncs==m->stop)?-1:0;
}
int __wrap_reboot(int how) { assert(how==RB_AUTOBOOT); return -1; }

static void reset(int fault,int stop) {
    assert(!m->unsafe_writes);
    memset(m,0,sizeof(*m));
    m->fault=fault;
    m->stop=stop;
    memset(m->misc,255,sizeof(image_t));
    for (int i=0;i<4;i++) {
        memcpy(m->misc[i]+HEAD,"\0AB0\xff\xff\xff\xff",8);
        memcpy(m->misc[i]+HEAD+8,(unsigned char[]){15,5,0,0,14,0,1,0},8);
        m->misc[i][BLOCK-1]=i;
    }
}
static void controls(void) {
    live=(struct ab_live){.uptime=239,.state="pending",.control="0f0500000e000100",
                          .id="00000000-0000-0000-0000-000000000000"};
    const char *ok="0f0001000e000100";
    reset(0,0);
    assert(!ab_control(&live,ok) && m->erases==4 && m->syncs==4);
    for (int i=0;i<4;i++) {
        assert(m->order[i]==3-i && m->misc[i][BLOCK-1]==i);
        assert(!memcmp(m->misc[i]+HEAD+8,(unsigned char[]){15,0,1,0,14,0,1,0},8));
    }
    for (int i=1;i<=4;i++) {
        reset(1,i);
        assert(ab_control(&live,ok)<0 && m->erases==i && m->syncs==i-1);
    }
    for (int i=2;i<=6;i++) {
        reset(i,1);
        assert(ab_control(&live,ok)<0 && m->erases==(i<5));
    }
    reset(0,0);
    m->misc[1][HEAD+31]^=1;
    assert(ab_control(&live,ok)<0 && !m->erases);
    live.uptime=240;
    assert(!transition(&live,ok));
    live.uptime=299;
    assert(!transition(&live,"0f0600000e000100"));
    live.uptime=300;
    assert(transition(&live,"0f0600000e000100"));
    live=(struct ab_live){.active=1,.uptime=239,.state="pending",.control="0e0001000f060000"};
    assert(transition(&live,"0e0001000f000100"));
    live.rollback=1;
    assert(!transition(&live,"0e0001000f000100"));
    live=(struct ab_live){.active=1,.uptime=18,.state="confirmed",.control="0e0401000f010100"};
    assert(!transition(&live,"0e0401000f000100"));
    assert(transition(&live,"0e0600000f000100"));
    live.control[3]='3';
    assert(transition(&live,"0e0301000f000100"));
    assert(!transition(&live,"0e0001000f000100"));
    strcpy(live.control,"0e0600000f000100");
    assert(isolated(&live) && transition(&live,"0f0500000e000100"));
    strcpy(live.state,"recovery");
    assert(isolated(&live));
    assert(transition(&live,"0f0500000e000100"));
    assert(!transition(&live,"0f0600000e000100"));
    strcpy(live.control,"0e0600000f010100");
    assert(!isolated(&live) && transition(&live,"0f0500000e000100"));
    assert(transition(&live,"0e0600000f000100"));
    strcpy(live.control,"0e0600000f070100");
    assert(!transition(&live,"0f0500000e000100"));
}
static void fallback(void) {
    for (unsigned a=0;a<2;a++) {
        const char *next=a?"0f0001000e060000":"0e0600000f000100";
        live=(struct ab_live){.active=a,.state="pending"};
        strcpy(live.control,a?"0e0001000f050000":"0f0500000e000100");
        for (char n='4';n<='7';n++) {
            live.control[8*a+3]=n;
            live.uptime=239;
            assert(!transition(&live,next));
            live.uptime=299;
            assert(!transition(&live,next));
            live.uptime=300;
            assert(transition(&live,next)==(n=='5'||n=='6'));
        }
        live.control[8*a+3]='6';
        live.control[8*(1-a)+5]='0';
        assert(!transition(&live,next));
        live.control[8*(1-a)+5]='1';
        live.control[8*a+5]='1';
        assert(!transition(&live,next));
    }
}
static void writer(void) {
    for (int i=0;i<=6;i++) {
        reset(i,1);
        pid_t pid=fork();
        if (!pid) {
            struct source src={.fd=12,.length=PAGE+1};
            program(13,&src,2*BLOCK);
            _exit(0);
        }
        assert((result(pid)==0)==(i==0));
        if (i==1 || i==5) assert(!m->writes);
        if (i==2) assert(m->writes==1 && m->erases==1);
        assert(m->syncs==(i==0 || i==4));
        if (!i) {
            assert(m->writes==2 && m->erases==2);
            assert(m->misc[0][PAGE]==42 && m->misc[0][PAGE+1]==255);
            assert(m->misc[1][BLOCK-1]==255);
        }
    }
}
/* Exercise recovery through the manager and the physical writer together. */
static int changes,restarts;
static struct ab_package incoming;
static int select_control(const struct ab_live *l,const char *next) {
    assert(!strcmp(l->control,live.control) && transition(l,next));
    strcpy(live.control,next);
    changes++;
    return 0;
}
static int restart_test(void) { restarts++; return 0; }
#define isolated flow_isolated
#define ab_control select_control
#define ab_restart restart_test
#include "abflow.c"
#undef ab_restart
#undef ab_control
#undef isolated
int __wrap_ab_txn_write(const char *dir,const struct ab_txn *t) {
    assert(!strcmp(dir,AB_STATE));
    txn=*t;
    return 0;
}
int ab_services(const struct ab_live *l) { return l->rollback; }
int ab_applied(char b[33],char d[65]) { strcpy(b,live.batch); strcpy(d,hash); return 0; }
int ab_capture(char d[65]) { strcpy(d,hash); return 0; }
int ab_load(const char *path,struct ab_package *p)
{ assert(!strcmp(path,AB_NEW)); *p=incoming; return 0; }
int ab_receipt(const struct ab_live *l,const struct ab_release *r,const char *c)
{ (void)l; (void)r; (void)c; abort(); }
int ab_stage(const struct ab_package *p,const struct ab_release *r,
             const struct ab_txn *s,char path[256],char digest[65]) {
    assert(p->r.serial>r->serial && !strcmp(s->boot_id,live.id));
    strcpy(path,"/tmp/rg-ab-cache.abcdef.ubi");
    strcpy(digest,hash);
    return 0;
}
int __wrap_unlink(const char *path) {
    extern int __real_unlink(const char *);
    return !strcmp(path,"/tmp/rg-ab-cache.abcdef.ubi")?0:__real_unlink(path);
}
int ab_previous(struct ab_release *r) { (void)r; abort(); }
static void joint(struct ab_package *p) {
    struct ab_package cur={0};
    cur.r.serial=live.serial;
    strcpy(cur.r.batch,live.batch);
    incoming=*p;
    struct ab_live original=live;
    struct ab_txn saved=txn;
    for (int i=0;i<4;i++) {
        reset(0,0);
        changes=restarts=0;
        live=original;
        txn=saved;
        strcpy(live.state,"recovery");
        if (i==1) strcpy(txn.phase,"syncing");
        if (i==2) strcpy(txn.boot_id,live.id);
        if (i==3) live.control[8*(1-live.active)+3]='5';
        if (i>=2) {
            assert(ab_resume(&live,&cur,txn.batch) && !changes && !m->opened && !restarts);
            continue;
        }
        assert(!ab_resume(&live,&cur,txn.batch));
        assert(changes==(i?1:2) && restarts==1 && !strcmp(txn.phase,"pending"));
        assert(m->opened==(i?0u:3u));
        assert(!strcmp(txn.boot_id,i?saved.boot_id:live.id));
    }
    live=original;
    txn=saved;
    reset(0,0);
}
static void transaction(void) {
    full=1;
    reset(0,0);
    assert(!ab_sha256_fd(MEDIA_FD,BLOCK,hash));
    struct ab_package p={0};
    memset(&p.f,-1,sizeof(p.f));
    p.r.version=1;
    p.r.serial=9;
    live.serial=8;
    memset(live.batch,'a',32);
    memset(p.r.batch,'b',32);
    strcpy(p.r.manifest_sha256,hash);
    txn.serial=9;
    strcpy(txn.batch,p.r.batch);
    strcpy(txn.manifest_sha256,hash);
    strcpy(txn.config_sha256,hash);
    strcpy(txn.purpose,"upgrade");
    strcpy(txn.phase,"writing");
    for (unsigned a=0;a<2;a++) {
        live.active=a;
        strcpy(live.state,a?"recovery":"confirmed");
        strcpy(live.control,a?"0e0600000f000100":"0f0001000e060000");
        txn.source='a'+a;
        txn.target='b'-a;
        strcpy(txn.control,live.control);
        strcpy(live.id,"00000000-0000-0000-0000-000000000000");
        live.id[0]='a'+a;
        strcpy(txn.boot_id,live.id);
        struct ab_slot *s=&p.r.slots[1-a];
        memcpy(s->regions,ab_expected[1-a],sizeof(s->regions));
        fixture=s;
        for (int j=BOOT;j<=ROOT;j++) {
            s->regions[j].length=BLOCK;
            strcpy(s->regions[j].sha256,hash);
            p.f.fd[1-a][j]=file_fd(1-a,j);
        }
        const char *path="/tmp/rg-ab-cache.abcdef.ubi";
        unsigned diff;
        reset(0,0);
        assert(!ab_prepare_io(&live,&p.r,0,&diff) && diff==0x7000 && !m->opened);
        s->regions[15].offset++;
        assert(ab_prepare_io(&live,&p.r,0,&diff)<0 && !m->opened);
        s->regions[15].offset--;
        assert(ab_program(&live,&p,path,hash,0,NULL)<0 && !m->opened);
        assert(ab_program(&live,&p,path,hash,1u<<ROOT,NULL)<0 && !m->opened);
        assert(ab_program(&live,&p,path,hash,0x8000|diff,NULL)<0 && !m->opened);
        assert(ab_program(&live,&p,"","",diff,NULL)<0 && !m->opened);
        strcpy(txn.phase,"syncing");
        assert(ab_program(&live,&p,path,hash,diff,NULL)<0 && !m->opened);
        strcpy(txn.phase,"writing");
        for (int fault=5;fault<=6;fault++) {
            reset(fault,0);
            assert(ab_prepare_io(&live,&p.r,0,&diff)<0 && !m->opened);
        }
        for (int j=BOOT;j<=ROOT;j++) {
            reset(7,expected_fd(j));
            assert(ab_program(&live,&p,path,hash,diff,NULL)<0 && !m->opened);
        }
        for (int fault=0;fault<=4;fault++) {
            for (int stop=fault?1:3;stop<=3;stop++) {
                reset(fault,stop);
                assert((ab_program(&live,&p,path,hash,diff,NULL)==0)==!fault);
                assert(m->opened==(unsigned)stop);
                assert(m->syncs==stop-(fault>0 && fault<4));
                for (unsigned j=0;j<m->opened;j++)
                    assert(m->targets[j]==s->regions[ROOT-j].mtd);
                if (!fault) assert(m->writes==3*BLOCK/PAGE && m->erases==6);
            }
        }
        /* A wide kernel can still install the v1 triplet. */
        struct ab_txn saved=txn;
        struct ab_package legacy=p;
        legacy.r.serial=live.serial=txn.serial=10;
        strcpy(txn.batch,live.batch);
        strcpy(legacy.r.batch,live.batch);
        strcpy(txn.purpose,"mirror");
        reset(0,0);
        assert(!ab_prepare_io(&live,&legacy.r,1,&diff) && diff==0x7000);
        assert(!ab_program(&live,&legacy,path,hash,diff,NULL) && m->opened==3);
        live.serial=8;
        txn=saved;
        reset(0,0);
        live.id[35]='9';
        assert(ab_program(&live,&p,path,hash,diff,NULL)<0 && !m->opened);
        live.control[8*a+3]='1';
        joint(&p);
    }
}
static void halves(char word[17],const char *self,const char *peer) {
    memcpy(word+8*live.active,self,8);
    memcpy(word+8*(1-live.active),peer,8);
    word[16]=0;
}
static void state(const char *name,const char *self,const char *peer) {
    strcpy(live.state,name);
    halves(live.control,self,peer);
}
static int allows(const char *self,const char *peer) {
    char next[17];
    halves(next,self,peer);
    return factory_transition(&live,next);
}

static void factory_controls(void) {
    full=0;
    live=(struct ab_live){.serial=10,.id="00000000-0000-0000-0000-000000000000"};
    for (unsigned a=0;a<2;a++) {
        live.active=a;
        state("confirmed","0f020100","0e010100");
        assert(allows("0f020102","0e010000"));
        assert(!allows("0e020100","0f030000")); /* Cannot skip the outgoing marker. */
        assert(!allows("0f000102","0e010000")); /* Preserve retry and peer priority. */
        char mark[17];
        halves(mark,"0f020102","0e010000");
        reset(0,0);
        for (int n=0;n<8;n++) {
            char byte[3]={live.control[2*n],live.control[2*n+1],0};
            for (int i=0;i<COPIES;i++) m->misc[i][HEAD+8+n]=strtoul(byte,NULL,16);
        }
        assert(!ab_factory_control(&live,mark) && m->erases==4 && m->syncs==4);
        strcpy(live.control,mark);
        assert(allows("0e020100","0f030000") && !allows("0e020100","0f050000"));
        live.serial=9;
        assert(!allows("0e020100","0f030000"));
        live.serial=10;

        state("pending","0f040000","0e020102");
        assert(allows("0f000000","0e020102"));
        assert(!allows("0f000100","0e000100")); /* Mirror and peer reset must finish first. */
        state("pending","0f000000","0e020102");
        assert(allows("0f000000","0e000102") && !allows("0f000100","0e000100"));
        state("pending","0f000000","0e000102");
        assert(allows("0f000100","0e000100") && !allows("0f000100","0e000000"));

        state("recovery","0f000102","0e040000");
        assert(allows("0f000102","0e000000") && !allows("0f000100","0e000100"));
        live.rollback=1;
        assert(!allows("0f000102","0e000000"));
        live.rollback=0;
        state("confirmed","0f000100","0e030100");
        assert(!allows("0f000100","0e000100"));
    }
}

static void full_package(struct ab_package *p) {
    unsigned slot=1-live.active;
    struct ab_slot *s=&p->r.slots[slot];
    memcpy(s->regions,ab_expected[slot],sizeof(s->regions));
    fixture=s;
    for (int j=0;j<16;j++) {
        struct ab_region *r=&s->regions[j];
        if (j>=BOOT && j<=ROOT)
            r->length=j==SIG ? 3680 : j==BOOT ? PAGE+1 : 2*BLOCK;
        else if (j==0 || j==11) {
            r->kind=AB_PAYLOAD;
            strcpy(r->name,j?"tee.img":"MCF_OTA_1.img");
            r->length=j ? 7 : BLOCK+19;
        } else
            r->kind=AB_CLONE;
        int fd=r->kind==AB_CLONE ? raw_fd(live.active,j) : file_fd(slot,j);
        p->f.fd[slot][j]=r->kind==AB_CLONE ? -1 : fd;
        assert(!ab_sha256_fd(fd,r->length,r->sha256));
    }
}

static void complete_bank(void) {
    assert(m->opened==16 && m->syncs==16 && m->erases==32);
    unsigned mask=0;
    for (int j=0;j<16;j++) {
        const struct ab_region *r=&fixture->regions[j];
        unsigned data=j==ROOT ? BLOCK : r->length;
        assert(m->blocks[j]==2 && m->pages[j]==(data+PAGE-1)/PAGE);
        assert(m->read_bytes[j]==(expected_fd(j)>=RAW_FD?r->capacity:data));
        for (unsigned k=0;k<m->opened;k++)
            if (m->targets[k]==r->mtd) mask|=1u<<j;
    }
    assert(mask==0xffff);
    assert(m->targets[0]==fixture->regions[ROOT].mtd &&
           m->targets[1]==fixture->regions[SIG].mtd &&
           m->targets[2]==fixture->regions[BOOT].mtd);
}

static void factory_program(void) {
    full=2;
    const char *path="/tmp/rg-ab-cache.abcdef.ubi";
    for (unsigned a=0;a<2;a++) {
        live=(struct ab_live){.active=a,.serial=10,.batch="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                              .id="00000000-0000-0000-0000-000000000000"};
        struct ab_package p={.r={.serial=11,.version=2,.batch="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}};
        memset(&p.f,-1,sizeof(p.f));
        strcpy(p.r.manifest_sha256,hash);
        struct ab_txn t={.serial=11,.phase="writing",.purpose="upgrade",.source='a'+a,.target='b'-a};
        strcpy(t.config_sha256,hash);
        strcpy(t.manifest_sha256,hash);
        strcpy(t.batch,p.r.batch);
        strcpy(t.boot_id,live.id);
        copy_raw=0;
        reset(0,0);
        full_package(&p);
        /* Even the mounted active root with MTD_WRITEABLE must be rejected
         * before open(O_RDWR). A failing syscall is already too late. */
        pid_t pid=fork();
        if (!pid) {
            nand_open(&live,a,ROOT,O_RDWR);
            _exit(0);
        }
        assert(result(pid)<0 && !m->unsafe_writes);
        struct ab_slot *s=&p.r.slots[1-a];
        unsigned mask=0;
        state("confirmed","0f020100","0e010100");
        live.serial=9;
        assert(ab_prepare_io(&live,&p.r,copy_raw,&mask)<0 && !m->opened);
        /* B re-installs the same signed release, still using package files. */
        live.serial=a?p.r.serial:10;
        if (a) strcpy(live.batch,p.r.batch);
        state("pending","0f030000","0e010100");
        assert(ab_prepare_io(&live,&p.r,copy_raw,&mask)<0 && !m->opened);
        state("confirmed","0f020100","0e010100");
        assert(!ab_prepare_io(&live,&p.r,copy_raw,&mask) && mask==0xffff && !m->opened);
        strcpy(t.control,live.control);
        assert(ab_program(&live,&p,path,hash,mask,&t)<0 && !m->opened);
        state("recovery","0f020102","0e010000");
        strcpy(t.control,live.control);
        assert(ab_program(&live,&p,path,hash,mask,NULL)<0 && !m->opened);
        assert(ab_program(&live,&p,path,hash,0x7000,&t)<0 && !m->opened);
        t.target=t.source;
        assert(ab_program(&live,&p,path,hash,mask,&t)<0 && !m->opened);
        t.target='b'-a;

        /* A late source failure, a bad final eraseblock, a mixed flag mask,
         * or a geometrically wrong MTD must precede the very first write. */
        int faults[][2]={
            {7,file_fd(1-a,11)},{7,raw_fd(a,15)},{7,MEDIA_FD},
            {8,s->regions[15].mtd},{8,ab_expected[a][15].mtd},
            {9,s->regions[15].mtd},{9,ab_expected[a][15].mtd},
            {10,raw_fd(1-a,15)},{10,raw_fd(a,15)},{11,0}
        };
        for (unsigned i=0;i<sizeof(faults)/sizeof(*faults);i++) {
            reset(faults[i][0],faults[i][1]);
            assert(ab_program(&live,&p,path,hash,mask,&t)<0 && !m->opened && !m->erases);
        }
        reset(0,0);
        s->regions[15].length--;
        assert(ab_prepare_io(&live,&p.r,copy_raw,&mask)<0 && !m->opened);
        s->regions[15].length++;
        s->regions[15].mtd=ab_expected[a][15].mtd;
        assert(ab_program(&live,&p,path,hash,mask,&t)<0 && !m->opened);
        s->regions[15].mtd=ab_expected[1-a][15].mtd;
        p.f.fd[1-a][BOOT]=file_fd(a,BOOT);
        assert(ab_program(&live,&p,path,hash,mask,&t)<0 && !m->opened);
        p.f.fd[1-a][BOOT]=file_fd(1-a,BOOT);

        /* A fault partway through a full-bank program stops at that row. */
        reset(2,11);
        assert(ab_program(&live,&p,path,hash,mask,&t)<0 && m->opened==11 && m->syncs==10);
        reset(12,file_fd(1-a,0));
        assert(ab_program(&live,&p,path,hash,mask,&t)<0 && m->opened==3 && m->syncs==3);
        reset(0,0);
        assert(!ab_program(&live,&p,path,hash,mask,&t));
        complete_bank();
        assert(m->targets[3]==s->regions[0].mtd && m->targets[4]==s->regions[11].mtd);

        /* On S99 sync and retry repair the raw rows come from the active
         * unit, including formerly supplied payloads and their erased tails. */
        strcpy(live.batch,p.r.batch);
        live.serial=p.r.serial;
        copy_raw=1;
        state("pending","0f000000","0e020100");
        strcpy(t.control,live.control);
        strcpy(t.purpose,"mirror");
        reset(13,raw_fd(a,0));
        assert(ab_prepare_io(&live,&p.r,copy_raw,&mask)<0 && !m->opened);
        assert(ab_program(&live,&p,path,hash,mask,&t)<0 && !m->opened);
        reset(0,0);
        assert(!ab_prepare_io(&live,&p.r,copy_raw,&mask) && mask==0xffff);
        assert(!ab_program(&live,&p,path,hash,mask,&t));
        complete_bank();
        reset(0,0);
        state("confirmed","0f000100","0e030000");
        strcpy(t.control,live.control);
        strcpy(t.purpose,"repair");
        assert(ab_program(&live,&p,path,hash,mask,&t)<0 && !m->opened);
        state("confirmed","0f000100","0e040000");
        strcpy(t.control,live.control);
        assert(!ab_program(&live,&p,path,hash,mask,&t));
        complete_bank();
    }
}

int main(void) {
    m=mmap(NULL,sizeof(*m),PROT_READ|PROT_WRITE,MAP_SHARED|MAP_ANONYMOUS,-1,0);
    assert(m!=MAP_FAILED);
    controls();
    fallback();
    writer();
    transaction();
    factory_controls();
    factory_program();
    assert(!m->unsafe_writes);
    return 0;
}
"""


class PhysicalIO(unittest.TestCase):
    def test_control_and_program(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            folder = Path(tmp)
            pins = {k: "0"*64 for k in abrelease.ORDER if k not in abrelease.SYSTEM}
            # Two erase blocks exercise both payload and erased tail under QEMU.
            header = abrelease.header(pins)
            for size in {row["capacity"] for row in abrelease.regions("a", pins)}:
                for length in (0, size):
                    header = header.replace(f", {size}, {length}, \"".encode(),
                                            f", 524288, {524288 if length else 0}, \"".encode())
            (folder / "abparts.h").write_bytes(header)
            (folder / "abrefs.h").write_text(abhealth.header({}, "0"*64, "1"*64))
            src = folder / "exercise.c"
            src.write_text(HARNESS)
            calls = "open read close fstat ioctl pread pwrite syscall reboot clock_gettime"
            calls += " opendir readdir closedir fopen fcntl unlink ab_txn_read ab_txn_write"
            abbuild.program(folder, "exercise", [src, "abmanifest.c", "abtxn.c"],
                            flags=["-ffunction-sections", "-Wl,--gc-sections",
                                   *[f"-Wl,--wrap={name}" for name in calls.split()]])
            run = subprocess.run(["qemu-aarch64", "./exercise"], cwd=folder,
                                 capture_output=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr.decode())
