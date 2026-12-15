"""Offline faults. Temporary usign keys only, no MTK signing material."""
import base64
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature
from firmware import HERE, TOP, WORK, disk, upgrade as u


class Format(unittest.TestCase):
    def test_only_canonical_headers(self):
        for name, kind, size in (
            ("../manifest.json", tarfile.REGTYPE, 1), ("/manifest.json", tarfile.REGTYPE, 1),
            ("manifest.json", tarfile.SYMTYPE, 1), ("manifest.json", tarfile.LNKTYPE, 1),
            ("manifest.json", tarfile.XHDTYPE, 1), ("manifest.json", tarfile.DIRTYPE, 1),
            ("manifest.json", tarfile.REGTYPE, 4097), ("manifest.json", tarfile.REGTYPE, 0),
        ):
            info = tarfile.TarInfo(name)
            info.size = size
            info.type = kind
            if info.islnk() or info.issym():
                info.linkname = "../escape"
            f = io.BytesIO(info.tobuf(tarfile.USTAR_FORMAT) + bytes(4608))
            with self.subTest(name=name, kind=kind, size=size), self.assertRaises(ValueError):
                u.read_member(f, "manifest.json")
            self.assertEqual(f.tell(), 512)
        for name, limit in u.LIMITS.items():
            with self.assertRaises(ValueError):
                u.header(name, limit + 1)

    def test_bounded_single_gzip(self):
        raw = gzip.compress(bytes(4096))
        self.assertEqual(u.inflate(raw, 4096), bytes(4096))
        for invalid in (raw + raw, raw + b"\0", raw[:-1], gzip.compress(bytes(4097))):
            with self.assertRaises(ValueError):
                u.inflate(invalid, 4096)


