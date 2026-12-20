"""No transport, no host reboot, and no untrusted image execution."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, abupdate, fullimage, native
from firmware.sim import native as simulator

HANDLER = r'''
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>

struct uloop_process { int pid; void (*cb)(struct uloop_process *, int); };
struct ubus_request_data { int dummy; };
struct ubus_context;
struct ubus_object;
struct blob_attr { int len; };
enum { UBUS_STATUS_INVALID_ARGUMENT=2, UBUS_STATUS_NOT_SUPPORTED=8, UBUS_STATUS_UNKNOWN_ERROR=9 };
static int container, ready=1, marker, status_code, shutdowns, deferred, responses, now;
static const char *blocked;
static int is_container(void) { return container; }
static int blob_len(struct blob_attr *msg) { return msg->len; }
static int rg_download_ready(void) { return ready; }
static bool rg_absent(const char *path) {
    if (!strcmp(path,"/tmp/rg500l-download-started")) return !marker;
    return !blocked || strcmp(path,blocked);
}
static int stat_marker(const char *path, struct stat *st) {
    assert(!strcmp(path,"/tmp/rg500l-download-started"));
    memset(st,0,sizeof(*st));
    st->st_mode = S_IFREG | (marker == 1 ? 0600 : 0644);
    st->st_nlink = 1;
    return marker ? 0 : -1;
}
static int uloop_process_add(struct uloop_process *p) { return p->pid!=123; }
static void procd_shutdown(int event) { assert(event==7); shutdowns++; }
static void ubus_defer_request(struct ubus_context *c,struct ubus_request_data *r,
                               struct ubus_request_data *d) { deferred++; }
static void ubus_complete_deferred_request(struct ubus_context *c,struct ubus_request_data *r,int s) {
    responses++; status_code=s;
}
static int fake_clock(clockid_t id,struct timespec *t) {
    assert(id==CLOCK_BOOTTIME);
    t->tv_sec=now;
    t->tv_nsec=0;
    return 0;
}
#define RG_NAND "nand-"
#define RG_DOWNLOAD_EVENT 7
#define open(path, flags) open(strrchr(path,'/') ? strrchr(path,'/')+1 : path, flags)
#define clock_gettime fake_clock
#define fork() 123
#define kill(pid, sig) abort()
#define waitpid(pid, status, flags) ((void)(status), abort())
#define lstat stat_marker
#include <stdlib.h>
#include "dual-download.h"
static int request(void) {
    return system_reboot_download(NULL,NULL,NULL,"reboot_download",NULL);
}
int main(int argc, char **argv) {
    if (argc>1) {
        assert(request()==8 && !deferred && !shutdowns);
        return 0;
    }
    struct blob_attr payload={1};
    assert(system_reboot_download(NULL,NULL,NULL,"reboot_download",&payload)==2);
    container=1; assert(request()==8); container=0;
    ready=0; assert(request()==8); ready=1;
    const char *bad[]={"nand-aonly","nand-ubi-test","nand-scratch-test","nand-ab-rollback","/rom/sbin/rgfull",
                       "/sbin/rgfull","/tmp/rg500l-upgrade","/tmp/sysupgrade.tgz",
                       "/tmp/rg500l-returnb-started","/tmp/rg500l-visit-started"};
    for (size_t i=0;i<sizeof(bad)/sizeof(*bad);i++) {
        blocked=bad[i]; assert(request()==8);
    }
    blocked=NULL;
    assert(!deferred && !responses && !shutdowns);
    for (int i=0;i<7;i++) {
        marker=0; now=0;
        assert(request()==0 && request()==8);
        assert(deferred==i+1);
        marker=i==0 ? 0 : i==1 ? 2 : 1;
        if (i==4) now=90;
        if (i==5) ready=0;
        download_child.cb(&download_child,i==2 ? SIGALRM : i==3 ? 256 : 0);
        download_child.cb(&download_child,0);
        assert(responses==deferred && status_code==(i==6 ? 0 : 8));
        assert(shutdowns==(i==6));
        ready=1;
    }
    marker=0;
    assert(request()==8 && shutdowns==1);
}
'''


class Native(unittest.TestCase):
    def test_async_download(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            tmp = Path(name)
            for path, data in (("nand-resident", b""), ("rg500l,action", b"resident\0"),
                               ("model", native.MODEL), ("rg500l-resident-state", b"confirmed\n")):
                (tmp / path).write_bytes(data)
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-I", native.SRC,
                            "-x", "c", "-", "-o", "test"], input=HANDLER.encode(), cwd=tmp, check=True)
            subprocess.run(["./test"], cwd=tmp, check=True, timeout=5)
            (tmp / "nand-resident").unlink()
            (tmp / "model").write_bytes(b"cellular\ngeneric\n8\n")
            for slot, root, other in (("a", "29", "42"), ("b", "42", "29")):
                selector = tmp / ("nand-ab-" + slot)
                selector.touch()
                action = ("ab-" + slot).encode() + b"\0"
                (tmp / "rg500l,action").write_bytes(action)
                (tmp / "mtd_num").write_text(root + "\n")
                subprocess.run(["./test"], cwd=tmp, check=True, timeout=5)
                for path, data in (("mtd_num", (other + "\n").encode()),
                                   ("rg500l,action", b"ab-rollback\0"),
                                   ("rg500l-resident-state", b"pending\n"),
                                   ("model", native.MODEL)):
                    original = (tmp / path).read_bytes()
                    (tmp / path).write_bytes(data)
                    subprocess.run(["./test", "reject"], cwd=tmp, check=True, timeout=5)
                    (tmp / path).write_bytes(original)
                selector.unlink()
                subprocess.run(["./test", "reject"], cwd=tmp, check=True, timeout=5)

    def test_wrong_receipt_or_missing_component(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            path = Path(name)
            (path / "SHA256SUMS").write_bytes(b"changed\n")
            with self.assertRaisesRegex(ValueError, "receipt"):
                simulator.read_candidate(path, "0" * 64)
            for filename in simulator.FILES:
                (path / filename).write_bytes(b"fake")
            with self.assertRaisesRegex(ValueError, "differs"):
                simulator.read_candidate(path, fullimage.sha(b"changed\n"))

    def test_model_six_boundary(self):
        with self.assertRaisesRegex(ValueError, "unexpected A"):
            abupdate.clean_media(b"hsqs", b"untrusted")
        with self.assertRaisesRegex(ValueError, "unexpected A"):
            abupdate.clean_media(b"hsqs", bytes(6094848))

    def test_identity(self):
        script = '. "$1"; rg_macs_ok "$2"'
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            source = Path(name) / "macs"
            for end in ("02:00:00:00:00:04", "02:00:00:00:00:01", "01:00:00:00:00:04",
                        "00:00:00:00:00:00", "02:00:00:00:00:0g"):
                source.write_text("02:00:00:00:00:01 02:00:00:00:00:02 02:00:00:00:00:03 "+end+"\n")
                status = subprocess.run(["sh", "-c", script, "test", native.SRC / "identity.sh", source])
                self.assertEqual(status.returncode == 0, end == "02:00:00:00:00:04")

    def test_release_sysupgrade_preflight_and_apply(self):
        command, _ = native.release_overlay(10)["sbin/sysupgrade"]
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            archive = str(Path(name) / "signed release.tar")
            manager = Path(name) / "rg-ab"
            manager.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\nexit 7\n')
            manager.chmod(0o700)
            script = command.read_text().replace("/rom/usr/sbin/rg-ab", str(manager))
            for args, operation in ((["-T", archive], "check-archive"), ([archive], "apply-archive"),
                                    (["/tmp/rg-ab/incoming"], "apply-archive"),
                                    (["-F", archive], None), (["--force"], None), (["-T", "-F"], None),
                                    (["https://host/ota"], "apply-archive"),
                                    (["-T", "http://host/ota"], "check-archive"), (["file:///tmp/ota"], None),
                                    ([archive, "extra"], None), ([], None)):
                with self.subTest(args=args):
                    result = subprocess.run(["sh", "-c", script, "sysupgrade", *args],
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 7 if operation else 1)
                    self.assertEqual(result.stdout.splitlines(), [operation, args[-1]] if operation else [])
        self.assertEqual(native.release_overlay(9)["sbin/sysupgrade"], native.OVERLAY["sbin/sysupgrade"])

    def test_rpc_cannot_invoke_release_cli(self):
        grants = {"read": {"file": {"/sbin/sysupgrade --list-backup": ["exec"],
                                    "/proc/mtd": ["read"]}},
                  "write": {"file": {"/sbin/sysupgrade /tmp/firmware.bin": ["exec"],
                                     "/sbin/sysupgrade": ["exec"], "/sbin/reboot": ["exec"]}}}
        acl = {"luci-mod-system-flash": grants, "other": {"read": {"uci": ["system"]}}}
        result = json.loads(native.local_upgrade_acl(json.dumps(acl)))
        self.assertEqual(result, {"luci-mod-system-flash": {"read": {"file": {"/proc/mtd": ["read"]}},
                                                            "write": {"file": {"/sbin/reboot": ["exec"]}}},
                                  "other": acl["other"]})

    def test_commands(self):
        for name in ("assemble.sh", "identity.sh", "download-check", "rg-identity", "rg-abhealth"):
            subprocess.run(["sh", "-n", native.SRC / name], check=True)
        self.assertNotEqual(subprocess.run(["sh", native.SRC / "sysupgrade", "-F", "-n", "/dev/null"],
                                          capture_output=True).returncode, 0)


class PeerTrial(unittest.TestCase):
    def test_masks_and_layout(self):
        from firmware import mtdpolicy, dual
        pol = mtdpolicy.peer_policy()
        self.assertEqual([i for i, r in enumerate(pol) if r[3]], [42])
        self.assertEqual(pol[42][:3], ["rootfs_b", 0x2bc00000, 256 << 20])
        self.assertEqual(mtdpolicy.header(pol, peer=True).count("true"), 1)
        with self.assertRaises(ValueError):
            mtdpolicy.header(pol)
        with self.assertRaises(ValueError):
            mtdpolicy.header(dual.policy(), peer=True)
        for i in range(50):
            pol[i][3] = not pol[i][3]
            with self.assertRaises(ValueError):
                mtdpolicy.build_policy(pol, peer=True)
            pol[i][3] = not pol[i][3]
        pol[42][-1] = 1
        with self.assertRaises(ValueError):
            mtdpolicy.build_policy(pol, peer=True)

    def test_early_slot_gate(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            tmp = Path(name)
            src = HERE / "nand"
            model = tmp / "model.c"
            subprocess.run(["patch", "-s", "--batch", "--fuzz=0", "-o", model,
                            src / "persistboot.c", src / "persistboot-model.patch"], check=True)
            subprocess.run(["patch", "-s", "--batch", "--fuzz=0", model,
                            src / "persistboot-peer.patch"], check=True)
            code = model.read_text()
            self.assertNotIn("mtd29", code)
            self.assertIn('"loader_ext_a"', code)
            self.assertIn('"rootfs_sig_b"', code)
            self.assertLess(code.index("    check_peer_trial();"), code.index("    control = attach_ubi(SLOT_MTD"))
            host = r'''
#include <assert.h>
#define ROOT_DIGEST "0000000000000000000000000000000000000000000000000000000000000000"
#define ROOT_BYTES 6094848
#define PERSIST_HOST_POLICY
#define RESIDENT
#define RESIDENT_WRITABLE_MASK (1ULL << 42)
#include "model.c"

int main(void) {
    assert(overlay_cmdline_physical("console=ttyS0 bootslot=b"));
    const char *bad[]={"bootslot=a", "bootslot=b bootslot=a", "bootslot=b bootslot=b",
                       "bootslot=b init=/bin/sh", "ubi.mtd=42 bootslot=b", "bootslot=bb"};
    for (unsigned i=0;i<sizeof(bad)/sizeof(*bad);i++)
        assert(!overlay_cmdline_physical(bad[i]));
}
'''
            subprocess.run(["cc", "-std=gnu11", "-x", "c", "-", "-o", "gate"], input=host.encode(),
                           cwd=tmp, check=True)
            subprocess.run(["./gate"], cwd=tmp, check=True)
            subprocess.run(["sh", "-n", src / "01_rg500l_peer"], check=True)

    def test_return_to_recovery(self):
        # Use the shipped hook with synthetic control samples. No device, lock,
        # clock, reboot or host configuration is exposed to the shell.
        src = HERE / "nand"
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            tmp = Path(name)
            patched = tmp / "test-hook"
            subprocess.run(["patch", "-s", "--batch", "--fuzz=0", "-o", patched,
                            src / "01_rg500l_resident", src / "preinit-native.patch"], check=True)
            body = patched.read_text().split("rg500l_resident_timeout()")[0]
            body = body.replace("/dev/kmsg", "kmsg").replace("/proc/cmdline", "cmdline")
            body = body.replace("/tmp/rg500l-resident-state", "result")
            body += '\nflock() { :; }\nrg500l_control() { echo "00414230ffffffff$record"; }\n'
            body += "record=$1\nrg500l_resident_begin\n"
            patched.write_text(body)
            for ctl, state in (("0f0101000e060000", "recovery"), ("0f0101000e000100", "confirmed"),
                               ("0f0600000e000100", "pending"), ("0f0101000e050000", None),
                               ("0f0701000e060000", None), ("0f0101000e060100", None),
                               ("0e0001000f060000", None)):
                (tmp / "result").unlink(missing_ok=True)
                (tmp / "cmdline").write_text("bootslot=a\n")
                ret = subprocess.run(["sh", patched, ctl], cwd=tmp, capture_output=True)
                self.assertEqual(ret.returncode == 0, bool(state), ctl)
                if state:
                    self.assertEqual((tmp / "result").read_text(), state + "\n")
                    self.assertEqual(bool(ret.stdout), state == "pending")
                else:
                    self.assertFalse((tmp / "result").exists())


class NativeReceipt(unittest.TestCase):
    def test_slot_substitution(self):
        import os
        from firmware import abhealth, dual
        if not all(os.environ.get(k) for k in ("RG_LAB_A", "RG_PIN_A", "RG_LAB_B", "RG_PIN_B")):
            self.skipTest("requires two separately pinned private lab builds")
        a, b = (Path(os.environ[k]).absolute() for k in ("RG_LAB_A", "RG_LAB_B"))
        for directory, pin, peer in ((b, os.environ["RG_PIN_B"], False),
                                     (a, os.environ["RG_PIN_A"], True)):
            with self.assertRaises(ValueError):
                simulator.read_candidate(directory, pin, peer=peer)
        ca, data_a = simulator.read_candidate(a, os.environ["RG_PIN_A"])
        cb, data_b = simulator.read_candidate(b, os.environ["RG_PIN_B"], peer=True)
        self.assertEqual(fullimage.sha(data_a["hook"]), abhealth.NATIVE_PREINIT)
        self.assertNotIn(b"--reserve-download", data_b["hook"])
        self.assertIn(b"rg_peer_pending", data_b["hook"])
        self.assertNotIn(b"rg_peer_pending", data_a["hook"])
        for candidate in (ca, cb):
            with self.assertRaises(ValueError):
                candidate.validate()
            with tempfile.TemporaryDirectory(dir=WORK) as name:
                volume = native.ubi.root_volume(candidate.media)
                with self.assertRaises(ValueError):
                    dual.initramfs(Path(name), native.ubi.payload(volume), volume,
                                   clean=True, peer=candidate.slot == "a")
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            other = Path(name)
            for p in a.iterdir():
                (other / p.name).write_bytes(p.read_bytes())
            (other / "rootfs.ubi").write_bytes(cb.media)
            with self.assertRaisesRegex(ValueError, "differs"):
                simulator.read_candidate(other, os.environ["RG_PIN_A"])

    def test_signed_policy(self):
        import os
        from firmware import abpair, upgrade
        if not all(os.environ.get(k) for k in ("RG_LAB_A", "RG_PIN_A", "RG_LAB_B", "RG_PIN_B")):
            self.skipTest("requires two separately pinned private lab builds")
        a, b = (Path(os.environ[k]).absolute() for k in ("RG_LAB_A", "RG_LAB_B"))
        pins = os.environ["RG_PIN_A"], os.environ["RG_PIN_B"]
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            tmp = Path(name)
            key, pub, path = tmp / "key", tmp / "pub", tmp / "pair"
            subprocess.run([upgrade.USIGN, "-G", "-s", key, "-p", pub], check=True)
            candidates = abpair.check(a, pins[0], b, pins[1], path, pub, secret=key)
            msg = abpair.record(candidates, pins)
            with self.assertRaises(ValueError):
                abpair.record(candidates[::-1], pins)
            with self.assertRaises(ValueError):
                abpair.verify(path, pub, abpair.record(candidates, pins[::-1]))
            for wrong in (msg.replace(b'"confirmable":false', b'"confirmable":true'),
                          msg.replace(b'"writable":[42]', b'"writable":[3,42]'),
                          msg.replace(b'"mtd":42', b'"mtd":29'),
                          msg.replace(b'"timeout_s":300', b'"timeout_s":1')):
                self.assertNotEqual(wrong, msg)
                (path / "manifest.json").write_bytes(wrong)
                (path / "manifest.sig").write_bytes(upgrade.sign(wrong, key))
                with self.assertRaisesRegex(ValueError, "wrong pair"):
                    abpair.verify(path, pub, msg)
            (path / "manifest.json").write_bytes(msg)
            with self.assertRaises(ValueError):
                abpair.verify(path, pub, msg)

    def test_no_unlisted_material(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            path = Path(name)
            for filename in simulator.FILES:
                (path / filename).write_bytes(b"fake")
            (path / "SHA256SUMS").write_bytes(b"test")
            (path / "temp.key").write_bytes(b"unlisted")
            with self.assertRaisesRegex(ValueError, "unexpected private build contents"):
                simulator.read_candidate(path, fullimage.sha(b"test"))
