// SPDX-License-Identifier: GPL-2.0-only
/* All decisions use a live snapshot under the shared maintenance lock. */
#define _GNU_SOURCE
#include "abruntime.h"
#include <errno.h>
#include <fcntl.h>
#include <linux/magic.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/vfs.h>
#include <time.h>
#include <unistd.h>

#define DOWNLOAD "/tmp/rg500l-download-started"
#define CHECKED "/tmp/rg-ab-checked"
static int standard_upgrade, stage2_upgrade;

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
    for (size_t i=0;i<sizeof(paths)/sizeof(*paths);i++) {
        if (standard_upgrade && (!strcmp(paths[i],"/tmp/sysupgrade.tgz") ||
                                 !strcmp(paths[i],"/tmp/sysupgrade"))) continue;
        if (!clear_path(paths[i]))
            return 0;
    }
    return 1;
}

static unsigned count(const struct ab_live *l,unsigned slot)
{
    return l->control[8*slot+3]-'0';
}

static int seed(const struct ab_live *l, const struct ab_package *p, const struct ab_txn *t)
{
    if (!ab_factory_slots(l->control,'a'+l->active)) return -1;
    const char *mode=ab_seed_mode(t,&p->r,'a'+l->active,l->id,l->control);
    if (mode) {
        printf("%s %s %s\n",mode,t->batch,t->config_sha256);
        return 0;
    }
    char batch[33],digest[65];
    if (ab_applied(batch,digest) || strcmp(batch,p->r.batch)) return -1;
    printf("installed %s %s\n",batch,digest);
    return 0;
}

