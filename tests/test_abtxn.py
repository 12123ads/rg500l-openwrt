"""Use the real target parser with no device files."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, image, ubiprobe
from firmware.full import install

HARNESS = r"""
#include "abtxn.h"
#include <stdio.h>
#include <string.h>
int main(int argc, char **argv)
{
    struct ab_release r={.serial=8};
    memset(r.batch,'b',32);
    memset(r.manifest_sha256,'e',64);
    struct ab_txn t;
    if (argc!=7 || ab_txn_read(argv[1],&t))
        return 1;
    if (argv[6][0]=='2' || argv[6][0]=='3') {
        r.serial=argv[6][0]=='3'?13:12;
        r.version=2;
    }
    const char *mode=ab_seed_mode(&t,&r,argv[2][0],argv[3],argv[4],argv[5][0]=='1');
    if (!mode)
        return 2;
    if (ab_txn_write(argv[1],&t))
        return 3;
    puts(mode);
    return 0;
}
"""


class Transaction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(dir=WORK)
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        cls.runner = cls.folder / "reader"
        cc, env = ubiprobe.toolchain()
        usr = image.TREE / "staging_dir" / install.TARGET / "usr"
        subprocess.run([cc, "-std=gnu11", "-Wall", "-Werror", "-Wextra", "-static",
                        "-I", HERE / "nand", "-I", usr / "include", HERE / "nand/abtxn.c",
                        "-x", "c", "-", "-L", usr / "lib", "-lmbedcrypto", "-o", cls.runner],
                       input=HARNESS.encode(), env=dict(env, TMPDIR=str(cls.folder)), check=True)
        cls.path = cls.folder / "transaction.json"
        cls.reset = hashlib.sha256(b"reset\n").hexdigest()
        cls.id0, cls.id1 = ("11111111-0000-4abc-8888-00000000000" + i for i in "01")

    def restore(self, mode, *, slot="a", rollback=False, now=None, record=None,
                transform=None, perm=0o600, version=1, **kwargs):
        ctrl = "0f0500000e000100" if slot == "a" else "0e0001000f050000"
        t = dict(serial=8, batch="b"*32, purpose="bootstrap", phase="pending",
                 source="b" if slot=="a" else "a", target=slot, control=ctrl,
                 boot_id=self.id0, config_sha256=self.reset, manifest_sha256="e"*64)
        t.update(kwargs)
        raw = (json.dumps(t, separators=(",", ":"), sort_keys=True)+"\n").encode()
        if transform:
            raw = transform(raw)
        install.put(self.path, raw, perm)
        before = self.path.stat().st_ino
        result = subprocess.run(["qemu-aarch64", self.runner, self.folder, slot, now or self.id1,
                                 record or ctrl, str(int(rollback)), str(version)], capture_output=True, timeout=5)
        self.assertEqual(result.returncode==0, mode is not None, result.stderr)
        self.assertEqual(result.stdout, (mode+"\n").encode() if mode else b"")
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(self.path.stat().st_ino==before, mode is None)

    def test_binding(self):
        self.restore("reset", record="0f0600000e000100")
        self.restore("reset", purpose="rollback-test", rollback=True)
        for difference in [dict(now=self.id0), dict(record="0f0400000e000100"),
                           dict(slot="b"), dict(purpose="rollback-test"), dict(rollback=True),
                           dict(phase="complete"), dict(serial=9), dict(batch="d"*32),
                           dict(manifest_sha256="3"*64), dict(target="b"), dict(perm=0o644)]:
            with self.subTest(change=difference):
                self.restore(None, **difference)

    def test_keep(self):
        for slot in "ab":
            for purpose in ("upgrade", "repair", "mirror"):
                self.restore("keep", slot=slot, purpose=purpose, config_sha256="a"*64)
                self.restore(None, slot=slot, purpose=purpose)
        self.restore(None, purpose="bootstrap", config_sha256="a"*64)

    def test_factory_seed(self):
        for slot in "ab":
            def order(active, peer):
                return active + peer if slot == "a" else peer + active

            base = dict(slot=slot, version=2, serial=12, config_sha256="c"*64)
            upgrade = dict(base, purpose="upgrade", control=order("0f030000", "0e020100"))
            self.restore("keep", **upgrade, record=order("0f040000", "0e020100"))
            self.restore("keep", **upgrade, record=order("0f010000", "0e000100"))
            for peer in ("0e020102", "0e020104", "0e020101"):
                self.restore(None, **upgrade, record=order("0f040000", peer))
            self.restore(None, **upgrade, record=order("0f000100", "0e020100"))
            standby = dict(base, purpose="mirror", phase="standby",
                           control=order("0e000100", "0f000100"))
            self.restore("keep", **standby, record=order("0f010100", "0e060000"))
            self.restore(None, **standby, record=order("0e000100", "0f000100"))
            self.restore(None, **standby, record=order("0f010100", "0e060000"), now=self.id0)

    def test_field_reset(self):
        base = dict(purpose="resident-a", serial=13, version=3)
        self.restore("reset", **base)
        self.restore("reset", **base, record="0f0600000e000100")
        for change in (dict(record="0f0400000e000100"), dict(slot="b"), dict(now=self.id0),
                       dict(config_sha256="0" * 64), dict(phase="standby"), dict(version=2),
                       dict(record="0f0600000e010100"), dict(record="0f0001000e000100")):
            with self.subTest(change=change):
                self.restore(None, **(base | change))

    def test_malformed(self):
        for transform in (lambda d: d[:-1], lambda d: d + b"\0", lambda d: d.replace(b":8,", b":08,"),
                          lambda d: d.replace(b":8,", b":2147483648,"),
                          lambda d: b'{"source":"a",' + d[1:]):
            self.restore(None, transform=transform)


class Manager(unittest.TestCase):
    """Run the actual v2 reconcile and show the unprotected repair path.

    This is the behaviour the 6.18.55 line (XZH/stock) suppresses on B with
    its stockrollback wrapper; kept here because the manager under test lives
    in firmware/nand/.
    """

    def test_unprotected_reconcile_repairs_a(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            folder = Path(tmp)
            try:
                cc, env = ubiprobe.toolchain()
            except (OSError, ValueError):
                self.skipTest("requires the OpenWrt target toolchain")
            usr = image.TREE / "staging_dir" / install.TARGET / "usr"
            if not usr.is_dir():
                self.skipTest("requires the OpenWrt target staging tree")
            env["TMPDIR"] = tmp
            source = r'''
#define _GNU_SOURCE
#include "abruntime.h"
#undef AB_STATE
#define AB_STATE "."
#define main device_entry
#include "abmanager.c"
#undef main
#include <assert.h>

static struct ab_live saved;
static unsigned repairs, calls;

int ab_control(const struct ab_live *l,const char *next) { (void)l; (void)next; calls++; return -1; }
int ab_factory_control(const struct ab_live *l,const char *next) { (void)l; (void)next; calls++; return -1; }
int ab_live_read(struct ab_live *l) { *l=saved; return 0; }
int ab_restart(void) { calls++; return 0; }
int ab_services(const struct ab_live *l) { (void)l; return 0; }
int ab_complete(const struct ab_live *l,const struct ab_package *p) { (void)l; (void)p; calls++; return 0; }
int ab_fault(const struct ab_live *l,const struct ab_package *p) { (void)l; (void)p; repairs++; return 0; }
int ab_peer_receipt(const struct ab_live *l,const struct ab_release *r,const char *h)
{ (void)l; (void)r; (void)h; return 0; }
int ab_load(const char *path,struct ab_package *p) { (void)path; (void)p; return -1; }
void ab_close_payloads(struct ab_payloads *p) { (void)p; }
int ab_check_endc(const char *s) { (void)s; return 0; }

int main(void)
{
    struct ab_package p={0};
    struct ab_txn t={0};
    p.r.version=2;
    p.r.serial=13;
    saved.active=1;
    saved.serial=13;
    strcpy(saved.state,"confirmed");
    strcpy(saved.control,"0e0600000f000100");
    assert(ab_factory_slots(saved.control,'b'));
    assert(!reconcile(&saved,&p,&t));
    assert(repairs==1 && calls==0);
    return 0;
}
'''
            binary = folder / "manager"
            subprocess.run([cc, "-std=gnu11", "-Os", "-Werror", "-Wall", "-Wextra",
                            "-static", "-ffunction-sections", "-Wl,--gc-sections",
                            "-I", HERE / "nand", "-I", usr / "include",
                            "-x", "c", "-", HERE / "nand/abtxn.c",
                            "-L", usr / "lib", "-lmbedcrypto", "-o", binary],
                           cwd=folder, env=env, input=source, text=True,
                           check=True, timeout=60)
            subprocess.run(["qemu-aarch64", binary], cwd=folder, check=True, timeout=10)
