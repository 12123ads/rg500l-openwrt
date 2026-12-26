"""Run the device verifier against the project MTK test certificate profiles."""
import gzip
import hashlib
import os
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from firmware import TOP, WORK, image, mtdpolicy, ubi
from kernel import mtk, pack


BINDING = dict(serial=12, batch="ab"*16, preinit="cd"*32)


HARNESS = r"""
#include "abinner.h"
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv)
{
    if (argc != 13) return 2;
    unsigned slot = atoi(argv[1]);
    struct ab_release release = {0};
    struct ab_payloads files;
    struct ab_slot *s = &release.slots[slot];
    release.serial = atoi(argv[10]);
    release.version = release.serial >= 10 ? 2 : 1;
    strcpy(release.batch, argv[11]);
    strcpy(s->preinit, argv[12]);
    s->root_lebs = atoi(argv[2]);
    s->data_lebs = 940-s->root_lebs;
    strcpy(s->kernel, argv[3]);
    strcpy(s->root_sha256, argv[4]);
    for (unsigned i = 0; i < 3; i++) {
        int fd = open(argv[7+i], O_RDONLY);
        if (fd < 0) return 2;
        files.fd[slot][12+i] = fd;
        struct ab_region *r = &s->regions[12+i];
        r->length = lseek(fd, 0, SEEK_END);
        r->mtd = 27+13*slot+i;
        if (i < 2) strcpy(r->sha256, argv[5+i]);
    }
    int rc = ab_inner(&release, &files, slot);
    for (unsigned i = 12; i <= 14; i++)
        if (lseek(files.fd[slot][i], 0, SEEK_CUR) != s->regions[i].length)
            return 2;
    return rc >= 0 ? 0 : rc == -1 ? 1 : 2;
}
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def profile(folder, med, *, pid_med=None):
    init = bytearray(64)
    init[:7] = b"\x7fELF\x02\x01\x01"
    init[18] = 0xb7
    init += b"RG-OVERLAY verified resident\n\0"
    if pid_med is None:
        pid_med = med
    if pid_med:
        init += b"/sys/kernel/rg500l_med_start\0/proc/device-tree/chosen/rg500l,med-resident\0"
    (folder / "init").write_bytes(init)
    (folder / "init").chmod(0o755)
    archive = subprocess.check_output(["cpio", "--quiet", "-o", "-H", "newc", "--owner=0:0"],
                                      cwd=folder, input=b"init\n")
    config = b"CONFIG_ARM64=y\n"
    if med:
        config += b"CONFIG_RG500L_MED=y\nCONFIG_RG500L_MED_RESIDENT=y\nCONFIG_MTK_TINYSYS_MEDMCU_SUPPORT=y\n"
    kernel = bytes(56) + b"ARM\x64" + bytes(4) + b"IKCFG_ST" + gzip.compress(config) + b"IKCFG_ED"
    if med:
        kernel += b"RG-MED resident transport\0rg500l_med_start\0"
    return kernel + gzip.compress(archive)


class Inner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        cls.addClassCleanup(tmp.cleanup)
        cls.tmp = Path(tmp.name)
        staging = WORK / "openwrt/staging_dir"
        cc, = staging.glob("toolchain-*/bin/aarch64-openwrt-linux-musl-gcc")
        usr = staging / "target-aarch64_cortex-a53_musl/usr"
        fdt, = (WORK / "openwrt/build_dir/host").glob("u-boot-*/scripts/dtc/libfdt")
        nand = TOP / "firmware/nand"
        cls.exe = cls.tmp / "inner"
        subprocess.run([cc, "-O2", "-static", "-Wall", "-Werror",
                        "-I", nand, "-I", usr / "include", "-I", fdt,
                        nand / "abinner.c", nand / "abprofile.c", fdt / "fdt.c", fdt / "fdt_ro.c",
                        fdt / "fdt_check.c", "-x", "c", "-", "-x", "none",
                        usr / "lib/libmbedcrypto.a", usr / "lib/libz.a", "-o", cls.exe],
                       input=HARNESS.encode(), check=True,
                       env=dict(os.environ, STAGING_DIR=str(staging), TMPDIR=str(cls.tmp)))
        cls.kernel = profile(cls.tmp, False)
        cls.med_kernel = profile(cls.tmp, True)
        cls.key = sha(cls.kernel)
        squash = bytearray(4096)
        squash[:4] = b"hsqs"
        struct.pack_into("<Q", squash, 40, 253)
        cls.volume = bytes(squash).ljust(24 * ubi.LEB, b"\xff")
        cls.signer = mtk.TestSigner(TOP / "private/keys")
        cls.sig = cls.signer.sign_pair(ubi.original("a")[1], ubi.payload(cls.volume), b"")
        cls.tree = image.release_tree(cls.key, cls.volume, "a", **BINDING)
        cls.boot = image.sign(cls.kernel, cls.tree)

    def verify(self, expected, *, boot=None, sig=None, volume=None, slot=0, key=None,
               binding=BINDING):
        boot = self.boot if boot is None else boot
        sig = self.sig if sig is None else sig
        volume = self.volume if volume is None else volume
        paths = [self.tmp / name for name in ("boot", "sig", "media")]
        paths[0].write_bytes(boot)
        paths[1].write_bytes(sig)
        # Only the logical blocks are consumed here. abmedia checks UBI headers.
        with paths[2].open("wb") as media:
            for i in range(len(volume)//ubi.LEB):
                media.seek((i+3)*ubi.PEB-ubi.LEB)
                media.write(volume[i*ubi.LEB:(i+1)*ubi.LEB])
        result = subprocess.run(["qemu-aarch64", self.exe, str(slot), str(len(volume)//ubi.LEB),
                                 key or self.key, sha(volume), sha(boot), sha(sig), *paths,
                                 str(binding["serial"]), binding["batch"], binding["preinit"]],
                                timeout=15)
        self.assertEqual(result.returncode, expected)

    def test_profiles(self):
        self.verify(0)
        volume = self.volume.ljust(32*ubi.LEB, b"\xff")
        tree = image.release_tree(self.key, volume, "b", **BINDING)
        self.verify(0, slot=1, volume=volume, boot=image.sign(self.kernel, tree))
        self.verify(1, slot=1)
        self.verify(1, volume=volume)

    def test_versioned_partition_permissions(self):
        for slot, serial in enumerate((10, 12)):
            active, peer = "ab"[slot], "ba"[slot]
            binding = dict(BINDING, serial=serial)
            tree = image.release_tree(self.key, self.volume, active, **binding)
            self.verify(0, slot=slot, binding=binding, boot=image.sign(self.kernel, tree))

            # Preserve the peer suffix and permissions but alter its physical label.
            altered = tree.replace(f"mcf1_{peer}\0".encode(), f"mcf9_{peer}\0".encode(), 1)
            self.verify(1, slot=slot, binding=binding, boot=image.sign(self.kernel, altered))

            for version, label, writable in ((serial, "loader_ext_" + peer, False),
                                             (serial, "boot_" + active, True),
                                             (serial, "preloader_backup", True),
                                             (serial, "mcf1_" + peer, False)):
                with self.subTest(slot=active, serial=version, label=label):
                    policy = mtdpolicy.release_policy(active, serial=version)
                    next(row for row in policy if row[0] == label)[3] = writable
                    expected = dict(BINDING, serial=version)
                    # Re-sign exactly one changed permission with canonical node/property order.
                    with patch.object(mtdpolicy, "release_policy", return_value=policy):
                        wrong = image.release_tree(self.key, self.volume, active, **expected)
                    self.verify(1, slot=slot, binding=expected, boot=image.sign(self.kernel, wrong))

    def test_signed_transport_modes(self):
        path = self.tmp / "transport.dtb"
        for slot, active in enumerate("ab"):
            for serial, med in ((38, False), (39, True), (40, False), (40, True),
                                (41, False), (41, True)):
                with self.subTest(slot=active, serial=serial, med=med):
                    binding = dict(BINDING, serial=serial)
                    kernel = self.med_kernel if med else self.kernel
                    key = sha(kernel)
                    tree = image.release_tree(key, self.volume, active, med=med, **binding)
                    self.verify(0, slot=slot, key=key, binding=binding, boot=image.sign(kernel, tree))
                    if serial <= 39:
                        path.write_bytes(tree)
                        option = "-d" if med else "-p"
                        subprocess.run(["fdtput", option, path, "/chosen", "rg500l,med-resident"],
                                       check=True)
                        self.verify(1, slot=slot, binding=binding,
                                    key=key, boot=image.sign(kernel, path.read_bytes()))

    def test_signed_invalid_med_properties(self):
        path = self.tmp / "med-properties.dtb"
        for slot, serial in ((0, 39), (1, 39), (1, 41)):
            binding = dict(BINDING, serial=serial)
            tree = image.release_tree(sha(self.med_kernel), self.volume, "ab"[slot], med=True, **binding)
            for options, prop, values in ((["-t", "s"], "rg500l,med-resident", ["enabled"]),
                                          ([], "rg500l,med-trial", []),
                                          ([], "rg500l,med-peer", []),
                                          ([], "rg500l,unknown", [])):
                with self.subTest(slot=slot, serial=serial, prop=prop):
                    path.write_bytes(tree)
                    subprocess.run(["fdtput", *options, path, "/chosen", prop, *values], check=True)
                    self.verify(1, slot=slot, binding=binding,
                                key=sha(self.med_kernel), boot=image.sign(self.med_kernel, path.read_bytes()))
        path.write_bytes(self.tree)
        subprocess.run(["fdtput", path, "/chosen", "rg500l,med-resident"], check=True)
        self.verify(1, boot=image.sign(self.kernel, path.read_bytes()))

    def test_pid1_bootargs(self):
        path = self.tmp / "bootargs.dtb"
        binding = dict(BINDING, serial=40)
        for med, kernel in ((False, self.kernel), (True, self.med_kernel)):
            key = sha(kernel)
            tree = image.release_tree(key, self.volume, "a", med=med, **binding)
            for args in ("panic=8 ubi.mtd=28", "panic=8 rdinit=/init", "panic=8 bootslot=a"):
                with self.subTest(med=med, args=args):
                    path.write_bytes(tree)
                    subprocess.run(["fdtput", "-t", "s", path, "/chosen", "bootargs", args], check=True)
                    self.verify(1, key=key, binding=binding, boot=image.sign(kernel, path.read_bytes()))

    def test_duplicate_signed_med_marker(self):
        binding = dict(BINDING, serial=40)
        path = self.tmp / "duplicate-marker.dtb"
        path.write_bytes(image.release_tree(sha(self.med_kernel), self.volume, "a", med=True, **binding))
        # fdtput replaces existing keys. Rename a second, equal-length key in the string table.
        subprocess.run(["fdtput", path, "/chosen", "second-med-resident"], check=True)
        duplicate = path.read_bytes().replace(b"second-med-resident\0", b"rg500l,med-resident\0", 1)
        self.verify(1, binding=binding, key=sha(self.med_kernel), boot=image.sign(self.med_kernel, duplicate))

    def test_pair_compares_verified_modes(self):
        # Exercise the same pair gate as both the ROM manager and offline target tool.
        src = r"""
