// SPDX-License-Identifier: GPL-2.0-only
/* All decisions use a live snapshot under the shared maintenance lock.
 * The preinit timer must survive damage to rootfs_data and to the cache. */
#define _GNU_SOURCE
#include "abruntime.h"
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <time.h>
#include <unistd.h>

#define DOWNLOAD "/tmp/rg500l-download-started"
#define EXPIRED AB_STATE "/expired"

static int clear_path(const char *path)
{
    struct stat st;
    return lstat(path,&st)<0 && errno==ENOENT;
}

static int idle(void)
{
    static const char *const paths[]={
        DOWNLOAD, "/tmp/rg500l-visit-started", "/tmp/rg500l-returnb-started",
        "/tmp/sysupgrade.tgz", "/sysupgrade.tgz", "/tmp/sysupgrade", "/tmp/rgfull",
        "/tmp/rg500l-upgrade", "/tmp/rg500l-full", "/tmp/rg500l-confirm-failed",
        "/etc/rg500l-restore.running", "/etc/rg500l-restore.failed"
    };
    for (size_t i=0;i<sizeof(paths)/sizeof(*paths);i++)
        if (!clear_path(paths[i]))
            return 0;
    return 1;
}

static unsigned count(const struct ab_live *l,unsigned slot)
{
    return l->control[8*slot+3]-'0';
}

static int pending(const struct ab_live *l)
{
    const char *last=l->active?"0e0001000f060000":"0f0600000e000100";
    const char *first=l->active?"0e0001000f050000":"0f0500000e000100";
    return !strcmp(l->state,"pending") &&
        (!strcmp(l->control,first) || !strcmp(l->control,last));
}

