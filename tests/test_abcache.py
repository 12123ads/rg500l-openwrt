"""Exercise the ARM64 cache with ephemeral signed files in a private tree."""
import os
import shutil
import subprocess
import unittest

from firmware import HERE, abbuild
from tests import test_abmanifest as fixtures


HARNESS = r"""
#include "abruntime.h"
#undef AB_STATE
#undef AB_DROP
#undef AB_KEY
#undef AB_CONFIG
#define AB_STATE "state"
#define AB_DROP "release"
#define AB_KEY "key.pub"
#define AB_CONFIG "./export"
#include "abcache.c"

int main(int argc,char **argv)
{
    if (argc!=2) return 2;
    char hash[65],batch[33];
    if (!strcmp(argv[1],"capture")) return ab_capture(hash)!=0;
    if (!strcmp(argv[1],"marker")) return ab_applied(batch,hash)!=0;
    if (!strcmp(argv[1],"freeze")) {
        struct ab_package p={.source=AB_DROP};
        if (ab_verify_open(AB_DROP,AB_KEY,&p.r,&p.f)) return 2;
        int rc=ab_incoming(&p);
        ab_close_payloads(&p.f);
        return rc!=0;
    }
    struct ab_release r={.serial=8};
    memset(r.batch,'b',32);
    memset(r.manifest_sha256,'d',64);
    memset(hash,'c',64);
    hash[64]=0;
    struct ab_live l={.serial=8,.id="11111111-0000-4abc-8888-000000000000",
                      .state="recovery",.control="0f0001000e060000"};
    strcpy(l.batch,r.batch);
    struct ab_txn t={.serial=8,.purpose="repair",.phase="complete",
                     .source='a',.target='b',.control="0e0001000f000100"};
    strcpy(t.batch,r.batch);
    strcpy(t.manifest_sha256,r.manifest_sha256);
    strcpy(t.config_sha256,hash);
    strcpy(t.boot_id,l.id);
    int upgrade=!strcmp(argv[1],"upgrade-seed");
    if (upgrade || !strcmp(argv[1],"seed") || !strcmp(argv[1],"standby")) {
        struct ab_package p={.source=upgrade?AB_DROP:AB_CURRENT};
        struct ab_release previous;
        if (ab_verify_open(p.source,AB_KEY,&p.r,&p.f) ||
            ab_verify_cached_manifest(AB_CURRENT,AB_KEY,&previous)) return 2;
        strcpy(l.batch,p.r.batch);
        strcpy(t.batch,p.r.batch);
        strcpy(t.manifest_sha256,p.r.manifest_sha256);
        int factory=p.r.version==2;
        l.serial=t.serial=p.r.serial;
        if (upgrade) {
            strcpy(t.purpose,"upgrade");
            strcpy(t.phase,"pending");
            strcpy(t.control,"0e0201000f030000");
        } else {
            strcpy(t.phase,factory?"standby":"pending");
            strcpy(t.control,factory?"0f0001000e000000":"0e0001000f050000");
        }
        int rc=(!factory && ab_receipt(&l,&p.r,hash)) || seed_package("state/seed",&p,&previous,&t);
        char state[2];
        if (!rc && (readlink("state/seed/.fs_state",state,2)!=1 || state[0]!='2')) rc=1;
        ab_close_payloads(&p.f);
        return rc;
    }
    if (!strcmp(argv[1],"source"))
        return ab_receipt(&l,&r,hash) || ab_txn_write(AB_STATE,&t);
    if (!strncmp(argv[1],"old-",4)) {
        strcpy(l.state,"confirmed");
        strcpy(l.control,"0f0101000e000100");
        if (strcmp(argv[1],"old-replay")) l.id[35]='1';
        if (!strcmp(argv[1],"old-unconfirmed")) l.control[13]='0';
        if (!strncmp(argv[1],"old-trial",9)) {
            strcpy(l.state,"pending");
            strcpy(l.control,"0f0600000e000100");
            if (!strcmp(argv[1],"old-trial-bad")) l.control[11]='1';
        }
        if (!strcmp(argv[1],"old-replace") && ab_receipt(&l,&r,hash)) return 2;
        return ab_peer_receipt(&l,&r,hash)!=0;
    }
    l.active=1;
    strcpy(l.state,"confirmed");
    strcpy(l.control,t.control);
    if (strcmp(argv[1],"replay")) l.id[35]='1';
    if (!strcmp(argv[1],"replace") && ab_receipt(&l,&r,hash)) return 2;
    return ab_peer_receipt(&l,&r,hash)!=0;
}
"""


