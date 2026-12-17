// SPDX-License-Identifier: GPL-2.0-only
#ifndef RG_ABRUNTIME_H
#define RG_ABRUNTIME_H
#include "abtxn.h"
#include "abinner.h"
#include "abmedia.h"
#include <stddef.h>
#define AB_STATE "/overlay/rg-ab"
#define AB_CURRENT AB_STATE "/current"
#define AB_PRIOR AB_STATE "/previous"
#define AB_NEW AB_STATE "/incoming"
#define AB_DROP "/tmp/rg-ab/incoming"
#define AB_KEY "/rom/etc/rg500l/maintenance.pub"
#define AB_CONFIG "/rom/lib/rg500l/ab-config"
#define AB_LOCK "/tmp/rg500l-slot.lock"
struct ab_live {
    unsigned active, serial, uptime;
    int rollback;
    char id[37], batch[33], control[17], state[16];
};
struct ab_package {
    struct ab_release r;
    struct ab_payloads f;
};
/* Return zero on success, -1 on any uncertainty. slot 0=A 1=B.
 * Caller serializes all operations, closes package descriptors on success. */
int ab_live_read(struct ab_live *live);
int ab_check_seed(const struct ab_live *live,const struct ab_release *r);
int ab_check_active(const struct ab_live *live,const struct ab_release *r);
int ab_check_peer(const struct ab_live *live,const struct ab_release *r);
int ab_check_old_b(const struct ab_live *live);
int ab_check_failed_peer(const struct ab_live *live,const struct ab_package *bad);
int ab_resume_root(const struct ab_live *live,const struct ab_package *p,const struct ab_txn *txn);
int ab_retrial(const struct ab_live *live,const struct ab_package *p,const struct ab_txn *txn);
int ab_services(const struct ab_live *live);
int ab_download_ready(const struct ab_live *live);
int ab_control(const struct ab_live *live,const char *next);
int ab_prepare_io(const struct ab_live *live,const struct ab_release *desired,unsigned *diff);
int ab_program(const struct ab_live *live,const struct ab_package *p,const char *media,
               const char *digest,unsigned diff);
int ab_restart(void);
int ab_load(const char *path,struct ab_package *p);
int ab_previous(struct ab_release *r);
int ab_incoming(const struct ab_package *p);
int ab_capture(char out[65]);
int ab_stage(const struct ab_package *p,const struct ab_release *previous,
             const struct ab_txn *target,char path[256],char hash[65]);
int ab_applied(char batch[33], char digest[65]);
int ab_receipt(const struct ab_live *live,const struct ab_release *r,const char *config);
int ab_peer_receipt(const struct ab_live *live,const struct ab_release *r,const char *config);
int ab_plan(const struct ab_live *live, const struct ab_package *current,
            const struct ab_package *desired, const char *purpose, int apply);
int ab_complete(const struct ab_live *live, const struct ab_package *current);
int ab_resume(const struct ab_live *live,const struct ab_package *current,const char *batch);
int ab_fault(const struct ab_live *live,const struct ab_package *current);
int ab_download(const struct ab_live *live,const struct ab_package *current,int reserve);
int ab_status(const struct ab_live *live,const struct ab_package *current);
#endif
