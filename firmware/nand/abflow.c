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
    return (r->version!=2 && ab_services(l)) || ab_applied(batch,digest) ||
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

/* Remove only members of the previously verified package. */
static int retire(const char *path,const struct ab_release *r)
{
    static const char *const dirs[]={"a","b","payload"};
    int flags=O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC|O_RDONLY;
    int dir=open(path,flags);
    if (dir<0) return -1;
    int error=0;
    for (unsigned i=0;i<3 && !error;i++) {
        enum ab_kind kind=i==2?AB_PAYLOAD:AB_SYSTEM;
        int sub=-1;
        for (unsigned j=0;j<16 && !error;j++) {
            const struct ab_region *reg=&r->slots[i==1].regions[j];
            if (reg->kind!=kind) continue;
            if (sub<0) sub=openat(dir,dirs[i],flags);
            error=sub<0 || unlinkat(sub,reg->name,0);
        }
        if (sub>=0 && (close(sub) || error || unlinkat(dir,dirs[i],AT_REMOVEDIR)))
            error=1;
    }
    if (!error)
        error=unlinkat(dir,"manifest.json",0) || unlinkat(dir,"manifest.sig",0) ||
            (r->version==2 && unlinkat(dir,"vendor_info",0));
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
        if (retire(path,&old.r) || rmdir(dir))
            return -1;
    } else if (errno!=ENOENT)
        return -1;
    return ab_incoming(p);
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

/* The source keeps the outgoing record. The target always receives pending,
 * even when resuming a partially programmed inactive slot. */
