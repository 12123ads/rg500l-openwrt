"""Run the target flow and transaction codec against an in-memory controller."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, image, ubiprobe
from firmware.full import install


HARNESS = r"""
#include "abruntime.h"
#undef AB_STATE
#define AB_STATE "."
#include "abflow.c"
#include <assert.h>
#include <stdlib.h>

static struct ab_live live;
static struct ab_package cur, incoming;
static struct ab_txn t, seed;
static unsigned writes, switches, boots, mask, seconds, freezes;
static int fault, reject, drift, stop_component=-1, fail_confirmation;
static unsigned programmed[16];
static char applied[65];
int __wrap_clock_gettime(clockid_t id,struct timespec *ts)
{ assert(id==CLOCK_BOOTTIME); ts->tv_sec=seconds; return 0; }
int ab_live_read(struct ab_live *l){ *l=live; return 0; }
static int bad_seed;
int ab_check_seed(const struct ab_live *l,const struct ab_release *r)
{ return bad_seed || l->serial!=r->serial; }
int ab_services(const struct ab_live *l){ return l->rollback || reject; }
int ab_applied(char b[33],char d[65])
{ strcpy(b,live.batch); strcpy(d,applied); return 0; }
int ab_capture(char out[65]){ memset(out,drift?'d':'c',64); out[64]=0; return 0; }
int ab_load(const char *path,struct ab_package *p)
{
    if (!strcmp(path,AB_NEW)) *p=incoming;
    else { assert(!strcmp(path,AB_CURRENT)); *p=!strcmp(live.batch,incoming.r.batch)?incoming:cur; }
    return 0;
}
void ab_close_payloads(struct ab_payloads *p){ assert(p); }
int ab_previous(struct ab_release *r){ *r=cur.r; return 0; }
int ab_incoming(const struct ab_package *p){ freezes++; incoming=*p; return 0; }
int ab_prepare_io(const struct ab_live *l,const struct ab_release *r,int sync_peer,unsigned *m)
{
    assert(l && r && (!sync_peer || (l->serial==r->serial && !strcmp(l->batch,r->batch))));
    *m=mask;
    return 0;
}
int ab_receipt(const struct ab_live *l,const struct ab_release *r,const char *c)
{ return l->serial!=r->serial || *c!='c'; }
int ab_peer_receipt(const struct ab_live *l,const struct ab_release *r,const char *c)
{ return ab_receipt(l,r,c); }
int ab_stage(const struct ab_package *p,const struct ab_release *r,
             const struct ab_txn *s,char path[256],char hash[65])
{
    assert(ab_txn_matches(s,&p->r) && r);
    assert(p->r.version==2 ? ab_factory_seed(s) : !strcmp(s->phase,"pending"));
    if (p->r.version==2 && !strcmp(s->purpose,"upgrade")) incoming=*p;
    seed=*s;
    strcpy(path,"media");
    strcpy(hash,"test");
    return close(open(path,O_WRONLY|O_CREAT|O_EXCL,0600));
}
int ab_control(const struct ab_live *l,const char *s)
{
    assert(!strcmp(l->control,live.control));
    switches++;
    strcpy(live.control,s);
    if (!strcmp(s,good[l->active])) strcpy(live.state,"confirmed");
    return 0;
}
int ab_factory_control(const struct ab_live *l,const char *next)
{
    unsigned self=8*l->active,peer=8-self;
    assert(!strcmp(live.control,l->control));
    if (l->control[self+5]=='0' && next[self+5]=='1') {
        assert(l->control[peer+3]=='0' && !strcmp(seed.phase,"standby"));
        if (fail_confirmation) return -1;
    }
    return ab_control(l,next);
}
int ab_program(const struct ab_live *l,const struct ab_package *p,const char *path,
               const char *hash,unsigned m,const struct ab_txn *intent)
{
    assert(!access(path,F_OK) && !strcmp(hash,"test"));
    writes++;
    if (p->r.version==2) {
        unsigned self=8*l->active,peer=8-self;
        assert(intent && m==0xffff && ab_txn_matches(intent,&p->r));
        assert(!strcmp(intent->boot_id,l->id) && !strcmp(intent->control,l->control));
        assert(intent->source=='a'+l->active && !strcmp(intent->phase,"writing"));
        if (!strcmp(intent->purpose,"upgrade"))
            assert(l->control[self+7]=='2' && l->control[peer+5]=='0');
        else {
            assert(l->control[self+3]=='0');
            assert(!strcmp(intent->purpose,"mirror") ? l->control[self+5]=='0' : l->control[peer+3]>'3');
        }
        for (int i=0;i<16;i++) {
            if (i==stop_component) return -1;
            programmed[i]++;
        }
        return 0;
    }
    assert(!intent && m==0x7000 && !strcmp(l->control,isolated[l->active]));
    return fault;
}
int ab_restart(void){ boots++; return 0; }

