// SPDX-License-Identifier: GPL-2.0-only
/* All decisions use a live snapshot under the shared maintenance lock.
 * The preinit timer must survive damage to rootfs_data and to the cache. */
#define _GNU_SOURCE
#include "abruntime.h"
#include <errno.h>
#include <fcntl.h>
#include <linux/magic.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/vfs.h>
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
    if (l->serial>=10) {
        /* No overlay or marker is needed to return an unconfirmed field A.
         * The reverse transition never programs either slot's firmware. */
        if (l->serial<AB_RESIDENT_MIN || l->active || l->rollback ||
            ab_control(l,"0e0600000f000100"))
            return -1;
        return ab_restart();
    }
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
    if (p->r.version==2) {
        if (l->rollback || !ab_factory_slots(l->control,'a'+l->active)) return -1;
        mode=ab_seed_mode(t,&p->r,'a'+l->active,l->id,l->control,0);
        if (mode) {
            printf("%s %s %s\n",mode,t->batch,t->config_sha256);
            return 0;
        }
        /* A provisioned target needs its bound seed for the first import.
         * An installed root uses its own applied marker across later boots. */
    } else if (pending(l)) {
        mode=ab_seed_mode(t,&p->r,'a'+l->active,l->id,l->control,l->rollback);
        if (!mode)
            return -1;
        printf("%s %s %s\n",mode,t->batch,t->config_sha256);
        return 0;
    }
    char batch[33],digest[65];
    if (l->rollback || (p->r.version!=2 && strcmp(l->state,"confirmed") && strcmp(l->state,"recovery")) ||
        ab_applied(batch,digest) || strcmp(batch,p->r.batch))
        return -1;
    printf("installed %s %s\n",batch,digest);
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
    if (!first && (strcmp(t.phase,"complete") || ab_peer_receipt(l,&p->r,t.config_sha256)))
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
    struct ab_txn t={0};
    int recorded=!ab_txn_read(AB_STATE,&t);
    if (!recorded && p->r.version!=2) return -1;
    if (p->r.version==2 && !ab_txn_matches(&t,&p->r)) recorded=0;
    const char *phase=recorded?t.phase:"unknown";
    const char *evidence=recorded?"receipt":"none";
    if (recorded && p->r.version==2 && !strcmp(t.purpose,AB_RESIDENT_PURPOSE)) {
        evidence="seed";
        if (!l->active && !strcmp(l->state,"confirmed") && l->control[5]=='1')
            phase="confirmed";
    } else if (recorded && p->r.version==2 && ab_factory_seed(&t)) evidence="seed";
    int incomplete=!strcmp(phase,"complete") &&
        (!ab_txn_matches(&t,&p->r) ||
         (p->r.version!=2 && (strcmp(l->state,"confirmed") || l->control[5]!='1' || l->control[13]!='1')) ||
         ab_peer_receipt(l,&p->r,t.config_sha256));
    printf("{\"result\":\"ok\",\"model\":8,\"active\":\"%c\",\"state\":\"%s\","
           "\"control\":\"%s\",\"serial\":%u,\"batch\":\"%s\",\"phase\":\"%s\","
           "\"matched_pairs\":null,\"evidence\":\"%s\",\"online_upgrade\":false,\"pair\":null,"
           "\"trust\":\"verified\",\"reason\":\"%s\"}\n",
           'a'+l->active,l->state,l->control,l->serial,l->batch,phase,evidence,
           !strcmp(phase,"failed")?"failed":incomplete?"incomplete":"");
    return 0;
}

static int reconcile(const struct ab_live *l,const struct ab_package *p,const struct ab_txn *t)
{
    if (l->rollback)
        return -1;
    if (p->r.version==2) {
        if (!ab_factory_slots(l->control,'a'+l->active))
            return -1;
        if (!l->active && l->serial>=AB_RESIDENT_MIN) {
            /* A missing or damaged seed must never fall through to S99's
             * automatic mirror/repair of an independently confirmed old B. */
            if (!ab_txn_matches(t,&p->r)) return -1;
            if (!strcmp(t->purpose,AB_RESIDENT_PURPOSE)) {
                if (strcmp(l->control+8,"0e000100")) return -1;
                if (pending(l)) return 0;
                if (strcmp(l->state,"confirmed") || memcmp(l->control+4,"0100",4)) return -1;
                return !count(l,0) ? 0 : ab_factory_control(l,AB_RESIDENT_GOOD);
            }
            /* The last-attempt selector with a pristine successful B is
             * reserved for host confirmation, even if a foreign OTA seed
             * was copied into this overlay. */
            if (pending(l) || (l->control[5]=='0' && !ab_seed_mode(t,&p->r,'a',l->id,l->control,0)))
                return -1;
        }
        if (l->control[8*l->active+5]=='0')
            return ab_complete(l,p);
        if (strcmp(l->state,"confirmed") && strcmp(l->state,"recovery")) return -1;
        if (count(l,1-l->active)>3)
            return ab_fault(l,p);
        if (!count(l,l->active)) return 0;
        char next[17];
        strcpy(next,l->control);
        next[8*l->active+3]='0';
        return ab_factory_control(l,next);
    }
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
    if (!count(l,l->active))
        return 0;
    if (ab_services(l))
        return -1;
    char next[17];
    memcpy(next,l->control,sizeof(next));
    next[8*l->active+3]='0';
    return ab_control(l,next);
}