#include "abinner.h"
#include <assert.h>
static int modes[2];
int ab_check_payloads(const struct ab_slot *s, const struct ab_payloads *f, unsigned i)
{ (void)s; (void)f; (void)i; return 0; }
int ab_inner(const struct ab_release *r, const struct ab_payloads *f, unsigned i)
{ (void)r; (void)f; return modes[i]; }
int main(void) {
    struct ab_release r = {0};
    struct ab_payloads f = {0};
    for (int a=-1; a<=1; a++) for (int b=-1; b<=1; b++) {
        modes[0]=a; modes[1]=b;
        assert((ab_inner_pair(&r,&f)==0) == (a>=0 && a==b));
    }
    return 0;
}
"""
        program = self.tmp / "pair"
        cc, env = image.toolchain()
        subprocess.run([cc, "-static", "-Werror", "-I", TOP / "firmware/nand", "-x", "c",
                        "-", "-o", program], env=env, input=src.encode(), check=True)
        subprocess.run(["qemu-aarch64", program], check=True)

    def test_transport_disagreement(self):
        binding = dict(BINDING, serial=40)
        for mode in (False, True):
            for kernel in (profile(self.tmp, not mode), profile(self.tmp, mode, pid_med=not mode)):
                tree = image.release_tree(sha(kernel), self.volume, "a", med=mode, **binding)
                self.verify(1, binding=binding, key=sha(kernel), boot=image.sign(kernel, tree))

    def test_manifest_binding(self):
        for field, value in (("serial", 9), ("batch", "ef"*16), ("preinit", "ac"*32)):
            with self.subTest(field=field):
                self.verify(1, binding=dict(BINDING, **{field: value}))
        other = dict(BINDING, batch="12"*16)
        boot = image.sign(self.kernel, image.release_tree(self.key, self.volume, "b", **other))
        self.verify(0, slot=1, boot=boot, binding=other)
        self.verify(1, slot=1, boot=boot)

    def test_signed_missing_fields_and_permissions(self):
        path = self.tmp / "modified.dtb"
        parts = image.PARTITIONS_PATH + "/partition@"
        for option, node, prop in (("-d", "/chosen", "rg500l,release"),
                                   ("-d", "/chosen", "rg500l,preinit-sha256"),
                                   ("-d", parts+"0", "read-only"),
                                   ("-p", parts+"700000", "read-only")):
            with self.subTest(node=node, prop=prop):
                path.write_bytes(self.tree)
                subprocess.run(["fdtput", option, path, node, prop], check=True)
                self.verify(1, boot=image.sign(self.kernel, path.read_bytes()))

    def test_resigned_tree(self):
        for name, tree in [
                ("action", self.tree.replace(b"ab-a\0", b"ab-b\0", 1)),
                ("selector", self.tree.replace(b"rg500l,ab-a", b"rg500l,ab-b")),
                ("data", self.tree.replace(b"916\0", b"915\0")),
                ("root", self.tree.replace(sha(self.volume).encode(), b"0"*64)),
                ("kernel", self.tree.replace(self.key.encode(), b"0"*64))]:
            with self.subTest(name=name):
                self.verify(1, boot=image.sign(self.kernel, tree))
        self.verify(1, boot=image.sign(self.kernel+b"x", self.tree))

    def test_corruption(self):
        for name, data, offsets in [
                ("sig", self.sig, (64, 693, 2220, 2917, 3235, 3673, 3679)),
                ("boot", self.boot, (64, 2048, -8, -1)),
                ("volume", self.volume, (100, 254, 1024, 4096))]:
            for offset in offsets:
                with self.subTest(name=name, offset=offset):
                    bad = bytearray(data)
                    bad[offset] ^= 1
                    self.verify(1, **{name: bad})
        self.verify(1, sig=self.sig[:-1])
        self.verify(1, boot=self.boot+b"\0")

    def test_resigned_boot_padding(self):
        n = mtk.u32(self.boot, 8)
        header, payload = pack.unsigned(self.boot[2048:2048+n], self.tree)
        damaged = payload[:n]+b"\1"+payload[n+1:]
        pair = self.signer.sign_pair(self.boot[2048+len(payload):], damaged, header)
        self.verify(1, boot=header+damaged+pair)
