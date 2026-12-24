"""Use the real target parser with no device files."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, image, upgrade

HARNESS = r"""
#include "abtxn.h"
#include <stdio.h>
#include <string.h>
int main(int argc, char **argv)
{
    struct ab_release r={.serial=12,.version=2};
    memset(r.batch,'b',32);
    memset(r.manifest_sha256,'e',64);
    struct ab_txn t;
    if (argc!=6 || ab_txn_read(argv[1],&t)) return 1;
    r.version=argv[5][0]-'0';
    const char *mode=ab_seed_mode(&t,&r,argv[2][0],argv[3],argv[4]);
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
        cc, env = image.toolchain()
        usr = image.TREE / "staging_dir" / image.TARGET / "usr"
        subprocess.run([cc, "-std=gnu11", "-Wall", "-Werror", "-Wextra", "-static",
                        "-I", HERE / "nand", "-I", usr / "include", HERE / "nand/abtxn.c",
                        "-x", "c", "-", "-L", usr / "lib", "-lmbedcrypto", "-o", cls.runner],
                       input=HARNESS.encode(), env=dict(env, TMPDIR=str(cls.folder)), check=True)
        cls.path = cls.folder / "transaction.json"
        cls.reset = hashlib.sha256(b"reset\n").hexdigest()
        cls.id0, cls.id1 = ("11111111-0000-4abc-8888-00000000000" + i for i in "01")

    def restore(self, mode, *, slot="a", now=None, record=None,
                transform=None, perm=0o600, version=2, **kwargs):
        ctrl = "0f0300000e000100" if slot == "a" else "0e0001000f030000"
        t = dict(serial=12, batch="b"*32, purpose="upgrade", phase="pending",
                 source="b" if slot=="a" else "a", target=slot, control=ctrl,
                 boot_id=self.id0, config_sha256=self.reset, manifest_sha256="e"*64)
        t.update(kwargs)
        raw = (json.dumps(t, separators=(",", ":"), sort_keys=True)+"\n").encode()
        if transform:
            raw = transform(raw)
        upgrade.put(self.path, raw, perm)
        before = self.path.stat().st_ino
        result = subprocess.run(["qemu-aarch64", self.runner, self.folder, slot, now or self.id1,
                                 record or ctrl, str(version)], capture_output=True, timeout=5)
        self.assertEqual(result.returncode==0, mode is not None, result.stderr)
        self.assertEqual(result.stdout, (mode+"\n").encode() if mode else b"")
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(self.path.stat().st_ino==before, mode is None)
    def test_binding(self):
        for difference in [dict(now=self.id0), dict(record="0f0700000e000100"),
                           dict(purpose="bootstrap"), dict(purpose="resident-a"), dict(version=1),
                           dict(phase="complete"), dict(serial=9), dict(batch="d"*32),
                           dict(manifest_sha256="3"*64), dict(target="b"), dict(perm=0o644)]:
            with self.subTest(change=difference):
                self.restore(None, **difference)


    def test_factory_seed(self):
        for slot in "ab":
            def order(active, peer):
                return active + peer if slot == "a" else peer + active

            base = dict(slot=slot, version=2, serial=12, config_sha256="c"*64)
            upgrade = dict(base, purpose="upgrade", control=order("0f030000", "0e020100"))
            self.restore("keep", **upgrade, record=order("0f040000", "0e020100"))
            self.restore("keep", **upgrade, record=order("0f060000", "0e000100"))
            self.restore("keep", **upgrade, record=order("0f010000", "0e000100"))
            for peer in ("0e020102", "0e020104", "0e020101"):
                self.restore(None, **upgrade, record=order("0f040000", peer))
            self.restore(None, **upgrade, record=order("0f000100", "0e020100"))
            standby = dict(base, purpose="mirror", phase="standby",
                           control=order("0e000100", "0f000100"))
            self.restore("keep", **standby, record=order("0f010100", "0e060000"))
            self.restore(None, **standby, record=order("0e000100", "0f000100"))
            self.restore(None, **standby, record=order("0f010100", "0e060000"), now=self.id0)

    def test_malformed(self):
        for transform in (lambda d: d[:-1], lambda d: d + b"\0", lambda d: d.replace(b":12,", b":08,"),
                          lambda d: d.replace(b":12,", b":2147483648,"),
                          lambda d: b'{"source":"a",' + d[1:]):
            self.restore(None, transform=transform)