static int transfer(const struct ab_live *l,const struct ab_release *old,
                    const struct ab_package *p,struct ab_txn t,unsigned diff,int resume)
{
    unsigned a=l->active;
    struct ab_live io=*l;
    char path[256]={0},hash[65]={0};
    int written=!strcmp(t.phase,"syncing");
    if (diff!=ab_full_mask(&p->r))
        return -1;
    /* Only syncing proves that all three writes and syncs finished.
     * An interrupted writing transaction starts again at the root. */
    if (!written) {
        struct ab_txn seed=t;
        strcpy(seed.phase,"pending");
        strcpy(seed.control,trial[1-a]);
        strcpy(seed.boot_id,l->id);
        if (strcmp(t.purpose,"upgrade") && ab_receipt(l,old,t.config_sha256))
            return -1;
        if (ab_stage(p,old,&seed,path,hash))
            return -1;
        strcpy(t.boot_id,l->id);
    }
    int rc=-1;
    if (stable(l,t.config_sha256))
        goto out;
    if (!resume && prepare(&t,l))
        goto out;
    if (!written) {
        if (save(&t,"writing",isolated[a]))
            goto out;
        if (strcmp(l->control,isolated[a]) && ab_control(l,isolated[a])) {
            failed(&t,"isolate");
            goto out;
        }
        strcpy(io.control,isolated[a]);
        int error=ab_program(&io,p,path,hash,diff,NULL);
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

static int factory_allowed(const struct ab_live *l,const struct ab_release *r,int upgrade,int mirror)
{
    if (r->version!=2 || l->rollback || !ab_uuid(l->id) || l->serial!=r->serial ||
        strcmp(l->batch,r->batch) ||
        !ab_factory_slots(l->control,'a'+l->active)) return 0;
    const char *self=l->control+8*l->active, *peer=l->control+8*(1-l->active);
    if (mirror)
        return !strcmp(l->state,"pending") && !memcmp(self+4,"0000",4);
    return (!strcmp(l->state,"confirmed") || !strcmp(l->state,"recovery")) &&
        self[5]=='1' && (upgrade || peer[3]>'3');
}

/* do_upgrade_ab marks an incomplete target before erasing. S99 keeps both
 * priorities, clears the current retry first, and commits success only after
 * all peer writes have synced. Neither path needs a durable write cursor. */
static int factory_transfer(const struct ab_live *l,const struct ab_release *old,
                            const struct ab_package *p,struct ab_txn t,unsigned mask)
{
    int upgrade=!strcmp(t.purpose,"upgrade"), mirror=!strcmp(t.purpose,"mirror");
    unsigned self=8*l->active, peer=8-self;
    struct ab_live io=*l;
    char finish[17],path[256],hash[65];
    if (upgrade) {
        io.control[self+7]='2';
        io.control[peer+5]='0';
    }
    strcpy(finish,io.control);
    if (upgrade) {
        finish[self+1]='e';
        finish[self+7]='0';
        memcpy(finish+peer,"0f030000",8);
    } else {
        finish[peer+3]='0';
        if (mirror) {
            finish[peer+7]='0';
            finish[self+5]='1';
        }
    }
    strcpy(t.phase,upgrade?"pending":"standby");
    strcpy(t.control,finish);
    if (ab_stage(p,old,&t,path,hash)) return -1;
    int error=stable(l,t.config_sha256) ||
        (strcmp(l->control,io.control) && ab_factory_control(l,io.control));
    if (!error) {
        strcpy(t.phase,"writing");
        strcpy(t.control,io.control);
        error=ab_program(&io,p,path,hash,mask,&t);
    }
    if (unlink(path) || error || stable(&io,t.config_sha256)) return -1;
    /* This is a receipt for a finished copy, not a boot of the standby.
     * Until misc is committed S99 still starts the entire copy from zero. */
    if (!upgrade && save(&t,"complete",finish)) return -1;
    if (mirror && io.control[peer+3]!='0') {
        char cleared[17];
        strcpy(cleared,io.control);
        cleared[peer+3]='0';
        if (ab_factory_control(&io,cleared)) return -1;
        strcpy(io.control,cleared);
    }
    if (ab_factory_control(&io,finish)) return -1;
    if (upgrade) return ab_restart();
    return mirror ? publish() : 0;
}

static int rolled_back(const struct ab_live *l,const struct ab_txn *t)
{
    return t->source=='a'+l->active && !strcmp(t->phase,"pending") &&
        strcmp(t->boot_id,l->id) && !strcmp(t->control,trial[1-l->active]) &&
        control_matches(l,isolated[l->active]);
}

static int eligible(const struct ab_live *l,const struct ab_release *r,
                    const struct ab_release *desired,int upgrade,int mirror)
{
    if (desired->version==2)
        return factory_allowed(l,r,upgrade,mirror) ? 0 : -1;
    struct ab_txn prior;
    if (!source(l,r) || ab_txn_read(AB_STATE,&prior)) return -1;
    unsigned a=l->active;
    int complete=!strcmp(prior.phase,"complete") && ab_txn_matches(&prior,r) &&
        !strcmp(prior.control,good[a]) &&
        (!strcmp(prior.purpose,"mirror") || !strcmp(prior.purpose,"repair"));
    if (upgrade) {
        if (!complete || strcmp(l->state,"confirmed") || !control_matches(l,good[a]) ||
            !newer(r,desired) ||
            ab_peer_receipt(l,r,prior.config_sha256))
            return -1;
    } else if (mirror) {
        struct ab_release previous;
        if (!ab_txn_matches(&prior,r) || prior.target!='a'+a ||
            strcmp(l->state,"confirmed") || !control_matches(l,good[a]) ||
            strcmp(prior.control,good[a]))
            return -1;
        if (!strcmp(prior.purpose,"bootstrap")) {
            if (strcmp(prior.phase,"await-return") || strcmp(l->control,"0f0201000e000100"))
                return -1;
        } else if (strcmp(prior.purpose,"upgrade") || strcmp(prior.phase,"confirmed") ||
                   ab_previous(&previous) || !newer(&previous,r))
            return -1;
    } else if (rolled_back(l,&prior) && !strcmp(prior.purpose,"upgrade")) {
        struct ab_package bad;
        if (frozen(&prior,r,&bad))
            return -1;
        ab_close_payloads(&bad.f);
    } else {
        const char *peer=l->control+8*(1-a);
        if (!complete || strncmp(peer,"0e0",3) || peer[3]<'4' || peer[3]>'6' ||
            memcmp(peer+4,"0100",4))
            return -1;
    }
    return 0;
}

int ab_plan(const struct ab_live *l,const struct ab_package *cur,
            const struct ab_package *desired,const char *purpose,int apply)
{
    int upgrade=!strcmp(purpose,"upgrade"),mirror=!strcmp(purpose,"mirror");
    if (l->active>1 || (!upgrade && !mirror && strcmp(purpose,"repair")) ||
        (apply!=0 && apply!=1)) return -1;
    if (!upgrade) desired=cur;
    const struct ab_release *r=&cur->r;
    if (eligible(l,r,&desired->r,upgrade,mirror)) return -1;
    int factory=desired->r.version==2;
    unsigned a=l->active,diff;
    struct ab_txn t={0};
    if (healthy(l,r,t.config_sha256)) return -1;
    struct ab_live cleared;
    if (factory && apply && !upgrade && l->control[8*a+3]!='0') {
        cleared=*l;
        cleared.control[8*a+3]='0';
        if (ab_factory_control(l,cleared.control)) return -1;
        l=&cleared;
    }
    if (ab_prepare_io(l,&desired->r,!upgrade,&diff) ||
        diff!=ab_full_mask(&desired->r) || stable(l,t.config_sha256))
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
    /* Archive intake already holds its private tree and verified descriptors.
     * Freeze them into the target seed. Keeping a second release on the
     * running configuration volume can prevent a full-size OTA from fitting. */
    if (factory && upgrade)
        return factory_transfer(l,r,desired,t,diff);
    struct ab_package copy;
    if ((upgrade && freeze_new(desired)) || ab_load(upgrade?AB_NEW:AB_CURRENT,&copy))
        return -1;
    if (!ab_txn_matches(&t,&copy.r)) {
        ab_close_payloads(&copy.f);
        return -1;
    }
    int rc=factory ? factory_transfer(l,r,&copy,t,diff) : transfer(l,r,&copy,t,diff,0);
    ab_close_payloads(&copy.f);
    return rc;
}

/* Invoked only by the explicit, boot-ID- and release-bound host command.
 * Leave the original seed intact. The four controller copies record success,
 * including across a power loss between the commit and publishing RAM state. */
int ab_confirm_resident(const struct ab_live *l,const struct ab_release *r,const struct ab_txn *t)
{
    char batch[33],digest[65];
    if (r->version!=2 || l->active || l->rollback || l->serial!=r->serial ||
        strcmp(l->batch,r->batch) || strcmp(l->state,"pending") || l->uptime>=240 ||
        strcmp(t->purpose,AB_RESIDENT_PURPOSE) ||
        !ab_seed_mode(t,r,'a',l->id,l->control,0) || ab_applied(batch,digest) ||
        strcmp(batch,t->batch) || strcmp(digest,AB_RESET_SHA256) || ab_services(l))
        return -1;
    return ab_control(l,AB_RESIDENT_GOOD) || publish() ? -1 : 0;
}

int ab_complete(const struct ab_live *l,const struct ab_package *cur)
{
    if (cur->r.version==2)
        return ab_plan(l,cur,cur,"mirror",1);
    struct ab_txn t;
    struct ab_release prev;
    const struct ab_release *r=&cur->r;
    unsigned a=l->active;
    if (a>1 || l->rollback || ab_txn_read(AB_STATE,&t) || !ab_txn_matches(&t,r) ||
        l->serial!=r->serial || strcmp(l->batch,r->batch) ||
        !strcmp(t.purpose,"rollback-test"))
        return -1;
    int pending=!strcmp(l->state,"pending");
    if (t.target!='a'+a)
        return -1;
    if (pending) {
        if (l->uptime>=240 || !ab_seed_mode(&t,r,t.target,l->id,l->control,0))
            return -1;
    } else if (!source(l,r) || strcmp(l->state,"confirmed") || !control_matches(l,good[a]) ||
               (!strcmp(t.phase,"pending") ?
                (strcmp(t.control,trial[a]) || !strcmp(t.boot_id,l->id)) :
                (strcmp(t.phase,"confirmed") || strcmp(t.control,good[a]))))
        return -1;

    int first=!strcmp(t.purpose,"bootstrap"),upgrade=!strcmp(t.purpose,"upgrade");
    char config[65],batch[33],digest[65];
    if (!first && (ab_previous(&prev) ||
                   (upgrade ? !newer(&prev,r) : !ab_txn_matches(&t,&prev))))
        return -1;
    if (ab_check_seed(l,r) || ab_services(l) || ab_capture(config) ||
        ab_applied(batch,digest) || strcmp(batch,t.batch) ||
        strcmp(digest,t.config_sha256) || (!first && strcmp(config,digest)) ||
        (!first && !upgrade && ab_peer_receipt(l,r,config)) || stable(l,config))
        return -1;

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
    if (strcmp(t.phase,"confirmed") && save(&t,"confirmed",good[a]))
        return -1;
    if (upgrade)
        return ab_plan(&next,cur,cur,"mirror",1);
    return save(&t,first?"await-return":"complete",good[a]);
}

int ab_fault(const struct ab_live *l,const struct ab_package *cur)
{
    if (cur->r.version==2)
        return ab_plan(l,cur,cur,"repair",1);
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
            ab_peer_receipt(l,&cur->r,config) ||
            stable(l,config))
            return -1;
        return save(&t,"complete",good[l->active]);
    }
    if (strcmp(t.phase,"complete"))
        return -1;
    return ab_plan(l,cur,cur,"repair",1);
}

