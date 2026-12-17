"""Exercise the real timeout dispatcher without accessing any MTD device."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, ubiprobe


class Expiry(unittest.TestCase):
    def test_no_overlay(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            cc, env = ubiprobe.toolchain()
            program = r"""
#define _GNU_SOURCE
#include "abruntime.h"
#undef AB_STATE
#define AB_STATE "./state"
#define main device_main
#include "abmanager.c"
#undef main
#include <assert.h>
static struct ab_live actual;
static int stop,writes,reboots;
int ab_control(const struct ab_live *l,const char *next) {
    assert(!strcmp(l->control,actual.control));
    writes++;
    if (stop==1) return -1;
    strcpy(actual.control,next);
    return 0;
}
int ab_live_read(struct ab_live *l) {
    *l=actual;
    if (stop==2) l->id[0]='b';
    return 0;
}
int ab_restart(void) { reboots++; return 0; }
int main(void) {
    for (unsigned i=0;i<2;i++) for (unsigned n=5;n<=6;n++) {
        struct ab_live l={.active=i,.uptime=300,.state="pending",
            .id="11111111-0000-4abc-8888-000000000001"};
        strcpy(l.control,i?"0e0001000f050000":"0f0500000e000100");
        l.control[8*i+3]='0'+n;
        writes=reboots=0;
        actual=l;
        assert(!symlink("missing","state"));
        assert(expired(&l,l.id,l.control) && !writes && !reboots);
        assert(!unlink("state"));
        assert(!mkdir("state",0700) && !mkdir("state/expired",0700));
        assert(expired(&l,l.id,l.control) && !writes && !reboots);
        assert(!rmdir("state/expired") && !rmdir("state"));
        for (stop=0;stop<=2;stop++) {
            writes=reboots=0;
            actual=l;
            int rc=expired(&l,l.id,l.control);
            assert((rc==0)==(!stop) && writes==1 && reboots==(!stop));
            if (!stop) {
                assert(!strcmp(actual.control,i?"0f0001000e060000":"0e0600000f000100"));
                assert(expired(&actual,l.id,l.control) && writes==1 && reboots==1);
            }
        }
    }
    return 0;
}
"""
            subprocess.run([cc, "-Os", "-static", "-Wall", "-Wextra", "-Werror",
                            "-ffunction-sections", "-Wl,--gc-sections", "-I", HERE / "nand",
                            "-x", "c", "-", "-o", "expiry"], cwd=tmp, text=True, input=program,
                           env=dict(env, TMPDIR=tmp), check=True, timeout=30)
            subprocess.run(["qemu-aarch64", "./expiry"], cwd=tmp, check=True, timeout=10)
