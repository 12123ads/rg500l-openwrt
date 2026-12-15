"""Offline configuration migration tests. Synthetic bundles only.

No device, network, real backup, private material or delegation is used. Every
archive is built in memory or below work/firmware/ and removed afterwards.
"""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from firmware import TOP, WORK
from firmware import migrate as m


def sample():
    return {
        "etc/config/network": (b"config interface 'lan'\n\toption proto 'static'\n"
                               b"\toption ipaddr '192.168.78.1'\n"),
        "etc/config/system": b"config system\n\toption hostname 'RG500L'\n",
        "etc/config/firewall": b"config defaults\n\toption input 'ACCEPT'\n",
        "etc/config/dhcp": b"config dnsmasq\n\toption domainneeded '1'\n",
        "etc/config/dropbear": b"config dropbear\n\toption PasswordAuth 'off'\n",
        "etc/config/luci": b"config core 'main'\n\toption lang 'zh_cn'\n",
        "etc/config/wireless": b"config wifi-device 'radio0'\n\toption disabled '1'\n",
    }


class Bundle(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(
            tempfile.TemporaryDirectory(dir=WORK, prefix="migrate-")))
        self.files = sample()

    def save(self, data, name="backup.tar.gz"):
        path = self.tmp / name
        path.write_bytes(data)
        return path

    def container(self, files, message=None, end=bytes(1024), trailer=b""):
        message = m.manifest(files) if message is None else message
        raw = io.BytesIO()
        m.write_member(raw, m.MANIFEST, message)
        for name in sorted(files):
            m.write_member(raw, name, files[name])
        raw.write(end)
        raw.write(trailer)
        return gzip.compress(raw.getvalue(), mtime=0)

    def raw(self, members, message=None, end=bytes(1024)):
        message = m.manifest(self.files) if message is None else message
        raw = io.BytesIO()
        m.write_member(raw, m.MANIFEST, message)
        for info, data in members:
            raw.write(info.tobuf(tarfile.USTAR_FORMAT))
            raw.write(data)
            raw.write(bytes(-len(data) % 512))
        raw.write(end)
        return gzip.compress(raw.getvalue(), mtime=0)

    @staticmethod
    def info(name, data, mode=0o600, kind=tarfile.REGTYPE, linkname=""):
        item = tarfile.TarInfo(name)
        item.size = len(data)
        item.mode = mode
        item.type = kind
        item.linkname = linkname
        item.uid = item.gid = 0
        item.mtime = 0
        item.uname = item.gname = ""
        return item

    def reject(self, data, pattern="."):
        path = self.save(data, "bad.tar.gz")
        with self.assertRaisesRegex(ValueError, pattern):
            m.verify(path, m.REVISION)


