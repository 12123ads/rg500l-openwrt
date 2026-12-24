"""ARM64 verifier with ephemeral keys, synthetic payloads and host or ARM64 usign."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from firmware import WORK, abmedia, abrelease, mtdpolicy, ubi, upgrade


VENDOR_INFO = b"PLATFORM=mt6890\r\nQL_ENDC=ENDC_211028\r\n"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def put(path, data):
    path.write_bytes(data)
    path.chmod(0o600)


class Manifest(unittest.TestCase):
    target = False

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        cls.addClassCleanup(tmp.cleanup)
        d = cls.d = Path(tmp.name).resolve()
        cls.public, cls.secret = d / "key.pub", d / "key.sec"
        subprocess.run([upgrade.USIGN, "-G", "-p", cls.public, "-s", cls.secret], check=True)
        cls.record = dict(format=abrelease.FORMAT_V2, vendor_info=abrelease.vendor_metadata(VENDOR_INFO), board=upgrade.BOARD,
                          target=upgrade.TARGET, layout=mtdpolicy.AB256_SHA256,
                          serial=10, batch="ab"*16, slots={})
        geo = mtdpolicy.geometry()
        files = dict(boot=upgrade.BOOT, rootfs_sig=upgrade.SIG, rootfs=upgrade.ROOT)
        cls.pins = {}
        cls.payloads = {}
        for slot, ids in zip("ab", [(10, 11, *range(17, 30), 43),
                                     (12, 13, *range(30, 43), 44)], strict=True):
            regions = []
            for number in ids:
                label, offset, capacity = geo[number]
                base = label[:-2]
                name = files.get(base, base)
                system = base in files
                data = label.encode() * 3000
                if base == "rootfs_sig":
                    data = data[:3680]
                if system:
                    cls.payloads[slot, name] = data
                pin = "" if system else sha(base.encode())
                if not system:
                    cls.pins[base] = pin
                regions.append(dict(name=name, label=label, offset=offset, capacity=capacity,
                                    mtd=number, kind="system" if system else "clone",
                                    length=len(data) if system else capacity,
                                    sha256=sha(data) if system else pin))
            cls.record["slots"][slot] = dict(kernel=sha(slot.encode()), preinit="d"*64,
                                             root_sha256=slot*64, root_lebs=24,
                                             data_lebs=916, regions=regions)
        stage = WORK / "openwrt/staging_dir"
        command = f"'{upgrade.USIGN.resolve()}'"
        if cls.target:
            cls.pins = abrelease.pins_from_backup(Path(os.environ["RG_AB_BACKUP"]))
            root = (WORK / "openwrt/build_dir/target-aarch64_cortex-a53_musl/root-mediatek").resolve()
            usign = root / "usr/bin/usign"
            command = f"'{shutil.which('qemu-aarch64')}' -L '{root}' '{usign}'"
            cls.record = json.loads(cls.produce())
        (d / "abparts.h").write_bytes(abrelease.header(cls.pins))
        (d / "main.c").write_text(r"""
#include "abmanifest.h"
#include <stdio.h>
#include <fcntl.h>
#include <string.h>
#include <unistd.h>
int main(int argc, char **argv) {
    struct ab_release out;
    struct ab_payloads files;
    int retain = argc == 5;
    int rc = retain ? ab_verify_open(argv[1], argv[2], &out, &files) :
        (argc == 3 ? ab_verify : !strcmp(argv[3], "cached") ? ab_verify_cached_manifest :
         ab_verify_manifest)(argv[1], argv[2], &out);
    if (rc == -1) return 1;
    if (rc) return 2;
    if (retain) {
        if (rename(argv[3], argv[4])) return 3;
        for (int i = 0; i < 2; i++)
            for (int j = 0; j < 16; j++) {
                int fd = files.fd[i][j];
                struct ab_region *r = &out.slots[i].regions[j];
                if (r->kind == AB_CLONE) {
                    if (fd != -1) return 4;
                    continue;
                }
                char hash[65];
                if (fcntl(fd, F_GETFD) != FD_CLOEXEC ||
                    ab_sha256_fd(fd, r->length, hash) || strcmp(hash, r->sha256) ||
                    lseek(fd, 0, SEEK_CUR) != 0) return 5;
            }
        ab_close_payloads(&files);
        ab_close_payloads(&files);
    }
    printf("%u %s %s %u %s\n", out.serial, out.batch, out.manifest_sha256,
           out.slots[1].root_lebs, out.slots[0].regions[12].sha256);
    return 0;
}
""")
        verifier = d / "verify"
        verifier.write_text(f"""#!/bin/sh
if [ -f '{d}/replace' ]; then
    /bin/mv '{d}/replace' '{d}/release/a/{upgrade.BOOT}' || exit 2
