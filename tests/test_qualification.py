import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from firmware import fullimage
from firmware.full import qualification as q


def record(serial, boot, kernel):
    digest = lambda name: fullimage.sha((name + str(serial)).encode())
    return dict(board=q.upgrade.BOARD, action="aonly", layout=fullimage.load_layout().digest,
                boot=f"00000000-0000-0000-0000-{boot:012x}", kernel=fullimage.sha(kernel),
                root=fullimage.sha(kernel + b"root"), macs=[digest(str(i)) for i in range(4)],
                host=digest("host"), network=digest("network"), system=digest("system"),
                firewall=digest("firewall"), dhcp=digest("dhcp"), rat="11",
                state="online", device="ccmni7", modem="ready")


class Qualification(unittest.TestCase):
    def setUp(self):
        self.samples = [record(1, 1, b"old"), record(1, 2, b"new"),
                        record(2, 3, b"old"), record(2, 4, b"new")]
        self.meta = {name + "_sha256": self.samples[1][name] for name in ("kernel", "root", "layout")}
        self.meta.update(format=2, profile="cellular", boot="fixed-a")

    def test_two_identity_pairs_one_kernel_and_root(self):
        q.pair(self.samples, self.meta)
        a, b, c, d = self.samples
        for field, value in (("kernel", a["kernel"]), ("root", a["root"]), ("boot", c["boot"]),
                             ("device", "eth0"), ("rat", "7"), ("dhcp", a["dhcp"]),
                             ("host", a["host"]), ("macs", a["macs"]), ("state", "offline")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                q.pair([a, b, c, dict(d, **{field: value})], self.meta)
        with self.assertRaises(ValueError):
            q.pair([a, b, record(1, 3, b"old"), record(1, 4, b"new")], self.meta)
        with self.assertRaises(ValueError):
            q.pair(self.samples, dict(self.meta, profile="management"))

    def test_factory_rejects_mixed_images_and_replaced_list(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            pmt = base / "pmt"
            pmt.write_bytes(bytes(2 * q.ubi.PEB))
            names = ("lk-verified.img", "boot-verified.img", "root_ro.sig",
                     "root.squashfs", "modem-verified.img", "dsp-verified.bin")
            for name in names:
                (base / name).write_bytes(name.encode())
            sums = base / "SHA256SUMS"

            def manifest():
                return "".join(f"{fullimage.sha((base / n).read_bytes())}  {n}\n" for n in names)

            sums.write_text(manifest())
            argv = ["factory", "--factory", folder, "--pmt", str(pmt)]
            with patch.object(q.spflash, "_scatter", return_value=b"scatter"), \
                    patch.object(q.spflash, "BOOT_ONLY_SHA", fullimage.sha(b"scatter")), \
                    patch.object(q.spflash, "AGENTS", {}), \
                    patch.object(q.trial, "PMT", fullimage.sha(pmt.read_bytes())), \
                    patch.object(q, "AB256_SUMS", fullimage.sha(sums.read_bytes())):
                self.assertEqual(q.main(argv), 0)
                for name in names:
                    with self.subTest(name=name):
                        (base / name).write_bytes(b"other")
                        self.assertEqual(q.main(argv), 1)
                        (base / name).write_bytes(name.encode())
                (base / "root_ro.sig").write_bytes(b"other")
                sums.write_text(manifest())
                self.assertEqual(q.main(argv), 1)

    @unittest.skipUnless(os.environ.get("FACTORY") and os.environ.get("PMT"),
                         "set FACTORY and PMT to the matching AB256 inputs")
    def test_ab256_inputs(self):
        factory = Path(os.environ["FACTORY"]).absolute()
        pmt = Path(os.environ["PMT"]).absolute()
        self.assertEqual(q.main(["factory", "--factory", str(factory), "--pmt", str(pmt)]), 0)
        # A boot-only kit takes its payload from the signed package. It must
        # remain verifiable with just the pinned scatter, agents and PMT.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "download_agent").mkdir()
            for part in [Path(q.spflash.SCATTER), *(Path("download_agent") / name
                                                   for name in q.spflash.AGENTS)]:
                (base / part).write_bytes((factory / part).read_bytes())
            self.assertEqual(q.factory_inputs(base, pmt), fullimage.load_layout())
            self.assertEqual(q.main(["factory", "--factory", tmp, "--pmt", str(pmt)]), 1)

    def test_recheck_saved_kit(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            kit = base / "kit"
            agent = kit / "download_agent"
            kit.mkdir(mode=0o700)
            agent.mkdir(mode=0o700)
            scatter = b"test boot-only scatter"
            (kit / q.spflash.SCATTER).write_bytes(scatter)
            (kit / "write.xml").write_bytes(q.spflash.COMMAND)
            boot = kit / q.upgrade.BOOT
            boot.write_bytes(b"boot-A")
            agents = {}
            for name in q.spflash.AGENTS:
                (agent / name).write_bytes(name.encode())
                agents[name] = fullimage.sha(name.encode())
            capture = base / "capture"
            current = json.dumps(self.samples[1])
            capture.write_text(current)
            argv = ["recovery", "--factory", folder, "--pmt", "pmt", "--capture", str(capture),
                    "--package", "signed", "--verify-kit", str(kit)]
            with patch.object(q, "factory_inputs", return_value=fullimage.load_layout()), \
                    patch.object(q, "release", return_value=("a"*64, self.meta, b"boot-A")), \
                    patch.object(q.spflash, "BOOT_ONLY_SHA", fullimage.sha(scatter)), \
                    patch.object(q.spflash, "AGENTS", agents):
                self.assertEqual(q.main(argv), 0)
                for key in ("layout", "kernel", "root"):
                    with self.subTest(key=key):
                        capture.write_text(json.dumps(dict(self.samples[1], **{key: "f"*64})))
                        self.assertEqual(q.main(argv), 1)
                        capture.write_text('{"' + key + '":"wrong",' + current[1:])
                        self.assertEqual(q.main(argv), 1)
                capture.write_text(current)
                boot.write_bytes(b"boot-B")
                self.assertEqual(q.main(argv), 1)
                self.assertEqual(boot.read_bytes(), b"boot-B")
                boot.write_bytes(b"boot-A")
                (kit / "write.xml").write_bytes(q.spflash.COMMAND.replace(b"boot_a", b"boot_b"))
                self.assertEqual(q.main(argv), 1)
                (kit / "write.xml").write_bytes(q.spflash.COMMAND)
                (kit / "rootfs_a").write_bytes(b"unexpected")
                self.assertEqual(q.main(argv), 1)
                self.assertTrue((kit / "rootfs_a").exists())

    def test_boot_repair_refuses_wrong_root_before_output(self):
        mixed = dict(self.samples[1], root=self.samples[0]["root"])
        with patch.object(q, "factory_inputs"), patch.object(q, "sample", return_value=mixed), \
                patch.object(q, "release", return_value=("a"*64, self.meta, b"boot")), \
                patch.object(q.spflash, "create") as create:
            self.assertEqual(q.main(["recovery", "--factory", ".", "--pmt", "pmt",
                                     "--capture", "stale", "--package", "other", "--output", "out"]), 1)
            create.assert_not_called()
