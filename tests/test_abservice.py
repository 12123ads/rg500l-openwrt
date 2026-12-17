import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from firmware import abdiff, abservice, upgrade


class Service(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path("work/firmware").absolute())
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        run = self.folder / "run"
        run.mkdir(mode=0o700)
        self.ctx = SimpleNamespace(run=run, port="1-1.4", public=self.folder / "release.pub",
                                   pin="1"*64, accepted=run / "boot-verified.img",
                                   old_b=self.folder / "original-b-ab256")
        self.sample = dict(port=self.ctx.port, handshake="brom", operation="read-pmt-misc",
                           da_reboot_ack=True, control="0f0101000e000100", misc_sha256="2"*64)

    def test_read_is_not_authorization(self):
        self.ctx.accepted.write_bytes(b"other boot")
        result = abservice.inspect(self.ctx, self.sample)
        self.assertFalse(result["boot_a_restore"])
        self.assertFalse(result["boot_a_single"])
        self.assertFalse(result["independent_restore"])
        for reason in ("serial 6", "ab-a-repair", "original-b-ab256", "single-region"):
            self.assertIn(reason, json.dumps(result))
        for key in ("qualified", "service", "tasks", "combinations"):
            self.assertEqual(result[key], [])

    def test_control(self):
        self.assertEqual(abservice._sample(self.sample), "a")
        self.assertEqual(abservice._sample(dict(self.sample, control="0e0001000f020100")), "b")
        for change in (dict(port="1-2"), dict(misc_sha256="bad"), dict(da_reboot_ack=1),
                       dict(operation="write-record"), dict(control="0f0301000e000100"),
                       dict(control="0e0001000f050000"), dict(handshake="unknown")):
            with self.assertRaises(ValueError):
                abservice._sample(dict(self.sample, **change))

    def test_group_does_not_authorize_individual_targets(self):
        host = self.folder / "25.host"
        host.write_text("""[00000001] [01:02:03:0] [Tid0x1] [info] create new hsession 1
[Tid0x1] [info] Device friendly name: /dev/ttyACM0
[Tid0x1] [info] brom connection. not preloader.
<command>CMD:GET-HW-INFO</command>
<command>CMD:WRITE-PARTITIONS</command>
<pt name="rootfs_a">/package/root.squashfs</pt>
<pt name="boot_a">/package/boot-verified.img</pt>
<pt name="lk_a">/package/lk-verified.img</pt>
<command>CMD:REBOOT</command>
""")
        console = self.folder / "25.console"
        console.write_text("""[2026-01-01 01:02:03.0] [0x1] [info] Manifest:
scan device succeed, symbolic_link: COM:///dev/ttyACM0@/dev/ttyACM0@1-1.4
connect brom successed.
enter DA mode successed.
CMD:GET-HW-INFO command execute successed.
CMD:WRITE-PARTITIONS command execute successed.
CMD:REBOOT command execute successed.
""")
        self.assertEqual(abservice._trace(console.read_bytes(), host.read_bytes(), (29, 27, 25)),
                         "brom")
        with self.assertRaises(ValueError):
            abservice._receipt(self.folder, 25, "3"*64)
        host.write_text("".join(line for line in host.read_text().splitlines(True)
                                if "rootfs_a" not in line and "boot_a" not in line))
        self.assertNotEqual(abservice._receipt(self.folder, 25, "3"*64),
                            abservice._receipt(self.folder, 25, "4"*64))
        host.write_text(host.read_text() + '<pt name="misc">/package/misc</pt>')
        with self.assertRaises(ValueError):
            abservice._receipt(self.folder, 25, "3"*64)
        for n in (3, 27, 28, 29, 40, 49, "25"):
            with self.assertRaises(ValueError):
                abservice._receipt(self.folder, n, "3"*64)

    def test_release_key_cannot_self_authorize(self):
        directory = self.ctx.run / "evidence"
        directory.mkdir(mode=0o700)
        secret = self.folder / "test.key"
        subprocess.run([upgrade.USIGN, "-G", "-s", secret, "-p", self.ctx.public], check=True)
        (self.folder / "audit.pub").write_bytes(self.ctx.public.read_bytes())
        raw = abdiff._canonical(dict(sample=self.sample))
        (directory / "field.json").write_bytes(raw)
        (directory / "field.sig").write_bytes(upgrade.sign(raw, secret))
        with self.assertRaisesRegex(ValueError, "independent auditor"):
            abservice._differences(self.ctx, self.sample)

    def test_incomplete_or_retargeted_measurements(self):
        state = {"25": "a"*64, "29": ["b"*64, "c"*64]}
        self.assertEqual(abservice._table(state, {25, 29})[29], tuple(state["29"]))
        for bad in ({"25": "a"*64}, {**state, "3": "d"*64}, {**state, "29": "b"*64}):
            with self.assertRaises(ValueError):
                abservice._table(bad, {25, 29})
