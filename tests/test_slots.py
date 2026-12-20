"""The maintenance view has one read-only RPC. No flash, upload or reboot command."""
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from firmware import HERE, TOP, mtdpolicy, native
from kernel import sourcekit

PKG = HERE / "packages/luci-app-rg500l/files"
RPC = PKG / "usr/libexec/rpcd/rgslots"
VIEW = PKG / "www/luci-static/resources/view/rg500l/slots.js"


class Slots(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # Redirect every virtual file and the single test device to an empty directory.
        s = re.sub(r"/(proc|sys|tmp|etc|dev|rom)/", r"$fixture/\1/", RPC.read_text())
        s = s.replace("-c $fixture/dev/mtd3ro", "-f $fixture/dev/mtd3ro")
        s = s.replace("$3==0 && $4==0", f"$3=={os.getuid()} && $4=={os.getgid()}")
        self.put("rpc",s)
        self.put("tmp/sysinfo/board_name", "cyber,rg500l-eu-aa\n")
        self.put("tmp/rg500l-slot.lock", b"").chmod(0o600)
        self.put("tmp/rg500l-resident-state", "confirmed\n")
        self.put("rom/etc/rg500l/model","cellular\ngeneric\n6\n")
        self.put("etc/rg500l/model","cellular\ngeneric\n6\n")
        self.put("sys/class/ubi/ubi0/mtd_num", "29\n")
        self.put("proc/cmdline", "console=test bootslot=a\n")
        self.put("proc/device-tree/chosen/rg500l,action", "resident\0")
        for i in (3,27,28,29,40,41,42):
            name,offset,size = mtdpolicy.geometry()[i]
            for key,value in (("name",name),("size",size),("offset",offset),
                              ("flags","0x400" if i in (3,29) else "0x0")):
                self.put(f"sys/class/mtd/mtd{i}/{key}",f"{value}\n")
        for key in ("ecc_failures","bad_blocks","corrected_bits"):
            self.put("sys/class/mtd/mtd3/"+key,"0\n")
        self.control("0f0101000e000100")

    def put(self, name, data):
        p = self.root/name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data,bytes) else data.encode())
        return p

    def control(self, value):
        record = bytes.fromhex("00414230ffffffff"+value+"ff"*16)
        self.put("dev/mtd3ro",(bytes(2048)+record+bytes(262144-2048-32))*4)

    def query(self):
        raw = subprocess.check_output(["sh",self.root/"rpc","call","status"],input=b"{}\n",
                                      env=dict(os.environ,fixture=str(self.root)),timeout=5)
        value=json.loads(raw)
        self.assertFalse(value["online_upgrade"])
        return value

    def test_current_and_peer(self):
        value=self.query()
        self.assertEqual((value["result"],value["model"],value["active"],value["control"]),
                         ("ok",6,"a","0f0101000e000100"))
        self.assertEqual(value["trust"],"absent")
        self.put("etc/rg500l/ab-lab.pub", b"untrusted").chmod(0o600)
        self.assertEqual(self.query()["trust"], "rejected")
        for name in ("rom/etc/rg500l/model","etc/rg500l/model"):
            self.put(name,"cellular\ngeneric\n7\n")
        self.put("tmp/rg500l-resident-state","recovery\n")
        self.control("0f0101000e060000")
        self.assertEqual(self.query()["state"],"recovery")
        self.control("0e0001000f060000")
        self.put("tmp/rg500l-resident-state","pending\n")
        self.put("proc/cmdline","bootslot=b\n")
        self.put("proc/device-tree/chosen/rg500l,action","peer-trial\0")
        self.put("sys/class/ubi/ubi0/mtd_num","42\n")
        for i in (3,29,42):
            self.put(f"sys/class/mtd/mtd{i}/flags","0x400\n" if i==42 else "0x0\n")
        self.assertEqual(self.query()["active"],"b")

    def test_release_status_only(self):
        for name in ("rom/etc/rg500l/model", "etc/rg500l/model"):
            self.put(name, "cellular\ngeneric\n8\n")
        status = dict(result="ok", model=8, active="b", state="confirmed",
                      control="0e0001000f000100", serial=9, batch="ab"*16,
                      phase="complete", matched_pairs=16, trust="verified",
                      pair=None, online_upgrade=False, reason="")
        helper = self.put("rom/usr/sbin/rg-ab",
                          '#!/bin/sh\n[ "$#" = 1 ] && [ "$1" = status ] || exit 2\n'
                          'cat "$fixture/status"\n')
        helper.chmod(0o755)
        self.put("proc/cmdline", "bootslot=b\n")
        self.put("proc/device-tree/chosen/rg500l,action", "ab-b\0")
        self.put("sys/class/ubi/ubi0/mtd_num", "42\n")
        for sample in (status, dict(status, matched_pairs=None, evidence="receipt")):
            self.put("status", json.dumps(sample))
            self.assertEqual(self.query(), sample)
        helper.write_text('#!/bin/sh\ncat "$fixture/status"\nexit 1\n')
        self.assertEqual(self.query()["result"], "state")
        for op in ("apply", "resume", "reconcile", "reserve-download", "finish-bootstrap"):
            self.assertEqual(subprocess.run([RPC, "call", op]).returncode, 2)

    def test_bad_state(self):
        with (self.root/"tmp/rg500l-slot.lock").open() as f:
            fcntl.flock(f,fcntl.LOCK_EX)
            self.assertEqual(self.query()["result"],"busy")
        with (self.root/"dev/mtd3ro").open("r+b") as f:
            f.seek(262144*3+2048+20)
            f.write(b"\0")
        self.assertEqual(self.query()["result"],"conflict")
        self.control("0f0701000e000100")
        self.assertEqual(self.query()["result"],"state")
        self.put("sys/class/mtd/mtd3/ecc_failures","1\n")
        self.assertEqual(self.query()["result"],"ecc")
        self.put("proc/cmdline","bootslot=a bootslot=b\n")
        self.assertEqual(self.query()["result"],"layout")
        self.put("etc/rg500l-trial","RAM\n")
        self.assertEqual(self.query()["result"],"ram")

    def test_native_and_source_distribution(self):
        menu = PKG / "usr/share/luci/menu.d/rg500l-slots.json"
        acl = PKG / "usr/share/rpcd/acl.d/rgslots.json"
        expected = {str(p.relative_to(PKG)): (p, 0o755 if p == RPC else 0o644)
                    for p in (RPC, VIEW, menu, acl)}
        self.assertEqual(set(native.SLOT_FILES), set(expected))
        for name, item in expected.items():
            self.assertEqual(native.OVERLAY[name], item)
            self.assertIn(str(item[0].relative_to(TOP)), sourcekit.TOP)
        entry = json.loads(menu.read_text())["admin/system/rg500l-slots"]
        self.assertEqual(entry["depends"]["acl"], ["rgslots"])
        self.assertEqual(entry["action"], {"type": "view", "path": "rg500l/slots"})

    def test_permissions(self):
        acl = json.loads((PKG/"usr/share/rpcd/acl.d/rgslots.json").read_text())["rgslots"]
        self.assertNotIn("write",acl)
        self.assertEqual(acl["read"],{"ubus":{"rgslots":["status"]}})
        self.assertEqual(json.loads(subprocess.check_output([RPC,"list"])),{"status":{}})
        self.assertEqual(subprocess.run([RPC,"call","upgrade"]).returncode,2)
        script=VIEW.read_text()
        for forbidden in ("cgi-upload","FormData","XMLHttpRequest","fetch(","require request","require fs"):
            self.assertNotIn(forbidden,script)
        self.assertIn("window.crypto.subtle.digest",script)
        self.assertTrue(shutil.which("node"))
        subprocess.run(["node", TOP/"tests/slot_view.mjs", VIEW],check=True)