static int archive_op(const char *op)
{
    return !strcmp(op,"apply-archive") || !strcmp(op,"check-archive");
}

/* Allow cancellation during archive intake. Once a writer enters the
 * transaction, losing the originating terminal must not interrupt a write. */
static int protect_writer(void)
{
    return signal(SIGHUP,SIG_IGN)==SIG_ERR || signal(SIGINT,SIG_IGN)==SIG_ERR ||
           signal(SIGTERM,SIG_IGN)==SIG_ERR;
}

static int upgrade_request(const char *op,const struct ab_live *l,const struct ab_package *p,
                           const struct ab_txn *t,const struct ab_package *desired)
{
    if (desired->r.version==2 && (l->serial<10 || ab_check_endc(desired->r.endc))) {
        fprintf(stderr,"RG-AB modem ENDC unavailable or different from signed vendor_info\n");
        return -1;
    }
    /* The factory image test returns before checking slot success or
     * preparing configuration. Every actual submission checks them anew. */
    if (!strcmp(op,"check-archive")) return 0;
    if (l->control[8*l->active+5]!='1' ||
        (strcmp(l->state,"confirmed") && (p->r.version!=2 || strcmp(l->state,"recovery"))) ||
        (p->r.version!=2 && (strcmp(t->phase,"complete") || !ab_txn_matches(t,&p->r))))
        return -1;
    if (!strcmp(op,"apply-archive") && protect_writer()) return -1;
    return ab_plan(l,p,desired,"upgrade",strcmp(op,"check")!=0);
}

static int dispatch(int argc,char **argv,const struct ab_live *l,const struct ab_package *p,
                    const struct ab_txn *t,const struct ab_package *staged)
{
    const char *op=argv[1];
    if (argc==2 && !strcmp(op,"check-seed"))
        return seed(l,p,t);
    if (l->rollback || !idle())
        return -1;
    if (argc==2) {
        if (!strcmp(op,"status"))
            return ab_status(l,p);
        if (!strcmp(op,"reconcile"))
            return reconcile(l,p,t);
        if (!strcmp(op,"check-download") || !strcmp(op,"reserve-download"))
            return ab_download(l,p,!strcmp(op,"reserve-download"));
    }
    if (argc==4 && !strcmp(op,"confirm-resident") && !strcmp(argv[2],p->r.manifest_sha256) &&
        !strcmp(argv[3],l->id))
        return ab_confirm_resident(l,&p->r,t);
    if (argc==4 && !strcmp(op,"finish-bootstrap") && !strcmp(argv[2],l->batch) &&
        !strcmp(argv[3],l->id) && first_a(l,t) && !strcmp(l->control,"0f0201000e000100") &&
        !ab_download(l,p,0) && !download_session(l,0))
        return ab_plan(l,p,p,"mirror",1);
    if (argc==3 && !strcmp(op,"resume"))
        return p->r.version==2 ? -1 : ab_resume(l,p,argv[2]);
    if (staged) return l->serial>=10 ? upgrade_request(op,l,p,t,staged) : -1;
    if (argc!=3 || (strcmp(op,"apply") && strcmp(op,"check")) || strcmp(argv[2],AB_DROP))
        return -1;
    struct ab_package desired;
    if (ab_load(AB_DROP,&desired)) return -1;
    int rc=upgrade_request(op,l,p,t,&desired);
    ab_close_payloads(&desired.f);
    return rc;
}