fi
exec {command} "$@"
""")
        verifier.chmod(0o700)
        usr = stage / "target-aarch64_cortex-a53_musl/usr"
        cc, = stage.glob("toolchain-aarch64*/bin/aarch64-openwrt-linux-musl-gcc")
        cls.binary = d / "check"
        subprocess.run([cc, "-static", "-Os", "-Wall", "-Wextra", "-Werror",
                        "-I", d, "-I", "firmware/nand", "-I", usr / "include",
                        f'-DAB_TEST_USIGN="{verifier}"', d / "main.c", "firmware/nand/abmanifest.c",
                        usr / "lib/libmbedcrypto.a", "-o", cls.binary],
                       env=dict(os.environ, STAGING_DIR=str(stage.resolve()), TMPDIR=str(d)),
                       check=True, timeout=60)

    def setUp(self):
        self.tree = self.d / "release"
        self.tree.mkdir(0o700)
        self.addCleanup(shutil.rmtree, self.tree)
        for slot in "ab":
            (self.tree / slot).mkdir(0o700)
        for (slot, name), data in self.payloads.items():
            put(self.tree / slot / name, data)
        put(self.tree / "vendor_info", VENDOR_INFO)
        self.sign(canonical(self.record))

    def sign(self, data):
        put(self.tree / "manifest.json", data)
        put(self.tree / "manifest.sig", upgrade.sign(data, self.secret))

    def check(self, good=False, previous=False, record=None, replace=None, cached=False, destination=None):
        args = ["qemu-aarch64", self.binary, self.tree, self.public]
        if cached:
            args.append("cached")
        elif previous:
            args.append("previous")
        if replace:
            args.extend([replace, destination or self.tree / "a" / upgrade.BOOT])
        run = subprocess.run(args, capture_output=True, timeout=10)
        self.assertEqual(run.returncode, 0 if good else 1, run.stderr)
        if good:
            rec = record or self.record
            self.assertEqual(run.stdout.decode().split(), [
                str(rec["serial"]), rec["batch"], sha(canonical(rec)),
                str(rec["slots"]["b"]["root_lebs"]), sha(self.payloads["a", upgrade.BOOT])])

    @classmethod
    def produce(cls, batch="ab"*16, *, serial=10, payloads=None):
        slots = [abrelease.Candidate(
            abmedia.Bundle(s, *(cls.payloads[s, f] for f in abmedia.NAMES)),
            sha(s.encode()), "d"*64, s.encode()*(24*ubi.LEB)) for s in "ab"]
        return abrelease.record(serial, batch, slots, cls.pins, payloads,
                                vendor_info=VENDOR_INFO if serial >= 10 else None)

    def test_payload_descriptors(self):
        replacement = self.d / "new-boot"
        put(replacement, b"other")
        self.check(True, replace=replacement)
        self.check()

    def test_v2_shared_descriptors_and_previous(self):
        put(self.tree / "vendor_info", VENDOR_INFO)
        files = {pattern.replace("*", ""): base.encode() for base, pattern in abrelease.OTA_NAMES.items()}
        payload = self.tree / "payload"
        payload.mkdir(0o700)
        for name, blob in files.items():
            put(payload / name, blob)
        raw = self.produce(serial=2147483647, payloads=files)
        rec = json.loads(raw)
        self.sign(raw)
        self.check(True, record=rec, cached=True)
        replacement = self.d / "replaced-payload"
        put(replacement, b"bad")
        self.check(True, record=rec, replace=replacement, destination=payload / "tee.img")
        self.check()
        put(payload / "tee.img", b"tee")
        put(payload / "unexpected.img", b"x")
        self.check()
        shutil.rmtree(payload)
        self.check(cached=True)
        (self.tree / "vendor_info").unlink()
        for slot in "ab":
            shutil.rmtree(self.tree / slot)
        self.check(True, previous=True, record=rec)

    def test_v2_source_binding(self):
        put(self.tree / "vendor_info", VENDOR_INFO)
        clones = self.produce(serial=10)
        self.sign(clones)
        self.check(True, record=json.loads(clones))
        raw = self.produce(serial=10, payloads={"modem-fw.img": b"firmware"})
        payload = self.tree / "payload"
        payload.mkdir(0o700)
        put(payload / "modem-fw.img", b"firmware")
        rec = json.loads(raw)
        self.sign(raw)
        self.check(True, record=rec)
        for slot in "ab":
            shutil.rmtree(self.tree / slot)
        shutil.rmtree(payload)
        (self.tree / "vendor_info").unlink()
        for index, key, value in [(0, "kind", "pinned"), (0, "length", 1),
                                  (2, "name", "dsp.img"), (2, "name", "modem/../bad.img"),
                                  (2, "name", "modem" + "x"*86 + ".img"), (2, "kind", "clone"),
                                  (2, "length", 2), (2, "sha256", "0"*64),
                                  (12, "kind", "payload")]:
            with self.subTest(index=index, key=key, value=value):
                wrong = copy.deepcopy(rec)
                slots = "a" if index == 2 and key in ("length", "sha256") else "ab"
                for slot in slots:
                    wrong["slots"][slot]["regions"][index][key] = value
                self.sign(canonical(wrong))
                self.check(previous=True)
        for serial, fmt in [(9, abrelease.FORMAT_V2), (10, "rg500l-ab256-release-v1")]:
            self.sign(canonical(dict(rec, serial=serial, format=fmt)))
            self.check(previous=True)

    def test_resigned_vendor_mode(self):
        record = json.loads(self.produce(serial=10))
        for raw in (b"QL_ENDC=ENDC_250101\n", b"QL_ENDC=ENDC_211028\nENDC=ENDC_211028\n",
                    b"QL_ENDC=ENDC_211028\rX=1", b"X=1\n", b"QL_ENDC=ENDC_211028\n\x00"):
            with self.subTest(raw=raw):
                record["vendor_info"].update(sha256=sha(raw), length=len(raw))
                self.sign(canonical(record))
                put(self.tree / "vendor_info", raw)
                self.check()
                self.check(cached=True)

    def test_all_payloads(self):
        for (slot, name), data in self.payloads.items():
            with self.subTest(slot=slot, name=name):
                path = self.tree / slot / name
                put(path, bytes([data[0] ^ 1]) + data[1:])
                self.check()
                put(path, data)

    def test_wrong_batch_signature(self):
        put(self.tree / "manifest.sig", upgrade.sign(self.produce("cd"*16), self.secret))
        put(self.tree / "manifest.json", self.produce())
        self.check()
        for slot in "ab":
            shutil.rmtree(self.tree / slot)
        self.check(previous=True)

    def test_other_formats(self):
        for rec in [dict(self.record, serial=7), dict(self.record, format="sysupgrade")]:
            self.sign(canonical(rec))
            self.check()

    def test_host_producer(self):
        data = self.produce()
        self.sign(data)
        self.check(True, record=json.loads(data))

    def test_boot_manifest(self):
        put(self.tree / "a" / upgrade.BOOT, b"damaged")
        self.check(True, cached=True)
        self.check()
        (self.tree / "manifest.sig").write_bytes(b"invalid")
        self.check(cached=True)

    def test_full_and_previous(self):
        self.check(True)
        self.check(previous=True)
        for slot in "ab":
            (self.tree / slot).rename(self.d / slot)
        self.check()
        (self.tree / "vendor_info").unlink()
        self.check(True, previous=True)
        (self.tree / "manifest.sig").chmod(0o644)
        self.check(previous=True)

    def test_resigned(self):
        for index, key, value in [(0, "mtd", 11), (15, "offset", 1), (1, "sha256", "0"*64),
                                  (12, "kind", "pinned"), (13, "length", 0),
                                  (14, "name", "../rootfs.ubi"), (15, "capacity", 1)]:
            with self.subTest(index=index, key=key):
                rec = copy.deepcopy(self.record)
                rec["slots"]["a"]["regions"][index][key] = value
                self.sign(canonical(rec))
                self.check()
        data = canonical(self.record)
        for bad in [data[:-1], data+b"\0", data+b" "*16384, b'{"serial":10,'+data[1:],
                    data.replace(b'"serial":10', b'"serial":010'), data.replace(b":10,", b":7,"),
                    data.replace(b":10,", b":2147483648,"), data.replace(b"ab"*16, b"AB"*16),
                    data.replace(b'":', b'": ', 1), data.replace(b"mt6890", b"mt6880")]:
            self.sign(bad)
            self.check()

    def test_sizes(self):
        for size in [24, 25, 32, 33]:
            rec = copy.deepcopy(self.record)
            rec["serial"] = 12
            for s in rec["slots"].values():
                s.update(root_lebs=size, data_lebs=940-size)
            self.sign(canonical(rec))
            self.check(size <= 32, record=rec)

    def test_replacement_and_modes(self):
        file = self.tree / "a" / upgrade.BOOT
        put(self.d / "replace", file.read_bytes())
        self.check()
        self.assertFalse((self.d / "replace").exists())
        file.chmod(0o640)
        self.check()
        put(file, self.payloads["b", upgrade.BOOT])
        self.check()
        file.unlink()
        self.check()
        other = self.d / "other"
        put(other, self.payloads["a", upgrade.BOOT])
        file.symlink_to(other)
        self.check()
        file.unlink()
        file.hardlink_to(other)
        self.check()
        other.unlink()
        put(self.tree / "b" / ".extra", b"")
        self.check()

    def test_previous_requires_distinct_system_files(self):
        (self.tree / "vendor_info").unlink()
        for slot in "ab":
            (self.tree / slot).rename(self.d / ("removed-" + slot))
        for index in (12, 13, 14):
            rec = copy.deepcopy(self.record)
            slots = rec["slots"]
            slots["b"]["regions"][index]["sha256"] = slots["a"]["regions"][index]["sha256"]
            self.sign(canonical(rec))
            self.check(previous=True)

    def test_signature(self):
        path = self.tree / "manifest.sig"
        sig = path.read_bytes()
        put(path, sig.replace(b"signed", b"Signed"))
        self.check()
        put(path, sig)
        put(self.tree / "manifest.json", canonical(dict(self.record, serial=9)))
        self.check()


@unittest.skipUnless(os.getenv("RG_AB_BACKUP"), "private hardware inputs")
class TargetManifest(Manifest):
    target = True
