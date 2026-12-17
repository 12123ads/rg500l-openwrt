"""Run the physical writer with all device and reboot operations intercepted."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import WORK, abbuild, abhealth, abrelease


HARNESS = r"""
#include "abio.c"
#include <assert.h>
#include <stdarg.h>
#include <sys/mman.h>

static struct ab_live live;
static struct ab_txn txn;
int ab_txn_read(const char *dir,struct ab_txn *t) {
    assert(!strcmp(dir,AB_STATE));
    *t=txn;
    return 0;
}
int ab_txn_matches(const struct ab_txn *t,const struct ab_release *r) {
    return t->serial==r->serial && !strcmp(t->batch,r->batch) &&
           !strcmp(t->manifest_sha256,r->manifest_sha256);
}
int __real_fstat(int,struct stat *);
int __real_close(int);
int __real_fsync(int);
ssize_t __real_read(int,void *,size_t);
static struct {
    image_t misc;
    int order[8], writes, erases, syncs, fault, stop;
    unsigned targets[3], opened, mask, bad_pin;
} *m;
static int mode, attr;
static char value[80], hash[65];
static const struct ab_region *part;
static int index_of_part;
static int full;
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
    return fd!=14 || s->regions[ROOT].length!=BLOCK;
}
int ab_check_installed(const struct ab_slot *s,int fd) {
    assert(s && fd==13);
    return (m->mask>>ROOT)&1;
}
int ab_sha256_fd(int fd,size_t n,char out[65]) {
    assert(n);
    strcpy(out,hash);
    if (fd==13 && (m->bad_pin==part->mtd || (m->mask&(1u<<index_of_part))))
        out[0]='1';
    return 0;
}
int __wrap_fcntl(int fd,int cmd,...) {
    assert(fd>=14 && fd<=16 && cmd==F_GETFL);
    return O_RDONLY;
}
static const char *const values[]={"misc\n","90:6\n","7340032\n"};
int ab_live_read(struct ab_live *out) { *out=live; return 0; }
int ab_uuid(const char *id) { return !strcmp(id,live.id); }
int __wrap_clock_gettime(clockid_t id,struct timespec *ts) {
    assert(id==CLOCK_BOOTTIME);
    ts->tv_sec=live.uptime;
    return 0;
}
int __wrap_open(const char *path,int flags,...) {
    if (full) {
        unsigned id;
        if (!strcmp(path,AB_STATE))
            return openat(AT_FDCWD,".",flags);
        if (!strcmp(path,"/tmp/rg-ab-cache.abcdef.ubi")) return 14;
        if (sscanf(path,"/dev/mtd%u",&id)==1) {
            for (int j=0;j<16;j++) {
                part=&ab_expected[1-live.active][j];
                if (part->mtd!=id) continue;
                index_of_part=j;
                if ((flags&O_ACCMODE)==O_RDWR) {
                    assert(!part->length && m->opened<3);
                    m->targets[m->opened++]=id;
                } else assert(!m->opened);
                return 13;
            }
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
    if (full && fd==13) {
        st->st_mode=S_IFCHR;
        st->st_rdev=makedev(90,2*part->mtd);
        return 0;
    }
    if (full && fd>=14) {
        st->st_mode=S_IFREG|0600;
        st->st_nlink=1;
        st->st_size=BLOCK;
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
        assert(fd>=13 && fd<=16 && (fd!=13 || !m->opened));
        memset(p,fd==13?255:42,n);
        if (fd==13 && !pos && (index_of_part==SIG || index_of_part==BOOT) &&
            !(m->mask&(1u<<index_of_part))) memset(p,42,n);
        if (fd==13 && index_of_part==ROOT) {
            if (m->fault==7) { errno=EIO; return -1; }
            if (!pos) memset(p,42,n);
            if (m->fault==8 && !pos) memset((char *)p+PAGE,255,n-PAGE);
            if (m->fault==12 && !pos) memset(p,255,n);
            if (m->fault==11 && pos) ((char *)p)[n-1]=0;
        }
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
    assert(fd==10 || fd==13);
    switch ((unsigned)req) {
    case MEMGETINFO:
        if (full) {
            *(struct mtd_info_user *)p=(struct mtd_info_user){
                .type=MTD_NANDFLASH,.flags=part->length?0:MTD_WRITEABLE,
                .size=part->capacity,.writesize=PAGE,.erasesize=BLOCK};
            return 0;
        }
        *(struct mtd_info_user *)p=(struct mtd_info_user){
            .type=MTD_NANDFLASH,.flags=MTD_WRITEABLE,.size=sizeof(image_t),
            .writesize=PAGE,.erasesize=BLOCK};
        return 0;
    case MEMGETBADBLOCK: return m->fault==5;
    case ECCGETSTATS:
        *(struct mtd_ecc_stats *)p=(struct mtd_ecc_stats){.corrected=m->fault==6};
        return 0;
    case MEMERASE: {
        struct erase_info_user *e=p;
        if (full) {
            assert(fd==13 && m->opened && e->start<part->capacity && e->length==BLOCK);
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
    if (m->fault==2) return n-1;
    memcpy((unsigned char *)m->misc+pos,p,n);
    return n;
}
int __wrap_fsync(int fd) {
    struct stat st;
    assert(!__real_fstat(fd,&st));
    if (m->fault==(S_ISDIR(st.st_mode)?10:9)) {
        errno=EIO;
        return -1;
    }
    return __real_fsync(fd);
}
int __wrap_close(int fd) {
    if (fd<10) return __real_close(fd);
    return m->fault==3 && (fd==13 || (fd==10 && mode==O_RDWR))?-1:0;
}
long __wrap_syscall(long nr,...) {
    assert(nr==SYS_sync);
    m->syncs++;
    return m->fault==4?-1:0;
}
int __wrap_reboot(int how) { assert(how==RB_AUTOBOOT); return -1; }

static void reset(int fault,int stop) {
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
    live=(struct ab_live){.uptime=239,.state="pending",.control="0f0500000e000100"};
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
    live=(struct ab_live){.active=1,.uptime=309,.state="confirmed",.control="0e0401000f030100"};
    assert(!transition(&live,"0e0401000f000100"));
    live.uptime=310;
    assert(transition(&live,"0e0401000f000100"));
    assert(!transition(&live,"0e0001000f000100"));
    assert(transition(&live,"0e0600000f000100"));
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
            struct source src={.fd=12};
            assert(!fstat(12,&src.st));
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
/* Keep the actual transaction flow, media scan, proof codec and writer in
 * one executable. Intercept only the final controller and restart here. */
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
int ab_txn_write(const char *dir,const struct ab_txn *t) {
    assert(!strcmp(dir,AB_STATE));
    txn=*t;
    return 0;
}
int ab_check_active(const struct ab_live *l,const struct ab_release *r)
{ return l->serial!=r->serial; }
int ab_services(const struct ab_live *l) { return l->rollback; }
int ab_applied(char b[33],char d[65]) { strcpy(b,live.batch); strcpy(d,hash); return 0; }
int ab_capture(char d[65]) { strcpy(d,hash); return 0; }
int ab_load(const char *path,struct ab_package *p)
{ assert(!strcmp(path,AB_NEW)); *p=incoming; return 0; }
void ab_close_payloads(struct ab_payloads *p) { assert(p); }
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
int ab_check_peer(const struct ab_live *l,const struct ab_release *r)
{ (void)l; (void)r; abort(); }
int ab_previous(struct ab_release *r) { (void)r; abort(); }
int ab_check_old_b(const struct ab_live *l) { (void)l; abort(); }
int ab_check_failed_peer(const struct ab_live *l,const struct ab_package *p)
{ (void)l; (void)p; abort(); }
static void joint(struct ab_package *p) {
    struct ab_package cur={0};
    cur.r.serial=live.serial;
    strcpy(cur.r.batch,live.batch);
    incoming=*p;
    struct ab_live original=live;
    struct ab_txn saved=txn;
    for (int i=0;i<6;i++) {
        reset(i==1?8:0,0);
        changes=restarts=0;
        live=original;
        txn=saved;
        strcpy(live.state,"recovery");
        if (i==2) m->mask=1u<<BOOT;
        if (i==1) m->mask=0x7000;
        if (i>=3) strcpy(txn.phase,"syncing");
        if (i==4) m->fault=8;
        if (i==5) live.batch[1]=cur.r.batch[1]='c';
        if (i>=4) {
            assert(ab_resume(&live,&cur,txn.batch) && !changes && !m->opened && !restarts);
            continue;
        }
        assert(!ab_resume(&live,&cur,txn.batch));
        assert(changes==(i==3?1:2) && restarts==1 && !strcmp(txn.phase,"pending"));
        assert(m->opened==(unsigned)(i==1?3:i==2));
        assert(!strcmp(txn.boot_id,i==1?live.id:saved.boot_id));
    }
    live=original;
    txn=saved;
    reset(0,0);
}
static void transaction(void) {
    full=1;
    memset(hash,'0',64);
    struct ab_package p={0};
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
        for (int j=BOOT;j<=ROOT;j++) {
            s->regions[j].length=BLOCK;
            strcpy(s->regions[j].sha256,hash);
            p.f.fd[1-a][j]=15+j-BOOT;
        }
        const char *path="/tmp/rg-ab-cache.abcdef.ubi";
        unsigned diff;
        reset(0,0);
        assert(!ab_prepare_io(&live,&p.r,&diff) && !diff && !m->opened);
        m->bad_pin=s->regions[15].mtd;
        assert(ab_prepare_io(&live,&p.r,&diff)<0 && !m->opened);
        m->bad_pin=0;
        m->mask=1u<<SIG;
        assert(!ab_prepare_io(&live,&p.r,&diff) && diff==m->mask);
        assert(ab_program(&live,&p,path,hash,0)<0 && !m->opened);
        assert(ab_program(&live,&p,path,hash,0x8000|diff)<0 && !m->opened);
        assert(!ab_program(&live,&p,path,hash,diff) && m->opened==1 &&
               m->targets[0]==s->regions[SIG].mtd);
        for (int fault=9;fault<=10;fault++) {
            reset(fault,0);
            live.id[35]='a'+fault-9;
            strcpy(txn.boot_id,live.id);
            assert(ab_program(&live,&p,path,hash,1u<<ROOT)<0 && !m->opened);
        }
        for (int stop=3;stop>=0;stop--) {
            reset(!!stop,stop);
            live.id[35]='1'+stop;
            strcpy(txn.boot_id,live.id);
            m->mask=0x7000;
            assert((ab_program(&live,&p,path,hash,m->mask)==0)==!stop);
            assert(m->opened==(unsigned)(stop?stop:3));
            for (unsigned j=0;j<m->opened;j++)
                assert(m->targets[j]==s->regions[ROOT-j].mtd);
        }
        reset(0,0);
        assert(ab_resume_root(&live,&p,&txn)==-1);
        assert(ab_program(&live,&p,path,hash,1u<<ROOT)<0 && !m->opened);
        live.id[35]='9';
        live.control[8*a+3]='1';
        strcpy(txn.phase,"failed");
        assert(ab_resume_root(&live,&p,&txn)==-1);
        assert(ab_program(&live,&p,"","",0)<0 && !m->opened);
        strcpy(txn.phase,"writing");
        assert(ab_resume_root(&live,&p,&txn)==1);
        joint(&p);
        m->mask=1u<<BOOT;
        assert(!ab_program(&live,&p,"","",m->mask) && m->opened==1 &&
               m->targets[0]==s->regions[BOOT].mtd);
        reset(0,0);
        assert(!ab_program(&live,&p,"","",0) && !m->opened);
        assert(ab_program(&live,&p,"","",1u<<ROOT)<0);
        m->fault=8;
        m->mask=0x7000;
        assert(ab_resume_root(&live,&p,&txn)==0);
        assert(ab_program(&live,&p,"","",0)<0 && !m->opened);
        m->fault=12;
        assert(ab_resume_root(&live,&p,&txn)==0);
        m->fault=11;
        assert(ab_resume_root(&live,&p,&txn)==-1 && !m->opened);
        for (int fault=3;fault<=7;fault++) {
            if (fault==4) continue;
            reset(fault,0);
            assert(ab_resume_root(&live,&p,&txn)==-1 && !m->opened);
        }
        reset(0,0);
        txn.config_sha256[0]='1';
        assert(ab_resume_root(&live,&p,&txn)==-1);
        txn.config_sha256[0]='0';
        char name[48];
        snprintf(name,sizeof(name),"root-%s",txn.boot_id);
        assert(!link(name,"alias") && ab_resume_root(&live,&p,&txn)==-1);
        assert(!unlink("alias") && !chmod(name,0644));
        assert(ab_resume_root(&live,&p,&txn)==-1);
        assert(!chmod(name,0600) && !truncate(name,4));
        assert(ab_resume_root(&live,&p,&txn)==-1);
        assert(!unlink(name) && ab_resume_root(&live,&p,&txn)==-1);
        assert(!symlink("exercise",name) && ab_resume_root(&live,&p,&txn)==-1);
        assert(!unlink(name));
    }
}
int main(void) {
    m=mmap(NULL,sizeof(*m),PROT_READ|PROT_WRITE,MAP_SHARED|MAP_ANONYMOUS,-1,0);
    assert(m!=MAP_FAILED);
    controls();
    fallback();
    writer();
    transaction();
    return 0;
}
"""


class PhysicalIO(unittest.TestCase):
    def test_control_and_program(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            folder = Path(tmp)
            pins = {k: "0"*64 for k in abrelease.ORDER if k not in abrelease.SYSTEM}
            # Two erase blocks exercise both payload and erased tail under QEMU.
            header = abrelease.header(pins)
            for size in (33554432, 1048576, 268435456):
                header = header.replace(f", {size}, 0,".encode(), b", 524288, 0,")
            (folder / "abparts.h").write_bytes(header)
            (folder / "abrefs.h").write_text(abhealth.header({}, "0"*64, "1"*64))
            src = folder / "exercise.c"
            src.write_text(HARNESS)
            calls = "open read close fstat ioctl pread pwrite syscall reboot clock_gettime"
            calls += " opendir readdir closedir fopen fcntl fsync unlink"
            abbuild.program(folder, "exercise", [src],
                            flags=["-ffunction-sections", "-Wl,--gc-sections",
                                   *[f"-Wl,--wrap={name}" for name in calls.split()]])
            run = subprocess.run(["qemu-aarch64", "./exercise"], cwd=folder,
                                 capture_output=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr.decode())
