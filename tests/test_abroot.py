"""Offline model 8 root assembly and target UBI tools."""
from functools import partial
import hashlib
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from threading import Thread
from urllib.parse import urljoin
from urllib.request import urlopen

from firmware import WORK, abrelease, abtools, dual, luci_root, native, ubi, ubiprobe, upgrade
from firmware.full import inputs, install


class ReleaseRoot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_identity_gate(self):
        script = (native.SRC / "ab-identity").read_text()
        before, _ = script.split("    /rom/lib/rg500l/ab-config restore\n")
        # Run the real gate in a private tree, with no network or UCI access.
        script = before + "    /rom/lib/rg500l/ab-config restore\n)\nboot\n"
        script = script.replace("/rom/", "./rom/").replace("/tmp/", "./tmp/")
        script = script.replace("/proc/", "./proc/").replace(' "/etc/', ' "./etc/')
        rom = self.folder / "rom/etc/rg500l"
        rom.mkdir(parents=True)
        (self.folder / "etc").symlink_to("rom/etc")
        (rom / "model").write_bytes(abrelease.MODEL)
        (rom / "maintenance.pub").write_bytes(b"test\n")
        action = self.folder / "proc/device-tree/chosen/rg500l,action"
        action.parent.mkdir(parents=True)
        config = self.folder / "rom/lib/rg500l/ab-config"
        install.put(config, b'#!/bin/sh\n[ "$1" = restore ]\n', 0o700)

        def accepted(cmdline):
            (self.folder / "proc/cmdline").write_text(cmdline + "\n")
            return subprocess.run(["sh"], cwd=self.folder, input=script.encode(),
                                  stderr=subprocess.PIPE, timeout=5).returncode == 0

        for slot in "ab":
            (rom / "release").write_bytes(abrelease.marker(8, "cd" * 16, slot))
            action.write_bytes(b"ab-" + slot.encode() + b"\0")
            self.assertTrue(accepted("bootslot=" + slot))
            self.assertFalse(accepted("bootslot=a bootslot=b"))
            self.assertFalse(accepted("bootslot=" + ("b" if slot == "a" else "a")))
            action.write_bytes(b"ab-rollback\0")
            self.assertFalse(accepted("bootslot=" + slot))
            state = self.folder / "tmp/rg500l-resident-state"
            state.write_text("pending\n")
            self.assertEqual(accepted("bootslot=" + slot), slot == "a")
            state.unlink()
        action.write_bytes(b"ab-b\0")
        config.unlink()
        self.assertFalse(accepted("bootslot=b"))

    def test_target_tools(self):
        for name, (data, mode) in abtools.files().items():
            install.put(self.folder / name, data, mode)
        private = self.folder / abtools.PREFIX
        cc, _ = ubiprobe.toolchain()
        runtime = cc.parent.parent / "lib"

        def run(name, *args):
            subprocess.run(["qemu-aarch64", runtime / "libc.so", "--library-path",
                            f"{private}/lib:{runtime}", private / "bin" / name, *args],
                           cwd=self.folder, check=True, timeout=30)

        (self.folder / "seed").mkdir()
        (self.folder / "seed/config").write_bytes(b"retained")
        run("mkfs.ubifs", "-m", "4096", "-e", "253952", "-c", "915", "-r", "seed", "-o", "data")
        (self.folder / "root").write_bytes(b"x" * (25 * ubi.LEB))
        (self.folder / "volumes").write_text("".join(
            f"[{name}]\nmode=ubi\nimage={source}\nvol_id={number}\nvol_type=dynamic\n"
            f"vol_name={name}\nvol_size={size * ubi.LEB}\n"
            for number, name, source, size in [(0, "rootfs", "root", 25),
                                               (1, "rootfs_data", "data", 915)]))
        run("ubinize", "-p", "262144", "-m", "4096", "-O", "4096", "-Q", "42",
            "-o", "media", "volumes")
        media = (self.folder / "media").read_bytes()
        self.assertEqual(media[:4], b"UBI#")
        self.assertEqual(media[27 * 262144 + 4096:27 * 262144 + 4108],
                         b"UBI!\x01\x01\x00\x00\x00\x00\x00\x01")
        self.assertEqual(media[27 * 262144 + 8192:28 * 262144],
                         (self.folder / "data").read_bytes()[:ubi.LEB])

    def check_ppe_modules(self, squash, tree, enabled):
        directory = tree / native.MODULE_DIR
        changed = set()
        with upgrade.memory(squash) as fd:
            index = inputs._entries(fd, (native.MODULE_DIR,))
            original = {Path(name).name: name for name in index if name.endswith(".ko")}
            self.assertEqual(set(original), {p.name for p in directory.glob("*.ko")})
            for name, path in original.items():
                before = inputs._read(fd, path, index[path][1])
                after = directory / name
                if before == after.read_bytes():
                    continue
                changed.add(name)
                # Compare the complete ELF module metadata, including the kernel
                # vermagic and dependencies used by the OpenWrt module loader.
                with upgrade.memory(before) as old:
                    cmd = ["readelf", "-p", ".modinfo"]
                    metadata = subprocess.check_output([*cmd, upgrade.proc(old)], pass_fds=(old,))
                self.assertIn(b"vermagic=6.18.67 ", metadata)
                self.assertEqual(subprocess.check_output([*cmd, after]), metadata, name)
        self.assertEqual(changed, {"nf_conntrack.ko", "nf_flow_table.ko"} if enabled else set())

    def check_ppe_firstboot(self, tree):
        # S10boot commits successful defaults and removes them. Run that same
        # function twice with the release's UCI and disposable config directories.
        config = self.folder / "firstboot-config"
        defaults = self.folder / "firstboot-defaults"
        shutil.copytree(tree / "etc/config", config)
        # Preinit generates these board sections before S10boot runs.
        (config / "network").write_text("config interface lan\nconfig interface wan\nconfig interface wan6\n")
        (config / "system").write_text("config system\n")
        defaults.mkdir()
        for path in ("etc/uci-defaults/98-rg500l", native.PPE_DEFAULTS):
            shutil.copy(tree / path, defaults)
        command = """
set -e
uci() { qemu-aarch64 /rom/lib/libc.so --library-path /rom/lib:/rom/usr/lib /rom/sbin/uci "$@"; }
sync() { /usr/bin/sync -f /etc/config; }
. /rom/etc/init.d/boot
mkdir -p /tmp/.uci
uci_apply_defaults
[ "$(uci get 'firewall.@defaults[0].flow_offloading')" = 1 ]
[ "$(uci get 'firewall.@defaults[0].flow_offloading_hw')" = 1 ]
[ "$(uci get 'firewall.@defaults[0].input')" = REJECT ]
[ "$(uci get firewall.usb.input)" = ACCEPT ]
[ "$(uci get firewall.usb_wan.dest)" = wan ]
[ "$(uci get network.wan.proto)" = rg500l ]
[ "$(uci get network.lan.ipaddr)" = 192.168.78.1 ]
[ -z "$(uci changes)" ]
uci set 'firewall.@defaults[0].flow_offloading_hw=0'
uci commit firewall
uci_apply_defaults
[ "$(uci get 'firewall.@defaults[0].flow_offloading_hw')" = 0 ]
"""
        subprocess.run(["bwrap", "--unshare-user", "--uid", "0", "--gid", "0", "--unshare-net",
                        "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
                        "--symlink", "usr/lib", "/lib64", "--symlink", "usr/bin", "/bin",
                        "--ro-bind", tree, "/rom", "--ro-bind", tree / "lib", "/lib",
                        "--ro-bind", tree / "usr/share/libubox", "/usr/share/libubox",
                        "--ro-bind", tree / "opt", "/opt", "--bind", config, "/etc/config",
                        "--bind", defaults, "/etc/uci-defaults", "--dir", "/tmp",
                        "--dir", "/var/run", "--dev", "/dev",
                        "--setenv", "PATH", "/usr/bin:/bin", "/bin/sh", "-c", command],
                       check=True, timeout=15)

    def check_luci(self, squash, result, stage):
        menu_path = install.MENU
        acl_path = "usr/share/rpcd/acl.d/rg500l.json"
        link_path = "www/luci-static/resources/rg500l/link.js"
        paths = (str(luci_root.INDEX), str(luci_root.TEMPLATE), str(luci_root.PANEL),
                 menu_path, acl_path, link_path)
        with upgrade.memory(squash) as old, upgrade.memory(result) as new:
            entries = inputs._entries(new, paths)
            self.assertNotIn(str(luci_root.TEMPLATE), entries)
            self.assertFalse(any(p == str(luci_root.PANEL) or
                                 p.startswith(str(luci_root.PANEL) + "/") for p in entries))
            menu = json.loads(inputs._read(new, menu_path, 1 << 20))
            previous = json.loads(inputs._read(old, menu_path, 1 << 20))
            previous.pop("admin/rg500l", None)
            self.assertEqual(menu, previous)
            self.assertIn("admin/network/rg500l", menu)
            self.assertEqual(inputs._read(new, acl_path, 1 << 20),
                             inputs._read(old, acl_path, 1 << 20))
            self.assertEqual(inputs._read(new, link_path, 1 << 20),
                             (native.LUCI / link_path).read_bytes())
            index = inputs._read(new, str(luci_root.INDEX), 1 << 20)
        self.assertEqual(hashlib.sha256(index).hexdigest(),
                         "f68138db6165da195c2b8347ebdfa43b1c1a13e1c96386d2abed09578cb06b30")
        served = stage / "http"
        install.put(served / "index.html", index)

        class Page(HTMLParser):
            def __init__(self):
                super().__init__()
                self.refresh = []
                self.links = []

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "meta" and attrs.get("http-equiv", "").lower() == "refresh":
                    delay, target = attrs["content"].split(";", 1)
                    self.refresh.append(target.strip().split("=", 1)[1])
                if tag == "a":
                    self.links.append(attrs["href"])

        server = ThreadingHTTPServer(("127.0.0.1", 0),
                                     partial(SimpleHTTPRequestHandler, directory=str(served)))
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/"
            with urlopen(url, timeout=5) as reply:
                body = reply.read()
            self.assertEqual(body, index)
            page = Page()
            page.feed(body.decode())
            expected = [url + "cgi-bin/luci/"]
            self.assertEqual([urljoin(url, p) for p in page.refresh], expected)
            self.assertEqual([urljoin(url, p) for p in page.links], expected)
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    @unittest.skipUnless(os.getenv("RG_CELLULAR_PACKAGE"), "requires local signed cellular input")
    def test_assembly(self):
        _, squash, _ = dual.components(Path(os.environ["RG_CELLULAR_PACKAGE"]))
        public = self.folder / "test.pub"
        subprocess.run([upgrade.USIGN, "-G", "-p", public, "-s", self.folder / "test.sec"],
                       check=True)
        daemon = native.procd(self.folder)
        cc, env = ubiprobe.toolchain()
        binary = self.folder / "manager"
        subprocess.run([cc, "-Os", "-s", "-x", "c", "-", "-o", binary], env=env, check=True,
                       input=b"int main(void) { return 1; }")
        from firmware import abbuild
        extras = abbuild.scripts() | {"usr/sbin/rg-ab": (binary.read_bytes(), 0o700)}
        shadow = native.candidate_shadow(squash)
        batch = "ab" * 16
        for slot, serial in (("a", 12), ("b", 13)):
            stage = self.folder / slot
            stage.mkdir()
            result = native.build_release_root(stage, squash, public, daemon, slot, serial, batch,
                                               shadow, extras=extras)
            with upgrade.memory(result) as fd:
                self.assertEqual(native.check_release_root(fd, public, abrelease.marker(serial, batch, slot)),
                                 shadow)
                with self.assertRaises(ValueError):
                    native.check_release_root(fd, public, abrelease.marker(serial + 1, batch, slot))
            self.check_luci(squash, result, stage)
            self.check_ppe_modules(squash, stage / "tree", serial == 13)
            if serial == 13:
                self.check_ppe_firstboot(stage / "tree")
            else:
                self.assertFalse((stage / "tree" / native.PPE_DEFAULTS).exists())
        extracted = self.folder / "runtime-test"
        subprocess.run([inputs._tool("unsquashfs4"), "-no-progress", "-d", extracted,
                        stage / "clean.sqfs", inputs.VENDOR], check=True, stdout=subprocess.DEVNULL)
        vendor = extracted / inputs.VENDOR
        libraries = f"LD_LIBRARY_PATH={vendor}/lib:{vendor}/usr/lib"
        for tool, arg, expected in (("ip", "-V", "iproute2"), ("ifconfig", "lo", "127.0.0.1")):
            run = subprocess.run(["qemu-aarch64", "-L", vendor, "-E", libraries,
                                  vendor / "sbin" / tool, arg], check=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=5)
            self.assertIn(expected, run.stdout)
        legacy = self.folder / "legacy"
        legacy.mkdir()
        extras["lib/rg500l/ab-config-data"] = (b"#!/rom/bin/sh\nexit 1\n", 0o700)
        result = native.build_release_root(legacy, squash, public, daemon, "a", 8, batch,
                                           shadow, extras=extras)
        with upgrade.memory(result) as fd, self.assertRaisesRegex(ValueError, "ab-config-data"):
            native.check_release_root(fd, public, abrelease.marker(8, batch, "a"))
