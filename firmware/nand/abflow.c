// SPDX-License-Identifier: GPL-2.0-only
#include "abruntime.h"
#include <fcntl.h>
#include <errno.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

int ab_check_failed_peer(const struct ab_live *,const struct ab_package *);

static const char *const trial[]={"0f0500000e000100","0e0001000f050000"};
static const char *const good[]={"0f0001000e000100","0e0001000f000100"};
static const char *const isolated[]={"0f0001000e060000","0e0600000f000100"};

static int source(const struct ab_live *l,const struct ab_release *r)
{
    if (l->active>1 || l->rollback || !ab_uuid(l->id) || l->serial!=r->serial ||
        strcmp(l->batch,r->batch) ||
        (strcmp(l->state,"confirmed") && strcmp(l->state,"recovery")))
        return 0;
    const char *s=l->control+8*l->active;
    return !strncmp(s,"0f0",3) && s[3]>='0' && s[3]<='6' && !memcmp(s+4,"0100",4);
}

static int control_matches(const struct ab_live *l,const char *expected)
{
    char s[17];
    strcpy(s,l->control);
    s[8*l->active+3]='0';
    return !strcmp(s,expected);
}

static int healthy(const struct ab_live *l,const struct ab_release *r,char config[65])
{
    char batch[33],digest[65];
    return ab_check_active(l,r) || ab_services(l) || ab_applied(batch,digest) ||
        strcmp(batch,r->batch) || ab_capture(config) ? -1 : 0;
}

static int stable(const struct ab_live *l,const char *config)
{
    struct ab_live now;
    char hash[65];
    return ab_capture(hash) || strcmp(hash,config) || ab_live_read(&now) ||
        now.active!=l->active || now.rollback || now.serial!=l->serial ||
        strcmp(now.batch,l->batch) || strcmp(now.id,l->id) ||
        strcmp(now.control,l->control) ? -1 : 0;
}

static int save(struct ab_txn *t,const char *phase,const char *control)
{
    strcpy(t->phase,phase);
    strcpy(t->control,control);
    return ab_txn_write(AB_STATE,t);
}

static int failed(struct ab_txn *t,const char *step)
{
    fprintf(stderr,"rg-ab %s failed at %s\n",t->purpose,step);
    strcpy(t->phase,"failed");
    if (ab_txn_write(AB_STATE,t))
        fprintf(stderr,"rg-ab failure record unavailable\n");
    return -1;
}

static int newer(const struct ab_release *old,const struct ab_release *next)
{
    return next->serial>old->serial && strcmp(next->batch,old->batch);
}

static int frozen(const struct ab_txn *t,const struct ab_release *old,
                  struct ab_package *p)
{
    if (ab_load(AB_NEW,p))
        return -1;
    if (newer(old,&p->r) && ab_txn_matches(t,&p->r))
        return 0;
    ab_close_payloads(&p->f);
    return -1;
}

#define PRIOR AB_STATE "/preparation"
static int prepare(struct ab_txn *t,const struct ab_live *l)
{
    struct ab_txn prior;
    if (ab_txn_read(AB_STATE,&prior) || (mkdir(PRIOR,0700) && errno!=EEXIST) ||
        ab_txn_write(PRIOR,&prior))
        return -1;
    return save(t,"prepared",l->control);
}

/* Only a complete source with a verified peer can retire an unused cache.
 * Remove only the eight verified files, never walk an arbitrary tree. */
static int retire(const char *path)
{
    static const char *const files[]={"boot-verified.img","root_ro.sig","rootfs.ubi"};
    int flags=O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC|O_RDONLY;
    int dir=open(path,flags);
    if (dir<0) return -1;
    int error=0;
    for (char s='a';s<='b' && !error;s++) {
        char name[]={s,0};
        int slot=openat(dir,name,flags);
        if (slot<0) {
            error=1;
            break;
        }
        for (unsigned i=0;i<sizeof(files)/sizeof(*files) && !error;i++)
            error=unlinkat(slot,files[i],0);
        if (close(slot) || error || unlinkat(dir,name,AT_REMOVEDIR)) error=1;
    }
    if (!error)
        error=unlinkat(dir,"manifest.json",0) || unlinkat(dir,"manifest.sig",0);
    return close(dir) || error || rmdir(path) ? -1 : 0;
}