class RoundTrip(Bundle):
    def test_keep_filters_and_repacks_0600(self):
        extras = {
            "etc/passwd": b"root:x:0:0:root:/root:/bin/sh\n",
            "etc/config/notallowed": b"config private\n\toption value 'x'\n",
            "etc/dropbear/authorized_keys": b"ssh-ed25519 AAAA test\n",
        }
        files = {**self.files, **extras}
        backup = self.save(m.encode(files))
        output = self.tmp / "keep.tar.gz"
        result = m.migrate(backup, output, m.REVISION, m.KEEP)

        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        record, payload = m.decode(output.read_bytes(), m.REVISION)
        self.assertEqual(payload, self.files)
        self.assertEqual(record["files"], {
            name: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            for name, data in self.files.items()})
        self.assertEqual(result["configs"], len(self.files))
        self.assertEqual(result["selected"], len(self.files))
        self.assertEqual(result["skipped"], len(extras))
        self.assertEqual(result["mode"], m.KEEP)
        self.assertEqual(result["output_sha256"],
                         hashlib.sha256(output.read_bytes()).hexdigest())
        self.assertEqual(result["archive_sha256"],
                         hashlib.sha256(backup.read_bytes()).hexdigest())
        with tarfile.open(output, "r:gz") as archive:
            members = archive.getmembers()
            self.assertEqual(members[0].name, m.MANIFEST)
            self.assertEqual({item.mode for item in members}, {0o600})
            self.assertEqual({(item.uid, item.gid, item.mtime) for item in members},
                             {(0, 0, 0)})
        self.assertEqual(backup.read_bytes(), m.encode(files))

    def test_reset_discards_all_configs(self):
        backup = self.save(m.encode(self.files))
        output = self.tmp / "reset.tar.gz"
        result = m.migrate(backup, output, m.REVISION, m.RESET)
        record, payload = m.decode(output.read_bytes(), m.REVISION)
        self.assertEqual(payload, {})
        self.assertEqual(record["files"], {})
        self.assertEqual(result["selected"], 0)
        self.assertEqual(result["skipped"], len(self.files))
        self.assertEqual(result["mode"], m.RESET)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)

    def test_verify_is_read_only_and_reproducible(self):
        backup = self.save(m.encode(self.files))
        before = set(self.tmp.iterdir())
        result = m.verify(backup, m.REVISION)
        self.assertEqual(set(self.tmp.iterdir()), before)
        self.assertEqual(result["files"], len(self.files))
        self.assertEqual(result["configs"], len(self.files))
        self.assertEqual(result["archive_sha256"],
                         hashlib.sha256(backup.read_bytes()).hexdigest())
        first, second = self.tmp / "one.tar.gz", self.tmp / "two.tar.gz"
        m.migrate(backup, first, m.REVISION, m.KEEP)
        m.migrate(backup, second, m.REVISION, m.KEEP)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(m.encode(self.files), m.encode(self.files))

    def test_empty_bundle_is_valid(self):
        path = self.save(m.encode({}))
        record, payload = m.decode(path.read_bytes(), m.REVISION)
        self.assertEqual(payload, {})
        self.assertEqual(record["files"], {})
        self.assertEqual(m.verify(path, m.REVISION)["files"], 0)


class VersionAndDigest(Bundle):
    def test_revision_is_required(self):
        old = self.save(m.encode(self.files, "r11111-aaaaaaaaaa"), "old.tar.gz")
        with self.assertRaisesRegex(ValueError, "revision"):
            m.verify(old, m.REVISION)
        output = self.tmp / "out.tar.gz"
        with self.assertRaisesRegex(ValueError, "revision"):
            m.migrate(old, output, m.REVISION, m.KEEP)
        self.assertFalse(output.exists())

    def test_identity_fields_are_fixed(self):
        for field, value in (("board", "mediatek,mt6890"), ("target", "mediatek/other"),
                             ("format", "rg500l-config-v0"), ("revision", "r22222-bbbbbbbbbb")):
            record = json.loads(m.manifest(self.files))
            record[field] = value
            message = (json.dumps(record, sort_keys=True, separators=(",", ":")) +
                       "\n").encode()
            with self.subTest(field=field):
                self.reject(self.container(self.files, message))

    def test_digest_size_and_content_mismatch(self):
        message = m.manifest(self.files)
        record = json.loads(message)
        record["files"]["etc/config/network"]["sha256"] = "0" * 64
        self.reject(self.container(self.files, (json.dumps(
            record, sort_keys=True, separators=(",", ":")) + "\n").encode()), "digest")

        record = json.loads(message)
        record["files"]["etc/config/network"]["size"] += 1
        self.reject(self.container(self.files, (json.dumps(
            record, sort_keys=True, separators=(",", ":")) + "\n").encode()), "size")

        changed = dict(self.files)
        changed["etc/config/network"] = b"X" + changed["etc/config/network"][1:]
        self.reject(self.container(changed, message), "digest")

    def test_manifest_and_archive_must_match(self):
        record = json.loads(m.manifest(self.files))
        missing = dict(record)
        missing["files"] = dict(record["files"])
        missing["files"].pop("etc/config/network")
        self.reject(self.container(self.files, (json.dumps(
            missing, sort_keys=True, separators=(",", ":")) + "\n").encode()), "differ")

        extra = dict(self.files)
        extra["etc/config/extra"] = b"config extra\n"
        self.reject(self.container(self.files, m.manifest(extra)), "differ")
        self.reject(self.container(extra, m.manifest(self.files)), "differ")

        changed = dict(self.files)
        changed["etc/passwd"] = b"root:x:0:0:root:/root:/bin/sh\n"
        message = m.manifest(changed)
        changed["etc/passwd"] = b"root:y:0:0:root:/root:/bin/sh\n"
        self.reject(self.container(changed, message), "digest")

    def test_manifest_is_canonical_and_strict(self):
        record = json.loads(m.manifest(self.files))
        self.reject(self.container(self.files, json.dumps(record, indent=2).encode() + b"\n"),
                    "noncanonical")
        record["extra"] = True
        self.reject(self.container(self.files, (json.dumps(
            record, sort_keys=True, separators=(",", ":")) + "\n").encode()),
                    "invalid manifest fields")
        duplicate = (b'{"board":"cyber,rg500l-eu-aa","board":"cyber,rg500l-eu-aa",'
                     b'"files":{},"format":"rg500l-config-v1",'
                     b'"revision":"r39359-16caa1fe55","target":"mediatek/mt6890"}\n')
        self.reject(self.container({}, duplicate), "duplicate manifest key")

    def test_manifest_must_be_first(self):
        raw = io.BytesIO()
        m.write_member(raw, "etc/config/network", self.files["etc/config/network"])
        m.write_member(raw, m.MANIFEST, m.manifest(self.files))
        raw.write(bytes(1024))
        self.reject(gzip.compress(raw.getvalue(), mtime=0), "manifest must be first")

    def test_manifest_size_limit(self):
        path = self.save(m.encode(self.files))
        with patch.object(m, "MAX_MANIFEST", 16), self.assertRaisesRegex(ValueError, "bad size"):
            m.verify(path, m.REVISION)


