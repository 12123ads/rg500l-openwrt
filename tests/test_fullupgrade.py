"""Offline checks of the single-slot configuration handoff and early restore.

Every case runs the real firmware/full/config.sh and rg-full-restore shell code
inside a private bwrap root: no host /etc, /tmp, MTD, network or private key is
read or written. Archives are synthetic and removed with the sandbox.
"""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest

from firmware import HERE, WORK, migrate

WORK.mkdir(parents=True, exist_ok=True)
CONFIG = HERE / "full/config.sh"
INIT = HERE / "full/rg-full-restore"
OUTPUT = Path("/tmp/sysupgrade.tgz")
SH = shutil.which("sh")
BWRAP = shutil.which("bwrap")
CONFIGS = frozenset({"dhcp", "dropbear", "firewall", "luci", "network",
                     "system", "wireless"})
REQUIRED = frozenset({"network", "firewall", "system"})
SECRET = "RGSECRET5791043310"


def _bwrap_ok():
    if not (SH and BWRAP and Path("/usr").is_dir()):
        return False
    try:
        result = subprocess.run(
            [BWRAP, "--bind", "/", "/", "--unshare-user", "--uid", "0",
             "--gid", "0", "--die-with-parent", SH, "-c", "true"],
            capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


BWRAP_OK = _bwrap_ok()


def sample():
    return {
        "dhcp": b"config dnsmasq\n\toption domainneeded '1'\n",
        "dropbear": (b"config dropbear\n\toption PasswordAuth 'off'\n"
                     b"\toption RootPasswordAuth 'off'\n"),
        "firewall": (b"config defaults\n\toption input 'ACCEPT'\n"
                     b"config zone 'usb'\n\toption name 'usb'\n"
                     b"\toption input 'ACCEPT'\n\toption output 'ACCEPT'\n"
                     b"\toption forward 'REJECT'\n"),
        "luci": b"config core 'main'\n\toption lang 'zh_cn'\n",
        "network": (b"config interface 'lan'\n\toption proto 'static'\n"
                    b"\toption ipaddr '192.168.78.1'\n"
                    b"\toption netmask '255.255.255.0'\n"
                    b"config interface 'usb'\n\toption device 'usb0'\n"
                    b"\toption proto 'static'\n"
                    b"\toption ipaddr '192.168.77.1'\n"
                    b"\toption netmask '255.255.255.0'\n"),
        "system": b"config system\n\toption hostname 'RG500L-TEST'\n",
        "wireless": (b"config wifi-device 'radio0'\n\toption disabled '1'\n"),
    }


UCI = r"""#!/bin/sh
cmd=
dir=/etc/config
while [ "$#" -gt 0 ]; do
	case "$1" in
	-c) dir=$2; shift 2 ;;
	-q) shift ;;
	-s) shift 2 ;;
	--) shift; break ;;
	-*) shift ;;
	*) cmd=$1; shift; break ;;
	esac
done
case "$cmd" in
commit) [ "$1" = network ] ;;
changes)
	[ "${RG_TEST_UCI_CHANGES_FAIL:-0}" = 1 ] && exit 1
	[ -f /etc/.uci-changes ] && cat /etc/.uci-changes
	exit 0 ;;
get)
	key=${1:-}
	pkg=${key%%.*}
	rest=${key#*.}
	sec=${rest%%.*}
	opt=${rest#*.}
	[ -f "$dir/$pkg" ] || exit 1
	LC_ALL=C awk -v sec="$sec" -v opt="$opt" '
		$1 == "config" {
			cur = $3
			gsub(/\047/, "", cur)
			inside = (cur == sec)
			next
		}
		inside && $1 == "option" && $2 == opt {
			value = $3
			gsub(/\047/, "", value)
			print value
			found = 1
			exit
		}
		END { exit found ? 0 : 1 }
	' "$dir/$pkg" ;;
export)
	name=${1:-}
	[ -n "$name" ] || exit 1
	[ -f "$dir/$name" ] || exit 1
	if [ -n "${RG_TEST_MUTATE:-}" ] && [ "$RG_TEST_MUTATE" = "$name" ] &&
	   [ ! -e /tmp/.rg-mutated ]; then
		printf '%s\n' "${RG_TEST_MUTATE_TEXT:-option mutated '1'}" >>"$dir/$name"
		: >/tmp/.rg-mutated
	fi
	grep -q '^#INVALID' "$dir/$name" && exit 1
	cat "$dir/$name" || exit 1
	exit 0 ;;
show)
	name=${1:-}
	[ -f "$dir/$name" ] || exit 1
	if grep -q 'keyfile' "$dir/$name"; then
		echo "dropbear.@dropbear[0].keyfile='/custom/key'"
	else
		echo "dropbear.@dropbear[0].PasswordAuth='off'"
	fi
	exit 0 ;;
*) exit 1 ;;
esac
"""

DROPBEARKEY = r"""#!/bin/sh
file=
while [ "$#" -gt 0 ]; do
	case "$1" in
	-f) file=$2; shift 2 ;;
	*) shift ;;
	esac
done
[ -n "$file" ] && [ -f "$file" ] && [ ! -L "$file" ] || exit 1
head -n 1 "$file" | grep -q '^RG-KEY ' || exit 1
echo "Public key: test"
"""

SYNC = "#!/bin/sh\n[ \"${RG_TEST_SYNC_FAIL:-0}\" = 1 ] && exit 1\nexit 0\n"

MOUNTS = (b"tmpfs /tmp tmpfs rw,relatime 0 0\n"
          b"ubifs /overlay ubifs rw,relatime 0 0\n"
          b"squashfs /rom squashfs ro,relatime 0 0\n"
          b"overlay / overlay rw,relatime 0 0\n")


class Sandbox:
    """One throwaway root used by exactly one test case."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.root = self.folder / "root"
        self.root.mkdir(mode=0o700)
        self.fakebin = self.root / "run/rgtest/bin"
        self.fakebin.mkdir(parents=True, mode=0o755)
        (self.root / "lib/rg500l").mkdir(parents=True, mode=0o755)
        shutil.copyfile(CONFIG, self.root / "lib/rg500l/config.sh")
        os.chmod(self.root / "lib/rg500l/config.sh", 0o755)
        init = self.root / "etc/init.d/rg-full-restore"
        init.parent.mkdir(parents=True, mode=0o755)
        shutil.copyfile(INIT, init)
        os.chmod(init, 0o755)
        for name, data in ((  "uci", UCI), ("dropbearkey", DROPBEARKEY),
                           ("sync", SYNC)):
            path = self.fakebin / name
            path.write_text(data)
            os.chmod(path, 0o755)
        for name in ("bin", "lib64"):
            if not (self.root / name).exists():
                (self.root / name).symlink_to("usr/" + ("lib" if name == "lib64" else name))
        # Minimal system tree for the fixed firmware paths.
        for path in ("etc/config", "etc/dropbear", "tmp", "proc", "dev",
                     "rom", "overlay"):
            (self.root / path).mkdir(parents=True, exist_ok=True)
        (self.root / "etc/passwd").write_text("root:x:0:0:root:/root:/bin/sh\n")
        (self.root / "etc/group").write_text("root:x:0:\n")
        (self.root / "proc/mounts").write_bytes(MOUNTS)
        self.write("etc/dropbear/dropbear_ed25519_host_key",
                   b"RG-KEY ed25519 host\n")
        self.write("etc/dropbear/authorized_keys",
                   b"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITest test\n")
        self.write("etc/shadow",
                   f"root:$6$salt$hash{SECRET}:19000:0:99999:7:::\n"
                   "user:$6$other$value:19000:0:99999:7:::\n".encode())
        for name, data in sample().items():
            self.write(f"etc/config/{name}", data)

    def write(self, relative, data, mode=0o600):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.chmod(path, mode)
        return path

    def read(self, relative):
        return (self.root / relative).read_bytes()

    def remove(self, relative):
        (self.root / relative).unlink()

    def configs(self):
        result = {}
        for name in CONFIGS:
            path = self.root / f"etc/config/{name}"
            if path.exists() or path.is_symlink():
                result[name] = (path.read_bytes() if path.is_file() else None)
        return result

    def set_configs(self, files):
        for name, data in files.items():
            self.write(f"etc/config/{name}", data)

    def bwrap(self, script, *arguments, env=None):
        command = [
            BWRAP, "--die-with-parent",
            "--bind", str(self.root), "/",
            "--ro-bind", "/usr", "/usr",
            "--dev", "/dev",
            "--unshare-user", "--uid", "0", "--gid", "0",
            "--unshare-pid", "--unshare-net",
            "--clearenv",
            "--setenv", "PATH", "/run/rgtest/bin:/usr/bin:/bin",
            "--setenv", "HOME", "/tmp",
            "--setenv", "TMPDIR", "/tmp",
            "--setenv", "LC_ALL", "C",
            "--chdir", "/",
        ]
        for key, value in (env or {}).items():
            command += ["--setenv", key, value]
        command += [SH, "-c", script, "rgtest", *map(str, arguments)]
        return subprocess.run(command, capture_output=True, text=True,
                              timeout=120)

    def save(self, env=None, expect=0):
        result = self.bwrap('. /lib/rg500l/config.sh; rg_save_config "$1"',
                            OUTPUT, env=env)
        self.assert_code(result, expect)
        return result

    def check(self, archive=None, env=None, expect=0):
        script = '. /lib/rg500l/config.sh; rg_check_config'
        arguments = []
        if archive is not None:
            script += ' "$1"'
            arguments.append(archive)
        result = self.bwrap(script, *arguments, env=env)
        self.assert_code(result, expect)
        return result

    def restore(self, expect=0, env=None):
        result = self.bwrap('. /lib/rg500l/config.sh; rg_restore_config', env=env)
        self.assert_code(result, expect)
        return result

    def boot(self, expect=0, env=None):
        result = self.bwrap('. /etc/init.d/rg-full-restore; boot', env=env)
        self.assert_code(result, expect)
        return result

    def assert_code(self, result, expected):
        if result.returncode != expected:
            raise AssertionError(
                f"exit {result.returncode} != {expected}\n"
                f"stdout: {result.stdout}\nstderr: {result.stderr}")

    def extract_archive(self):
        with tarfile.open(self.root / "tmp/sysupgrade.tgz", "r:gz") as archive:
            try:
                archive.extractall(self.root, filter="fully_trusted")
            except TypeError:  # Python before 3.12
                archive.extractall(self.root)
        os.chmod(self.root / "etc/rg500l-restore", 0o700)

    def marker(self, name):
        return self.root / f"etc/rg500l-restore.{name}"


class Contract(unittest.TestCase):
    def test_contract_files(self):
        self.assertTrue(CONFIG.is_file() and os.access(CONFIG, os.X_OK))
        self.assertTrue(INIT.is_file() and os.access(INIT, os.X_OK))
        text = CONFIG.read_text()
        names = re.search(r'^RG_CONFIG_NAMES="([^"]+)"$', text, re.M).group(1)
        required = re.search(r'^RG_REQUIRED_NAMES="([^"]+)"$', text, re.M).group(1)
        self.assertEqual(set(names.split()), set(migrate.CONFIGS))
        self.assertEqual(set(required.split()), set(REQUIRED))
        init = INIT.read_text()
        self.assertIn("START=10", init)
        self.assertIn("RG-FULL restore failed", init)
        self.assertNotIn('-v h="$hash"', text)
        self.assertIn('hashfile=', text)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not BWRAP_OK:
            raise unittest.SkipTest("needs a working bubblewrap user namespace")

    def setUp(self):
        self.sandbox = Sandbox(self.enterContext(
            tempfile.TemporaryDirectory(dir=WORK, prefix="fullupgrade-root-")))
        self.s = self.sandbox


class ModelIdentity(Base):
    def model(self, mode="generic"):
        data = f"management\n{mode}\n2\n".encode()
        for prefix in ("rom/", ""):
            self.s.write(prefix + "etc/rg500l/model", data)
        self.s.write("rom/etc/shadow", self.s.read("etc/shadow"))
        self.s.write("run/rgtest/bin/nft", b'#!/bin/sh\ncat >/tmp/input.rules\n'
                     b'[ -z "$RG_TEST_NFT_FAIL" ]\n', 0o755)
        network = sample()["network"]
        for idx in range(2):
            network += (f"config device 'eth{idx}'\n"
                        f"\toption macaddr '02:01:00:00:00:0{idx}'\n").encode()
        self.s.write("etc/config/network", network)

    def transfer(self):
        (self.s.root / "tmp/sysupgrade.tgz").rename(self.s.root / "sysupgrade.tgz")

    def test_keep_and_reset(self):
        self.model()
        self.s.boot()
        self.assertIn(b'iifname != "usb0"', self.s.read("tmp/input.rules"))
        self.assertIn(b"DirectInterface 'usb'", self.s.read("etc/config/dropbear"))
        self.assertFalse((self.s.root / "etc/dropbear/authorized_keys").exists())
        macs = self.s.read("etc/rg500l/macs")
        self.assertEqual(len(set(macs.split())), 4)
        self.s.boot()
        self.assertEqual(macs, self.s.read("etc/rg500l/macs"))
        changed = self.s.read("etc/shadow").replace(b"$salt$", b"$changed$")
        self.s.write("etc/shadow", changed)
        self.s.save()
        self.transfer()
        self.s.remove("etc/rg500l/macs")
        self.s.write("etc/shadow", self.s.read("rom/etc/shadow"))
        self.s.remove("etc/dropbear/dropbear_ed25519_host_key")
        self.s.boot()
        self.assertTrue(self.s.marker("done").exists())
        self.assertEqual(changed, self.s.read("etc/shadow"))
        self.assertEqual(macs, self.s.read("etc/rg500l/macs"))
        self.assertEqual(b"RG-KEY ed25519 host\n", self.s.read("etc/dropbear/dropbear_ed25519_host_key"))
        self.s.boot()
        self.assertEqual(changed, self.s.read("etc/shadow"))
        self.s.remove("etc/rg500l-restore.done")
        self.s.remove("etc/rg500l/macs")
        self.s.write("etc/shadow", self.s.read("rom/etc/shadow"))
        self.s.boot()
        self.assertNotEqual(macs, self.s.read("etc/rg500l/macs"))
        self.assertEqual(self.s.read("rom/etc/shadow"), self.s.read("etc/shadow"))

    def test_migration(self):
        self.model("migrate")
        self.s.remove("rom/etc/rg500l/model")
        self.s.save()
        self.transfer()
        self.s.write("rom/etc/rg500l/model", self.s.read("etc/rg500l/model"))
        default = self.s.read("etc/shadow").replace(b"$salt$", b"$default$")
        self.s.write("rom/etc/shadow", default)
        self.s.write("etc/shadow", default)
        values = []
        for idx, name in enumerate(("eth0", "eth1", "usb0", "host")):
            values.append(f"02:01:00:00:00:0{idx}".encode())
            self.s.write("rom/etc/rg500l/" + name, values[-1] + b"\n")
        self.s.boot()
        self.assertEqual(values, self.s.read("etc/rg500l/macs").split())
        self.assertEqual(default, self.s.read("etc/shadow"))
        self.assertFalse((self.s.root / "etc/dropbear/authorized_keys").exists())
        self.assertIn(b"RootPasswordAuth 'on'", self.s.read("etc/config/dropbear"))
        self.s.save()
        with tarfile.open(self.s.root / "tmp/sysupgrade.tgz") as archive:
            self.assertNotIn("etc/rg500l-restore/identity/authorized_keys", archive.getnames())
            self.assertIn("etc/rg500l-restore/identity/macs", archive.getnames())

    def test_corrupt_archive_blocks_reboot(self):
        self.model()
        self.s.boot()
        self.s.write("sysupgrade.tgz", b"broken")
        self.s.boot(expect=1)
        self.assertTrue(self.s.marker("failed").exists())
        self.assertFalse((self.s.root / "tmp/rg500l/management-ready").exists())
        self.s.remove("sysupgrade.tgz")
        self.s.boot(expect=1)

    def test_simulated_management_requires_matching_board(self):
        self.model()
        self.s.write("rom/etc/rg500l/simulated", b"1\n")
        self.s.write("tmp/sysinfo/board_name", b"linux,dummy-virt\n")
        self.s.write("proc/device-tree/model", b"linux,dummy-virt\0")
        self.s.write("etc/config/network", sample()["network"].replace(
            b"interface 'lan'", b"interface 'lan'\n\toption device 'br-lan'") +
            b"config device 'eth0'\n\toption macaddr '02:11:22:33:44:55'\n"
            b"config device 'eth1'\n\toption macaddr '02:11:22:33:44:56'\n")
        self.s.boot()
        self.assertIn(b'iifname != "br-lan"', self.s.read("tmp/input.rules"))
        self.assertIn(b'iifname "lo" accept', self.s.read("tmp/input.rules"))
        self.s.write("proc/device-tree/model", b"RG500L-EU\0")
        self.s.boot(expect=1)
        self.assertFalse((self.s.root / "tmp/rg500l/management-ready").exists())

    def test_filter_failure_blocks_management(self):
        self.model()
        self.s.boot(expect=1, env={"RG_TEST_NFT_FAIL": "1"})
        self.assertFalse((self.s.root / "tmp/rg500l/management-ready").exists())
        self.assertFalse(self.s.marker("done").exists())

    def test_corrupt_macs_are_not_regenerated(self):
        self.model()
        self.s.write("etc/rg500l/macs", b" ".join([b"02:00:00:00:00:01"] * 4) + b"\n")
        self.s.boot(expect=1)
        self.assertTrue(self.s.marker("failed").exists())


class Save(Base):
    def test_round_trip_members_and_modes(self):
        self.s.check()
        result = self.s.save()
        self.assertIn("config saved", result.stderr)
        path = self.s.root / "tmp/sysupgrade.tgz"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with tarfile.open(path, "r:gz") as archive:
            members = archive.getmembers()
            names = {item.name.rstrip("/") for item in members}
            expected = {"etc", "etc/rg500l-restore",
                        "etc/rg500l-restore/config",
                        "etc/rg500l-restore/identity",
                        "etc/rg500l-restore/manifest"}
            expected |= {f"etc/rg500l-restore/config/{name}" for name in CONFIGS}
            expected |= {"etc/rg500l-restore/identity/"
                         "dropbear_ed25519_host_key",
                         "etc/rg500l-restore/identity/authorized_keys",
                         "etc/rg500l-restore/identity/root_hash"}
            self.assertEqual(names, expected)
            self.assertEqual(len(members), len(names))
            manifest = archive.extractfile(
                "etc/rg500l-restore/manifest").read()
            self.assertTrue(manifest.startswith(b"rg500l-config-v1\n"))
            self.assertNotIn(SECRET.encode(), manifest)
            self.assertEqual({item.type for item in members},
                             {tarfile.REGTYPE, tarfile.DIRTYPE})
            for item in members:
                if item.isdir():
                    mode = 0o755 if item.name.rstrip("/") == "etc" else 0o700
                    self.assertEqual(item.mode, mode, item.name)
                else:
                    self.assertEqual(item.mode, 0o600, item.name)
        self.s.check(OUTPUT)
        self.assertNotIn(SECRET, result.stdout + result.stderr)

    def test_live_change_after_save_is_rejected(self):
        self.s.save()
        self.s.write("etc/config/network", sample()["network"] +
                     b"\toption ipaddr '192.168.78.2'\n")
        self.s.check(OUTPUT, expect=1)
        # A fresh save follows the new live state.
        self.s.save()

    def test_change_during_capture_is_rejected(self):
        output = self.s.root / "tmp/sysupgrade.tgz"
        output.unlink(missing_ok=True)
        self.s.save(env={"RG_TEST_MUTATE": "network",
                         "RG_TEST_MUTATE_TEXT": "option mutated '1'"}, expect=1)
        self.assertFalse(output.exists())

    def test_whitelist_only_and_optional_absence(self):
        self.s.write("etc/config/private", b"config private\n\toption x '1'\n")
        self.s.remove("etc/config/wireless")
        self.s.save()
        with tarfile.open(self.s.root / "tmp/sysupgrade.tgz", "r:gz") as archive:
            names = {item.name.rstrip("/") for item in archive.getmembers()}
        self.assertNotIn("etc/rg500l-restore/config/private", names)
        self.assertNotIn("etc/rg500l-restore/config/wireless", names)
        self.assertIn("etc/rg500l-restore/config/network", names)
        self.s.check(OUTPUT)

    def test_output_and_input_paths_are_fixed(self):
        for path in ("/etc/shadow", "/etc/rg500l-restore/manifest",
                     "/tmp/sub/sysupgrade.tgz", "/tmp/../etc/shadow"):
            result = self.s.bwrap(
                '. /lib/rg500l/config.sh; rg_save_config "$1"', path)
            self.assertEqual(result.returncode, 1, path)
        result = self.s.bwrap(
            '. /lib/rg500l/config.sh; rg_check_config "$1"', "/etc/shadow")
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.s.root / "tmp/sub/sysupgrade.tgz").exists())

    def test_sync_failure_aborts(self):
        result = self.s.save(env={"RG_TEST_SYNC_FAIL": "1"}, expect=1)
        self.assertIn("config save failed", result.stderr)
        self.assertFalse((self.s.root / "tmp/sysupgrade.tgz").exists())

    def test_no_identity_or_content_is_logged(self):
        result = self.s.save()
        combined = result.stdout + result.stderr
        self.assertNotIn(SECRET, combined)
        self.assertNotIn("RG-KEY", combined)
        self.assertNotIn("ssh-ed25519", combined)
        self.assertNotIn("config network", combined)


class Reject(Base):
    def assert_rejected(self, pattern="config save failed"):
        result = self.s.save(expect=1)
        self.assertIn(pattern, result.stderr)
        self.assertFalse((self.s.root / "tmp/sysupgrade.tgz").exists())

    def test_symlink_and_hardlink_are_rejected(self):
        network = self.s.root / "etc/config/network"
        other = self.s.write("etc/alternate", sample()["network"])
        network.unlink()
        network.symlink_to(other)
        self.assert_rejected()
        network.unlink()
        os.link(other, network)
        self.assert_rejected()
        network.unlink()
        self.s.write("etc/config/network", sample()["network"])
        keys = self.s.root / "etc/dropbear/authorized_keys"
        keys.unlink()
        keys.symlink_to(other)
        self.assert_rejected()
        self.s.write("etc/dropbear/authorized_keys",
                     b"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITest test\n")

    def test_dangling_optional_symlink_is_rejected(self):
        wireless = self.s.root / "etc/config/wireless"
        wireless.unlink()
        wireless.symlink_to("/no/such/config")
        self.s.save(expect=1)
        wireless.unlink()
        self.s.write("etc/config/wireless", sample()["wireless"])
        self.s.save()

    def test_usb_static_profile_is_required(self):
        original_network = sample()["network"]
        original_firewall = sample()["firewall"]
        cases = [
            original_network.replace(b"option ipaddr '192.168.77.1'",
                                     b"option ipaddr '192.168.77.2'"),
            original_network.replace(b"option device 'usb0'",
                                     b"option device 'eth9'"),
            original_network.replace(
                b"config interface 'usb'\n\toption device 'usb0'\n"
                b"\toption proto 'static'",
                b"config interface 'usb'\n\toption device 'usb0'\n"
                b"\toption proto 'dhcp'"),
            original_firewall.replace(
                b"config zone 'usb'\n\toption name 'usb'\n"
                b"\toption input 'ACCEPT'",
                b"config zone 'usb'\n\toption name 'usb'\n"
                b"\toption input 'REJECT'"),
        ]
        for index, data in enumerate(cases):
            with self.subTest(case=index):
                if index < 3:
                    self.s.write("etc/config/network", data)
                    self.s.write("etc/config/firewall", original_firewall)
                else:
                    self.s.write("etc/config/network", original_network)
                    self.s.write("etc/config/firewall", data)
                self.s.check(expect=1)
                self.s.save(expect=1)
        self.s.write("etc/config/network", original_network)
        self.s.write("etc/config/firewall", original_firewall)
        self.s.save()

    def test_uci_changes_command_error_is_rejected(self):
        self.s.check(env={"RG_TEST_UCI_CHANGES_FAIL": "1"}, expect=1)
        self.s.save(env={"RG_TEST_UCI_CHANGES_FAIL": "1"}, expect=1)

    def test_size_and_content_limits(self):
        cases = {
            "empty": b"",
            "oversize": b"a" * (migrate.MAX_FILE + 1),
            "nul": b"config system\n\x00\n",
            "script": b"#!/bin/sh\necho bad\n",
            "control": b"config system\n\x07\n",
            "invalid-utf8": b"config system\n\xff\n",
            "invalid-uci": b"#INVALID\nconfig system\n",
        }
        for label, data in cases.items():
            with self.subTest(label=label):
                self.s.write("etc/config/system", data)
                self.s.save(expect=1)
        self.s.write("etc/config/system",
                     "config system\n\toption hostname 'RG500L-测试'\n".encode())
        self.s.save()

    def test_required_configs(self):
        for name in sorted(REQUIRED):
            with self.subTest(name=name):
                data = sample()[name]
                self.s.remove(f"etc/config/{name}")
                self.s.check(expect=1)
                self.s.save(expect=1)
                self.s.write(f"etc/config/{name}", data)

    def test_uncommitted_uci_changes(self):
        self.s.write("etc/.uci-changes", b"network.lan.ipaddr='192.0.2.1'\n")
        self.s.check(expect=1)
        self.s.save(expect=1)

    def test_identity_requirements(self):
        key = self.s.root / "etc/dropbear/dropbear_ed25519_host_key"
        auth = self.s.root / "etc/dropbear/authorized_keys"
        shadow = self.s.root / "etc/shadow"
        original_shadow = shadow.read_bytes()
        original_dropbear = self.s.read("etc/config/dropbear")
        cases = []
        cases.append(("no-host-key", key.unlink, None))
        cases.append(("invalid-host-key",
                      lambda: self.s.write("etc/dropbear/"
                                           "dropbear_ed25519_host_key",
                                           b"not a key\n"), None))
        cases.append(("no-authorized-keys", auth.unlink, None))
        cases.append(("locked-root",
                      lambda: self.s.write("etc/shadow",
                                           b"root:!:19000:0:99999:7:::\n"),
                      None))
        cases.append(("duplicate-root",
                      lambda: self.s.write("etc/shadow",
                                           original_shadow +
                                           b"root:$6$x$y:19000:0:99999:7:::\n"),
                      None))
        cases.append(("custom-keyfile",
                      lambda: self.s.write(
                          "etc/config/dropbear",
                          original_dropbear +
                          b"\tlist keyfile '/custom/key'\n"), None))
        for label, mutate, _ in cases:
            with self.subTest(label=label):
                self.s.write("etc/dropbear/dropbear_ed25519_host_key",
                             b"RG-KEY ed25519 host\n")
                self.s.write("etc/dropbear/authorized_keys",
                             b"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITest test\n")
                self.s.write("etc/shadow", original_shadow)
                self.s.write("etc/config/dropbear", original_dropbear)
                mutate()
                self.s.save(expect=1)
        # A single valid host key, no rsa/ecdsa, is enough.
        self.s.write("etc/dropbear/dropbear_ed25519_host_key",
                     b"RG-KEY ed25519 host\n")
        self.s.write("etc/dropbear/authorized_keys",
                     b"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITest test\n")
        self.s.write("etc/shadow", original_shadow)
        self.s.write("etc/config/dropbear", original_dropbear)
        self.s.save()


class Restore(Base):
    def prepared(self):
        self.s.save()
        originals = self.s.configs()
        self.s.extract_archive()
        return originals

    def test_keep_restores_bytes_identity_and_shadow(self):
        originals = self.prepared()
        old_shadow = self.s.read("etc/shadow")
        self.s.write("etc/config/network",
                     b"config interface 'lan'\n\toption ipaddr '10.0.0.1'\n")
        self.s.write("etc/config/system",
                     b"config system\n\toption hostname 'changed'\n")
        self.s.write("etc/dropbear/dropbear_ed25519_host_key", b"new key\n")
        self.s.remove("etc/dropbear/authorized_keys")
        self.s.write("etc/shadow",
                     b"root:$6$new$new:19999:1:99998:8:::\n"
                     b"user:$6$changed$value:19999:0:99999:7:::\n")
        result = self.s.restore()
        self.assertIn("restore complete", result.stderr)
        self.assertEqual(self.s.configs(), originals)
        self.assertEqual(self.s.read("etc/dropbear/"
                                     "dropbear_ed25519_host_key"),
                         b"RG-KEY ed25519 host\n")
        self.assertEqual(self.s.read("etc/dropbear/authorized_keys"),
                         b"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITest test\n")
        restored = self.s.read("etc/shadow")
        root = [line for line in restored.splitlines() if line.startswith(b"root:")][0]
        fields = root.split(b":")
        self.assertEqual(fields[1], old_shadow.split(b":")[1])
        self.assertEqual(fields[2:], [b"19999", b"1", b"99998", b"8", b"", b"", b""])
        self.assertIn(b"user:$6$changed$value:19999:0:99999:7:::\n", restored)
        self.assertFalse((self.s.root / "etc/rg500l-restore").exists())
        self.assertFalse(self.s.marker("running").exists())
        self.assertFalse(self.s.marker("failed").exists())
        self.assertTrue(self.s.marker("done").is_file())
        self.assertEqual(self.s.marker("done").stat().st_mode & 0o777, 0o600)
        # A second normal boot must not replay anything.
        before = self.s.configs()
        self.s.restore()
        self.s.boot()
        self.assertEqual(self.s.configs(), before)

    def test_successful_restore_is_not_replayed(self):
        originals = self.prepared()
        self.s.restore()
        self.s.extract_archive()
        self.s.write("etc/config/network",
                     b"config interface 'lan'\n\toption ipaddr '10.9.9.9'\n")
        result = self.s.restore()
        self.assertIn("restore already complete", result.stderr)
        self.assertEqual(self.s.read("etc/config/network"),
                         b"config interface 'lan'\n\toption ipaddr '10.9.9.9'\n")
        self.assertNotEqual(self.s.configs()["system"], b"")
        self.assertEqual(self.s.configs()["firewall"], originals["firewall"])
        self.assertFalse((self.s.root / "etc/rg500l-restore").exists())
        self.assertTrue(self.s.marker("done").is_file())

    def test_reset_has_no_stage_and_no_marker(self):
        self.s.restore()
        self.s.boot()
        self.assertFalse(self.s.marker("done").exists())
        self.assertFalse(self.s.marker("failed").exists())
        self.assertFalse((self.s.root / "etc/rg500l-restore").exists())

    def test_failure_is_not_replayed(self):
        originals = self.prepared()
        staged = self.s.root / "etc/rg500l-restore/config/network"
        staged.write_bytes(staged.read_bytes() + b"option broken '1'\n")
        self.s.restore(expect=1)
        self.assertTrue(self.s.marker("failed").is_file())
        self.assertEqual(self.s.marker("failed").read_bytes(),
                         b"RG-FULL restore failed\n")
        self.assertTrue((self.s.root / "etc/rg500l-restore").is_dir())
        self.assertEqual(self.s.configs(), originals)
        # Repair the stage. The failure marker alone must block a replay.
        self.s.extract_archive()
        self.s.write("etc/config/network", b"config interface 'lan'\n")
        result = self.s.restore(expect=1)
        self.assertIn("restore blocked", result.stderr)
        self.assertEqual(self.s.read("etc/config/network"),
                         b"config interface 'lan'\n")
        self.assertEqual(self.s.configs()["firewall"], originals["firewall"])
        # Removing the evidence by hand allows the still-valid stage to apply.
        self.s.marker("failed").unlink()
        self.s.restore()
        self.assertEqual(self.s.configs(), originals)

    def test_sync_failure_aborts_restore(self):
        originals = self.prepared()
        result = self.s.restore(expect=1, env={"RG_TEST_SYNC_FAIL": "1"})
        self.assertIn("restore failed", result.stderr)
        self.assertTrue(self.s.marker("failed").is_file())
        self.assertFalse(self.s.marker("done").exists())
        self.assertTrue((self.s.root / "etc/rg500l-restore").is_dir())
        self.assertEqual(self.s.configs(), originals)

    def test_usb_profile_is_enforced_on_restore(self):
        self.prepared()
        staged = self.s.root / "etc/rg500l-restore/config/network"
        data = staged.read_bytes().replace(b"192.168.77.1",
                                          b"192.168.77.9")
        staged.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        manifest = self.s.root / "etc/rg500l-restore/manifest"
        lines = []
        for line in manifest.read_text().splitlines():
            if line.startswith("config network "):
                line = f"config network {len(data)} {digest} {digest}"
            lines.append(line)
        manifest.write_text("\n".join(lines) + "\n")
        originals = self.s.configs()
        self.s.restore(expect=1)
        self.assertTrue(self.s.marker("failed").is_file())
        self.assertEqual(self.s.configs(), originals)

    def test_interrupted_restore_is_not_retried(self):
        originals = self.prepared()
        self.s.marker("running").write_bytes(b"interrupted\n")
        os.chmod(self.s.marker("running"), 0o600)
        self.s.restore(expect=1)
        self.assertTrue(self.s.marker("failed").is_file())
        self.assertTrue(self.s.marker("running").exists())
        self.assertEqual(self.s.configs(), originals)
        self.s.restore(expect=1)
        self.assertEqual(self.s.configs(), originals)

    def test_wrong_mounts_are_rejected(self):
        originals = self.prepared()
        for mounts in (
                MOUNTS.replace(b"ubifs /overlay ubifs", b"tmpfs /overlay tmpfs"),
                MOUNTS.replace(b"squashfs /rom squashfs", b"tmpfs /rom tmpfs"),
                MOUNTS.replace(b"overlay / overlay", b"tmpfs / tmpfs")):
            with self.subTest(mounts=mounts):
                self.s.write("proc/mounts", mounts)
                result = self.s.boot(expect=1)
                self.assertIn("restore failed", result.stderr)
                self.assertTrue(self.s.marker("failed").is_file())
                self.assertEqual(self.s.configs(), originals)
                self.s.marker("failed").unlink()
        self.s.write("proc/mounts", MOUNTS)
        self.s.boot()

    def test_archive_is_not_extracted_by_restore(self):
        # 80_mount_root, not rg_restore_config, unpacks /sysupgrade.tgz.
        # A tar with no extracted stage is an extraction failure: fail closed.
        originals = self.s.configs()
        self.s.save()
        shutil.copyfile(self.s.root / "tmp/sysupgrade.tgz",
                        self.s.root / "sysupgrade.tgz")
        os.chmod(self.s.root / "sysupgrade.tgz", 0o600)
        self.s.boot(expect=1)
        self.assertTrue(self.s.marker("failed").is_file())
        self.assertFalse(self.s.marker("done").exists())
        self.assertFalse((self.s.root / "etc/rg500l-restore").exists())
        self.assertEqual(self.s.configs(), originals)


class Archive(Base):
    def rewrite(self, transform):
        source = self.s.root / "tmp/sysupgrade.tgz"
        self.s.save()
        with tarfile.open(source, "r:gz") as archive:
            members = [(item, archive.extractfile(item).read()
                        if item.isreg() else None)
                       for item in archive.getmembers()]
        target = self.s.root / "tmp/tampered.tgz"
        with tarfile.open(target, "w:gz") as archive:
            for item, data in transform(members):
                if data is None:
                    archive.addfile(item)
                else:
                    info = tarfile.TarInfo(item.name)
                    info.mode = item.mode
                    info.type = item.type
                    info.size = len(data)
                    archive.addfile(info, tarfile.io.BytesIO(data))
        os.chmod(target, 0o600)
        return target

    def rejected(self, path, pattern="config check failed"):
        result = self.s.check(path, expect=1)
        self.assertIn(pattern, result.stderr)

    def test_extra_duplicate_and_missing_members(self):
        def extra(members):
            info = tarfile.TarInfo("etc/rg500l-restore/config/evil")
            info.mode = 0o600
            info.size = 3
            return members + [(info, b"bad")]
        self.rejected(self.rewrite(extra))
        self.s.save()

        def duplicate(members):
            manifest = [item for item, _ in members
                        if item.name.rstrip("/") ==
                        "etc/rg500l-restore/manifest"][0]
            return members + [(manifest, b"rg500l-config-v1\n")]
        self.rejected(self.rewrite(duplicate))
        self.s.save()

        def missing(members):
            return [(item, data) for item, data in members
                    if item.name.rstrip("/") !=
                    "etc/rg500l-restore/manifest"]
        self.rejected(self.rewrite(missing))
        self.s.save()

    def test_links_and_special_members(self):
        def symlink(members):
            info = tarfile.TarInfo("etc/rg500l-restore/identity/evil")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/shadow"
            return members + [(info, None)]
        self.rejected(self.rewrite(symlink))
        self.s.save()

    def test_hardlink_member_is_rejected(self):
        def hardlink(members):
            result = []
            for item, data in members:
                if item.name.rstrip("/") == "etc/rg500l-restore/config/network":
                    info = tarfile.TarInfo(item.name)
                    info.type = tarfile.LNKTYPE
                    info.linkname = "etc/rg500l-restore/config/dhcp"
                    info.mode = 0o600
                    result.append((info, None))
                else:
                    result.append((item, data))
            return result
        self.rejected(self.rewrite(hardlink))

    def test_tampered_manifest_and_bytes(self):
        def manifest(members):
            result = []
            for item, data in members:
                if item.name.rstrip("/") == "etc/rg500l-restore/manifest":
                    data = data.replace(b"config network ",
                                        b"config networkx ", 1)
                    info = tarfile.TarInfo(item.name)
                    info.mode = item.mode
                    info.type = item.type
                    info.size = len(data)
                    result.append((info, data))
                else:
                    result.append((item, data))
            return result
        self.rejected(self.rewrite(manifest))
        self.s.save()

        def content(members):
            result = []
            for item, data in members:
                if item.name.rstrip("/") == "etc/rg500l-restore/config/network":
                    data += b"option tampered '1'\n"
                    info = tarfile.TarInfo(item.name)
                    info.mode = item.mode
                    info.type = item.type
                    info.size = len(data)
                    result.append((info, data))
                else:
                    result.append((item, data))
            return result
        self.rejected(self.rewrite(content))

    def test_stage_manifest_digest_mismatch_fails_restore(self):
        self.s.save()
        self.s.extract_archive()
        manifest = self.s.root / "etc/rg500l-restore/manifest"
        manifest.write_bytes(manifest.read_bytes().replace(
            b"config network ", b"config networkx ", 1))
        self.s.restore(expect=1)
        self.assertTrue(self.s.marker("failed").is_file())


if __name__ == "__main__":
    unittest.main()
