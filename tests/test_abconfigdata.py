"""Offline AArch64 tools, private generated identities, no system configuration."""
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import unittest


class ConfigData(unittest.TestCase):
    def setUp(self):
        root = next(Path("work/firmware/openwrt/build_dir").glob("target-aarch64*/root-mediatek")).resolve()
        tmp = tempfile.TemporaryDirectory(dir="work/firmware")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.live = self.base / "etc"
        self.out = self.base / "snapshot"
        self.script = self.base / "ab-config"
        data = self.base / "ab-config-data"
        dispatcher = Path("firmware/native/ab-config").read_text()
        for sub in ("config", "rg500l", "dropbear"):
            (self.live / sub).mkdir(parents=True, mode=0o700)
        self.target = root
        self.qemu = ["qemu-aarch64", "-L", str(root), "-E",
                     f"LD_LIBRARY_PATH={root}/usr/lib:{root}/lib"]
        self.sh = [*self.qemu, str(root / "bin/busybox"), "sh"]
        for name in ("sbin/uci", "usr/bin/dropbearkey", "usr/bin/ucode", "usr/sbin/px5g"):
            wrapper = self.base / Path(name).name
            wrapper.write_text("#!/bin/sh\nexec " + " ".join(self.qemu) + f' {root}/{name} "$@"\n')
            wrapper.chmod(0o700)
        source = Path("firmware/native/ab-config-data").read_text()
        self.script.write_text(dispatcher.replace('exec "$data" "$@"',
            f'exec {" ".join(self.sh)} {data} "$@"').replace("PATH=", "PATH=/usr/bin:"))
        data.write_text(source.replace("/rom/lib/rg500l/config.sh", str(Path(
            "firmware/native/identity.sh").resolve())).replace("/rom/", f"{root}/")
            .replace("PATH=", f"PATH={self.base}:/usr/bin:")
            .replace("live=/etc", f"live={self.live}").replace("/tmp/ab-config.", f"{self.base}/tmp.")
            .replace("s.uid == 0", f"s.uid == {os.getuid()}"))
        self.hash = "$6$test$" + "a" * 86
        self.put("shadow", f"root:{self.hash}:0:0:99999:7:::\nother:!:0:0:99999:7:::\n")
        macs = [f"02:00:00:00:00:0{i}" for i in range(4)]
        self.put("rg500l/macs", " ".join(macs) + "\n")
        self.put("config/system", "config system\n option hostname sample\n")
        self.put("config/network", """config interface usb
 option device usb0
 option proto static
 option ipaddr 192.168.77.1
 option netmask 255.255.255.0
config interface lan
 option ipaddr 192.168.78.1
""" + "".join(f"config device eth{i}\n option name eth{i}\n option macaddr {macs[i]}\n"
              for i in range(2)))
        self.put("config/firewall", """config zone usb
 option name usb
 list network usb
 option input ACCEPT
 option output ACCEPT
 option forward REJECT
""")
        self.put("config/dhcp", "config dhcp usb\n option interface usb\n")
        self.put("config/dropbear", """config dropbear
 option Port 22
 option PasswordAuth on
 option RootPasswordAuth on
 option RootLogin on
""")
        self.put("rgstats", "100 20\n")
        self.put("rg500l-mobile.json", '{"rf":false}\n')
        self.put("ignored", "ignored")
        self.put("config/rg_ports", "config ports usb\n option at 0\n")
        self.host = self.live / "dropbear/dropbear_ed25519_host_key"
        result = subprocess.run([self.base / "dropbearkey", "-t", "ed25519", "-f", self.host],
                                check=True, capture_output=True, text=True)
        self.put("dropbear/authorized_keys", next(line for line in result.stdout.splitlines()
                                                 if line.startswith("ssh-ed25519 ")) + "\n")
        subprocess.run([self.base / "px5g", "selfsigned", "-der", "-days", "397", "-newkey",
                        "ec", "-pkeyopt", "ec_paramgen_curve:P-384", "-keyout", self.live / "uhttpd.key",
                        "-out", self.live / "uhttpd.crt", "-subj", "/CN=test"],
                       check=True, capture_output=True)
        (self.live / "uhttpd.key").chmod(0o600)
        self.host.chmod(0o600)

    def put(self, name, value):
        path = self.live / name
        path.write_text(value)
        path.chmod(0o600)

    def invoke(self, action, ok=True):
        result = subprocess.run([*self.sh, self.script, action, self.out], capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        self.assertFalse(list(self.base.glob("tmp.*")))
        if ok:
            self.assertRegex(result.stdout, r"^[a-f0-9]{64}\n\Z")
        else:
            self.assertEqual(result.stdout, "")
        return result.stdout

    def test_after_passwd(self):
        # Run the actual OpenWrt applet on private, throwaway accounts.
        # Do not expose any host accounts or the host's /etc to the child.
        self.put("passwd", "root:x:0:0:root:/root:/bin/sh\n")
        value = secrets.token_hex(18).encode() + b"\n"
        subprocess.run([
            "bwrap", "--unshare-user", "--uid", "0", "--gid", "0", "--unshare-net",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64", "--dev", "/dev", "--proc", "/proc",
            "--ro-bind", self.target / "lib", "/target/lib",
            "--ro-bind", self.target / "bin/busybox", "/target/busybox",
            "--bind", self.live, "/etc", "--chdir", "/",
            "/usr/bin/qemu-aarch64", "-L", "/target", "/target/busybox", "passwd", "root",
        ], input=value * 2, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15, check=True)
        saved = (self.live / "shadow").read_text().splitlines()[0].split(":")[1]
        self.assertTrue(saved.startswith("$5$") and len(saved.split("$")[-1]) == 43)
        digest = self.invoke("export")
        self.assertEqual(self.invoke("check"), digest)
        self.assertTrue((self.out / "etc/shadow.root").read_text() == saved + "\n")

    def test_reject_invalid_crypt(self):
        for method, salt, size in (("5", "abc", 42), ("5", "abc", 44),
                                   ("5", "abc", 86), ("6", "abc", 43),
                                   ("5", "", 43), ("5", "a"*17, 43), ("1", "abc", 43)):
            with self.subTest(method=method, size=size, salt_length=len(salt)):
                self.put("shadow", f"root:${method}${salt}$" + "a"*size + ":0:0:99999:7:::\n")
                self.invoke("export", False)
                self.assertFalse(self.out.exists())

    def test_roundtrip(self):
        digest = self.invoke("export")
        self.assertEqual(self.invoke("check"), digest)
        self.invoke("export", False)
        self.assertEqual((self.out / "etc/shadow.root").read_text(), self.hash + "\n")
        self.assertFalse((self.out / "etc/ignored").exists())
        self.assertFalse((self.out / "etc/shadow").exists())
        sums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(self.out)}\n"
                       for p in sorted(self.out.rglob("*"), key=str)
                       if p.is_file() and p.name != "SHA256SUMS")
        self.assertEqual((self.out / "SHA256SUMS").read_text(), sums)
        self.assertEqual(digest, hashlib.sha256(sums.encode()).hexdigest() + "\n")
        path = self.out / "etc/config/system"
        path.chmod(0o644)
        self.invoke("check", False)
        path.chmod(0o600)
        extra = self.out / "etc/.extra"
        extra.touch()
        self.invoke("check", False)
        extra.unlink()
        path.write_text("config system\n")
        self.invoke("check", False)

    def test_changes(self):
        delta = self.base / "delta"
        delta.mkdir()
        wrapper = self.base / "uci"
        wrapper.write_text(wrapper.read_text().replace(' "$@"', f' -P {delta} "$@"'))
        subprocess.run([wrapper, "-c", self.live / "config", "set", "network.usb.ipaddr=192.168.77.2"],
                       check=True)
        self.invoke("export", False)
        (delta / "network").unlink()
        self.assertFalse(self.out.exists())
        # Change a live setting after staging, while the staged host key is parsed.
        key = self.base / "dropbearkey"
        key.write_text(key.read_text().replace("exec ", f"echo '200 30' > {self.live}/rgstats\nexec "))
        self.invoke("export", False)
        self.assertFalse(self.out.exists())
        key.write_text(key.read_text().replace(f"echo '200 30' > {self.live}/rgstats\n", ""))
        self.invoke("export")

    def test_pairs(self):
        key = self.live / "uhttpd.key"
        saved = key.read_bytes()
        key.unlink()
        self.invoke("export", False)
        key.write_bytes(saved[:-1] + bytes([saved[-1] ^ 1]))
        key.chmod(0o600)
        self.invoke("export", False)
        key.write_bytes(saved)
        key.chmod(0o644)
        self.invoke("export", False)
        key.unlink()
        (self.live / "uhttpd.crt").unlink()
        self.invoke("export")
        self.invoke("check")

    def test_invalid(self):
        for name, value in [
                ("shadow", (self.live / "shadow").read_text() * 2),
                ("rg500l/macs", ("02:00:00:00:00:00 " * 4).strip() + "\n"),
                ("config/network", (self.live / "config/network").read_text().replace("77.1", "77.2")),
                ("config/luci", "bogus\n"), ("config/wireless", "x" * 262145),
                ("rgstats", "-1 0\n"), ("rg500l-mobile.json", "[]"),
                ("uhttpd.crt", "broken"), ("dropbear/authorized_keys", "ssh-ed25519 AAAA\n"),
                ("dropbear/dropbear_ed25519_host_key", "broken")]:
            with self.subTest(name=name):
                path = self.live / name
                saved = path.read_bytes() if path.exists() else None
                self.put(name, value)
                self.invoke("export", False)
                self.assertFalse(self.out.exists())
                path.unlink()
                if saved is not None:
                    path.write_bytes(saved)
                    path.chmod(0o600)
        path = self.live / "config/luci"
        for create in (lambda: path.symlink_to("system"), lambda: os.mkfifo(path),
                       lambda: os.link(self.host, path)):
            create()
            self.invoke("export", False)
            path.unlink()
        self.host.unlink()
        self.invoke("export", False)