static int expired(const struct ab_live *l,const char *id,const char *expected)
{
    if (!pending(l) || l->uptime<300 || strcmp(l->id,id) || strcmp(l->control,expected))
        return -1;
    char next[17];
    memcpy(next,l->control,sizeof(next));
    next[8*l->active+3]='6';
    /* A fresh seed has no marker. If the same exhausted trial is picked
     * again after an abnormal reset, preserve the scene instead of cycling. */
    int dir=open(AB_STATE,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    int no_overlay=dir<0 && errno==ENOENT;
    if (dir>=0) {
        struct statvfs fs;
        struct stat st;
        int ok=!fstat(dir,&st) && st.st_uid==geteuid() && st.st_mode==(S_IFDIR|0700) &&
               !fstatvfs(dir,&fs) && clear_path(EXPIRED);
        no_overlay=ok && (fs.f_flag&ST_RDONLY);
        if (ok && !no_overlay) {
            int fd=openat(dir,"expired",O_WRONLY|O_CLOEXEC|O_CREAT|O_EXCL|O_NOFOLLOW,0600);
            ok=fd>=0 && write(fd,l->id,36)==36 && !fsync(fd);
            if (fd>=0 && close(fd))
                ok=0;
            if (ok)
                ok=!fsync(dir);
        }
        if (close(dir) || !ok)
            return -1;
    } else if (!no_overlay)
        return -1;
    /* Only before any write, if a persistent marker cannot be stored.
     * Record the timeout and prefer the confirmed peer in one transition.
     * Re-selection can no longer replay a pending timeout. */
    if (no_overlay)
        strcpy(next,l->active?"0f0001000e060000":"0e0600000f000100");
    if (strcmp(next,l->control) && ab_control(l,next))
        return -1;
    struct ab_live latest;
    if (ab_live_read(&latest) || strcmp(latest.id,l->id) || strcmp(latest.control,next) ||
        latest.active!=l->active || strcmp(latest.state,l->state) ||
        latest.serial!=l->serial || strcmp(latest.batch,l->batch) || latest.rollback!=l->rollback)
        return -1;
    return ab_restart();
}

static int seed(const struct ab_live *l, const struct ab_package *p, const struct ab_txn *t)
{
    const char *mode;
    if (pending(l) && ab_retrial(l,p,t)!=1) {
        mode=ab_seed_mode(t,&p->r,'a'+l->active,l->id,l->control,l->rollback);
        if (!mode)
            return -1;
        printf("%s %s %s\n",mode,t->batch,t->config_sha256);
    } else {
        char batch[33],digest[65];
        if (l->rollback || (!pending(l) && strcmp(l->state,"confirmed") && strcmp(l->state,"recovery")) ||
            ab_applied(batch,digest) || strcmp(batch,p->r.batch))
            return -1;
        printf("installed %s %s\n",batch,digest);
    }
    return 0;
}

/* Persist the one allowed download before handing the request to PID 1.
 * A reboot alone cannot authorize a mirror. The host verifies the DA logs
 * and calls finish-bootstrap with the independently observed return ID. */
static int download_session(const struct ab_live *l, int start)
{
    struct stat s;
    char raw[80];
    int dir=open(AB_STATE,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (dir<0)
        return -1;
    int mode=start?O_WRONLY|O_CREAT|O_EXCL:O_RDONLY;
    int fd=openat(dir,"download-started",mode|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK,0600);
    int ok=0;
    if (fd>=0) {
        if (start) {
            int n=snprintf(raw,sizeof(raw),"%s %s\n",l->id,l->batch);
            ok=n==70 && write(fd,raw,n)==n && !fsync(fd) && !fsync(dir);
        } else {
            ok=!fstat(fd,&s) && s.st_mode==(S_IFREG|0600) && !s.st_uid && s.st_nlink==1 &&
                read(fd,raw,sizeof(raw))==70 && raw[36]==' ' && raw[69]=='\n' &&
                !memcmp(raw+37,l->batch,32);
            raw[36]=0;
            ok=ok && ab_uuid(raw) && strcmp(raw,l->id);
        }
        if (close(fd))
            ok=0;
    }
    return !close(dir) && ok?0:-1;
}

static int first_a(const struct ab_live *l, const struct ab_txn *t)
{
    return !l->active && l->serial==8 && !strcmp(t->purpose,"bootstrap") &&
           !strcmp(t->phase,"await-return") && !strcmp(l->state,"confirmed") &&
           !count(l,1) && l->control[13]=='1';
}

int ab_download(const struct ab_live *l,const struct ab_package *p,int reserve)
{
    struct ab_txn t;
    if (l->rollback || strcmp(l->state,"confirmed") || l->uptime<=300 ||
        count(l,l->active)>4 || count(l,1-l->active)>3 || ab_txn_read(AB_STATE,&t) ||
        !ab_txn_matches(&t,&p->r) || !idle() || ab_download_ready(l) || ab_services(l))
        return -1;
    int first=first_a(l,&t);
    if (first ? ab_check_old_b(l) :
        (strcmp(t.phase,"complete") || ab_check_peer(l,&p->r)))
        return -1;
    if (!reserve)
        return 0;
    if (first && (count(l,0)!=1 || download_session(l,1)))
        return -1;
    int fd=open(DOWNLOAD,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
    return fd>=0 && !close(fd)?0:-1;
}

int ab_status(const struct ab_live *l,const struct ab_package *p)
{
    struct ab_txn t;
    if (ab_txn_read(AB_STATE,&t))
        return -1;
    unsigned matched=0,diff;
    int complete=!strcmp(t.phase,"complete");
    if (!l->rollback && !pending(l) && !ab_prepare_io(l,&p->r,&diff)) {
        matched=16-__builtin_popcount(diff & 0x7000U);
        if (matched==16 && (!complete || !ab_txn_matches(&t,&p->r) ||
            strcmp(l->state,"confirmed") || l->control[5]!='1' || l->control[13]!='1' ||
            ab_peer_receipt(l,&p->r,t.config_sha256)))
            matched=15;
    }
    printf("{\"result\":\"ok\",\"model\":8,\"active\":\"%c\",\"state\":\"%s\","
           "\"control\":\"%s\",\"serial\":%u,\"batch\":\"%s\",\"phase\":\"%s\","
           "\"matched_pairs\":%u,\"online_upgrade\":false,\"pair\":null,"
           "\"trust\":\"verified\",\"reason\":\"%s\"}\n",
           'a'+l->active,l->state,l->control,l->serial,l->batch,t.phase,matched,
           !strcmp(t.phase,"failed")?"failed":complete && matched!=16?"incomplete":"");
    return 0;
}

static int reconcile(const struct ab_live *l,const struct ab_package *p,const struct ab_txn *t)
{
    if (l->rollback)
        return -1;
    if (pending(l))
        return l->uptime<240 && clear_path(EXPIRED) ? ab_complete(l,p) : -1;
    if (!strcmp(t->phase,"failed") || !strcmp(t->phase,"writing") ||
        !strcmp(t->phase,"prepared"))
        return -1;
    if (!strcmp(l->state,"recovery") ||
        (t->source=='a'+l->active && strcmp(t->phase,"complete")) ||
        !strcmp(t->phase,"syncing"))
        return ab_fault(l,p);
    if (!strcmp(t->phase,"confirmed") || !strcmp(t->phase,"pending"))
        return ab_complete(l,p);
    if (strcmp(l->state,"confirmed") || !ab_txn_matches(t,&p->r))
        return -1;
    if (first_a(l,t))
        return 0;
    if (strcmp(t->phase,"complete"))
        return -1;
    if (count(l,1-l->active)>3)
        return ab_fault(l,p);
    if (count(l,l->active)<3)
        return 0;
    if (l->uptime<310 || ab_services(l) || ab_check_peer(l,&p->r))
        return -1;
    char next[17];
    memcpy(next,l->control,sizeof(next));
    next[8*l->active+3]='0';
    return ab_control(l,next);
}

static int dispatch(int argc,char **argv,const struct ab_live *l,const struct ab_package *p)
{
    const char *op=argv[1];
    struct ab_txn t;
    if (ab_txn_read(AB_STATE,&t))
        return -1;
    if (argc==2 && !strcmp(op,"check-seed"))
        return seed(l,p,&t);
    if (l->rollback || !idle())
        return -1;
    if (argc==2) {
        if (!strcmp(op,"status"))
            return ab_status(l,p);
        if (!strcmp(op,"reconcile"))
            return reconcile(l,p,&t);
        if (!strcmp(op,"check-download") || !strcmp(op,"reserve-download"))
            return ab_download(l,p,!strcmp(op,"reserve-download"));
    }
    if (argc==4 && !strcmp(op,"finish-bootstrap") && !strcmp(argv[2],l->batch) &&
        !strcmp(argv[3],l->id) && first_a(l,&t) && !strcmp(l->control,"0f0201000e000100") &&
        !ab_download(l,p,0) && !download_session(l,0))
        return ab_plan(l,p,p,"mirror",1);
    if (argc==3 && !strcmp(op,"resume"))
        return ab_resume(l,p,argv[2]);
    if (argc!=3 || (strcmp(op,"apply") && strcmp(op,"check")) || strcmp(argv[2],AB_DROP) ||
        strcmp(t.phase,"complete") || !ab_txn_matches(&t,&p->r))
        return -1;
    struct ab_package desired;
    if (ab_load(AB_DROP,&desired))
        return -1;
    int result=ab_plan(l,p,&desired,"upgrade",!strcmp(op,"apply"));
    ab_close_payloads(&desired.f);
    return result;
}

static int locked(int argc,char **argv)
{
    struct ab_live l;
    if (ab_live_read(&l) || l.active>1 || !ab_uuid(l.id))
        return -1;
    if (argc==4 && !strcmp(argv[1],"timeout"))
        return expired(&l,argv[2],argv[3]);
    struct ab_package p;
    if (ab_load(AB_CURRENT,&p))
        return -1;
    int rc=-1;
    if (l.serial==p.r.serial && !strcmp(l.batch,p.r.batch)) {
        int import=argc==2 && !strcmp(argv[1],"check-seed");
        /* Pending ab_complete checks ACTIVE in healthy or ab_retrial. */
        int defer=argc==2 && !strcmp(argv[1],"reconcile") && pending(&l);
        if (l.rollback ? import && pending(&l) :
            import ? !ab_check_seed(&l,&p.r) : defer || !ab_check_active(&l,&p.r))
            rc=dispatch(argc,argv,&l,&p);
    }
    ab_close_payloads(&p.f);
    return rc;
}

/* The boot marker only sets the wait budget. locked() reads the live
 * board again before dispatching any operation. */
static int boot_lock(int fd,const char *marker)
{
    char state[16];
    int in=open(marker,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if (in<0)
        return -1;
    ssize_t n=read(in,state,sizeof(state));
    struct timespec now;
    if (close(in) || clock_gettime(CLOCK_BOOTTIME,&now))
        return -1;
    time_t end;
    if (n==8 && !memcmp(state,"pending\n",8))
        end=240;
    else if ((n==10 && !memcmp(state,"confirmed\n",10)) ||
             (n==9 && !memcmp(state,"recovery\n",9)))
        end=now.tv_sec+30;
    else
        return -1;
    while (now.tv_sec<end) {
        if (!flock(fd,LOCK_EX|LOCK_NB))
            return clock_gettime(CLOCK_BOOTTIME,&now) || now.tv_sec>=end ? -1 : 0;
        if (errno!=EWOULDBLOCK)
            return -1;
        now.tv_nsec+=50000000;
        if (now.tv_nsec>=1000000000) {
            now.tv_nsec-=1000000000;
            now.tv_sec++;
        }
        if (now.tv_sec>=end)
            now.tv_nsec=0;
        if (clock_nanosleep(CLOCK_BOOTTIME,TIMER_ABSTIME,&now,NULL) ||
            clock_gettime(CLOCK_BOOTTIME,&now))
            return -1;
    }
    return -1;
}

/* Linux record locks are independent of flock. Announce a waiting writer
 * before draining readers so a stream of status requests cannot starve it. */
static int maintenance_lock(int fd,int observer,int timer,int boot,const char *marker)
{
    struct flock gate={.l_type=F_WRLCK,.l_whence=SEEK_SET};
    if (observer) {
        if (flock(fd,LOCK_SH|LOCK_NB) || fcntl(fd,F_GETLK,&gate))
            return -1;
        return gate.l_type==F_UNLCK ? 0 : -1;
    }
    if (fcntl(fd,timer?F_SETLKW:F_SETLK,&gate))
        return -1;
    if (boot)
        return boot_lock(fd,marker);
    return flock(fd,LOCK_EX|(timer?0:LOCK_NB));
}

int main(int argc,char **argv)
{
    if (argc<2 || argc>4 || geteuid() || getpid()==1)
        return 1;
    umask(077);
    int observer=!strcmp(argv[1],"status") || !strcmp(argv[1],"check") ||
                 !strcmp(argv[1],"check-download") || !strcmp(argv[1],"check-seed");
    int timer=argc==4 && !strcmp(argv[1],"timeout");
    int boot=argc==2 && !strcmp(argv[1],"reconcile");
    int lock=open(AB_LOCK,(observer?O_RDONLY:O_RDWR)|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    struct stat s;
    if (lock<0 || fstat(lock,&s) || s.st_mode!=(S_IFREG|0600) || s.st_uid || s.st_nlink!=1 ||
        maintenance_lock(lock,observer,timer,boot,"/tmp/rg500l-resident-state"))
        return 1;
    if (!observer && (signal(SIGHUP,SIG_IGN)==SIG_ERR || signal(SIGINT,SIG_IGN)==SIG_ERR ||
                      signal(SIGTERM,SIG_IGN)==SIG_ERR))
        return 1;
    int rc=locked(argc,argv);
    if (close(lock) || rc) {
        fprintf(stderr,"RG-AB refused or incomplete\n");
        return 1;
    }
    return 0;
}