int ab_download(const struct ab_live *l,const struct ab_package *p,int reserve)
{
    struct ab_txn t;
    if (p->r.version!=2 || strcmp(l->state,"confirmed") || l->uptime<=300 ||
        count(l,l->active)>4 || count(l,1-l->active)>3 || ab_txn_read(AB_STATE,&t) ||
        !ab_txn_matches(&t,&p->r) || !idle() || ab_download_ready(l) || ab_services(l) ||
        strcmp(t.phase,"complete") || ab_peer_receipt(l,&p->r,t.config_sha256))
        return -1;
    if (!reserve) return 0;
    int fd=open(DOWNLOAD,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
    return fd>=0 && !close(fd)?0:-1;
}

int ab_status(const struct ab_live *l,const struct ab_package *p)
{
    if (p->r.version!=2) return -1;
    struct ab_txn t;
    int recorded=!ab_txn_read(AB_STATE,&t) && ab_txn_matches(&t,&p->r);
    const char *phase=recorded?t.phase:"unknown";
    const char *evidence=!recorded?"none":ab_factory_seed(&t)?"seed":"receipt";
    int incomplete=!strcmp(phase,"complete") && ab_peer_receipt(l,&p->r,t.config_sha256);
    printf("{\"result\":\"ok\",\"model\":8,\"active\":\"%c\",\"state\":\"%s\","
           "\"control\":\"%s\",\"serial\":%u,\"batch\":\"%s\",\"phase\":\"%s\","
           "\"matched_pairs\":null,\"evidence\":\"%s\",\"online_upgrade\":false,\"pair\":null,"
           "\"trust\":\"verified\",\"reason\":\"%s\"}\n",
           'a'+l->active,l->state,l->control,l->serial,l->batch,phase,evidence,
           incomplete?"incomplete":"");
    return 0;
}

static int reconcile(const struct ab_live *l,const struct ab_package *p,const struct ab_txn *t)
{
    char active='a'+l->active;
    if (p->r.version!=2 || !ab_factory_slots(l->control,active))
        return -1;
    if (l->control[8*l->active+5]=='0') {
        /* A synced mirror can have recorded completion before the final
         * misc commit failed. Retry the entire copy on that pending boot. */
        int copied=ab_txn_matches(t,&p->r) && t->source==active &&
            !strcmp(t->phase,"complete") && !strcmp(t->purpose,"mirror") &&
            !strcmp(t->control,l->active?"0e0001000f000100":"0f0001000e000100");
        if (!copied && !ab_seed_mode(t,&p->r,active,l->id,l->control))
            return -1;
        return ab_plan(l,p,p,"mirror",1);
    }
    if (strcmp(l->state,"confirmed") && strcmp(l->state,"recovery")) return -1;
    if (count(l,1-l->active)>3)
        return ab_plan(l,p,p,"repair",1);
    if (!count(l,l->active)) return 0;
    char next[17];
    strcpy(next,l->control);
    next[8*l->active+3]='0';
    return ab_factory_control(l,next);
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

/* stage2 has stopped the modem services. Remember only their live ENDC check;
 * the signed archive and all write prerequisites are verified again at use. */
static int checked_modem(const struct ab_live *l,const struct ab_release *r,int remember)
{
    char expected[128], observed[128];
    int len=snprintf(expected,sizeof(expected),"%s %s %s\n",r->manifest_sha256,l->id,l->control);
    if (len<=0 || len>=(int)sizeof(expected)) return -1;
    if (remember) {
        char tmp[]="/tmp/rg-ab-check.XXXXXX";
        int fd=mkstemp(tmp);
        if (fd<0) return -1;
        int error=write(fd,expected,len)!=len || fsync(fd);
        if (close(fd)) error=1;
        if (!error && rename(tmp,CHECKED)) error=1;
        if (error) unlink(tmp);
        return error ? -1 : 0;
    }
    int fd=open(CHECKED,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if (fd<0) return -1;
    struct stat st;
    int error=fstat(fd,&st) || st.st_uid || st.st_mode!=(S_IFREG|0600) ||
              st.st_nlink!=1 || st.st_size!=len ||
              read(fd,observed,sizeof(observed))!=len || memcmp(observed,expected,len);
    return close(fd) || error ? -1 : 0;
}

static int upgrade_request(const char *op,const struct ab_live *l,const struct ab_package *p,
                           const struct ab_package *desired)
{
    if (desired->r.version!=2 || l->serial<10 ||
        (stage2_upgrade ? checked_modem(l,&desired->r,0) : ab_check_endc(desired->r.endc))) {
        fprintf(stderr,"RG-AB modem ENDC unavailable or different from signed vendor_info\n");
        return -1;
    }
    if (!strcmp(op,"check-archive")) return checked_modem(l,&desired->r,1);
    if (l->control[8*l->active+5]!='1' ||
        (strcmp(l->state,"confirmed") && strcmp(l->state,"recovery")) || protect_writer())
        return -1;
    return ab_plan(l,p,desired,"upgrade",1);
}

/* Both ends of a completed mirror may be selected. Only its source has
 * a complete copy receipt. A booted standby must retain the original
 * matching seed and applied archive; do not turn that into a copy receipt. */
static int visit_receipt(const struct ab_live *l,const struct ab_release *r,
                         const struct ab_txn *t)
{
    const char *settled=l->active?"0e0001000f000100":"0f0001000e000100";
    if (strcmp(l->state,"confirmed") || strcmp(l->control,settled) ||
        !ab_txn_matches(t,r) || (strcmp(t->purpose,"mirror") && strcmp(t->purpose,"repair")))
        return -1;
    if (!strcmp(t->phase,"complete"))
        return ab_peer_receipt(l,r,t->config_sha256);
    if (strcmp(t->phase,"standby") ||
        !ab_seed_mode(t,r,'a'+l->active,l->id,l->control) ||
        strcmp(t->control,l->active?"0f0001000e000100":"0e0001000f000100"))
        return -1;
    char batch[33],hash[65];
    return ab_applied(batch,hash) || strcmp(batch,r->batch) || strcmp(hash,t->config_sha256) ? -1 : 0;
}

static int visit(int argc,char **argv,const struct ab_live *l,const struct ab_release *r)
{
    struct ab_txn t;
    if (argc!=6 || strlen(argv[2])!=1 || argv[2][0]!='b'-l->active ||
        strcmp(argv[3],l->id) || strcmp(argv[4],r->manifest_sha256) ||
        ab_txn_read(AB_STATE,&t) || visit_receipt(l,r,&t) ||
        ab_visit_backup(argv[5]) ||
        ab_check_endc(r->endc) || ab_services(l)) return -1;
    struct ab_package pkg;
    if (ab_load(AB_CURRENT,&pkg)) return -1;
    int error=!ab_txn_matches(&t,&pkg.r);
    ab_close_payloads(&pkg.f);
    if (error) return -1;
    return ab_visit_media(l,r,!strcmp(argv[1],"boot-slot")?argv[5]:NULL);
}

static int locked(int argc,char **argv,const struct ab_package *staged)
{
    struct ab_live l;
    struct ab_package p;
    if (ab_live_read(&l) || l.active>1 || l.serial<10 || !ab_uuid(l.id) ||
        ab_verify_cached_manifest(AB_CURRENT,AB_KEY,&p.r) || p.r.version!=2 ||
        l.serial!=p.r.serial || strcmp(l.batch,p.r.batch) || ab_check_seed(&l,&p.r))
        return -1;
    const char *op=argv[1];
    if (argc==2 && (!strcmp(op,"check-seed") || !strcmp(op,"reconcile"))) {
        struct ab_txn t={0};
        ab_txn_read(AB_STATE,&t);
        if (!strcmp(op,"check-seed")) return seed(&l,&p,&t);
        return idle() ? reconcile(&l,&p,&t) : -1;
    }
    if (!idle()) return -1;
    if (staged) return upgrade_request(op,&l,&p,staged);
    if (!strcmp(op,"check-slot") || !strcmp(op,"boot-slot")) return visit(argc,argv,&l,&p.r);
    if (argc!=2) return -1;
    if (!strcmp(op,"status")) return ab_status(&l,&p);
    if (!strcmp(op,"check-download") || !strcmp(op,"reserve-download"))
        return ab_download(&l,&p,!strcmp(op,"reserve-download"));
    return -1;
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
    if ((n==8 && !memcmp(state,"pending\n",8)) ||
        (n==10 && !memcmp(state,"confirmed\n",10)) ||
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
static int maintenance_lock(int fd,enum lock_use use,int boot,const char *marker)
{
    struct flock gate={.l_type=F_WRLCK,.l_whence=SEEK_SET};
    if (use==READER) {
        if (flock(fd,LOCK_SH|LOCK_NB) || fcntl(fd,F_GETLK,&gate))
            return -1;
        return gate.l_type==F_UNLCK ? 0 : -1;
    }
    if (fcntl(fd,F_SETLK,&gate))
        return -1;
    if (boot)
        return boot_lock(fd,marker);
    return flock(fd,LOCK_EX|LOCK_NB);
}

static int slot_lock(enum lock_use use,int boot)
{
    int fd=open(AB_LOCK,(use==WRITER?O_RDWR:O_RDONLY)|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (fd<0) return -1;
    struct stat s;
    if (fstat(fd,&s) || s.st_mode!=(S_IFREG|0600) || s.st_uid || s.st_nlink!=1 ||
        maintenance_lock(fd,use,boot,"/tmp/rg500l-resident-state")) {
        close(fd);
        return -1;
    }
    return fd;
}

static int run_locked(int argc,char **argv,const struct ab_package *staged)
{
    const char *op=argv[1];
    int reader=!strcmp(op,"status") || !strcmp(op,"check-archive") ||
               !strcmp(op,"check-download") || !strcmp(op,"check-seed");
    int lock=slot_lock(reader?READER:WRITER,argc==2 && !strcmp(op,"reconcile"));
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
    int lock=slot_lock(READER,0);
    if (lock<0) return -1;
    struct ab_live l;
    struct ab_release current;
    int rc=ab_live_read(&l) || l.active>1 || !ab_uuid(l.id) || l.serial<10 ||
           !idle() || ab_verify_cached_manifest(AB_CURRENT,AB_KEY,&current) ||
           ab_check_seed(&l,&current);
    return close(lock) || rc ? -1 : 0;
}

static int archive_command(int argc,char **argv)
{
    int check=!strcmp(argv[1],"check-archive");
    if (argc!=(check?3:4)) return -1;
    standard_upgrade=1;
    stage2_upgrade=!check;
    if (check && unlink(CHECKED) && errno!=ENOENT) return -1;
    if (!check && ab_config_source(argv[3])) return -1;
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
    if (argc<2 || argc>6 || geteuid() || getpid()==1) return 1;
    /* All helpers are direct children. Retain their status until waitpid,
     * even when a service launched the CLI with SIGCHLD ignored. */
    if (signal(SIGCHLD,SIG_DFL)==SIG_ERR) return 1;
    umask(077);
    int rc=archive_op(argv[1]) ? archive_command(argc,argv) : run_locked(argc,argv,NULL);
    ab_config_end();
    if (rc) fprintf(stderr,"RG-AB refused or incomplete\n");
    return !!rc;
}