static void factory(unsigned a)
{
    unsigned self=8*a, peer=8-self;
    cur.r.version=2;
    cur.r.serial=live.serial=10;
    struct ab_package next=cur;
    next.r.serial=12; /* No intermediate release was installed. */
    next.r.batch[0]='a';
    next.r.manifest_sha256[0]='e';
    mask=0xffff;
    /* The installed marker and live success bit govern a new request.
     * An old release's receipt is neither an authorization nor a cursor. */
    assert(!ab_plan(&live,&cur,&next,"upgrade",0) && !writes && !switches);
    live.control[self+3]='2';
    live.control[peer+3]='1';
    mask=0x7000;
    assert(ab_plan(&live,&cur,&next,"upgrade",1) && !freezes && !switches);
    mask=0xffff;
    assert(!ab_plan(&live,&cur,&next,"upgrade",0) && !freezes && !writes);
    stop_component=4;
    assert(ab_plan(&live,&cur,&next,"upgrade",1) && !boots && !freezes);
    assert(live.control[self+5]=='1' && live.control[self+7]=='2' && live.control[peer+5]=='0');
    assert(!ab_txn_read(".",&t) && t.serial==8 && !strcmp(t.phase,"complete"));
    assert(ab_resume(&live,&cur,next.r.batch));
    live.id[0]='d';
    strcpy(live.state,"recovery");
    stop_component=-1;
    assert(!ab_plan(&live,&cur,&next,"upgrade",1) && boots==1);
    for (unsigned i=0;i<16;i++) assert(programmed[i]==(i<4?2u:1u));
    assert(!memcmp(live.control+self,"0e020100",8) && !memcmp(live.control+peer,"0f030000",8));
    assert(!ab_txn_write(".",&seed));
    live.active=1-a;
    live.serial=next.r.serial;
    strcpy(live.batch,next.r.batch);
    strcpy(live.state,"pending");
    live.id[0]='e';
    live.control[peer+3]='4';
    live.uptime=650;
    assert(ab_seed_mode(&seed,&next.r,seed.target,live.id,live.control,0));
    assert(ab_plan(&live,&next,&next,"upgrade",1) && writes==2);
    mask=0xfffe;
    assert(ab_complete(&live,&next) && writes==2 && !memcmp(live.control+peer,"0f000000",8));
    mask=0xffff;
    stop_component=6;
    assert(ab_complete(&live,&next) && writes==3 && boots==1);
    assert(!memcmp(live.control+peer,"0f000000",8) && !memcmp(live.control+self,"0e020100",8));
    assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"pending"));
    stop_component=-1;
    live.id[0]='f';
    live.control[peer+3]='1';
    fail_confirmation=1;
    assert(ab_complete(&live,&next) && writes==4 && boots==1);
    assert(live.control[peer+5]=='0' && live.control[self+3]=='0');
    assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"complete"));
    /* The successful copy is recorded, but misc still requires a fresh S99 sync. */
    fail_confirmation=0;
    live.id[0]='1';
    live.control[peer+3]='1';
    assert(!ab_complete(&live,&next) && writes==5 && boots==1);
    assert(!strcmp(live.control,good[1-a]) && !strcmp(seed.phase,"standby"));
    assert(ab_seed_mode(&seed,&next.r,'a'+a,"22222222-2222-4222-8222-222222222222",good[a],0));
    for (unsigned i=0;i<16;i++) assert(programmed[i]==3u+(i<4)+(i<6));
    live.control[self+3]='3';
    assert(ab_fault(&live,&next) && writes==5);
    live.control[self+3]='4';
    live.control[self+5]='0';
    live.control[peer+3]='2';
    strcpy(live.state,"recovery");
    assert(!ab_fault(&live,&next) && writes==6 && boots==1);
    assert(!memcmp(live.control+peer,"0f000100",8) && !memcmp(live.control+self,"0e000000",8));
    assert(!ab_plan(&live,&next,&next,"upgrade",0) && writes==6 && boots==1);
}

