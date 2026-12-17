import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kernel import trial
from firmware import abdiff, abrelease, abupdate, install, mtdpolicy, upgrade


def digest(value):
    return hashlib.sha256(str(value).encode()).hexdigest()


class Differences(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(dir=Path("work/firmware").absolute())
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        cls.public = cls.folder / "audit.pub"
        cls.secret = cls.folder / "audit.key"
        subprocess.run([upgrade.USIGN, "-G", "-s", cls.secret, "-p", cls.public], check=True)
        pairs = abrelease.slot_pairs()
        # Only the baseline hashes can come from the real capture. The audit
        # key, observed states and recovery receipts are always test-only.
        if backup := os.environ.get("RG_AB_BACKUP"):
            cls.pins = abdiff.snapshot(Path(backup))
        else:
            cls.pins = {b: digest(b) for _, b in pairs.values()}
            cls.pins.update({25: cls.pins[38], 43: cls.pins[44]})
        cls.config = digest("config")
        cls.state = {}
        cls.slots = {}
        geo = mtdpolicy.geometry()
        for slot in "ab":
            (cls.folder / slot).mkdir(mode=0o700)
            regions = []
            for name, pair in pairs.items():
                n, b = pair[slot == "b"], pair[1]
                label, offset, capacity = geo[n]
                kind = "pinned"
                sha = cls.state[n] = cls.pins[b]
                length = capacity
                if name in abrelease.SYSTEM:
                    kind = "system"
                    name = abrelease.SYSTEM[name]
                    data = label.encode()
                    path = cls.folder / slot / name
                    path.write_bytes(data)
                    path.chmod(0o600)
                    length = len(data)
                    sha = digest(label)
                    cls.state[n] = ((digest(slot), cls.config) if name == upgrade.ROOT else
                                    install.padded_digest(data, capacity))
                regions.append(dict(label=label, mtd=n, offset=offset, capacity=capacity,
                                    length=length, sha256=sha, name=name, kind=kind))
            cls.slots[slot] = dict(regions=regions, root_sha256=digest(slot))

    def setUp(self):
        self.manifest = dict(format="rg500l-ab256-release-v1", serial=9, batch="a"*32,
                             board=upgrade.BOARD, target=upgrade.TARGET,
                             layout=mtdpolicy.AB256_SHA256, slots=self.slots)
        self.previous = self.state.copy()
        self.actual = self.state.copy()
        self.recovery = {}

    def change(self, n, value):
        self.previous[n] = self.actual[n] = value
        self.recovery[n] = digest(("receipt", n))

    def compare(self, purpose="upgrade", active="a", signature=None):
        msg = abdiff.audit_message(self.manifest, active, self.previous, self.config,
                                   purpose, self.recovery)
        if signature is None:
            signature = upgrade.sign(msg, self.secret)
        with patch.object(abdiff, "snapshot", return_value=self.pins):
            return abdiff.plan(self.manifest, active, self.actual, folder=self.folder,
                               backup=self.folder, previous=self.previous, config=self.config,
                               purpose=purpose, recovery=self.recovery, signature=signature,
                               public=self.public)

    def refused(self, *args, **kwargs):
        result = self.compare(*args, **kwargs)
        self.assertTrue(result.blocked)
        self.assertEqual((result.writes, result.service), ((), ()))

    def test_padding_and_single_change(self):
        self.assertEqual(self.compare(), abdiff.Plan((), 16))
        self.change(40, digest("previous boot"))
        self.assertEqual(self.compare(), abdiff.Plan((40,), 15))
        self.actual[41] = digest("rootfs_sig_b")
        self.refused()

    def test_root_and_order(self):
        self.change(29, (digest("a"), digest("old config")))
        self.assertEqual(self.compare(active="b"), abdiff.Plan((29,), 15))
        self.change(28, digest("old sig"))
        self.change(27, digest("old boot"))
        self.assertEqual(self.compare(active="b"), abdiff.Plan((29, 28, 27), 13))
        self.actual[29] = digest("rootfs_a")
        self.refused(active="b")

    def test_prior_release_and_unauthorized(self):
        self.previous[27] = self.actual[27] = digest("accepted A")
        self.change(41, digest("prior signature"))
        self.assertEqual(self.compare(), abdiff.Plan((41,), 14))
        self.refused(signature=True)
        self.refused(signature=b"bad")
        self.recovery.clear()
        self.refused()
        del self.actual[10]
        self.refused()

    def test_service_only(self):
        self.change(35, digest("prior med"))
        self.refused()
        self.assertEqual(self.compare("service-plan"), abdiff.Plan((), 15, (), (35,)))
        self.change(12, digest("prior mcf"))
        self.refused("service-plan")
        self.setUp()
        self.change(22, digest("prior A med"))
        self.refused("service-plan", "b")

    def test_preserve_b(self):
        self.change(40, self.pins[40])
        self.change(41, self.pins[41])
        self.change(42, (trial.B_VOLUME, digest("legacy config")))
        self.refused()
        self.assertEqual(self.compare("mirror-b"), abdiff.Plan((42, 41, 40), 13))
        self.actual[27] = digest("unknown")
        self.refused("mirror-b")

    def test_repair_requires_current_source(self):
        for active, source, target in (("a", 27, 40), ("b", 40, 27)):
            with self.subTest(active=active):
                self.setUp()
                self.assertEqual(self.compare("repair", active), abdiff.Plan((), 16))
                self.change(target, digest("failed boot"))
                self.assertEqual(self.compare("repair", active), abdiff.Plan((target,), 15))
                self.previous[source] = self.actual[source] = digest("other release")
                self.refused("repair", active)
                self.assertEqual(self.compare("upgrade", active), abdiff.Plan((target,), 15))
                self.recovery[source] = digest("wrong side")
                self.refused("upgrade", active)

    def test_bootstrap_requires_intact_original_b(self):
        self.previous[40] = self.actual[40] = self.pins[40]
        self.previous[41] = self.actual[41] = self.pins[41]
        self.change(29, (abupdate.A_VOLUME, digest("legacy config")))
        self.refused("bootstrap", "b")
        self.previous[42] = self.actual[42] = (trial.B_VOLUME, digest("legacy B"))
        self.assertEqual(self.compare("bootstrap", "b"), abdiff.Plan((29,), 13))
        self.refused("upgrade", "b")
        self.actual[41] = digest("unknown signature")
        self.refused("bootstrap", "b")

    def test_partial_legacy_and_cross_slot(self):
        self.previous[29] = self.actual[29] = (abupdate.A_VOLUME, self.config)
        self.change(40, digest("prior B"))
        self.refused()
        self.setUp()
        self.change(41, self.pins[41])
        for purpose in ("mirror-b", "upgrade", "repair", "service-plan"):
            self.refused(purpose)
        self.change(41, self.state[41])
        self.change(42, (abupdate.A_VOLUME, self.config))
        self.refused()
        self.change(42, (self.state[29][0], digest("different config")))
        self.refused()
        self.change(42, (digest("same old root"), self.config))
        self.previous[29] = self.actual[29] = (digest("same old root"), digest("other"))
        self.refused()

    def test_offline_service_order_and_atomic_refusal(self):
        for n in (38, 44, 35, 40):
            self.change(n, digest(("prior", n)))
        self.assertEqual(self.compare("service-plan"), abdiff.Plan((), 12, (), (35, 44, 38)))
        self.refused("upgrade")
        del self.recovery[44]
        self.refused("service-plan")
        self.setUp()
        self.change(25, digest("prior LK"))
        self.change(43, digest("prior loader"))
        self.assertEqual(self.compare("service-plan", "b"), abdiff.Plan((), 14, (), (43, 25)))
        self.actual[38] = digest("unknown active LK")
        self.refused("service-plan", "b")

    def test_signed_scope(self):
        self.change(40, digest("prior"))
        message = abdiff.audit_message(self.manifest, "a", self.previous, self.config,
                                       "upgrade", self.recovery)
        signature = upgrade.sign(message, self.secret)
        self.assertEqual(self.compare(signature=signature), abdiff.Plan((40,), 15))
        self.refused("repair", signature=signature)
        for table, key, value in ((self.manifest, "batch", "b"*32),
                                  (self.recovery, 40, digest("replacement receipt")),
                                  (self.previous, 40, self.state[40])):
            with patch.dict(table, {key: value}):
                self.refused(signature=signature)

    def test_foreign_or_replaced_source(self):
        self.change(40, digest("prior"))
        with patch.dict(self.slots["a"]["regions"][0], sha256=digest("foreign")):
            self.refused()
        path = self.folder / "b" / upgrade.BOOT
        original = path.read_bytes()
        try:
            path.write_bytes((self.folder / "a" / upgrade.BOOT).read_bytes())
            self.refused()
            path.write_bytes(original)
            path.chmod(0o644)
            self.refused()
        finally:
            path.write_bytes(original)
            path.chmod(0o600)

    def test_wrong_slot_and_geometry(self):
        self.change(40, self.state[27])
        self.refused()
        self.change(40, digest("prior boot"))
        for pos, wrong in ((0, 13), (15, 43)):
            with patch.dict(self.slots["b"]["regions"][pos], mtd=wrong):
                self.refused()