static int freeze_new(const struct ab_package *p)
{
    struct stat st;
    if (!lstat(AB_NEW,&st)) {
        struct ab_package old;
        char dir[]=AB_STATE "/.retired.XXXXXX",path[256];
        if (!S_ISDIR(st.st_mode) || ab_load(AB_NEW,&old))
            return -1;
        ab_close_payloads(&old.f);
        if (old.r.serial==p->r.serial && !strcmp(old.r.batch,p->r.batch) &&
            !strcmp(old.r.manifest_sha256,p->r.manifest_sha256))
            return 0;
        if (!mkdtemp(dir))
            return -1;
        snprintf(path,sizeof(path),"%s/incoming",dir);
        if (rename(AB_NEW,path)) {
            rmdir(dir);
            return -1;
        }
        if (retire(path) || rmdir(dir))
            return -1;
    } else if (errno!=ENOENT)
        return -1;
    return ab_incoming(p);
}

/* The source keeps the outgoing record. The target always receives pending,
 * even when resuming a partially programmed inactive slot. */
static int transfer(const struct ab_live *l,const struct ab_release *old,
                    const struct ab_package *p,struct ab_txn t,unsigned diff,int resume)
{
    unsigned a=l->active;
    struct ab_live io=*l;
    char path[256]={0},hash[65]={0};
    int written=!strcmp(t.phase,"syncing");
    if (diff & ~0x7000U || (written && diff))
        return -1;
    int root=0;
    if (resume) {
        root=ab_resume_root(l,p,&t);
        if ((root!=0 && root!=1) || (written && !root) || (root && (diff & (1U<<14))))
            return -1;
    }
    int stage=!written && !root;
    unsigned original=diff;
    if (stage) {
        struct ab_txn seed=t;
        strcpy(seed.phase,"pending");
        strcpy(seed.control,trial[1-a]);
        strcpy(seed.boot_id,l->id);
        if (strcmp(t.purpose,"upgrade") && ab_receipt(l,old,t.config_sha256))
            return -1;
        if (ab_stage(p,old,&seed,path,hash))
            return -1;
        /* Logical root equality alone cannot prove the new UBIFS seed. */
        diff|=1U<<14;
    }
    int rc=-1;
    unsigned check;
    if (ab_prepare_io(l,&p->r,&check) || (check & ~0x7000U) ||
        check!=original || stable(l,t.config_sha256))
        goto out;
    if (stage) {
        if (resume && ab_resume_root(l,p,&t)!=0)
            goto out;
        strcpy(t.boot_id,l->id);
    }
    if (!resume && prepare(&t,l))
        goto out;
    if (!written) {
        if (stage && save(&t,"writing",isolated[a]))
            goto out;
        if (strcmp(l->control,isolated[a]) && ab_control(l,isolated[a])) {
            failed(&t,"isolate");
            goto out;
        }
        strcpy(io.control,isolated[a]);
        int error=ab_program(&io,p,path,hash,diff);
        int cleanup=*path && unlink(path);
        path[0]=0;
        if (error || cleanup)
            return failed(&t,error?"program":"cleanup");
        if (save(&t,"syncing",io.control))
            return failed(&t,"syncing");
    }
    if (stable(&io,t.config_sha256))
        return failed(&t,"snapshot");
    if (save(&t,"pending",trial[1-a]))
        return failed(&t,"pending");
    if (ab_control(&io,trial[1-a]))
        return failed(&t,"switch");
    rc=ab_restart();
out:
    if (*path && unlink(path))
        return -1;
    return rc;
}

static int rolled_back(const struct ab_live *l,const struct ab_txn *t)
{
    return t->source=='a'+l->active && !strcmp(t->phase,"pending") &&
        strcmp(t->boot_id,l->id) && !strcmp(t->control,trial[1-l->active]) &&
        control_matches(l,isolated[l->active]);
}

/* Keep the existing seed and its receipt intact. A stopped isolation is
 * never a resumable media write. */
static int retry_peer(const struct ab_live *l,const struct ab_release *r,struct ab_txn t)
{
    unsigned a=l->active,diff;
    struct ab_live io=*l;
    if (ab_prepare_io(l,r,&diff) || diff || stable(l,t.config_sha256) ||
        ab_receipt(l,r,t.config_sha256) || prepare(&t,l))
        return -1;
    if (ab_control(l,isolated[a]))
        return failed(&t,"isolate");
    strcpy(io.control,isolated[a]);
    if (stable(&io,t.config_sha256) || save(&t,"pending",trial[1-a]) ||
        ab_control(&io,trial[1-a]))
        return failed(&t,"retrial");
    return ab_restart();
}

