"""Offline target media checks with synthetic signed-manifest fields."""
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

from firmware import WORK, persistcheck as pc, ubi

PEB, PAGE, LEB = ubi.PEB, ubi.PAGE, ubi.LEB


def sha(data):
    return hashlib.sha256(data).hexdigest()


def crc(data):
    return zlib.crc32(data) ^ 0xffffffff


MAIN = r"""
#include "abmedia.h"
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
int main(int argc, char **argv)
{
    if (argc != 8) return 2;
    struct ab_slot s = {0};
    struct ab_payloads f;
    unsigned i = atoi(argv[1]);
    s.root_lebs = atoi(argv[2]);
    s.data_lebs = 940-s.root_lebs;
    strcpy(s.root_sha256, argv[3]);
    const char *paths[] = {"boot", "sig", "template"};
    for (unsigned j=12; j<=14; j++) {
        struct ab_region *r = &s.regions[j];
        struct stat st;
        int fd = f.fd[i][j] = open(paths[j-12], O_RDONLY|O_CLOEXEC);
        if (fd < 0 || fstat(fd, &st)) return 2;
        r->length = st.st_size;
        r->mtd = 27+i*13+j-12;
        strcpy(r->sha256, argv[j-8]);
    }
    if (!strcmp(argv[7], "active"))
        return ab_check_active_root(&s, open("installed", O_RDONLY)) ? 1 : 0;
    if (!strcmp(argv[7], "installed"))
        return ab_check_installed(&s, open("installed", O_RDONLY)) ? 1 : 0;
    if (ab_check_payloads(&s, &f, i)) return 1;
    char hash[65];
    if (ab_materialize(&s, f.fd[i][14], argv[7], "out", hash)) return 1;
    if (lseek(f.fd[i][14], 0, SEEK_CUR)) return 2;
    puts(hash);
    return 0;
}
"""