class UnsafeArchive(Bundle):
    def test_paths_are_rejected(self):
        for name in ("../etc/config/network", "/etc/config/network",
                     "etc/config/../network", "etc/config/./network",
                     "etc/config//network", "etc\\config\\network",
                     "etc/config/network\x7f"):
            with self.subTest(name=name):
                self.reject(self.raw([(self.info(name, self.files["etc/config/network"]),
                                       self.files["etc/config/network"])]),
                            "unsafe")

    def test_links_and_nonregular_members_are_rejected(self):
        for kind, link in ((tarfile.SYMTYPE, "../escape"), (tarfile.LNKTYPE, "etc/config/network"),
                           (tarfile.DIRTYPE, ""), (tarfile.FIFOTYPE, ""),
                           (tarfile.CHRTYPE, ""), (tarfile.BLKTYPE, "")):
            with self.subTest(kind=kind):
                self.reject(self.raw([(self.info("etc/config/network", b"", kind=kind,
                                                 linkname=link), b"")]), "non-regular")

    def test_executable_modes_are_rejected(self):
        data = self.files["etc/config/network"]
        for info in (self.info("etc/config/network", data, mode=0o755),
                     self.info("etc/config/network", data, mode=0o4755),
                     self.info("etc/config/network", data, mode=0o644),
                     self.info("etc/config/network", data, mode=0o600, kind=tarfile.AREGTYPE)):
            with self.subTest(mode=info.mode, kind=info.type):
                self.reject(self.raw([(info, data)]))

    def test_duplicate_members_are_rejected(self):
        data = self.files["etc/config/network"]
        info = self.info("etc/config/network", data)
        manifest = m.manifest({"etc/config/network": data})
        self.reject(self.raw([(info, data), (info, data)], manifest), "duplicate")

    def test_trailing_and_truncated_containers(self):
        data = m.encode(self.files)
        self.reject(data + b"x", "gzip")
        self.reject(data[:-1], "gzip")
        self.reject(data + gzip.compress(b"", mtime=0), "gzip")
        raw = io.BytesIO()
        m.write_member(raw, m.MANIFEST, m.manifest(self.files))
        for name in sorted(self.files):
            m.write_member(raw, name, self.files[name])
        body = raw.getvalue()
        self.reject(gzip.compress(body + bytes(512), mtime=0), "missing tar end blocks")
        self.reject(gzip.compress(body + bytes(1024) + bytes(512), mtime=0),
                    "trailing tar data")
        self.reject(gzip.compress(body + bytes(1024) + b"junk", mtime=0), "trailing tar data")
        self.reject(gzip.compress(body + bytes(1024), mtime=0)[:-1], "gzip")

    def test_decompression_and_size_bombs(self):
        with patch.object(m, "MAX_TAR", 1024):
            self.reject(gzip.compress(bytes(1025), mtime=0), "expands")

        huge = self.info("etc/config/network", b"")
        huge.size = m.MAX_FILE + 1
        raw = io.BytesIO()
        m.write_member(raw, m.MANIFEST, m.manifest({"etc/config/network": b"x"}))
        raw.write(huge.tobuf(tarfile.USTAR_FORMAT))
        self.reject(gzip.compress(raw.getvalue(), mtime=0), "bad size")

        path = self.save(m.encode(self.files))
        with patch.object(m, "MAX_TOTAL", 8), self.assertRaisesRegex(ValueError, "too large"):
            m.verify(path, m.REVISION)

        path = self.save(m.encode(self.files), "many.tar.gz")
        with patch.object(m, "MAX_FILES", 1), self.assertRaisesRegex(ValueError, "too many"):
            m.verify(path, m.REVISION)

    def test_input_file_limits_and_links(self):
        path = self.save(m.encode(self.files), "oversize.tar.gz")
        with path.open("wb") as stream:
            stream.truncate(m.MAX_ARCHIVE + 1)
        with self.assertRaisesRegex(ValueError, "size"):
            m.verify(path, m.REVISION)

        real = self.save(m.encode(self.files), "real.tar.gz")
        soft = self.tmp / "soft.tar.gz"
        soft.symlink_to(real)
        with self.assertRaisesRegex(ValueError, "unsafe"):
            m.verify(soft, m.REVISION)
        hard = self.tmp / "hard.tar.gz"
        os.link(real, hard)
        with self.assertRaisesRegex(ValueError, "unsafe"):
            m.verify(hard, m.REVISION)

    def test_output_never_overwrites(self):
        backup = self.save(m.encode(self.files))
        output = self.tmp / "out.tar.gz"
        output.write_bytes(b"keep me")
        with self.assertRaises(FileExistsError):
            m.migrate(backup, output, m.REVISION, m.KEEP)
        self.assertEqual(output.read_bytes(), b"keep me")

        soft = self.tmp / "soft-out.tar.gz"
        soft.symlink_to(output)
        with self.assertRaises(FileExistsError):
            m.migrate(backup, soft, m.REVISION, m.KEEP)
        self.assertEqual(output.read_bytes(), b"keep me")

        parent = self.tmp / "linked"
        parent.symlink_to(self.tmp)
        with self.assertRaisesRegex(ValueError, "directory"):
            m.migrate(backup, parent / "new.tar.gz", m.REVISION, m.KEEP)