@unittest.skipUnless(u.USIGN.is_file(), "requires OpenWrt host usign")
class Bundle(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK, prefix="upgrade-")))
        self.enterContext(patch.dict(os.environ, TMPDIR=str(self.tmp)))
        self.secret = self.tmp / "release.key"
        self.public = self.tmp / "release.pub"
        self.package = self.tmp / "upgrade.tar"
        subprocess.run([u.USIGN, "-G", "-s", self.secret, "-p", self.public], check=True)
        self.parts = {u.BOOT: b"boot", u.SIG: b"signature", u.ROOT: b"ubi"}
        self.source = self.tmp / "input"
        self.source.mkdir()
        sums = ""
        for name, data in self.parts.items():
            (self.source / name).write_bytes(data)
            sums += hashlib.sha256(data).hexdigest() + "  " + name + "\n"
        (self.source / "SHA256SUMS").write_text(sums)

    def bundle(self, parts, message=None, signature=None):
        if message is None:
            message = u.manifest(parts)
        if signature is None:
            signature = u.sign(message, self.secret)
        with self.package.open("wb") as f:
            u.write_member(f, "manifest.json", message)
            u.write_member(f, "manifest.sig", signature)
            for name, data in parts.items():
                u.write_member(f, name, data)
            f.write(bytes(1024))

    def test_reproducible_container(self):
        # Isolate the container from MTK in this test. Full CLI test below.
        with patch.object(u, "check_parts") as validate:
            other = self.tmp / "repeat.tar"
            for path in (self.package, other):
                u.create(self.source, path, self.secret, self.public)
            raw = self.package.read_bytes()
            self.assertEqual(raw, other.read_bytes())
            self.assertEqual(self.package.stat().st_mode & 0o777, 0o600)
            with tarfile.open(self.package, "r:") as archive:
                self.assertEqual(archive.getnames(), list(u.LIMITS))
            with self.assertRaises(FileExistsError):
                u.create(self.source, other, self.secret, self.public)
            self.secret.unlink()
            before = set(self.tmp.iterdir())
            result = u.verify(self.package, self.public)
            validate.assert_called_with(self.parts)
            self.assertEqual(result["mode"], "trial")
            self.assertEqual(result["slot"], "a")
            self.assertEqual(set(self.tmp.iterdir()), before)
            self.assertEqual(self.package.read_bytes(), raw)

    def test_signature_and_key_substitution(self):
        message = u.manifest(self.parts)
        valid = u.sign(message, self.secret)
        comment, encoded = valid.splitlines()
        raw = bytearray(base64.b64decode(encoded))
        scalar = int.from_bytes(raw[-32:], "little") + 2**252 + 27742317777372353535851937790883648493
        alternate = raw[:-32] + scalar.to_bytes(32, "little")
        raw[-20] ^= 1
        for sig in (valid + b"x", valid.replace(b"signed", b"forged"),
                    comment + b"\n" + base64.b64encode(alternate) + b"\n",
                    comment + b"\n" + base64.b64encode(raw) + b"\n"):
            self.bundle(self.parts, message, sig)
            with self.assertRaisesRegex(ValueError, "signature"):
                u.verify(self.package, self.public)
        self.bundle(self.parts, message.replace(b"trial", b"other"), valid)
        with self.assertRaisesRegex(ValueError, "release signature"):
            u.verify(self.package, self.public)
        other = self.tmp / "other.pub"
        subprocess.run([u.USIGN, "-G", "-s", self.tmp / "other.key", "-p", other], check=True)
        self.bundle(self.parts)
        with self.assertRaisesRegex(ValueError, "signature"):
            u.verify(self.package, other)
        output = self.tmp / "wrong.tar"
        with patch.object(u, "check_parts"), self.assertRaisesRegex(ValueError, "signature"):
            u.create(self.source, output, self.secret, other)
        self.assertFalse(output.exists())

    def test_even_signed_metadata_must_match(self):
        original = u.manifest(self.parts)
        invalid = [b'{"slot":"b",' + original[1:]]
        for field, value in (("board", "mediatek,mt6890"), ("layout", "AB128"), ("slot", "b"),
                             ("target", "mediatek/other"), ("compat_version", "2.0"),
                             ("format", "first-install"), ("version", "r99999-deadbeef00"),
                             ("mode", "candidate"), ("extra", True)):
            record = json.loads(original)
            record[field] = value
            invalid.append(json.dumps(record, sort_keys=True, separators=(",", ":")).encode() + b"\n")
        for name in u.PARTS:
            for field in ("mtd", "length", "offset", "capacity", "sha256"):
                record = json.loads(original)
                record["files"][name][field] = "0" * 64 if field == "sha256" else 1
                invalid.append(json.dumps(record, sort_keys=True, separators=(",", ":")).encode() + b"\n")
        for n, message in enumerate(invalid):
            self.bundle(self.parts, message)
            with self.subTest(case=n), self.assertRaisesRegex(ValueError, "metadata"):
                u.verify(self.package, self.public)

    def test_corruption_and_archive_boundaries(self):
        self.bundle(self.parts)
        data = self.package.read_bytes()
        with tarfile.open(self.package, "r:") as archive:
            offsets = {m.name: m.offset_data for m in archive}
        first = offsets[u.BOOT] - 512
        for damaged in (data[:-1], data[:first], data + b"\0", data + data, data[:first] + data,
                        data[:first] + data[first + 1024:], data[:-1024] + data[first:],
                        data[:first - 1] + b"x" + data[first:]):
            self.package.write_bytes(damaged)
            with self.assertRaises(ValueError):
                u.verify(self.package, self.public)
        for name in self.parts:
            pos = offsets[name]
            self.package.write_bytes(data[:pos] + b"x" + data[pos + 1:])
            with self.assertRaisesRegex(ValueError, "digest"):
                u.verify(self.package, self.public)
        with self.package.open("wb") as f:
            f.truncate(u.MAX_PACKAGE + 1)
        with self.assertRaisesRegex(ValueError, "size"):
            u.verify(self.package, self.public)

    def test_unsafe_inputs(self):
        def reject():
            with patch.object(u, "check_parts", side_effect=AssertionError), self.assertRaises(ValueError):
                u.create(self.source, self.package, self.secret, self.public)
            self.assertFalse(self.package.exists())

        alias = self.tmp / "alias"
        alias.symlink_to(self.source)
        with self.assertRaises(ValueError):
            u.create(alias, self.package, self.secret, self.public)
        extra = self.source / "unknown"
        extra.touch()
        reject()
        extra.unlink()
        path = self.source / u.SIG
        saved = path.rename(self.tmp / "saved")
        reject()
        path.symlink_to(saved)
        reject()
        path.unlink()
        path.hardlink_to(saved)
        reject()
        path.unlink()
        path.write_bytes(b"wrong")
        reject()
        with path.open("wb") as f:
            f.truncate(u.LIMITS[u.SIG] + 1)
        reject()
        self.package.symlink_to(saved)
        with self.assertRaisesRegex(ValueError, "unsafe"):
            u.verify(self.package, self.public)

    @unittest.skipUnless((u.HOST / "mksquashfs4").is_file(), "requires SquashFS host tools")
    def test_trial_policy_in_squashfs(self):
        files = {"etc/openwrt_version": (u.VERSION + "\n").encode(), "etc/rg500l-trial": b"RAM\n",
                 "etc/openwrt_release": (f"DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='SNAPSHOT'\n"
                                         f"DISTRIB_REVISION='{u.VERSION}'\n"
                                         f"DISTRIB_TARGET='{u.TARGET}'\n").encode()}
        for name in ("lib/preinit/01_rg500l_trial", "lib/upgrade/platform.sh"):
            files[name] = (HERE / "files" / name).read_bytes()
        folder = self.tmp / "root"
        output = self.tmp / "root.sqfs"

        def squash():
            subprocess.run([u.HOST / "mksquashfs4", folder, output, "-noappend", "-processors", "1",
                            "-comp", "xz"], stdout=subprocess.DEVNULL, check=True)
            return output.read_bytes()

        for name, content in files.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        u.check_trial(squash())
        for name, content in files.items():
            path = folder / name
            if name == "etc/rg500l-trial":
                path.unlink()
            else:
                path.write_bytes(content.replace(u.VERSION.encode(), b"r1-fake")
                                 if "openwrt" in name else b"exit 0\n")
            with self.subTest(file=name), self.assertRaises((ValueError, subprocess.CalledProcessError)):
                u.check_trial(squash())
            path.write_bytes(content)

    @unittest.skipUnless((disk.OUTPUT / "SHA256SUMS").is_file(), "requires local signed trial images")
    def test_local_trial_cli_and_resigned_faults(self):
        cmd = [sys.executable, "-B", "-m", "firmware.upgrade"]
        opts = ["--public-key", self.public, self.package]
        result = subprocess.check_output([*cmd, "pack", "--input", disk.OUTPUT, "--secret-key",
                                          self.secret, *opts], cwd=TOP)
        self.assertEqual(subprocess.check_output([*cmd, "verify", *opts], cwd=TOP), result)
        repeat = self.tmp / "repeat.tar"
        u.create(disk.OUTPUT, repeat, self.secret, self.public)
        self.assertEqual(self.package.read_bytes(), repeat.read_bytes())
        parts = {name: (disk.OUTPUT / name).read_bytes() for name in u.PARTS}
        for name in parts:
            broken = bytearray(parts[name])
            broken[-32 if name != u.ROOT else 2 * u.ubi.PEB + 2 * u.ubi.PAGE + 128] ^= 1
            self.bundle({**parts, name: bytes(broken)})
            with self.subTest(name=name), self.assertRaises((ValueError, InvalidSignature)):
                u.verify(self.package, self.public)
        self.bundle(parts)
        # Simulate a different, independently authenticated volume.
        with patch.object(u.root, "verify", return_value="0" * 64), self.assertRaisesRegex(
                ValueError, "not bound"):
            u.verify(self.package, self.public)