class Material(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        cls.addClassCleanup(tmp.cleanup)
        d = cls.d = Path(tmp.name).resolve()
        ow = WORK / "openwrt"
        stage = ow / "staging_dir"
        cls.host = stage / "host/bin"
        target = stage / "target-aarch64_cortex-a53_musl"
        chain, = stage.glob("toolchain-aarch64*")
        cc = chain / "bin/aarch64-openwrt-linux-musl-gcc"
        tools, = ow.glob("build_dir/target-aarch64*/mtd-utils-*/ipkg-install/usr/sbin")
        for name in ("mkfs.ubifs", "ubinize"):
            wrapper = d / name
            wrapper.write_text(
                f"#!/bin/sh\nexec '{shutil.which('qemu-aarch64')}' '{chain}/lib/libc.so' "
                f"--library-path '{target}/usr/lib:{target}/lib:{chain}/lib' "
                f"'{tools / name}' \"$@\"\n")
            wrapper.chmod(0o700)
        (d / "main.c").write_text(MAIN)
        (d / "abparts.h").write_text("static const struct ab_region ab_expected[2][16] = {0};\n")
        subprocess.run([cc, "-static", "-Os", "-Wall", "-Wextra", "-Werror",
                        "-I", d, "-I", "firmware/nand", "-I", target / "usr/include",
                        f'-DAB_MEDIA_TEST_BIN="{d}"', d / "main.c", "firmware/nand/abmedia.c",
                        "firmware/nand/abmanifest.c", target / "usr/lib/libmbedcrypto.a",
                        "-o", d / "check"], env=dict(os.environ, STAGING_DIR=str(stage)), check=True)
        (d / "empty").mkdir()
        (d / "seed").mkdir(mode=0o700)
        for name in ("upper", "work", "rg-ab"):
            (d / "seed" / name).mkdir(mode=0o700 if name == "rg-ab" else 0o755)
        (d / "seed/rg-ab/current").write_bytes(os.urandom(600000))
        (d / "boot").write_bytes(b"offline boot")
        (d / "sig").write_bytes(b"s"*3680)

    def template(self, r):
        d = self.d
        volume = b"".join(bytes([i])*LEB for i in range(r))
        (d / "root").write_bytes(volume)
        (d / "ini").write_text(
            f"[root]\nmode=ubi\nvol_id=0\nvol_name=rootfs\nvol_type=dynamic\n"
            f"image=root\nvol_size={r*LEB}\n[data]\nmode=ubi\nvol_id=1\n"
            f"vol_name=rootfs_data\nvol_type=dynamic\nimage=data\nvol_size={(940-r)*LEB}\n")
        for path in ("data", "media"):
            (d / path).unlink(missing_ok=True)
        subprocess.run([self.host / "mkfs.ubifs", "-m", str(PAGE), "-e", str(LEB),
                        "-c", str(940-r), "-r", "empty", "-o", "data"], cwd=d, check=True)
        subprocess.run([self.host / "ubinize", "-p", str(PEB), "-m", str(PAGE), "-O",
                        str(PAGE), "-Q", "3289000001", "-o", "media", "ini"], cwd=d, check=True)
        raw = bytearray((d / "media").read_bytes())
        for i in range(2):
            p = i*PEB+PAGE
            raw[p+6] = 1
            struct.pack_into(">I", raw, p+20, pc.TABLE_IO)
            struct.pack_into(">I", raw, p+32, crc(raw[p+PAGE:p+PAGE+pc.TABLE_IO]))
            struct.pack_into(">Q", raw, p+40, i+1)
            struct.pack_into(">I", raw, p+60, crc(raw[p:p+60]))
        self.r, self.volume = r, volume
        return raw

    def check(self, raw, *, valid=False, installed=False, change=None, active=False):
        d = self.d
        (d / "template").write_bytes(raw)
        hashes = [sha(self.volume), sha(b"offline boot"), sha(b"s"*3680), sha(raw)]
        if change is not None:
            hashes[change] = "0"*64
        out = d / "out"
        out.unlink(missing_ok=True)
        result = subprocess.run(["qemu-aarch64", "./check", str(self.r % 2), str(self.r),
                                 *hashes, "active" if active else "installed" if installed else d / "seed"],
                                cwd=d, stdout=subprocess.PIPE, timeout=60)
        self.assertEqual(result.returncode, 0 if valid else 1)
        self.assertFalse(list(d.glob("rg-ab-media.*")))
        if not valid or installed or active:
            self.assertFalse(out.exists())
            return
        image = out.read_bytes()
        prefix = (2+self.r)*PEB
        self.assertEqual(result.stdout.splitlines()[-1].decode(), sha(image))
        self.assertTrue(image[:prefix] == raw[:prefix])
        self.assertGreater(len(image), len(raw))
        with (d / "installed").open("wb") as stream:
            stream.write(image)
            for _ in range(len(image)//PEB, 1024):
                stream.write(pc.ERASED_PEB)
        with (d / "installed").open("rb") as stream:
            pc.verify_stream(stream, self.volume, expanded=True)
        self.check(raw, installed=True, valid=True)
        block = bytearray(image[2*PEB:3*PEB])
        with (d / "installed").open("r+b") as stream:
            stream.seek(len(image))
            struct.pack_into(">Q", block, PAGE+40, 3)
            struct.pack_into(">I", block, PAGE+60, crc(block[PAGE:PAGE+60]))
            stream.write(block)
        self.check(raw, installed=True, valid=True)
        with (d / "installed").open("r+b") as stream:
            stream.seek(len(image)+PEB)
            stream.write(image[2*PEB:3*PEB])
        self.check(raw, installed=True)
        with (d / "installed").open("r+b") as stream:
            stream.seek(len(image))
            stream.write(pc.ERASED_PEB)
            stream.write(pc.ERASED_PEB)
            stream.seek(2*PEB+2*PAGE)
            stream.write(b"x")
        self.check(raw, installed=True)

    def test_active_root(self):
        raw = self.template(24)
        # Keep only one configuration mapping, marked as a UBI copy.
        image = raw[:27*PEB]
        vid = 26*PEB+PAGE
        image[vid+6] = 1
        struct.pack_into(">I", image, vid+20, PAGE)
        struct.pack_into(">I", image, vid+32, crc(image[vid+PAGE:vid+2*PAGE]))
        struct.pack_into(">Q", image, vid+40, 3)
        struct.pack_into(">I", image, vid+60, crc(image[vid:vid+60]))
        with (self.d / "installed").open("wb") as stream:
            stream.write(image)
            for _ in range(27, 1024):
                stream.write(pc.ERASED_PEB)
        self.check(raw, active=True, valid=True)
        with (self.d / "installed").open("r+b", buffering=0) as stream:
            for pos in (2*PAGE, 2*PEB+2*PAGE, vid+PAGE, vid+60):
                stream.seek(pos)
                stream.write(bytes([image[pos] ^ 1]))
                self.check(raw, active=True)
                stream.seek(pos)
                stream.write(image[pos:pos+1])
            stream.seek(len(image)+2*PAGE)
            stream.write(b"x")
            self.check(raw, active=True, valid=True)
            self.check(raw, installed=True)

    def test_real_tools(self):
        for r in (24, 25, 32):
            with self.subTest(r=r):
                self.check(self.template(r), valid=True)

    def test_reject(self):
        self.check(self.template(33))
        raw = self.template(24)
        for i in range(4):
            self.check(raw, change=i)
        self.check(raw[:26*PEB])
        for pos in (2*PAGE, PEB+PAGE+60, 2*PEB+2*PAGE, 26*PEB+24):
            raw[pos] ^= 1
            self.check(raw)
            raw[pos] ^= 1
        for pos, field, value in ((27*PEB+PAGE, 12, 0), (26*PEB, 24, 7)):
            altered = raw.copy()
            struct.pack_into(">I", altered, pos+field, value)
            struct.pack_into(">I", altered, pos+60, crc(altered[pos:pos+60]))
            self.check(altered)