class ConfigPolicy(Bundle):
    def test_untrusted_files_are_verified_but_not_copied(self):
        files = dict(self.files)
        files["etc/dropbear/hostkey"] = b"\x00\xff binary"
        files["etc/config/private"] = b"config private\n\toption token 'x'\n"
        backup = self.save(m.encode(files))
        output = self.tmp / "out.tar.gz"
        m.migrate(backup, output, m.REVISION, m.KEEP)
        _, payload = m.decode(output.read_bytes(), m.REVISION)
        self.assertEqual(payload, self.files)

    def test_whitelisted_content_must_be_text(self):
        for data, pattern in (
            (b"#!/bin/sh\nreboot\n", "executable content"),
            (b"config x\n\0binary\n", "binary"),
            (b"config x\n\xff\xfe\n", "UTF-8"),
            (b"config x\n\x1b[31mred\n", "control character"),
        ):
            files = dict(self.files)
            files["etc/config/network"] = data
            with self.subTest(pattern=pattern):
                self.reject(m.encode(files), pattern)

    def test_unknown_names_are_skipped_even_in_reset(self):
        files = dict(self.files)
        files["etc/config/vendor"] = b"config vendor\n"
        result = m.migrate(self.save(m.encode(files)), self.tmp / "out.tar.gz",
                           m.REVISION, m.RESET)
        self.assertEqual(result["selected"], 0)
        self.assertEqual(result["skipped"], len(files))


