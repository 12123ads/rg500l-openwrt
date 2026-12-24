"""Run the target flow and transaction codec against an in-memory controller."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, image


HARNESS = r"""
#include "abruntime.h"
#undef AB_STATE
#define AB_STATE "."
#include "abflow.c"
#include <assert.h>
#include <stdlib.h>

static const char *const good[]={"0f0001000e000100","0e0001000f000100"};
static struct ab_live live;
static struct ab_package cur, incoming;
static struct ab_txn t, seed;
static unsigned writes, switches, boots, mask;
static int stop_component=-1, fail_confirmation;
static unsigned programmed[16];
static char applied[65];
int ab_live_read(struct ab_live *l){ *l=live; return 0; }
int ab_applied(char b[33],char d[65])
{ strcpy(b,live.batch); strcpy(d,applied); return 0; }
int ab_capture(char out[65]){ memset(out,'c',64); out[64]=0; return 0; }
int ab_load(const char *path,struct ab_package *p)
{
    assert(!strcmp(path,AB_CURRENT));
    *p=!strcmp(live.batch,incoming.r.batch)?incoming:cur;
    return 0;
}
void ab_close_payloads(struct ab_payloads *p){ assert(p); }
int ab_prepare_io(const struct ab_live *l,const struct ab_release *r,int sync_peer,unsigned *m)
{
    assert(l && r && (!sync_peer || (l->serial==r->serial && !strcmp(l->batch,r->batch))));
    *m=mask;
    return 0;
}
int ab_stage(const struct ab_package *p,const struct ab_release *r,
             const struct ab_txn *s,char path[256],char hash[65])
{
    assert(ab_txn_matches(s,&p->r) && r);
    assert(p->r.version==2 && ab_factory_seed(s));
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
    assert(ab_plan(&live,&cur,&next,"upgrade",1) && !switches);
    mask=0xffff;
    assert(!ab_plan(&live,&cur,&next,"upgrade",0) && !writes);
    stop_component=4;
    assert(ab_plan(&live,&cur,&next,"upgrade",1) && !boots);
    assert(live.control[self+5]=='1' && live.control[self+7]=='2' && live.control[peer+5]=='0');
    assert(!ab_txn_read(".",&t) && t.serial==10 && !strcmp(t.phase,"complete"));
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
    assert(ab_seed_mode(&seed,&next.r,seed.target,live.id,live.control));
    assert(ab_plan(&live,&next,&next,"upgrade",1) && writes==2);
    mask=0xfffe;
    assert(ab_plan(&live,&next,&next,"mirror",1) && writes==2 && !memcmp(live.control+peer,"0f000000",8));
    mask=0xffff;
    stop_component=6;
    assert(ab_plan(&live,&next,&next,"mirror",1) && writes==3 && boots==1);
    assert(!memcmp(live.control+peer,"0f000000",8) && !memcmp(live.control+self,"0e020100",8));
    assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"pending"));
    stop_component=-1;
    live.id[0]='f';
    live.control[peer+3]='1';
    fail_confirmation=1;
    assert(ab_plan(&live,&next,&next,"mirror",1) && writes==4 && boots==1);
    assert(live.control[peer+5]=='0' && live.control[self+3]=='0');
    assert(!ab_txn_read(".",&t) && !strcmp(t.phase,"complete"));
    /* The successful copy is recorded, but misc still requires a fresh S99 sync. */
    fail_confirmation=0;
    live.id[0]='1';
    live.control[peer+3]='1';
    assert(!ab_plan(&live,&next,&next,"mirror",1) && writes==5 && boots==1);
    assert(!strcmp(live.control,good[1-a]) && !strcmp(seed.phase,"standby"));
    assert(ab_seed_mode(&seed,&next.r,'a'+a,"22222222-2222-4222-8222-222222222222",good[a]));
    for (unsigned i=0;i<16;i++) assert(programmed[i]==3u+(i<4)+(i<6));
    live.control[self+3]='3';
    assert(ab_plan(&live,&next,&next,"repair",1) && writes==5);
    live.control[self+3]='4';
    live.control[self+5]='0';
    live.control[peer+3]='2';
    strcpy(live.state,"recovery");
    assert(!ab_plan(&live,&next,&next,"repair",1) && writes==6 && boots==1);
    assert(!memcmp(live.control+peer,"0f000100",8) && !memcmp(live.control+self,"0e000000",8));
    assert(!ab_plan(&live,&next,&next,"upgrade",0) && writes==6 && boots==1);
}

int main(int argc,char **argv)
{
    assert(argc==2);
    unsigned a=atoi(argv[1]);
    live.active=a;
    mask=0x7000;
    cur.r.version=1;
    live.serial=cur.r.serial=t.serial=10;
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
    assert(ab_plan(&live,&cur,&cur,"upgrade",1) && !switches && !writes);
    factory(a);
    return 0;
}
"""


class Flow(unittest.TestCase):
    def test_target(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            folder = Path(tmp).resolve()
            cc, env = image.toolchain()
            usr = image.TREE / "staging_dir" / image.TARGET / "usr"
            nand = HERE / "nand"
            source = (nand / "abflow.c").read_text()
            (folder / "abflow.c").write_text(source.replace("/tmp/rg500l-resident-state", "state"))
            subprocess.run([cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror",
                            "-static", "-I", folder, "-I", nand, "-I", usr / "include",
                            nand / "abtxn.c", "-x", "c", "-", "-L", usr / "lib",
                            "-lmbedcrypto", "-o", folder / "flow"],
                           input=HARNESS.encode(), env=dict(env, TMPDIR=tmp), check=True)
            for slot in ("0", "1"):
                with self.subTest(slot=slot):
                    subprocess.run(["qemu-aarch64", "./flow", slot], cwd=folder, check=True, timeout=5)