int ab_plan(const struct ab_live *l,const struct ab_package *cur,
            const struct ab_package *desired,const char *purpose,int apply)
{
    struct ab_txn prior,t={0};
    const struct ab_release *r=&cur->r;
    int upgrade=!strcmp(purpose,"upgrade"),mirror=!strcmp(purpose,"mirror");
    if (!source(l,r) || ab_txn_read(AB_STATE,&prior) ||
        (!upgrade && !mirror && strcmp(purpose,"repair")) ||
        (apply!=0 && apply!=1))
        return -1;
    unsigned a=l->active;
    int complete=!strcmp(prior.phase,"complete") && ab_txn_matches(&prior,r) &&
        !strcmp(prior.control,good[a]) &&
        (!strcmp(prior.purpose,"mirror") || !strcmp(prior.purpose,"repair"));
    if (!upgrade)
        desired=cur;
    if (upgrade) {
        if (!complete || strcmp(l->state,"confirmed") || !control_matches(l,good[a]) ||
            !newer(r,&desired->r) || ab_check_peer(l,r) ||
            ab_peer_receipt(l,r,prior.config_sha256))
            return -1;
    } else if (mirror) {
        struct ab_release previous;
        if (!ab_txn_matches(&prior,r) || prior.target!='a'+a ||
            strcmp(l->state,"confirmed") || !control_matches(l,good[a]) ||
            strcmp(prior.control,good[a]))
            return -1;
        if (!strcmp(prior.purpose,"bootstrap")) {
            if (strcmp(prior.phase,"await-return") || strcmp(l->control,"0f0201000e000100") ||
                ab_check_old_b(l))
                return -1;
        } else if (strcmp(prior.purpose,"upgrade") || strcmp(prior.phase,"confirmed") ||
                   ab_previous(&previous) || !newer(&previous,r) || ab_check_peer(l,&previous))
            return -1;
    } else if (rolled_back(l,&prior) && !strcmp(prior.purpose,"upgrade")) {
        struct ab_package bad;
        if (frozen(&prior,r,&bad))
            return -1;
        int error=ab_check_failed_peer(l,&bad);
        ab_close_payloads(&bad.f);
        if (error)
            return -1;
    } else {
        const char *peer=l->control+8*(1-a);
        if (!complete || strncmp(peer,"0e0",3) || peer[3]<'4' || peer[3]>'6' ||
            memcmp(peer+4,"0100",4) || ab_check_peer(l,r))
            return -1;
    }
    unsigned diff;
    if (healthy(l,r,t.config_sha256) || ab_prepare_io(l,&desired->r,&diff) ||
        (diff & ~0x7000U) || stable(l,t.config_sha256))
        return -1;
    int retry=complete && !upgrade && !mirror && !diff &&
        !strcmp(prior.config_sha256,t.config_sha256);
    if (retry && (strcmp(l->state,"confirmed") ||
                  ab_peer_receipt(l,r,t.config_sha256)))
        return -1;
    if (!apply)
        return 0;
    t.serial=desired->r.serial;
    t.source='a'+a;
    t.target='a'+1-a;
    strcpy(t.batch,desired->r.batch);
    strcpy(t.manifest_sha256,desired->r.manifest_sha256);
    strcpy(t.purpose,purpose);
    strcpy(t.boot_id,l->id);
    if (retry)
        return retry_peer(l,r,t);
    if (!upgrade)
        return transfer(l,r,cur,t,diff,0);
    struct ab_package copy;
    if (freeze_new(desired) || frozen(&t,r,&copy))
        return -1;
    int rc=transfer(l,r,&copy,t,diff,0);
    ab_close_payloads(&copy.f);
    return rc;
}