class StagedBackup(Bundle):
    def stage(self, contents, name="etc-config"):
        root = self.tmp / name
        root.mkdir()
        for entry, data in contents.items():
            path = root / entry
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return root

    def test_partial_whitelist_is_bundled(self):
        subset = {"network": self.files["etc/config/network"],
                  "system": self.files["etc/config/system"]}
        root = self.stage(subset)
        output = self.tmp / "staged.tar.gz"
        result = m.backup(root, output, m.REVISION)

        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        expected = {f"etc/config/{name}": data for name, data in subset.items()}
        record, payload = m.decode(output.read_bytes(), m.REVISION)
        self.assertEqual(payload, expected)
        self.assertEqual(record["files"], {
            name: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            for name, data in expected.items()})
        self.assertEqual(result, {
            "archive_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "board": m.BOARD, "configs": 2, "files": 2, "format": m.FORMAT,
            "revision": m.REVISION, "target": m.TARGET})
        self.assertEqual(m.verify(output, m.REVISION)["configs"], 2)

        kept = self.tmp / "kept.tar.gz"
        again = m.migrate(output, kept, m.REVISION, m.KEEP)
        self.assertEqual(again["selected"], 2)
        self.assertEqual(kept.read_bytes(), output.read_bytes())
        dropped = self.tmp / "dropped.tar.gz"
        reset = m.migrate(output, dropped, m.REVISION, m.RESET)
        self.assertEqual(reset["selected"], 0)
        self.assertEqual(m.decode(dropped.read_bytes(), m.REVISION)[1], {})

    def test_outside_entries_are_never_read(self):
        root = self.stage({"network": self.files["etc/config/network"]})
        (root / "passwd").write_bytes(b"root:x:0:0:root:/root:/bin/sh\0binary")
        (root / "shadow").symlink_to("/nonexistent/shadow")
        (root / "extra").mkdir()
        (root / ".hidden").write_bytes(b"\xff")
        output = self.tmp / "only-network.tar.gz"

        opened = []
        real = os.open

        def spy(path, *args, **kwargs):
            opened.append(Path(os.fspath(path)))
            return real(path, *args, **kwargs)

        with patch.object(m.os, "open", spy):
            result = m.backup(root, output, m.REVISION)
        self.assertEqual(result["files"], 1)
        self.assertEqual(set(opened), {root / "network", output})
        self.assertEqual(m.decode(output.read_bytes(), m.REVISION)[1],
                         {"etc/config/network": self.files["etc/config/network"]})

    def test_empty_directory_is_rejected(self):
        for index, contents in enumerate(({}, {"passwd": b"root:x:0:0:root:/root:/bin/sh\n"})):
            with self.subTest(entries=len(contents)):
                root = self.stage(contents, name=f"empty-{index}")
                output = self.tmp / f"empty-{index}.tar.gz"
                with self.assertRaisesRegex(ValueError, "empty"):
                    m.backup(root, output, m.REVISION)
                self.assertFalse(output.exists())

    def test_links_and_nonregular_entries_are_rejected(self):
        data = self.files["etc/config/network"]
        cases = (
            ("symlink", lambda root: (root / "system").symlink_to("/etc/passwd")),
            ("hardlink", lambda root: os.link(root / "network", root / "system")),
            ("directory", lambda root: (root / "system").mkdir()),
            ("fifo", lambda root: os.mkfifo(root / "system")),
        )
        for label, hostile in cases:
            with self.subTest(entry=label):
                root = self.stage({"network": data}, name=f"unsafe-{label}")
                hostile(root)
                output = self.tmp / f"unsafe-{label}.tar.gz"
                with self.assertRaisesRegex(ValueError, "unsafe"):
                    m.backup(root, output, m.REVISION)
                self.assertFalse(output.exists())

    def test_content_and_size_limits(self):
        data = self.files["etc/config/network"]
        for index, (content, pattern) in enumerate((
            (b"#!/bin/sh\nreboot\n", "executable content"),
            (b"config x\n\0binary\n", "binary"),
            (b"config x\n\xff\xfe\n", "UTF-8"),
            (b"config x\n\x1b[31mred\n", "control character"),
            (b"", "size"),
        )):
            with self.subTest(pattern=pattern):
                root = self.stage({"network": content}, name=f"content-{index}")
                with self.assertRaisesRegex(ValueError, pattern):
                    m.backup(root, self.tmp / f"content-{index}.tar.gz", m.REVISION)

        root = self.stage({"network": b"#" + b"x" * m.MAX_FILE}, "oversize")
        with self.assertRaisesRegex(ValueError, "size"):
            m.backup(root, self.tmp / "oversize.tar.gz", m.REVISION)

        root = self.stage({"network": data, "system": self.files["etc/config/system"]},
                          "too-total")
        with patch.object(m, "MAX_TOTAL", 8), self.assertRaisesRegex(ValueError, "too large"):
            m.backup(root, self.tmp / "too-total.tar.gz", m.REVISION)

    def test_read_change_is_rejected(self):
        root = self.stage({"network": self.files["etc/config/network"]})
        target = root / "network"
        real = os.fdopen

        class Changing:
            def __init__(self, stream):
                self.stream = stream

            def read(self, size):
                target.write_bytes(target.read_bytes() + b"#")
                return self.stream.read(size)

            def fileno(self):
                return self.stream.fileno()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return self.stream.__exit__(*args)

        def spy(descriptor, mode="r", *args, **kwargs):
            stream = real(descriptor, mode, *args, **kwargs)
            return Changing(stream) if mode == "rb" else stream

        output = self.tmp / "changed.tar.gz"
        with patch.object(m.os, "fdopen", spy), \
                self.assertRaisesRegex(ValueError, "changed"):
            m.backup(root, output, m.REVISION)
        self.assertFalse(output.exists())

    def test_directory_revision_and_output_safety(self):
        root = self.stage({"network": self.files["etc/config/network"]})

        soft = self.tmp / "linked-configs"
        soft.symlink_to(root)
        with self.assertRaisesRegex(ValueError, "directory"):
            m.backup(soft, self.tmp / "linked.tar.gz", m.REVISION)
        traversal = root / ".." / root.name
        with self.assertRaisesRegex(ValueError, "directory"):
            m.backup(traversal, self.tmp / "traversal.tar.gz", m.REVISION)
        plain = self.tmp / "not-a-directory"
        plain.write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "directory"):
            m.backup(plain, self.tmp / "plain.tar.gz", m.REVISION)

        for index, revision in enumerate(("latest", "", "r" + "a" * 70, "r1-\xff")):
            with self.subTest(revision=revision):
                output = self.tmp / f"revision-{index}.tar.gz"
                with self.assertRaisesRegex(ValueError, "revision"):
                    m.backup(root, output, revision)
                self.assertFalse(output.exists())

        custom = self.tmp / "custom.tar.gz"
        m.backup(root, custom, "r11111-aaaaaaaaaa")
        self.assertEqual(m.verify(custom, "r11111-aaaaaaaaaa")["files"], 1)
        with self.assertRaisesRegex(ValueError, "revision"):
            m.verify(custom, m.REVISION)

        existing = self.tmp / "existing.tar.gz"
        existing.write_bytes(b"keep me")
        with self.assertRaises(FileExistsError):
            m.backup(root, existing, m.REVISION)
        self.assertEqual(existing.read_bytes(), b"keep me")

        linked = self.tmp / "linked-parent"
        linked.symlink_to(self.tmp)
        with self.assertRaisesRegex(ValueError, "directory"):
            m.backup(root, linked / "new.tar.gz", m.REVISION)
        with self.assertRaisesRegex(ValueError, "directory"):
            m.backup(root, self.tmp / "missing" / "new.tar.gz", m.REVISION)