int main(int argc,char **argv)
{
    assert(argc==3);
    unsigned a=atoi(argv[1]);
    const char *op=argv[2];
    live.active=a;
    mask=0x7000;
    cur.r.version=1;
    live.serial=cur.r.serial=t.serial=8;
    strcpy(live.state,"confirmed");
    strcpy(live.control,good[a]);
    strcpy(live.id,"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa");
    strcpy(t.boot_id,"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb");
    memset(t.batch,'b',32);
    memset(t.manifest_sha256,'d',64);
    strcpy(live.batch,t.batch);
    strcpy(cur.r.batch,t.batch);
    strcpy(cur.r.manifest_sha256,t.manifest_sha256);
    const char *names[]={"boot-verified.img","root_ro.sig","rootfs.ubi"};
    for (int i=0;i<2;i++)
        for (int j=0;j<3;j++) {
            cur.r.slots[i].regions[12+j].kind=AB_SYSTEM;
            strcpy(cur.r.slots[i].regions[12+j].name,names[j]);
        }
    ab_capture(t.config_sha256);
    strcpy(applied,t.config_sha256);
    t.target='a'+a;
    t.source='a'+1-a;
    strcpy(t.control,good[a]);
    strcpy(t.phase,"complete");
    strcpy(t.purpose,"mirror");
    assert(!ab_txn_write(".", &t));
    struct ab_package next=cur;
    next.r.serial++;
    next.r.batch[0]='a';
    next.r.manifest_sha256[0]='e';
    if (!strcmp(op,"resident")) {
        cur.r.version=2;
        cur.r.serial=t.serial=live.serial=13;
        strcpy(t.purpose,AB_RESIDENT_PURPOSE);
        strcpy(t.phase,"pending");
        strcpy(t.config_sha256,AB_RESET_SHA256);
        strcpy(t.control,AB_RESIDENT_TRIAL);
        strcpy(live.control,AB_RESIDENT_LAST);
        strcpy(live.state,"pending");
        assert(ab_confirm_resident(&live,&cur.r,&t) && !switches && !writes);
        strcpy(applied,AB_RESET_SHA256);
        reject=1;
        assert(ab_confirm_resident(&live,&cur.r,&t) && !switches && !writes);
        reject=0;
        live.uptime=240;
        assert(ab_confirm_resident(&live,&cur.r,&t) && !switches && !writes);
        live.uptime=239;
        assert(!ab_confirm_resident(&live,&cur.r,&t) && switches==1 && !writes && !boots);
        assert(!strcmp(live.control,AB_RESIDENT_GOOD));
        assert(ab_confirm_resident(&live,&cur.r,&t) && switches==1 && !writes);
    } else if (!strcmp(op,"factory")) {
        factory(a);
    } else if (!strcmp(op,"replace")) {
        incoming=next;
        incoming.r.batch[0]='f';
        assert(!mkdir(AB_NEW,0700));
        const char *files[]={"manifest.json","manifest.sig",
            "a/boot-verified.img","a/root_ro.sig","a/rootfs.ubi",
            "b/boot-verified.img","b/root_ro.sig","b/rootfs.ubi"};
        assert(!mkdir(AB_NEW "/a",0700) && !mkdir(AB_NEW "/b",0700));
        incoming.r.version=2;
        incoming.r.serial=10;
        assert(!close(open(AB_NEW "/vendor_info",O_CREAT|O_EXCL|O_WRONLY,0600)));
        incoming.r.slots[0].regions[15].kind=AB_PAYLOAD;
        strcpy(incoming.r.slots[0].regions[15].name,"loader_ext-ota.img");
        assert(!mkdir(AB_NEW "/payload",0700));
        assert(!close(open(AB_NEW "/payload/loader_ext-ota.img",O_CREAT|O_EXCL|O_WRONLY,0600)));
        for (unsigned i=0;i<sizeof(files)/sizeof(*files);i++) {
            char path[256];
            snprintf(path,sizeof(path),"%s/%s",AB_NEW,files[i]);
            assert(!close(open(path,O_CREAT|O_WRONLY|O_EXCL,0600)));
        }
        assert(!ab_plan(&live,&cur,&next,"upgrade",1) && writes==1 && freezes==1);
        assert(access(AB_NEW,F_OK) && errno==ENOENT);
    } else if (!strcmp(op,"cancel")) {
        struct ab_txn pending=t;
        pending.source='a'+a;
        pending.target='b'-a;
        strcpy(pending.purpose,"upgrade");
        pending.serial=next.r.serial;
        strcpy(pending.batch,next.r.batch);
        strcpy(pending.manifest_sha256,next.r.manifest_sha256);
        incoming=next;
        assert(!prepare(&pending,&live));
        live.control[8*a+3]='1';
        reject=1;
        assert(ab_resume(&live,&cur,next.r.batch));
        reject=0;
        assert(!ab_resume(&live,&cur,next.r.batch) && !writes && !switches && !boots);
        assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"complete"));
        assert(!mkdir(AB_NEW,0700));
        assert(!ab_plan(&live,&cur,&next,"upgrade",1) && writes==1);
        assert(!freezes && !rmdir(AB_NEW));
    } else if (!strcmp(op,"upgrade")) {
        assert(ab_plan(&live,&cur,&cur,"upgrade",1));
        assert(!ab_plan(&live,&cur,&next,"upgrade",0));
        assert(!writes && !switches && !freezes);
        assert(!ab_plan(&live,&cur,&next,"upgrade",1));
        assert(writes==1 && switches==2 && boots==1 && freezes==1);
        assert(!strcmp(live.control,trial[1-a]));
        assert(!ab_txn_write(".",&seed));
        live.active=1-a;
        live.serial=9;
        live.id[0]='c';
        strcpy(live.batch,next.r.batch);
        strcpy(live.state,"pending");
        mask=0x1000;
        assert(ab_complete(&live,&next) && writes==1 && boots==1);
        assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"confirmed"));
        mask=0x7000;
        assert(!ab_complete(&live,&next));
        assert(writes==2 && boots==2 && !strcmp(seed.purpose,"mirror"));
    } else if (!strcmp(op,"rollback")) {
        assert(!ab_plan(&live,&cur,&next,"upgrade",1));
        strcpy(live.control,isolated[a]);
        live.id[0]='c';
        reject=1;
        assert(ab_fault(&live,&cur) && writes==1);
        reject=0;
        assert(!ab_fault(&live,&cur) && writes==2 && boots==2);
        assert(seed.serial==8 && !strcmp(seed.purpose,"repair"));
    } else if (!strcmp(op,"converge")) {
        t.source='a'+a;
        t.target='a'+1-a;
        strcpy(t.phase,"pending");
        strcpy(t.control,trial[1-a]);
        assert(!ab_txn_write(".",&t));
        reject=1;
        assert(ab_fault(&live,&cur));
        reject=0;
        assert(!ab_fault(&live,&cur) && !ab_fault(&live,&cur));
        assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"complete"));
        assert(!writes && !switches && !boots);
    } else if (!strcmp(op,"changed")) {
        t.config_sha256[0]='e';
        assert(!ab_txn_write(".",&t));
        live.control[8*(1-a)+3]='6';
        assert(!ab_fault(&live,&cur) && writes==1 && boots==1);
        assert(!strcmp(seed.purpose,"repair") && seed.config_sha256[0]=='c');
    } else if (!strcmp(op,"repair")) {
        live.control[8*(1-a)+3]='3';
        assert(ab_fault(&live,&cur) && !writes);
        live.control[8*(1-a)+3]='4';
        assert(!ab_fault(&live,&cur) && writes==1 && boots==1 && switches==2 && seed.serial==8);
        strcpy(live.control,isolated[a]);
        live.id[0]='c';
        assert(ab_resume(&live,&cur,t.batch));
        assert(ab_fault(&live,&cur) && ab_fault(&live,&cur));
        assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"failed") && writes==1);
    } else if (!strcmp(op,"program")) {
        fault=-1;
        assert(ab_plan(&live,&cur,&next,"upgrade",1));
        assert(writes==1 && switches==1 && !boots && access("media",F_OK));
        assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"failed"));
    } else if (!strcmp(op,"pending") || !strcmp(op,"bootstrap") || !strcmp(op,"pending-repair")) {
        if (!strcmp(op,"pending-repair")) strcpy(t.purpose,"repair");
        int first=!strcmp(op,"bootstrap");
        if (first) {
            strcpy(t.purpose,"bootstrap");
            strcpy(t.config_sha256,"RESET_HASH");
            strcpy(applied,t.config_sha256);
        }
        strcpy(t.phase,"pending");
        strcpy(t.control,trial[a]);
        strcpy(live.control,t.control);
        strcpy(live.state,"pending");
        assert(!ab_txn_write(".",&t));
        seconds=240;
        assert(ab_complete(&live,&cur) && !switches);
        seconds=239;
        reject=1;
        assert(ab_complete(&live,&cur) && !switches);
        reject=0;
        bad_seed=1;
        assert(ab_complete(&live,&cur) && !switches);
        bad_seed=0;
        assert(!ab_complete(&live,&cur) && switches==1 && !writes && !boots);
        assert(!ab_txn_read(".",&t) && !strcmp(t.phase,first?"await-return":"complete"));
    } else {
        t.source='a'+a;
        t.target='a'+1-a;
        strcpy(t.phase,op);
        strcpy(t.control,isolated[a]);
        strcpy(live.control,t.control);
        live.control[8*a+3]='1';
        assert(!ab_txn_write(".",&t));
        assert(ab_resume(&live,&cur,"wrong") && !switches);
        assert(!ab_resume(&live,&cur,t.batch));
        assert(boots==1 && writes==(unsigned)!strcmp(op,"writing"));
        if (!strcmp(op,"syncing")) {
            assert(!seed.serial && !ab_txn_read(".",&t));
            assert(t.boot_id[0]=='b');
        }
    }
    return 0;
}
"""


class Flow(unittest.TestCase):
    def test_target(self):
        import hashlib
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            folder = Path(tmp).resolve()
            cc, env = ubiprobe.toolchain()
            usr = image.TREE / "staging_dir" / install.TARGET / "usr"
            nand = HERE / "nand"
            source = (nand / "abflow.c").read_text()
            (folder / "abflow.c").write_text(source.replace("/tmp/rg500l-resident-state", "state"))
            code = HARNESS.replace("RESET_HASH", hashlib.sha256(b"reset\n").hexdigest())
            subprocess.run([cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror",
                            "-static", "-I", folder, "-I", nand, "-I", usr / "include",
                            nand / "abtxn.c", "-x", "c", "-", "-L", usr / "lib",
                            "-lmbedcrypto", "-Wl,--wrap=clock_gettime", "-o", folder / "flow"],
                           input=code.encode(), env=dict(env, TMPDIR=tmp), check=True)
            for slot in ("0", "1"):
                for action in ("upgrade", "repair", "program", "pending", "bootstrap", "pending-repair",
                               "writing", "syncing", "rollback", "converge",
                               "changed", "cancel", "replace", "factory", "resident"):
                    if slot == "1" and action in ("bootstrap", "resident"):
                        continue
                    with self.subTest(slot=slot, action=action):
                        subprocess.run(["qemu-aarch64", "./flow", slot, action],
                                       cwd=folder, check=True, timeout=5)
