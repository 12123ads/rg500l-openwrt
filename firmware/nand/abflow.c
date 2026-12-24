// SPDX-License-Identifier: GPL-2.0-only
#include "abruntime.h"
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

/* Live state must still be the same, without taking a second snapshot. */
static int stable_live(const struct ab_live *l)
{
    struct ab_live now;
    return ab_live_read(&now) || now.active!=l->active ||
        now.serial!=l->serial || strcmp(now.batch,l->batch) ||
        strcmp(now.id,l->id) || strcmp(now.control,l->control) ? -1 : 0;
}

static int stable(const struct ab_live *l,const char *config)
{
    char hash[65];
    return ab_capture(hash) || strcmp(hash,config) || stable_live(l);
}

static int save(struct ab_txn *t,const char *phase,const char *control)
{
    strcpy(t->phase,phase);
    strcpy(t->control,control);
    return ab_txn_write(AB_STATE,t);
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

static int factory_allowed(const struct ab_live *l,const struct ab_release *r,int upgrade,int mirror)
{
    if (r->version!=2 || l->serial<10 || !ab_uuid(l->id) || l->serial!=r->serial ||
        strcmp(l->batch,r->batch) ||
        !ab_factory_slots(l->control,'a'+l->active)) return 0;
    const char *self=l->control+8*l->active, *peer=l->control+8*(1-l->active);
    if (mirror)
        return !strcmp(l->state,"pending") && !memcmp(self+4,"0000",4) && !memcmp(peer+4,"0100",4);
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
    /* One snapshot per operation: ab_stage and these checks reuse the archive
     * ab_plan already took, so a live /etc change cannot repackage it. */
    char config[65];
    int error=ab_capture(config) || strcmp(config,t.config_sha256) || stable_live(l) ||
        (strcmp(l->control,io.control) && ab_factory_control(l,io.control));
    if (!error) {
        strcpy(t.phase,"writing");
        strcpy(t.control,io.control);
        error=ab_program(&io,p,path,hash,mask,&t);
    }
    if (unlink(path) || error || stable_live(&io)) return -1;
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

int ab_plan(const struct ab_live *l,const struct ab_package *cur,
            const struct ab_package *desired,const char *purpose,int apply)
{
    int upgrade=!strcmp(purpose,"upgrade"),mirror=!strcmp(purpose,"mirror");
    if (l->active>1 || (!upgrade && !mirror && strcmp(purpose,"repair")) ||
        (apply!=0 && apply!=1)) return -1;
    if (!upgrade) desired=cur;
    const struct ab_release *r=&cur->r;
    if (desired->r.version!=2 || desired->r.serial<10 || !factory_allowed(l,r,upgrade,mirror)) return -1;
    unsigned a=l->active,diff;
    struct ab_txn t={0};
    char batch[33],digest[65];
    if (ab_applied(batch,digest) || strcmp(batch,r->batch) || ab_capture(t.config_sha256))
        return -1;
    struct ab_live cleared;
    if (apply && !upgrade && l->control[8*a+3]!='0') {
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
    if (upgrade)
        return factory_transfer(l,r,desired,t,diff);
    struct ab_package copy;
    if (ab_load(AB_CURRENT,&copy))
        return -1;
    if (!ab_txn_matches(&t,&copy.r)) {
        ab_close_payloads(&copy.f);
        return -1;
    }
    int rc=factory_transfer(l,r,&copy,t,diff);
    ab_close_payloads(&copy.f);
    return rc;
}