class CommandLine(Bundle):
    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "firmware.migrate", *args],
                              cwd=TOP, capture_output=True, text=True, timeout=30)

    def test_summary_never_prints_content(self):
        secret = b"TOP-SECRET-CONFIG-VALUE-9f3a"
        files = dict(self.files)
        files["etc/config/network"] += b"\toption secret '" + secret + b"'\n"
        backup = self.save(m.encode(files))
        output = self.tmp / "cli.tar.gz"
        result = self.cli("migrate", str(backup), str(output),
                          "--revision", m.REVISION, "--mode", m.KEEP)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(secret.decode(), result.stdout + result.stderr)
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        record = json.loads(result.stdout)
        self.assertEqual(record["mode"], m.KEEP)
        self.assertEqual(record["selected"], len(files))

        checked = self.cli("verify", str(backup), "--revision", m.REVISION)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertNotIn(secret.decode(), checked.stdout + checked.stderr)
        self.assertEqual(json.loads(checked.stdout)["files"], len(files))

    def test_rejection_has_no_content(self):
        bad = self.save(m.encode(self.files, "r11111-aaaaaaaaaa"), "old.tar.gz")
        result = self.cli("verify", str(bad))
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("REJECT:"), result.stderr)
        self.assertNotIn("config interface", result.stdout + result.stderr)
        self.assertIn("revision", result.stderr)

    def test_backup_cli_and_interop(self):
        secret = b"TOP-SECRET-CONFIG-VALUE-9f3a"
        root = self.tmp / "cli-configs"
        root.mkdir()
        (root / "network").write_bytes(
            self.files["etc/config/network"] + b"\toption secret '" + secret + b"'\n")
        (root / "system").write_bytes(self.files["etc/config/system"])
        (root / "shadow").write_bytes(b"root:*:19000:0:99999:7:::\n")
        output = self.tmp / "cli-staged.tar.gz"

        result = self.cli("backup", str(root), str(output), "--revision", m.REVISION)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(secret.decode(), result.stdout + result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["files"], 2)
        self.assertEqual(summary["configs"], 2)
        self.assertEqual(summary["archive_sha256"],
                         hashlib.sha256(output.read_bytes()).hexdigest())
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)

        checked = self.cli("verify", str(output), "--revision", m.REVISION)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertEqual(json.loads(checked.stdout)["files"], 2)
        self.assertNotIn(secret.decode(), checked.stdout + checked.stderr)

        kept = self.tmp / "cli-keep.tar.gz"
        outcome = self.cli("migrate", str(output), str(kept),
                           "--revision", m.REVISION, "--mode", "keep")
        self.assertEqual(outcome.returncode, 0, outcome.stderr)
        self.assertEqual(json.loads(outcome.stdout)["selected"], 2)
        dropped = self.tmp / "cli-reset.tar.gz"
        outcome = self.cli("migrate", str(output), str(dropped),
                           "--revision", m.REVISION, "--mode", "reset")
        self.assertEqual(outcome.returncode, 0, outcome.stderr)
        self.assertEqual(json.loads(outcome.stdout)["selected"], 0)

    def test_backup_cli_rejections_are_clean(self):
        empty = self.tmp / "cli-empty"
        empty.mkdir()
        result = self.cli("backup", str(empty), str(self.tmp / "cli-empty.tar.gz"))
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stderr.startswith("REJECT:"), result.stderr)
        self.assertNotIn("config interface", result.stdout + result.stderr)
        self.assertNotIn("option ", result.stdout + result.stderr)
        self.assertFalse((self.tmp / "cli-empty.tar.gz").exists())

        source = self.tmp / "cli-source"
        source.mkdir()
        (source / "network").write_bytes(self.files["etc/config/network"])
        output = self.tmp / "cli-source.tar.gz"
        made = self.cli("backup", str(source), str(output))
        self.assertEqual(made.returncode, 0, made.stderr)
        again = self.cli("backup", str(source), str(output))
        self.assertEqual(again.returncode, 1)
        self.assertTrue(again.stderr.startswith("REJECT:"), again.stderr)

        bad = self.cli("backup", str(source), str(self.tmp / "cli-rev.tar.gz"),
                       "--revision", "latest")
        self.assertEqual(bad.returncode, 1)
        self.assertIn("revision", bad.stderr)
        self.assertFalse((self.tmp / "cli-rev.tar.gz").exists())

        custom = self.tmp / "cli-custom.tar.gz"
        crossed = self.cli("backup", str(source), str(custom),
                           "--revision", "r11111-aaaaaaaaaa")
        self.assertEqual(crossed.returncode, 0, crossed.stderr)
        mismatch = self.cli("verify", str(custom))
        self.assertEqual(mismatch.returncode, 1)
        self.assertIn("revision", mismatch.stderr)
        matched = self.cli("verify", str(custom), "--revision", "r11111-aaaaaaaaaa")
        self.assertEqual(matched.returncode, 0, matched.stderr)
        self.assertEqual(json.loads(matched.stdout)["files"], 1)


if __name__ == "__main__":
    unittest.main()
