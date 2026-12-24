"""Exercise the ARM64 cache with ephemeral signed files in a private tree."""
import os
import hashlib
import io
import tarfile
import shutil
import shlex
import subprocess
import unittest

from firmware import HERE, abbuild, image
from tests import test_abmanifest as fixtures


HARNESS = r"""
#include <dirent.h>
#include <stdlib.h>
#include <sys/stat.h>
#include "abruntime.h"
#undef AB_STATE
#undef AB_DROP
#undef AB_KEY
#define AB_STATE "state"
#define AB_DROP "release"
#define AB_KEY "key.pub"
#define AB_SYSUPGRADE "./export"
#define AB_TAR "./tar"
#include "abcache.c"

int main(int argc,char **argv)
{
    if (argc!=2) return 2;
    char hash[65],batch[33];
    atexit(ab_config_end);
    if (!strcmp(argv[1],"capture")) return ab_capture(hash)!=0;
    if (!strcmp(argv[1],"lifetime")) {
        char again[65],dir[128],path[320];
        struct dirent *entry;
        struct stat st;
        DIR *scan;
        int found=0,fd;
        unsigned char byte;
        if (ab_capture(hash)) return 2;
        /* The export stays runnable, but its source is now a different valid
         * archive. Reuse must return the first hash, not re-run the export. */
        if (rename("config2.tgz","config.tgz")) return 3;
        if (ab_capture(again) || strcmp(hash,again)) return 4;
        if (mkdir("upper",0755) || config_restore("upper",hash)) return 5;
        scan=opendir(".");
        while (scan && (entry=readdir(scan)))
            if (!strncmp(entry->d_name,"rg-ab-cache.",12) &&
                snprintf(path,sizeof(path),"%s/config.tgz",entry->d_name) < (int)sizeof(path) &&
                snprintf(dir,sizeof(dir),"%s",entry->d_name) >= 0 &&
                !stat(dir,&st) && st.st_mode==(S_IFDIR|0700) &&
                !stat(path,&st) && st.st_mode==(S_IFREG|0600)) {
                found=1;
                break;
            }
        if (scan) closedir(scan);
        if (!found) return 6;
        fd=open(path,O_RDWR);
        if (fd<0 || pread(fd,&byte,1,0)!=1) return 7;
        byte^=1;
        if (pwrite(fd,&byte,1,0)!=1 || close(fd)) return 8;
        return config_restore("upper",hash)==0;
    }
    if (!strcmp(argv[1],"marker")) return ab_applied(batch,hash)!=0;
    struct ab_txn t={.purpose="repair",.source='a',.target='b',
                     .boot_id="11111111-0000-4abc-8888-000000000000"};
    int reset=!strcmp(argv[1],"reset-seed");
    int upgrade=!strcmp(argv[1],"upgrade-seed") || reset;
    if (reset && ab_config_source("reset")) return 2;
    if (upgrade || !strcmp(argv[1],"standby")) {
        struct ab_package p={.source=upgrade?AB_DROP:AB_CURRENT};
        struct ab_release previous;
        if (ab_verify_open(p.source,AB_KEY,&p.r,&p.f) ||
            ab_verify_cached_manifest(AB_CURRENT,AB_KEY,&previous)) return 2;
        strcpy(t.batch,p.r.batch);
        strcpy(t.manifest_sha256,p.r.manifest_sha256);
        t.serial=p.r.serial;
        if (upgrade) {
            strcpy(t.purpose,"upgrade");
            strcpy(t.phase,"pending");
            strcpy(t.control,"0e0201000f030000");
        } else {
            strcpy(t.phase,"standby");
            strcpy(t.control,"0f0001000e000000");
        }
        if (ab_capture(hash)) return 2;
        strcpy(t.config_sha256,hash);
        int rc=seed_package("state/seed",&p,&previous,&t);
        char state[2];
        if (!rc && (readlink("state/seed/.fs_state",state,2)!=1 || state[0]!='2')) rc=1;
        ab_close_payloads(&p.f);
        return rc;
    }
    return 2;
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
        root = image.TREE / "build_dir/target-aarch64_cortex-a53_musl/root-mediatek"
        command = [shutil.which("qemu-aarch64"), "-L", str(root), "-E",
                   f"LD_LIBRARY_PATH={root}/usr/lib:{root}/lib", str(root / "bin/busybox"), "tar"]
        wrapper = cls.d / "tar"
        wrapper.write_text('#!/bin/sh\nexec ' + shlex.join(command) + ' "$@"\n')
        wrapper.chmod(0o700)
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

    def seed_export(self):
        seed = self.state / "seed"
        seed.mkdir(0o700)
        command = self.d / "export"
        with tarfile.open(self.d / "config.tgz", "w:gz") as archive:
            item = tarfile.TarInfo("etc/config/network")
            data = b"config interface 'wan'\n option apn 'saved.apn'\n"
            item.size = len(data)
            archive.addfile(item, io.BytesIO(data))
            item = tarfile.TarInfo("etc/dropbear/private")
            item.mode = 0o600
            item.size = 4
            archive.addfile(item, io.BytesIO(b"test"))
            item = tarfile.TarInfo("etc/network-link")
            item.type, item.linkname = tarfile.SYMTYPE, "config/network"
            archive.addfile(item)
        (self.d / "config.tgz").chmod(0o600)
        # A second, different valid archive the guest swaps in after capture.
        with tarfile.open(self.d / "config2.tgz", "w:gz") as archive:
            item = tarfile.TarInfo("etc/config/network")
            data = b"config interface 'wan'\n option apn 'mutated.apn'\n"
            item.size = len(data)
            archive.addfile(item, io.BytesIO(data))
        (self.d / "config2.tgz").chmod(0o600)
        command.write_text('#!/bin/sh\nset -e\n[ "$1" = -q ] && [ "$2" = -b ]\n'
                           'exec /bin/cp config.tgz "$3"\n')
        command.chmod(0o700)
        return seed

    def test_owned_config_archive(self):
        """One private archive per operation; later live changes cannot matter."""
        self.seed_export()
        global_name = self.d / "rg-ab-config.tgz"
        sentinel = self.d / "sentinel"
        sentinel.write_bytes(b"pre-existing")
        global_name.symlink_to("sentinel")
        # The guest replaces the export source with a different valid archive
        # after capture; reuse must still restore the first tree and reject a
        # corrupted retained archive. check() also proves the private
        # rg-ab-cache.* workspace is gone.
        self.check("lifetime")
        upper = self.d / "upper"
        self.assertIn(b"saved.apn", (upper / "etc/config/network").read_bytes())
        self.assertNotIn(b"mutated.apn", (upper / "etc/config/network").read_bytes())
        self.assertEqual(os.readlink(upper / "etc/network-link"), "config/network")
        self.assertEqual((upper / "etc").stat().st_mode & 0o777, 0o755)
        self.assertEqual((upper / "etc/dropbear/private").stat().st_mode & 0o777, 0o600)
        self.assertEqual(os.readlink(global_name), "sentinel")
        self.assertEqual(sentinel.read_bytes(), b"pre-existing")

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
        seed = self.seed_export()
        self.check("upgrade-seed")
        target = seed / "rg-ab"
        self.assertEqual((target / "previous/manifest.json").read_bytes(), previous)
        self.assertFalse((target / "previous/vendor_info").exists())
        self.assertEqual((target / "current/vendor_info").read_bytes(), vendor)
        self.assertIn(b"saved.apn", (seed / "upper/etc/config/network").read_bytes())
        self.assertEqual(os.readlink(seed / "upper/etc/network-link"), "config/network")
        self.assertEqual((seed / "upper/etc").stat().st_mode & 0o777, 0o755)
        self.assertEqual((seed / "upper/etc/dropbear/private").stat().st_mode & 0o777, 0o600)
        self.assertEqual((target / "current/manifest.sig").stat().st_mode & 0o777, 0o600)
        self.assertFalse((target / "config").exists())
        self.assertTrue((target / "applied").is_file())
        # Reset keeps the signed firmware cache but carries no user configuration.
        shutil.rmtree(seed)
        seed = self.seed_export()
        self.check("reset-seed")
        target = seed / "rg-ab"
        self.assertEqual(list((seed / "upper").iterdir()), [])
        self.assertTrue((target / "applied").read_text().endswith(
            hashlib.sha256(b"reset\n").hexdigest() + "\n"))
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

    def test_marker(self):
        marker = self.state / "applied"
        valid = b"b"*32 + b" " + b"c"*64 + b"\n"
        for data in (valid, valid[:-1], valid+b"\n", valid.upper()):
            fixtures.put(marker, data)
            self.check("marker", data == valid)
        marker.chmod(0o644)
        self.check("marker", False)

    def test_export(self):
        self.seed_export()
        command = self.d / "export"
        for code in (0, 1):
            command.write_text('#!/bin/sh\n/bin/cp config.tgz "$3"\nexit ' + str(code) + '\n')
            command.chmod(0o700)
            self.check("capture", code == 0)
