"""Exercise commitFile with real target I/O, locks, UCI and one rate recovery."""
import hashlib
import json
import os
from pathlib import Path
import select
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
OPENWRT = Path(os.environ.get("RG_RATE_OPENWRT", ROOT / "work/firmware/openwrt"))
TARGET = OPENWRT / "build_dir/target-aarch64_cortex-a53_musl/root-mediatek"
UCI = Path(os.environ.get("RG_RATE_UCI_ROOT", TARGET))
MODULE = Path(os.environ.get("RG_CONFIGWRITE_MODULES", ROOT / "firmware/packages/rg500l-modem/files/usr/share/ucode"))
SHARED = Path(os.environ.get("RG_RATE_SHARED", MODULE))
RATE = Path(os.environ.get("RG_CONFIGWRITE_RATE_FILES", ROOT / "firmware/packages/rg500l-ratelimit/files"))
QEMU = ["qemu-aarch64", "-L", str(TARGET), "-E", f"LD_LIBRARY_PATH={UCI}/lib:{TARGET}/usr/lib:{TARGET}/lib"]
OLD = "config policy 'main'\n\toption note 'base'\n"
NEW = OLD.replace("base", "next")
STORAGE = {"ok": False, "error": "storage", "published": False}
STALE = {"ok": False, "error": "stale", "published": False}
SAVED = {"ok": True, "published": True}

CALL = """import {commitFile} from 'rg500l.configwrite';
printf('%J\\n', commitFile(ARGV[0],json(ARGV[1]),ARGV[2]));"""
PROBE = """import * as fs from 'fs';
import {commitFile} from 'rg500l.configwrite';
let path=ARGV[0], first=commitFile(path,json(ARGV[1]),ARGV[2]);
fs.unlink(ARGV[3]);
let disk=fs.readfile(path), st=fs.stat(path), free=true;
if (st) {
    let f=fs.open(path,'r+');
    free=!!(f && f.lock('xn'));
    if (f) f.close();
}
let leftovers=filter(fs.lsdir(fs.dirname(path)), n => index(n,'.uci-write-')==0);
let retry=free ? commitFile(path,disk,ARGV[2]) : null;
printf('%J\\n',{first,disk,inode:st?.inode,free,leftovers,retry});"""