static int locked(int argc,char **argv,const struct ab_package *staged)
{
    struct ab_live l;
    if (ab_live_read(&l) || l.active>1 || !ab_uuid(l.id))
        return -1;
    if (argc==4 && !strcmp(argv[1],"timeout"))
        return expired(&l,argv[2],argv[3]);
    struct ab_txn t={0};
    if (ab_txn_read(AB_STATE,&t) && l.serial<10)
        return -1;
    int import=argc==2 && !strcmp(argv[1],"check-seed");
    if (l.rollback && !(import && pending(&l)))
        return -1;
    /* Only a writer consumes cached images. ab_plan opens its own signed
     * payloads after the transaction and slot checks have passed. */
    int resume=argc==3 && !strcmp(argv[1],"resume");
    if (resume && l.serial>=10) return -1;
    struct ab_package p;
    if (resume ? ab_load(AB_CURRENT,&p) : ab_verify_cached_manifest(AB_CURRENT,AB_KEY,&p.r))
        return -1;
    int rc=-1;
    int confirming=p.r.version!=2 && argc==2 && !strcmp(argv[1],"reconcile") && pending(&l);
    if (l.serial==p.r.serial && !strcmp(l.batch,p.r.batch) &&
        (l.rollback || confirming || !ab_check_seed(&l,&p.r)))
        rc=dispatch(argc,argv,&l,&p,&t,staged);
    if (resume)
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
    if (n==8 && !memcmp(state,"pending\n",8)) {
        struct ab_live live;
        if (ab_live_read(&live)) return -1;
        end=live.serial>=10 ? now.tv_sec+30 : 240;
    } else if ((n==10 && !memcmp(state,"confirmed\n",10)) ||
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

enum lock_use { WRITER, READER };

static int readonly_preflight(void)
{
    /* Read-only opens alone can dirty access times on persistent files.
     * fstools mounts both the writable overlay and its upper with noatime. */
    struct statvfs root,upper;
    struct statfs tmp;
    return !statvfs("/",&root) && (root.f_flag&(ST_RDONLY|ST_NOATIME)) &&
           !statvfs("/overlay",&upper) && (upper.f_flag&(ST_RDONLY|ST_NOATIME)) &&
           !statfs("/tmp",&tmp) && tmp.f_type==TMPFS_MAGIC;
}

/* Linux record locks are independent of flock. Announce a waiting writer
 * before draining readers so a stream of status requests cannot starve it. */
static int maintenance_lock(int fd,enum lock_use use,int timer,int boot,const char *marker)
{
    struct flock gate={.l_type=F_WRLCK,.l_whence=SEEK_SET};
    if (use==READER) {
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

static int slot_lock(enum lock_use use,int timer,int boot)
{
    int fd=open(AB_LOCK,(use==WRITER?O_RDWR:O_RDONLY)|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (fd<0) return -1;
    struct stat s;
    if (fstat(fd,&s) || s.st_mode!=(S_IFREG|0600) || s.st_uid || s.st_nlink!=1 ||
        maintenance_lock(fd,use,timer,boot,"/tmp/rg500l-resident-state")) {
        close(fd);
        return -1;
    }
    return fd;
}

static int run_locked(int argc,char **argv,const struct ab_package *staged)
{
    const char *op=argv[1];
    int reader=!strcmp(op,"status") || !strcmp(op,"check") || !strcmp(op,"check-archive") ||
               !strcmp(op,"check-download") || !strcmp(op,"check-seed");
    int lock=slot_lock(reader?READER:WRITER,argc==4 && !strcmp(op,"timeout"),
                       argc==2 && !strcmp(op,"reconcile"));
    if (lock<0) return -1;
    int rc=(reader || staged || !protect_writer()) ? locked(argc,argv,staged) : -1;
    return close(lock) || rc ? -1 : 0;
}

/* Immutable, common inode for the staging memory budget. Network reception
 * must not hold the slot lock needed by boot confirmation or recovery. */
static int intake_lock(void)
{
    int fd=open("/rom/usr/sbin/rg-ab",O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    struct stat st;
    if (fd>=0 && (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_uid || (st.st_mode&0077) ||
                  flock(fd,LOCK_EX|LOCK_NB))) {
        close(fd);
        return -1;
    }
    return fd;
}

static int receiver_ready(void)
{
    int lock=slot_lock(READER,0,0);
    if (lock<0) return -1;
    struct ab_live l;
    struct ab_release current;
    int rc=ab_live_read(&l) || l.active>1 || !ab_uuid(l.id) || l.serial<10 || l.rollback ||
           !idle() || ab_verify_cached_manifest(AB_CURRENT,AB_KEY,&current) ||
           ab_check_seed(&l,&current);
    return close(lock) || rc ? -1 : 0;
}

static int archive_command(int argc,char **argv)
{
    if (argc!=3) return -1;
    if (!strcmp(argv[1],"check-archive") && !readonly_preflight()) {
        fprintf(stderr,"RG-AB preflight needs tmpfs /tmp and read-only or noatime state mounts\n");
        return -1;
    }
    int guard=intake_lock();
    if (guard<0) {
        fprintf(stderr,"RG-AB archive receiver busy or unavailable\n");
        return -1;
    }
    int rc=-1;
    if (!receiver_ready()) {
        struct ab_package desired;
        char dir[AB_STAGE_PATH];
        int root=ab_load_archive(argv[2],dir,&desired);
        if (root>=0) {
            rc=run_locked(argc,argv,&desired);
            ab_close_payloads(&desired.f);
            if (close(root)) rc=-1;
        } else {
            fprintf(stderr,"RG-AB could not receive and verify the signed archive\n");
        }
    }
    return close(guard) || rc ? -1 : 0;
}

int main(int argc,char **argv)
{
    if (argc<2 || argc>4 || geteuid() || getpid()==1) return 1;
    /* All helpers are direct children. Retain their status until waitpid,
     * even when a service launched the CLI with SIGCHLD ignored. */
    if (signal(SIGCHLD,SIG_DFL)==SIG_ERR) return 1;
    umask(077);
    int rc=archive_op(argv[1]) ? archive_command(argc,argv) : run_locked(argc,argv,NULL);
    if (rc) fprintf(stderr,"RG-AB refused or incomplete\n");
    return !!rc;
}