static int publish(void)
{
    const char *tmp="/tmp/rg500l-resident-state.new";
    int fd=open(tmp,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
    if (fd<0)
        return -1;
    int error=write(fd,"confirmed\n",10)!=10 || fsync(fd);
    if (close(fd) || error || rename(tmp,"/tmp/rg500l-resident-state")) {
        unlink(tmp);
        return -1;
    }
    return 0;
}

int ab_retrial(const struct ab_live *l,const struct ab_package *p,const struct ab_txn *t)
{
    unsigned a=l->active;
    const struct ab_release *r=&p->r;
    char batch[33],digest[65],config[65];
    if (a>1 || l->rollback || strcmp(l->state,"pending") || !ab_uuid(l->id) ||
        l->serial!=r->serial || strcmp(l->batch,r->batch) || !ab_txn_matches(t,r) ||
        !strcmp(t->boot_id,l->id) ||
        (strcmp(t->purpose,"mirror") && strcmp(t->purpose,"repair")) ||
        (strcmp(l->control,trial[a]) && strcmp(l->control,
            a?"0e0001000f060000":"0f0600000e000100")))
        return 0;
    int outgoing=t->source=='a'+a;
    if (!strcmp(t->phase,"complete")) {
        if (strcmp(t->control,good[a])) return 0;
    } else if (!outgoing || strcmp(t->phase,"pending") ||
               strcmp(t->control,trial[1-a])) return 0;
    /* The original mirror source can still carry its bootstrap marker.
     * Its receipt binds the later exported configuration. */
    return !ab_applied(batch,digest) && !strcmp(batch,t->batch) &&
        (outgoing || !strcmp(digest,t->config_sha256)) &&
        !ab_peer_receipt(l,r,t->config_sha256) && !ab_check_active(l,r) &&
        !ab_check_peer(l,r) && !ab_capture(config) && !strcmp(config,t->config_sha256);
}

int ab_complete(const struct ab_live *l,const struct ab_package *cur)
{
    struct ab_txn t;
    struct ab_release prev;
    const struct ab_release *r=&cur->r;
    unsigned a=l->active;
    if (a>1 || l->rollback || ab_txn_read(AB_STATE,&t) || !ab_txn_matches(&t,r) ||
        l->serial!=r->serial || strcmp(l->batch,r->batch) ||
        !strcmp(t.purpose,"rollback-test"))
        return -1;
    int pending=!strcmp(l->state,"pending");
    int retry=pending && ab_retrial(l,cur,&t);
    if (!retry && t.target!='a'+a)
        return -1;
    if (pending) {
        if (l->uptime>=240 || (!retry && !ab_seed_mode(&t,r,t.target,l->id,l->control,0)))
            return -1;
    } else if (!source(l,r) || strcmp(l->state,"confirmed") || !control_matches(l,good[a]) ||
               (!strcmp(t.phase,"pending") ?
                (strcmp(t.control,trial[a]) || !strcmp(t.boot_id,l->id)) :
                (strcmp(t.phase,"confirmed") || strcmp(t.control,good[a]))))
        return -1;

    int first=!strcmp(t.purpose,"bootstrap"),upgrade=!strcmp(t.purpose,"upgrade");
    char config[65],batch[33],digest[65];
    if (retry) {
        if (ab_services(l) || stable(l,t.config_sha256))
            return -1;
    } else {
        if (first ? ab_check_old_b(l) :
            (ab_previous(&prev) || (upgrade ? !newer(&prev,r) : !ab_txn_matches(&t,&prev)) ||
             ab_check_peer(l,&prev)))
            return -1;
        if (healthy(l,r,config) || ab_applied(batch,digest) || strcmp(batch,t.batch) ||
            strcmp(digest,t.config_sha256) || (!first && strcmp(config,digest)) ||
            (!first && !upgrade && ab_peer_receipt(l,r,config)) || stable(l,config))
            return -1;
    }

    struct ab_live next=*l;
    if (pending) {
        struct timespec now;
        if (clock_gettime(CLOCK_BOOTTIME,&now) || now.tv_sec>=240 ||
            ab_control(l,good[a]) || publish())
            return -1;
        strcpy(next.state,"confirmed");
        strcpy(next.control,good[a]);
        next.uptime=now.tv_sec;
    }
    if (retry)
        return save(&t,"complete",good[a]);
    if (strcmp(t.phase,"confirmed") && save(&t,"confirmed",good[a]))
        return -1;
    if (upgrade)
        return ab_plan(&next,cur,cur,"mirror",1);
    return save(&t,first?"await-return":"complete",good[a]);
}

int ab_fault(const struct ab_live *l,const struct ab_package *cur)
{
    struct ab_txn t;
    if (!source(l,&cur->r) || ab_txn_read(AB_STATE,&t))
        return -1;
    if (rolled_back(l,&t)) {
        if (!strcmp(t.purpose,"upgrade"))
            return ab_plan(l,cur,cur,"repair",1);
        if (ab_txn_matches(&t,&cur->r) &&
            (!strcmp(t.purpose,"mirror") || !strcmp(t.purpose,"repair")))
            return failed(&t,"rollback");
    }
    if (t.source=='a'+l->active && ab_txn_matches(&t,&cur->r) &&
        (!strcmp(t.purpose,"mirror") || !strcmp(t.purpose,"repair")) &&
        strcmp(t.boot_id,l->id) && !strcmp(l->state,"confirmed") &&
        control_matches(l,good[l->active])) {
        if (!strcmp(t.phase,"complete") && !strcmp(t.control,good[l->active]))
            return 0;
        char config[65];
        if (strcmp(t.phase,"pending") || strcmp(t.control,trial[1-l->active]) ||
            healthy(l,&cur->r,config) || strcmp(config,t.config_sha256) ||
            ab_check_peer(l,&cur->r) || ab_peer_receipt(l,&cur->r,config) ||
            stable(l,config))
            return -1;
        return save(&t,"complete",good[l->active]);
    }
    if (strcmp(t.phase,"complete"))
        return -1;
    return ab_plan(l,cur,cur,"repair",1);
}

/* Restore the exact pre-transaction record only while the original peer
 * and control state are still independently verifiable. */
static int cancel_prepared(const struct ab_live *l,const struct ab_release *r,
                           const struct ab_txn *t)
{
    struct ab_txn prior;
    unsigned a=l->active;
    char before[17];
    strcpy(before,t->control);
    char count=before[8*a+3];
    before[8*a+3]='0';
    if (count<'0' || count>l->control[8*a+3] || !control_matches(l,before) ||
        ab_txn_read(PRIOR,&prior))
        return -1;
    if (rolled_back(l,&prior) && !strcmp(prior.purpose,"upgrade") &&
        !strcmp(t->purpose,"repair")) {
        struct ab_package bad;
        if (frozen(&prior,r,&bad)) return -1;
        int error=ab_check_failed_peer(l,&bad);
        ab_close_payloads(&bad.f);
        if (error) return -1;
    } else if (!ab_txn_matches(&prior,r) || strcmp(prior.control,good[a]) ||
               strcmp(l->state,"confirmed")) {
        return -1;
    } else if (!strcmp(prior.phase,"complete")) {
        const char *peer=before+8*(1-a);
        if ((strcmp(prior.purpose,"mirror") && strcmp(prior.purpose,"repair")) ||
            (!strcmp(t->purpose,"upgrade") ? strcmp(before,good[a]) :
             (strcmp(t->purpose,"repair") || strncmp(peer,"0e0",3) ||
              peer[3]<'4' || peer[3]>'6' || memcmp(peer+4,"0100",4))) ||
            ab_check_peer(l,r))
            return -1;
    } else {
        if (strcmp(t->purpose,"mirror") || prior.target!='a'+a || strcmp(before,good[a]))
            return -1;
        if (!strcmp(prior.purpose,"bootstrap")) {
            if (strcmp(prior.phase,"await-return") || ab_check_old_b(l)) return -1;
        } else {
            struct ab_release previous;
            if (strcmp(prior.phase,"confirmed") || strcmp(prior.purpose,"upgrade") ||
                ab_previous(&previous) || !newer(&previous,r) || ab_check_peer(l,&previous))
                return -1;
        }
    }
    return stable(l,t->config_sha256) ? -1 : ab_txn_write(AB_STATE,&prior);
}

int ab_resume(const struct ab_live *l,const struct ab_package *cur,const char *batch)
{
    struct ab_txn t;
    char config[65];
    unsigned diff;
    const struct ab_release *r=&cur->r;
    if (!source(l,r) || ab_txn_read(AB_STATE,&t) || strcmp(batch,t.batch) ||
        !strcmp(t.boot_id,l->id) || t.source!='a'+l->active ||
        t.target!='b'-l->active ||
        (strcmp(t.phase,"prepared") &&
         (!control_matches(l,isolated[l->active]) ||
          (strcmp(t.phase,"writing") && strcmp(t.phase,"syncing")) ||
          strcmp(t.control,isolated[l->active]))) ||
        healthy(l,r,config) || strcmp(config,t.config_sha256)) {
        fprintf(stderr,"rg-ab resume: invalid source, transaction or configuration\n");
        return -1;
    }
    struct ab_package copy;
    int upgrade=!strcmp(t.purpose,"upgrade");
    if (upgrade) {
        if (frozen(&t,r,&copy))
            return -1;
    } else if (!ab_txn_matches(&t,r) ||
               (strcmp(t.purpose,"mirror") && strcmp(t.purpose,"repair")))
        return -1;
    const struct ab_package *p=upgrade?&copy:cur;
    int rc=-1;
    if (!strcmp(t.phase,"prepared"))
        rc=cancel_prepared(l,r,&t);
    else if (!ab_prepare_io(l,&p->r,&diff)) {
        fprintf(stderr,"rg-ab resume %s %s diff=%x\n",t.purpose,t.phase,diff);
        rc=transfer(l,r,p,t,diff,1);
    }
    if (upgrade)
        ab_close_payloads(&copy.f);
    return rc;
}