/* A prepared transaction has not started programming the isolated slot. */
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
        ab_close_payloads(&bad.f);
    } else if (!ab_txn_matches(&prior,r) || strcmp(prior.control,good[a]) ||
               strcmp(l->state,"confirmed")) {
        return -1;
    } else if (!strcmp(prior.phase,"complete")) {
        const char *peer=before+8*(1-a);
        if ((strcmp(prior.purpose,"mirror") && strcmp(prior.purpose,"repair")) ||
            (!strcmp(t->purpose,"upgrade") ? strcmp(before,good[a]) :
             (strcmp(t->purpose,"repair") || strncmp(peer,"0e0",3) ||
              peer[3]<'4' || peer[3]>'6' || memcmp(peer+4,"0100",4))))
            return -1;
    } else {
        if (strcmp(t->purpose,"mirror") || prior.target!='a'+a || strcmp(before,good[a]))
            return -1;
        if (!strcmp(prior.purpose,"bootstrap")) {
            if (strcmp(prior.phase,"await-return")) return -1;
        } else {
            struct ab_release previous;
            if (strcmp(prior.phase,"confirmed") || strcmp(prior.purpose,"upgrade") ||
                ab_previous(&previous) || !newer(&previous,r))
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
    if (r->version==2 || !source(l,r) || ab_txn_read(AB_STATE,&t) || t.serial>=10 ||
        strcmp(batch,t.batch) ||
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
    else if (!ab_prepare_io(l,&p->r,!upgrade,&diff)) {
        rc=transfer(l,r,p,t,diff,1);
    }
    if (upgrade)
        ab_close_payloads(&copy.f);
    return rc;
}