class ConfigWriteIO(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        parent = Path(os.environ.get("RG_RATE_TMP", ROOT / "work"))
        parent.mkdir(parents=True, exist_ok=True)
        work = tempfile.TemporaryDirectory(dir=parent)
        cls.addClassCleanup(work.cleanup)
        cls.work = Path(work.name)
        cc = next((OPENWRT / "staging_dir").glob("toolchain-*/bin/aarch64-openwrt-linux-musl-gcc"))
        cls.fault_so = cls.work / "fault.so"
        subprocess.run([cc, "-Wall", "-Wextra", "-Werror", "-O2", "-shared", "-fPIC",
                        Path(__file__).with_name("configwrite_io_fault.c"), "-o", cls.fault_so, "-ldl"], check=True)
        bindir = cls.work / "bin"
        bindir.mkdir()
        for app in ("fsync", "ln"):
            executable = bindir / app
            executable.write_text("#!/bin/sh\nexec " + shlex.join(QEMU + [str(TARGET / "bin" / app)]) + ' "$@"\n')
            executable.chmod(0o700)
        cls.env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}")
        cls.uc = [str(TARGET / "usr/bin/ucode"), "-L", str(TARGET / "usr/lib/ucode/*.so"),
                  "-L", str(SHARED / "*.uc"), "-L", str(MODULE / "*.uc")]

    def setUp(self):
        area = tempfile.TemporaryDirectory(dir=self.work)
        self.addCleanup(area.cleanup)
        self.area = Path(area.name)
        self.path = self.area / ("configwrite_io_" + self.area.name)
        self.marker = self.area / "inject"

    def command(self, args, fault=None, **extra):
        opts = []
        if fault:
            self.marker.touch()
            values = dict(LD_PRELOAD=self.fault_so, TEST_CONFIG_PATH=self.path,
                          TEST_CONFIG_ACTIVE=self.marker, TEST_CONFIG_FAULT=fault, **extra)
            for key, value in values.items():
                opts.extend(["-E", f"{key}={value}"])
        return QEMU + opts + self.uc + list(map(str, args))

    def invoke(self, args, fault=None, data=None):
        proc = subprocess.run(self.command(args, fault), cwd=self.area, env=self.env, input=data,
                              text=True, capture_output=True, timeout=6)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def rejected(self, expected, fault, reason, original):
        inode = self.path.stat().st_ino if self.path.exists() else None
        r = self.invoke(["-e", PROBE, self.path, json.dumps(expected), NEW, self.marker], fault)
        self.assertEqual(r["first"], reason)
        self.assertEqual((r["disk"], r["inode"]), (original, inode))
        self.assertEqual((r["free"], r["leftovers"], r["retry"]), (True, [], SAVED))
        self.assertEqual(self.path.read_text(), NEW)
        self.assertFalse(list(self.area.glob(".uci-write-*")))

    def test_metadata_and_read_faults_release_the_locked_input(self):
        for mode in ("realpath", "target_stat", "fd_stat", "read", "short"):
            with self.subTest(mode=mode):
                self.path.write_text(OLD)
                self.rejected(OLD, mode, STORAGE, OLD)

    def test_confirmed_absence_and_complete_content_conflicts(self):
        for expected in (None, OLD):
            with self.subTest(inaccessible_lookup=expected):
                self.path.unlink(missing_ok=True)
                self.rejected(expected, "lookup", STORAGE, None)
        self.path.unlink()
        self.rejected(OLD, None, STALE, None)
        for expected in (OLD.replace("base", "diff"), "different length"):
            with self.subTest(expected=expected):
                self.path.write_text(OLD)
                self.rejected(expected, None, STALE, OLD)

    def test_confirmed_inode_replacement_reopens_the_target(self):
        self.path.write_text(OLD)
        delta = self.area / "draft"
        delta.mkdir()
        cli = QEMU + [str(UCI / "sbin/uci"), "-c", str(self.area), "-C", "", "-t", str(delta)]
        subprocess.run(cli + ["set", self.path.name + ".main.note=administrator"], env=self.env, check=True, timeout=5)
        ready, go = self.area / "opened", self.area / "go"
        for path in (ready, go):
            os.mkfifo(path, 0o600)
        rd = os.open(ready, os.O_RDWR | os.O_NONBLOCK)
        wr = os.open(go, os.O_RDWR | os.O_NONBLOCK)
        self.addCleanup(os.close, rd)
        self.addCleanup(os.close, wr)

        def opened():
            self.assertTrue(select.select([rd], [], [], 4)[0], "missing target lock attempt")
            return int(os.read(rd, 128))

        args = self.command(["-e", CALL, self.path, json.dumps(OLD), NEW], "reopen",
                            TEST_CONFIG_READY=ready, TEST_CONFIG_GO=go)
        proc = subprocess.Popen(args, cwd=self.area, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            old = opened()
            self.assertEqual(old, self.path.stat().st_ino)
            subprocess.run(cli + ["commit", self.path.name], env=self.env, check=True, timeout=5)
            committed = self.path.read_bytes()
            new = self.path.stat().st_ino
            self.assertNotEqual(old, new)
            os.write(wr, b"x")
            self.assertEqual(opened(), new)
            out, err = proc.communicate(timeout=5)
            self.assertEqual(proc.returncode, 0, err)
            self.assertEqual(json.loads(out), STALE)
            self.assertIn(b"administrator", committed)
            self.assertEqual(self.path.read_bytes(), committed)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.communicate()

    def test_rate_recovery_keeps_journal_on_unreadable_input(self):
        runtime = self.area / "run"
        runtime.mkdir()
        modules = self.area / "modules/rg500l"
        modules.mkdir(parents=True)
        main = self.area / "ratelimit"
        source = RATE / "usr/libexec/rg500l/ratelimit"
        main.write_text(source.read_text().replace("mkdir('/tmp/rg500l')", f"mkdir({str(self.area)!r})"))
        for module in (RATE / "usr/share/ucode/rg500l").glob("rate*.uc"):
            text = module.read_text().replace("'/etc/config/rg_ratelimit'", repr(str(self.path)))
            (modules / module.name).write_text(text.replace("'/tmp/rg500l/ratelimit'", repr(str(runtime))))
        args = ["-L", str(modules.parent / "*.uc"), main, "call", "save"]
        # The ordinary RPC performs recovery before it rejects the unconfirmed
        # save. No requested network action can run, even after recovery succeeds.
        self.path.write_text(NEW)
        digest = lambda s: hashlib.sha256(s.encode()).hexdigest()
        journal = runtime / "save.json"
        raw = json.dumps({"before":digest(OLD), "after":digest(NEW), "raw":OLD})
        journal.write_text(raw)
        result = self.invoke(args, "short", data="{}\n")
        self.assertTrue(journal.exists(), f"recovery removed the unconfirmed journal: {result}")
        self.assertEqual(result, {"ok": False, "error": "storage"})
        self.assertEqual((self.path.read_text(), journal.read_text()), (NEW, raw))
        self.marker.unlink()
        self.assertEqual(self.invoke(args, data="{}\n"), {"ok": False, "error": "invalid"})
        self.assertEqual(self.path.read_text(), OLD)
        self.assertFalse(journal.exists())


if __name__ == "__main__":
    unittest.main()
