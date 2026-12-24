"""No ADB or physical flash. Test the device profile and native firmware invariants."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import unittest
import tempfile
from unittest.mock import patch

from firmware import HERE, PRIVATE, WORK, identity, prepare, root, ubi, vendor
from kernel import mtk

MODEM = HERE / "packages/rg500l-modem/files"
SESSION = MODEM / "usr/libexec/rg500l/session"
LUCIPKG = HERE / "packages/luci-app-rg500l/files"


class Profile(unittest.TestCase):
    def test_pins_and_config(self):
        self.assertEqual(set(prepare.SOURCES), {"packages","openwrt","luci"})
        for name,(revision,digest) in prepare.SOURCES.items():
            self.assertRegex(revision,r"^[0-9a-f]{40}$")
            self.assertRegex(digest,r"^[0-9a-f]{64}$")
            path=WORK/"pins"/(name+".tar.gz")
            if path.exists():
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),digest)
        config=set((HERE/"config").read_text().splitlines())
        self.assertTrue({"CONFIG_PACKAGE_luci-ssl=y","CONFIG_PACKAGE_luci-app-rg500l=y",
                         "CONFIG_TARGET_mediatek_mt6890_DEVICE_quectel_rg500l-eu=y",
                         "CONFIG_KERNEL_DEVTMPFS=y", "CONFIG_PACKAGE_firewall4=y"} <= config)
        board=(HERE/"target/config-6.18").read_text().splitlines()
        for option in ("UBIFS_FS","USB_CONFIGFS_ECM","MTK_ECCCI_DRIVER","MTD_UBI",
                       "POWER_RESET","REBOOT_MODE","SYSCON_REBOOT_MODE",
                       "REALTEK_PHY","MTK_NET_CCMNI","MEDIATEK_WATCHDOG","PSTORE_CONSOLE"):
            self.assertIn("CONFIG_"+option+"=y",board)
        self.assertNotIn("CONFIG_MTD_NAND_NANDSIM=y",board)
        self.assertNotIn("/home/", "\n".join(board))

    def test_shell_syntax_and_permissions(self):
        for path in HERE.rglob("*"):
            if not path.is_file() or path.is_symlink():
                continue
            line = path.read_bytes().split(b"\n",1)[0]
            if line.startswith(b"#!/bin/sh"):
                self.assertTrue(path.stat().st_mode & 0o111, path)
                subprocess.run(["sh","-n",path],check=True)
            elif line.startswith(b"#!/usr/bin/env bash"):
                subprocess.run(["bash","-n",path],check=True)
        for file in (HERE/"nand/01_rg500l_ab",
                     HERE/"files/lib/upgrade/platform.sh",
                     HERE/"target/base-files/etc/board.d/02_network"):
            subprocess.run(["sh","-n",file],check=True)

    def test_luci_only_controlled_verbs(self):
        acl = json.loads((MODEM/"usr/share/rpcd/acl.d/rg500l.json").read_text())["rg500l"]
        self.assertEqual(acl["write"]["ubus"],{"rg500l":["up","down","redial"]})
        self.assertEqual(acl["read"]["ubus"]["rg500l"],["status"])
        menu = json.loads((LUCIPKG/"usr/share/luci/menu.d/luci-app-rg500l.json").read_text())
        page = menu["admin/network/rg500l"]
        self.assertEqual(page["depends"]["acl"],["rg500l"])
        self.assertTrue((LUCIPKG/"www/luci-static/resources/view"/(page["action"]["path"]+".js")).is_file())
        if shutil.which("node"):
            for path in LUCIPKG.rglob("*.js"):
                subprocess.run(["node","-e","new Function(require('fs').readFileSync(process.argv[1],'utf8'))",path],check=True)

    def test_trial_upgrade_fails_closed(self):
        script = (HERE/"files/lib/upgrade/platform.sh").read_text()
        for command in ("platform_check_image","platform_do_upgrade"):
            # EX_CONFIG (74) is the board's deliberate fail-closed status; any
            # other non-zero exit is also a refusal, and zero is never allowed.
            proc = subprocess.run(["sh","-c",script+"\n"+command+" /dev/null"],capture_output=True)
            self.assertNotEqual(proc.returncode,0)
            force = subprocess.run(["sh","-c",script+"\n"+command+" --force /dev/null"],
                                   capture_output=True)
            self.assertNotEqual(force.returncode,0)


class TrialIdentity(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        self.private = self.temp / "private/firmware"
        for key, path in (("PRIVATE", self.private), ("TOP", self.temp), ("WORK", self.temp)):
            self.enterContext(patch.object(identity, key, path))
        self.enterContext(patch.dict(os.environ))
        identity.trial_secret.cache_clear()
        self.addCleanup(identity.trial_secret.cache_clear)
        self.addCleanup(os.umask, os.umask(0o077))

        shadow = self.temp / "openwrt/package/base-files/files/etc/shadow"
        shadow.parent.mkdir(parents=True)
        shadow.write_bytes(b"root:!:0:0:99999:7:::\ndaemon:!:0:0:99999:7:::\n")

    def test_trial_keeps_only_the_ssh_identity(self):
        os.environ["RG500L_TRIAL_SECRET"] = "ephemeral-trial-test"
        identity.provision()
        overlay = self.temp / "openwrt/files/etc"
        self.assertEqual({p.name for p in self.private.iterdir()}, {"admin"})
        self.assertNotIn("RG500L_TRIAL_SECRET", os.environ)
        content = (overlay / "shadow").read_bytes()
        self.assertIn(b"daemon:!:", content)
        self.assertNotIn(b"ephemeral-trial-test", content)
        salt = content.split(b"$")[2]
        expected = subprocess.check_output(["openssl", "passwd", "-6", "-salt", salt, "-stdin"],
                                           input=b"ephemeral-trial-test\n").strip()
        self.assertEqual(content.split(b":")[1], expected)
        public = (overlay / "dropbear/authorized_keys").read_bytes()
        identity.provision()
        self.assertEqual((overlay / "dropbear/authorized_keys").read_bytes(), public)

    def test_bad_trial_secret_does_not_create_credentials(self):
        for value in ("", "prefix\nextra", "x" * 257):
            with self.subTest(size=len(value)), self.assertRaises(ValueError):
                os.environ["RG500L_TRIAL_SECRET"] = value
                identity.provision()
        self.assertFalse(self.private.exists())
        self.assertFalse((self.temp / "openwrt/files/etc/shadow").exists())


class Network(unittest.TestCase):
    def test_apn_and_address_validation(self):
        src=SESSION.read_text()
        funcs=src[src.index("valid_apn()"):src.index("registered()")]
        for fn,valid,invalid in (
                ("valid_apn",["internet","abc-4.ip","a.b"],["","-foo","a;echo","a..b","a"*101]),
                ("valid4",["192.0.2.2","10.1.1.1"],["0.0.0.0","1.2.3.456","abc","1.2.3","224.1.1.1"]),
                ("valid6",["2001:db8::1","2a03::3"],["::","::1","fe80::12","ff02::2","127.0.0.1"])):
            for val in valid + invalid:
                with self.subTest(name=fn,value=val):
                    r=subprocess.run(["sh","-c",funcs+'\n'+fn+' "$1"',"validation",val])
                    self.assertEqual(r.returncode==0, val in valid)

    def test_registration_failures(self):
        src=SESSION.read_text()
        funcs=src[src.index("registered()"):src.index("\nactivate()")]
        stub="""