class Cache(unittest.TestCase):
    target = False
    sign = fixtures.Manifest.sign

    @classmethod
    def setUpClass(cls):
        fixtures.Manifest.setUpClass.__func__(cls)
        cls.runner = cls.d / "cache"
        cls.state = cls.d / "state"
        (cls.d / "rg-ab").mkdir(0o700)
        source = (HERE / "nand/abcache.c").read_text().replace('"/tmp/', f'"{cls.d}/')
        (cls.d / "abcache.c").write_text(source)
        (cls.d / "cache.c").write_text(HARNESS)
        abbuild.program(cls.d, "cache", [cls.d / "cache.c", "abtxn.c", "abmanifest.c"],
                        flags=[f'-DAB_TEST_USIGN="{cls.d}/verify"'])

    def setUp(self):
        self.state.mkdir(0o700)
        self.addCleanup(shutil.rmtree, self.state)

    def check(self, action, success=True):
        result = subprocess.run(["qemu-aarch64", self.runner, action], cwd=self.d,
                                timeout=15, umask=0o077)
        self.assertEqual(result.returncode, 0 if success else 1)
        self.assertFalse(list(self.d.glob("rg-ab-cache.*")))

    def test_freeze(self):
        fixtures.Manifest.setUp(self)
        self.check("freeze")
        self.check("freeze", False)
        dest = self.state / "incoming"
        for leaf in self.tree.rglob("*"):
            if leaf.is_file():
                copy = dest / leaf.relative_to(self.tree)
                self.assertFalse(os.path.samefile(leaf, copy))
                self.assertEqual(leaf.read_bytes(), copy.read_bytes())
        self.assertEqual(list(self.state.iterdir()), [dest])

    def seed_export(self):
        seed = self.state / "seed"
        seed.mkdir(0o700)
        command = self.d / "export"
        command.write_text('#!/bin/sh\nset -e\nif [ "$1" = export ]; then '
                           '/bin/mkdir -m 700 "$2"; fi\necho ' + "c"*64 + "\n")
        command.chmod(0o700)
        return seed

    def test_factory_cache_and_seed(self):
        fixtures.Manifest.setUp(self)
        vendor = fixtures.VENDOR_INFO
        fixtures.put(self.tree / "vendor_info", vendor)
        produce = fixtures.Manifest.produce.__func__
        previous = produce(type(self), serial=10)
        self.sign(previous)
        current = self.state / "current"
        shutil.copytree(self.tree, current)
        files = {"MCF_OTA_2.img": b"mcf-two", "loader_ext-r12.img": b"new loader"}
        (self.tree / "payload").mkdir(0o700)
        for leaf, blob in files.items():
            fixtures.put(self.tree / "payload" / leaf, blob)
        self.sign(produce(type(self), serial=12, payloads=files))
        self.check("freeze")
        incoming = self.state / "incoming"
        self.assertEqual((incoming / "vendor_info").read_bytes(), vendor)
        shutil.rmtree(incoming)
        seed = self.seed_export()
        self.check("upgrade-seed")
        target = seed / "rg-ab"
        self.assertEqual((target / "previous/manifest.json").read_bytes(), previous)
        self.assertFalse((target / "previous/vendor_info").exists())
        self.assertEqual((target / "current/vendor_info").read_bytes(), vendor)
        # Boot the provisioned target and build the standby without the OTA.
        shutil.rmtree(self.tree / "payload")
        shutil.rmtree(current)
        (target / "current").rename(current)
        shutil.rmtree(seed)
        seed = self.seed_export()
        self.check("standby")
        state = seed / "rg-ab"
        self.assertFalse((state / "peer").exists())
        self.assertEqual({f.name for f in (state / "previous").iterdir()},
                         {"manifest.json", "manifest.sig"})
        cached = state / "current"
        self.assertEqual((cached / "vendor_info").read_bytes(), vendor)
        self.assertEqual({p.relative_to(cached) for p in cached.rglob("*")},
                         {p.relative_to(current) for p in current.rglob("*")})
        for leaf, blob in files.items():
            self.assertEqual((cached / "payload" / leaf).read_bytes(), blob)
            self.assertFalse(os.path.samefile(cached / "payload" / leaf, current / "payload" / leaf))

    def test_repair_seed(self):
        fixtures.Manifest.setUp(self)
        current = self.state / "current"
        shutil.copytree(self.tree, current)
        seed = self.seed_export()
        self.check("seed")
        state = seed / "rg-ab"
        self.assertEqual((state / "peer").read_bytes(), (self.state / "receipt").read_bytes())
        self.assertEqual({f.name for f in (state / "previous").iterdir()},
                         {"manifest.json", "manifest.sig"})
        self.assertEqual((state / "current/manifest.json").read_bytes(),
                         (current / "manifest.json").read_bytes())
        self.assertEqual((seed / "upper").stat().st_mode & 0o777, 0o755)
        self.assertFalse((state / "applied").exists())

    def test_restarted_source(self):
        self.check("source")
        self.check("old-replay", False)
        self.check("old-unconfirmed", False)
        self.check("old-confirmed")
        txn = self.state / "transaction.json"
        raw = txn.read_bytes()
        fixtures.put(txn, raw.replace(b'"complete"', b'"pending"'))
        self.check("old-confirmed")
        fixtures.put(txn, raw.replace(b'"complete"', b'"failed"'))
        self.check("old-confirmed", False)
        fixtures.put(txn, raw)
        self.check("old-replace")
        self.check("old-confirmed")
        (self.state / "receipt.previous").unlink()
        self.check("old-confirmed", False)

    def test_trial_receipt(self):
        self.check("source")
        self.check("old-trial", False)
        txn = self.state / "transaction.json"
        raw = txn.read_bytes()
        fixtures.put(txn, raw.replace(b"0e0001000f000100", b"0f0001000e000100"))
        self.check("old-trial")
        self.check("old-trial-bad", False)
        fixtures.put(txn, raw.replace(b'"complete"', b'"pending"').replace(
            b"0e0001000f000100", b"0e0001000f050000"))
        self.check("old-trial")
        (self.state / "receipt").unlink()
        self.check("old-trial", False)

    def test_receipts(self):
        self.check("source")
        peer = self.state / "peer"
        (self.state / "receipt").rename(peer)
        self.check("replay", False)
        self.check("replace")
        raw = peer.read_bytes()
        for n in (0, 2, 39, 72, 137, 201):
            fixtures.put(peer, raw[:n] + b"f" + raw[n+1:])
            self.check("peer", False)

    def test_marker(self):
        marker = self.state / "applied"
        valid = b"b"*32 + b" " + b"c"*64 + b"\n"
        for data in (valid, valid[:-1], valid+b"\n", valid.upper()):
            fixtures.put(marker, data)
            self.check("marker", data == valid)
        marker.chmod(0o644)
        self.check("marker", False)

    def test_export(self):
        command = self.d / "export"
        for extra in ("", "echo", "exit 1"):
            command.write_text('#!/bin/sh\n/bin/mkdir -m 700 "$2" || exit 1\necho ' +
                               "b"*64 + "\n" + extra + "\n")
            command.chmod(0o700)
            self.check("capture", not extra)
