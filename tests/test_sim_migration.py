"""Offline guards for the simulated configuration migration. No QEMU or hardware."""
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from firmware import TOP, WORK
from firmware import migrate as m
from firmware.sim import migration as sim

def hexdump(data, width=16):
    lines = [data[at:at + width].hex().ljust(width * 2) for at in range(0, len(data), width)]
    return "\n".join(lines) + ("\n" if lines else "")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(
            tempfile.TemporaryDirectory(dir=WORK, prefix="migration-test-")))


class Reading(Fixture):
    def test_exact_hex_round_trip(self):
        data = b"config interface 'lan'\n\toption ipaddr '192.168.78.9'\n"
        self.assertEqual(sim.parse_hex(hexdump(data), len(data)), data)
        self.assertEqual(sim.parse_hex(data.hex(), len(data)), data)

    def test_hex_must_match_size_and_alphabet(self):
        for text, size, pattern in (("", 1, "invalid"), ("zz", 1, "invalid"),
                                    ("41", 2, "size changed"), ("414", 2, "invalid")):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, pattern):
                    sim.parse_hex(text, size)
        for size in (0, -1, m.MAX_FILE + 1):
            with self.subTest(size=size), self.assertRaisesRegex(ValueError, "size"):
                sim.parse_hex("41", size)

    def test_guest_scripts_use_whitelisted_names_only(self):
        self.assertIn("/etc/config/network", sim.probe("network"))
        self.assertIn("sha256sum", sim.details("network"))
        self.assertIn("hexdump", sim.dump("network"))
        for name in ("vendor-migration", "../network", "etc/config/network", ""):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "whitelisted"):
                sim.probe(name)


class Staging(Fixture):
    def directory(self, mode=0o700):
        path = self.tmp / f"config-{len(list(self.tmp.iterdir()))}"
        path.mkdir(mode=mode)
        os.chmod(path, mode)
        return path

    def test_stage_writes_private_regular_file(self):
        directory = self.directory()
        data = b"config interface 'lan'\n"
        path = sim.stage(directory, "network", data)
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        with self.assertRaises(FileExistsError):
            sim.stage(directory, "network", data)

    def test_stage_rejects_untrusted_content_and_names(self):
        directory = self.directory()
        for data in (b"#!/bin/sh\nreboot\n", b"config x\n\0binary\n",
                     b"config x\n\xff\xfe\n", b"config x\n\x1b[31mred\n"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                sim.stage(directory, "network", data)
        with self.assertRaisesRegex(ValueError, "whitelisted"):
            sim.stage(directory, "vendor-migration", b"config vendor\n")

class Command(Fixture):
    def test_backup_goes_through_the_migrate_cli(self):
        directory = self.tmp / "config"
        output = self.tmp / "config.bundle"
        summary = '{"configs": 1, "files": 1, "archive_sha256": "' + "0" * 64 + '"}\n'
        done = subprocess.CompletedProcess([], 0, summary, "")
        with patch.object(sim.subprocess, "run", return_value=done) as run:
            result = sim.run_migrate("backup", directory, output)
        command = run.call_args.args[0]
        self.assertEqual(command[1:4], ["-B", "-m", "firmware.migrate"])
        self.assertEqual(command[4:], ["backup", str(directory), str(output)])
        self.assertEqual(run.call_args.kwargs["cwd"], TOP)
        self.assertEqual(result["configs"], 1)

    def test_failure_never_echoes_output(self):
        secret = "must-not-leak-config-value"
        failed = subprocess.CompletedProcess([], 1, "", f"REJECT: {secret}")
        with patch.object(sim.subprocess, "run", return_value=failed):
            with self.assertRaises(ValueError) as caught:
                sim.run_migrate("verify", self.tmp / "bad.bundle")
        self.assertNotIn(secret, str(caught.exception))

    def test_invalid_summary_is_rejected(self):
        done = subprocess.CompletedProcess([], 0, "not json\n", "")
        with patch.object(sim.subprocess, "run", return_value=done):
            with self.assertRaisesRegex(ValueError, "summary"):
                sim.run_migrate("verify", self.tmp / "bundle")

    def test_only_explicit_luci_rejection_counts(self):
        with patch.object(sim.check.http.client, "HTTPSConnection") as connect:
            client = connect.return_value
            response = client.getresponse.return_value
            required = ("X-LuCI-Login-Required", "yes")
            response.status = 403
            response.getheaders.return_value = [required]
            sim.check.login(443, secret="wrong", expect_rejection=True)
            for status, headers in ((403, []), (500, [required]), (200, []),
                                    (403, [required, ("Set-Cookie", "sysauth=x")]),
                                    (302, [("Set-Cookie", "sysauth=x")])):
                with self.subTest(status=status, headers=headers), self.assertRaises(ValueError):
                    response.status = status
                    response.getheaders.return_value = headers
                    sim.check.login(443, secret="wrong", expect_rejection=True)
            client.getresponse.side_effect = OSError("unreachable")
            with self.assertRaises(OSError):
                sim.check.login(443, secret="wrong", expect_rejection=True)


class Policy(Fixture):
    def test_load_bundle_allows_only_whitelisted_members(self):
        allowed = self.tmp / "allowed.bundle"
        allowed.write_bytes(m.encode({"etc/config/network": b"config x\n"}))
        self.assertEqual(sim.load_bundle(allowed),
                         {"etc/config/network": b"config x\n"})

        mixed = self.tmp / "mixed.bundle"
        mixed.write_bytes(m.encode({"etc/config/network": b"config x\n",
                                    "etc/passwd": b"root:x:0:0:root:/root:/bin/sh\n"}))
        with self.assertRaisesRegex(ValueError, "non-whitelisted"):
            sim.load_bundle(mixed)

    def test_apply_writes_and_reads_back_only_whitelisted_files(self):
        data = b"config interface 'lan'\n"
        digest = hashlib.sha256(data).hexdigest()
        run = Mock(side_effect=["", f"{digest}  /etc/config/network\n", ""])
        self.assertEqual(sim.apply(run, {"etc/config/network": data}),
                         ["etc/config/network"])
        self.assertEqual(run.call_args_list[0].args[0],
                         "cat > /etc/config/network; chmod 600 /etc/config/network")
        self.assertEqual(run.call_args_list[0].kwargs["stdin"], data.decode())

        untouched = Mock()
        for files, pattern in (({"etc/passwd": data}, "non-whitelisted"),
                               ({"etc/config/network": b"config x\r\n"}, "carriage")):
            with self.subTest(files=files), self.assertRaisesRegex(ValueError, pattern):
                sim.apply(untouched, files)
        untouched.assert_not_called()


if __name__ == "__main__":
    unittest.main()