cat() { echo ready; }
call() { [ "$RC" = 0 ] || return "$RC"; [ "$EMPTY" = 1 ] || echo "$SIM"; }
check_network() { echo "MIPC_NW_REGISTER_STATE_$NW"; }
work=test
roaming=$3
registered && echo ONLINE || echo "$reason"
"""
        for sim,nw,allow,rc,empty,want in [
                ("COMPLETE_READY","HOME",0,0,0,"ONLINE"),("READY","ROAMING",1,0,0,"ONLINE"),
                ("SIM_PIN","HOME",0,0,0,"RG_SIM_LOCKED"),("SIM_PUK","HOME",0,0,0,"RG_SIM_LOCKED"),
                ("NOT_INSERT","HOME",0,0,0,"RG_SIM_MISSING"),
                ("BUSY","HOME",0,0,0,"RG_SIM_QUERY"),
                ("READY","HOME",0,137,0,"RG_SIM_QUERY"),
                ("READY","HOME",0,0,1,"RG_SIM_QUERY"),
                ("READY","ROAMING",0,0,0,"RG_ROAMING"),("READY","SEARCHING",0,0,0,"RG_REGISTERING")]:
            result=subprocess.check_output(["sh","-c",funcs+'\nSIM=QL_SIM_STATUS_$1; NW=$2; RC=$4; EMPTY=$5\n'+stub,
                                            "registration",sim,nw,str(allow),str(rc),str(empty)],text=True)
            self.assertEqual(result.strip(),want)

    def test_sim_query_error_mapping(self):
        proto=(LUCIPKG/"www/luci-static/resources/protocol/rg500l.js").read_text()
        link=(LUCIPKG/"www/luci-static/resources/rg500l/link.js").read_text()
        self.assertIn("registerErrorCode('RG_SIM_QUERY', 'SIM 状态查询失败", proto)
        self.assertIn("RG_SIM_QUERY: 'SIM 状态查询失败", link)


class RootFormat(unittest.TestCase):
    def test_volume_geometry(self):
        self.assertEqual(ubi.LEB,253952)
        self.assertGreater(root.check_space(30<<20),700)
        # Hardware M4 recorded 1024 PEBs, 80 reserved for bad blocks,
        # 24 root LEBs, 5 data LEBs before growth and 911 free.
        self.assertEqual(root.check_space(24*ubi.LEB), 911+5)
        self.assertEqual(root.check_space(812*ubi.LEB), 128)
        for bad in (0, -1, 812*ubi.LEB+1):
            with self.assertRaises(ValueError):
                root.check_space(bad)
        with self.assertRaises(ValueError):
            root.check_space(ubi.ROOT_LIMIT)
        for invalid in (b"", b"x"*ubi.PEB, bytes(ubi.PEB-1)):
            with self.assertRaises(ValueError):
                ubi.root_volume(invalid)

    def test_squash_padding(self):
        data = bytearray(111)
        data[:4] = b"hsqs"
        struct.pack_into("<H",data,20,4)
        struct.pack_into("<Q",data,40,len(data))
        page=root.aligned_squash(data)
        self.assertEqual(len(page),4096)
        self.assertEqual(len(ubi.payload(page)),112)
        for pos in (114,4095):
            broken=bytearray(page)
            broken[pos]=1
            with self.assertRaises(ValueError):
                ubi.payload(broken)
        with self.assertRaises(ValueError):
            root.aligned_squash(data+b"dirty")

    def test_no_host_link_escape(self):
        self.assertEqual(vendor.target("usr/bin/awk","../../bin/busybox"),"bin/busybox")
        self.assertEqual(vendor.target("lib/load","/lib/libc.so"),"lib/libc.so")
        with self.assertRaises(ValueError):
            vendor.target("lib/load","../../outside")

    @unittest.skipUnless((PRIVATE/"original/mtd29").is_file(), "needs local original snapshot")
    def test_original_root_signatures(self):
        for slot in ("a","b"):
            volume,signature = ubi.original(slot)
            payload=ubi.payload(volume)
            mtk.check_pair(signature,payload,b"")
            with self.assertRaises(ValueError):
                mtk.check_pair(signature,payload+b"x",b"")
            with self.assertRaises(ValueError):
                mtk.check_pair(signature,payload,b"not detached")
