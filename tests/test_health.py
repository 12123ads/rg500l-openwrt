"""Offline M5 preflight. Fake procfs, sysfs, OpenWrt tools, clock and SSH."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import health


BOOT = "aaaaaaaa-bbbb-4ccc-8ddd-000000000001"
PRIVATE = "must-not-leak"
PARTS = (b"boot", b"sig", b"volume")
EXPECTED = tuple(hashlib.sha256(v).hexdigest() for v in PARTS)
ROOT = ("overlay / overlay rw,relatime,lowerdir=/rom,upperdir=/overlay/upper,"
        "workdir=/overlay/work 0 0\n/dev/ubiblock0_0 /rom squashfs ro,relatime 0 0\n"
        "ubi0:rootfs_data /overlay ubifs rw,noatime 0 0")
# Exactly what current fstools writes in firmware/sim/persistent.py (and the logs in
# work/firmware/sim/persistent-ykujw3g3): overlayfs source, lowerdir=/ and host uuid.
ACTUAL = ("overlayfs:/overlay / overlay rw,noatime,lowerdir=/,upperdir=/overlay/upper,"
          "workdir=/overlay/work,uuid=on,xino=off 0 0\n"
          "/dev/ubiblock0_0 /rom squashfs ro,relatime 0 0\n"
          "/dev/ubi0_1 /overlay ubifs rw,relatime 0 0")
TRIAL = ROOT.replace("/overlay/", "/ram/").replace("ubi0:rootfs_data /overlay ubifs",
                                                   "tmpfs /overlay tmpfs")


def snapshot(t=0, mounts=ROOT):
    lines = ["slot a", "/etc no", "/rom/etc no", "ubi 29 0 253952",
             "vol0 rootfs 0 0", "vol1 rootfs_data 0 0", "watchdog active 30",
             "radio ready unknown RG_SIM_MISSING", "wan down", f"boot {BOOT} {100 + t}.00 0"]
    lines.extend("digest " + digest for digest in EXPECTED)
    lines.extend("mount " + line[:-4].replace(",relatime", "").replace(",noatime", "")
                 .replace(",uuid=on", "").replace(",xino=off", "")
                 for line in mounts.splitlines())
    lines.extend(f"{key} yes" for key in sorted(health.FLAGS))
    lines.extend(f"mtd{i} {name} {off} {size} 0" for i, (name, off, size) in health.GEOMETRY.items())
    lines.extend(f"ecc {i} 0 2 " + ("0x400" if i == 29 else "0x0") for i in range(50))
    return "\n".join(lines + ["end", ""]).encode()


def trial():
    return (snapshot().replace(b"/etc no", b"/etc yes").replace(b"ubi 29 0", b"ubi 29 1")
            .replace(b"/overlay/", b"/ram/").replace(b"0x400", b"0x0")
            .replace(b"ubi0:rootfs_data /overlay ubifs", b"tmpfs /overlay tmpfs"))


def window(rows, times=(0, 30, 60), expected=EXPECTED):
    replies = [subprocess.CompletedProcess([], 0, row) if isinstance(row, bytes) else row
               for row in rows]
    with patch.object(health.subprocess, "run", side_effect=replies), \
            patch.object(health.time, "monotonic", side_effect=times), \
            patch.object(health.time, "sleep"):
        return health.run(["never-execute"], expected, len(rows), 30)


class Preflight(unittest.TestCase):
    def test_package_and_logical_readback(self):
        parts = dict(zip((27, 28, 29), PARTS))
        with patch.object(health.install, "candidate", return_value=parts) as verify, \
                patch.object(health.ubi, "root_volume", return_value=b"volume") as volume:
            actual = health.reference(Path("package"))
        verify.assert_called_once_with(Path("package"))
        volume.assert_called_once_with(b"volume", fresh=True)
        self.assertEqual(actual, tuple(hashlib.sha256(p.ljust(size, b"\xff")).hexdigest()
                                       for p, size in zip(PARTS, (32 << 20, 1 << 20, 6))))

    def test_signed_trial_never_resident(self):
        raw = trial()
        result = window([raw])
        self.assertTrue(result["latest"]["verified_readonly_trial"])
        self.assertFalse(result["resident_candidate"])
        self.assertIn("persistent_root", result["blockers"])
        self.assertFalse(window([raw], expected=None)["latest"]["verified_readonly_trial"])
        for old, new in [(b"ubi 29 1", b"ubi 42 1"), (b"ubi 29 1", b"ubi 29 0"),
                         (b"/rom/etc yes", b"/rom/etc no"), (b"slot a", b"slot b"),
                         (b"ubiblock0_0", b"ubiblock1_0"), (b"tmpfs /", b"other /"),
                         (b"workdir=/ram/work", b"workdir=/overlay/work"),
                         (b"ecc 28 0", b"ecc 28 1"), (b"ecc 3 0 2 0x0", b"ecc 3 0 2 0x400"),
                         *((digest.encode(), b"0"*64) for digest in EXPECTED)]:
            with self.subTest(old=old):
                changed = raw.replace(old, new)
                self.assertNotEqual(changed, raw)
                self.assertFalse(window([changed])["latest"]["verified_readonly_trial"])

    def test_actual_fstools_mount_stack_is_persistent(self):
        result = window([snapshot(t, ACTUAL) for t in (0, 30, 60)])
        self.assertEqual(result["latest"]["storage"], "ubifs")
        self.assertTrue(result["resident_candidate"], result)

    def test_writable_ubifs_trial_is_never_resident(self):
        rows = [snapshot(t, ACTUAL).replace(b"/etc no", b"/etc yes")
                .replace(b"/rom/etc no", b"/rom/etc yes") for t in (0, 30, 60)]
        result = window(rows)
        self.assertEqual(result["latest"]["storage"], "ubifs_trial")
        self.assertFalse(result["resident_candidate"])
        self.assertFalse(result["latest"]["verified_readonly_trial"])
        self.assertIn("persistent_root", result["blockers"])

    def test_no_sim_or_carrier_is_not_a_local_failure(self):
        for state, wan in [(b"unknown RG_SIM_MISSING", b"down"), (b"locked RG_SIM_LOCKED", b"down"),
                           (b"ready RG_REGISTERING", b"down"), (b"unknown unknown", b"unknown"),
                           (b"ready online", b"ccmni7")]:
            result = window([snapshot(t).replace(b"unknown RG_SIM_MISSING", state)
                             .replace(b"wan down", b"wan " + wan) for t in (0, 30, 60)])
            self.assertTrue(result["resident_candidate"], result)
            self.assertEqual(result["latest"]["network"]["wan"], wan.decode())
            self.assertTrue(result["latest"]["modem"]["self_check"])
            self.assertEqual(result["confirmation"], "manual_review_required")
            self.assertNotIn(BOOT, json.dumps(result))
            self.assertNotIn(EXPECTED[0], json.dumps(result))

    def test_candidate_blockers_stick(self):
        for old, new, reason in [
                (b"slot a", b"slot b", "persistent_root"),
                (b"/etc no", b"/etc yes", "persistent_root"),
                (b"ubi 29 0", b"ubi 42 0", "persistent_root"),
                (b"ubi 29 0", b"ubi 29 1", "persistent_root"),
                (b"rootfs_data 0 0", b"rootfs_data 1 0", "persistent_root"),
                (b"ubi0:rootfs_data", b"ubi1:rootfs_data", "persistent_root"),
                (b"upperdir=/overlay/upper", b"upperdir=/tmp/upper", "persistent_root"),
                (b"squashfs ro", b"squashfs rw", "persistent_root"),
                (b"ubifs rw", b"ubifs ro", "persistent_root"),
                (b"watchdog active", b"watchdog inactive", "watchdog"),
                (b"watchdog active 30", b"watchdog - -", "watchdog"),
                (b"radio ready", b"radio stopped", "modem"),
                (b"130.00 0", b"130.00 128", "kernel_no_oops"),
                (b"ecc 40 0", b"ecc 40 1", "ecc"),
                (b"ecc 49 0 2 0x0\n", b"", "ecc"),
                (b"ecc 29 0 2", b"ecc 29 0 1", "ecc_counter_reset"),
                (b"0x400", b"0x0", "protection"),
                (b"rootfs_b", b"rootfs_a", "layout"),
                (EXPECTED[0].encode(), b"-", "signature"),
                (BOOT.encode(), BOOT[:-1].encode() + b"2", "boot_changed"),
                (b"130.00", b"100.00", "uptime_discontinuity"),
                *((k.encode() + b" yes", k.encode() + b" no", k) for k in health.FLAGS)]:
            with self.subTest(old=old):
                middle = snapshot(30).replace(old, new)
                self.assertNotEqual(middle, snapshot(30))
                result = window([snapshot(), middle, snapshot(60)])
                self.assertIn(reason, result["blockers"])
                self.assertFalse(result["resident_candidate"])

    def test_short_gap_and_missing_evidence(self):
        self.assertFalse(window([snapshot()])["resident_candidate"])
        self.assertFalse(window([snapshot(), snapshot(60)], times=[0, 60])["resident_candidate"])
        rows = [snapshot(), snapshot(30), snapshot(60)]
        self.assertIn("signature", window(rows, expected=None)["blockers"])
        self.assertIn("sampling_gap", window(rows, times=[0, 30, 90])["blockers"])
        self.assertIn("short_window", window(rows[:2] + [snapshot(59)])["blockers"])
        for failure, reason in [(subprocess.TimeoutExpired(PRIVATE, 1), "timeout"),
                                (subprocess.CompletedProcess([], 42, b""), "wrong_board"),
                                (subprocess.CompletedProcess([], 255, PRIVATE), "ssh_or_probe"),
                                (OSError(PRIVATE), "transport"), (KeyboardInterrupt(), "interrupted")]:
            result = window([snapshot(), failure, snapshot(60)])
            self.assertFalse(result["resident_candidate"])
            self.assertEqual(result["samples"], 1)
            self.assertIn(reason, result["blockers"])
            self.assertNotIn(PRIVATE, json.dumps(result))

    def test_closed_protocol(self):
        for raw in (snapshot()[:-4], snapshot() + b"end\n", b"x" * 16385,
                    snapshot().replace(b"slot a", b"slot a\nslot b"),
                    snapshot().replace(b"wan down", b"wan ccmni21"),
                    snapshot().replace(b"ready", PRIVATE.encode()),
                    snapshot().replace(b"watchdog active 30\n", b""),
                    b"ecc 40 0 2 0x0\n" + snapshot(), b"mount dev / fs rw\n" + snapshot(),
                    b"serial " + PRIVATE.encode() + b"\n" + snapshot(), b"\xff" + snapshot()):
            result = window([raw])
            self.assertEqual(result["samples"], 0)
            self.assertIn("invalid_sample", result["blockers"])
            self.assertNotIn(PRIVATE, json.dumps(result))

    def test_cli_uses_preverified_trust_store_only(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(health.subprocess, "run") as ssh, \
                redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            hosts = Path(tmp) / "hosts"
            args = ["--host", "192.168.77.1", "--known-hosts", str(hosts), "--bind", "usb0"]
            self.assertEqual(health.main(args), 2)
            hosts.touch()
            self.assertEqual(health.main(args), 2)
            hosts.write_text("synthetic trust store\n")
            for bad in (["--host", "name"], ["--bind", "bad dev"], ["--samples", "0"],
                        ["--interval", "1"]):
                self.assertEqual(health.main(args + bad), 2)
            with patch.object(health.install, "candidate", side_effect=ValueError(PRIVATE)):
                self.assertEqual(health.main(args + ["--candidate", "unused"]), 2)
            ssh.assert_not_called()
            ssh.return_value = subprocess.CompletedProcess([], 0, PRIVATE.encode(), PRIVATE)
            self.assertEqual(health.main(args), 1)
            cmd, = ssh.call_args.args
            self.assertEqual(cmd[-2], "root@192.168.77.1")
            self.assertNotIn("sha256sum", cmd[-1])
            for option in ("StrictHostKeyChecking=yes", "UpdateHostKeys=no", "IdentityFile=none",
                           "UserKnownHostsFile=" + str(hosts.resolve()), "ForwardAgent=no",
                           "GlobalKnownHostsFile=/dev/null", "ClearAllForwardings=yes", "-nT"):
                self.assertIn(option, cmd)
            self.assertEqual(ssh.call_args.kwargs["stderr"], subprocess.DEVNULL)
            self.assertNotIn(PRIVATE, out.getvalue() + err.getvalue())
            with patch.object(health, "reference", return_value=EXPECTED):
                ssh.return_value = subprocess.CompletedProcess([], 0, trial())
                self.assertEqual(health.main(args + ["--candidate", "unused"]), 1)
            self.assertEqual(ssh.call_count, 2)
            self.assertIn("/dev/mtd27ro", ssh.call_args.args[0][-1])
            self.assertTrue(json.loads(out.getvalue().splitlines()[-1])["latest"]["verified_readonly_trial"])


class Script(unittest.TestCase):
    def test_real_shell_with_fake_tree(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))

        def put(path, text):
            p = root / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(text) + "\n")

        probe = health.PROBE.replace("# OPTIONAL_HASHES", health.HASHES)
        self.assertNotRegex(probe, r"\b(?:reboot|uci|redial|sysupgrade|fw_setenv|dd|nandwrite|"
                                   r"flash_erase|logger|logread|dmesg|kill|sync|touch|mktemp)\b")
        self.assertNotIn("/dev/watchdog", probe)
        # Replace device files only. Mount and marker labels stay absolute.
        probe = re.sub(r"(?<![\w/])/(?=(?:proc|sys|etc|tmp|www)/|dev/(?:mtd|ubiblock))", "./", probe)
        probe = probe.replace('file="$dir/', 'file=".$dir/').replace('-d "$dir"', '-d ".$dir"')
        script = r"""
uname() { echo 6.18.67; }
pidof() { [ "$1" != "$lost" ]; }
nft() {
    [ "$*" = "-n list chain inet fw4 $6" ] || return 1
    echo "type filter hook $6 priority filter; policy $policy;"
    if [ "$6" = input ] && [ "$lost" != rules ]; then
        echo 'iifname "br-lan" jump input_lan'
        echo 'iifname "usb0" jump input_usb'
    fi
}
ubus() { echo "$2"; }
jsonfilter() {
    read -r source
    case "$source:$2" in
        system:*) echo mediatek/mt6890 ;;
        network.interface.wan:*) printf 'true\nccmni2\n' ;;
        network.interface.*:@.up) echo true ;;
        network.interface.lan:@.l3_device) echo br-lan ;;
        network.interface.usb:@.l3_device) echo usb0 ;;
        network.interface.lan:*) echo 192.168.78.1 ;;
        network.interface.*:*) echo 192.168.77.1 ;;
        rg500l:@.modem) echo ready ;;
        rg500l:@.sim) echo unknown ;;
        rg500l:@.state) echo "$state" ;;
        *) echo must-not-leak ;;
    esac
}
""" + probe

        def execute(lost="", state="RG_REGISTERING", policy="drop", code=0, raw=False):
            p = subprocess.run(["sh"], cwd=root, input=script.encode(), capture_output=True,
                               env={"lost": lost, "state": state, "policy": policy, "PATH": "/bin:/usr/bin"})
            self.assertEqual(p.returncode, code, p.stderr)
            self.assertNotIn(PRIVATE.encode(), p.stdout)
            if code == 0:
                result = health.parse(p.stdout, EXPECTED)[-1]
                return (result, p.stdout) if raw else result

        put("tmp/sysinfo/board_name", "cyber,rg500l-eu-aa")
        put("proc/cmdline", "bootslot=a ubi.mtd=29 serial=" + PRIVATE)
        put("proc/uptime", "123.45 67.89")
        put("proc/sys/kernel/random/boot_id", BOOT)
        put("proc/sys/kernel/tainted", 0)
        put("proc/net/tcp", "0: 00000000:01BB 00000000:0000 0A")
        put("proc/mounts", ROOT + "\n" + PRIVATE + " /opt overlay rw 0 0")
        put("sys/class/watchdog/watchdog0/state", "active")
        compat = "sys/class/watchdog/watchdog0/device/of_node/compatible"
        put(compat, "mediatek,mt6880-wdt\0mediatek,mt6589-wdt\0")
        put("sys/class/watchdog/watchdog0/timeout", "30")
        put("sys/kernel/ccci/boot", "md1:4")
        put("etc/uhttpd.crt", PRIVATE)
        (root / "rom/etc").mkdir(parents=True)
        (root / "www/luci-static").mkdir(parents=True)
        for node, data in zip(("mtd27ro", "mtd28ro", "ubiblock0_0"), PARTS):
            (root / "dev").mkdir(exist_ok=True)
            (root / "dev" / node).write_bytes(data)
        for i in range(50):
            base = f"sys/class/mtd/mtd{i}/"
            put(base + "ecc_failures", 0)
            put(base + "corrected_bits", 3)
            put(base + "flags", "0x400" if i == 29 else "0x0")
            if i in health.GEOMETRY:
                for key, value in zip(("name", "offset", "size", "bad_blocks"), (*health.GEOMETRY[i], 0)):
                    put(base + key, value)
        u = "sys/class/ubi/ubi0"
        put(u + "/mtd_num", 29)
        put(u + "/ro_mode", 0)
        put(u + "/eraseblock_size", 253952)
        for i, name in enumerate(("rootfs", "rootfs_data")):
            put(u + f"_{i}/name", name)
            put(u + f"_{i}/corrupted", 0)
            put(u + f"_{i}/upd_marker", 0)
        result = execute()
        self.assertEqual(result["storage"], "ubifs")
        self.assertEqual(result["signature"], "matched")
        self.assertTrue(all(result["checks"].values()), result)
        self.assertEqual(result["network"]["wan"], "ccmni2")
        # Real /proc/mounts text from the fstools simulator. The probe awk must keep the
        # four semantic options; uuid=on and xino=off are irrelevant to persistence.
        put("proc/mounts", ACTUAL)
        result = execute()
        self.assertEqual(result["storage"], "ubifs")
        self.assertEqual(result["signature"], "matched")
        self.assertTrue(all(result["checks"].values()), result)
        # Invalid stacks are extracted by the same shell path, not hand-built parse input.
        for broken in (
                ACTUAL.replace("lowerdir=/", "lowerdir=/tmp"),
                ACTUAL.replace("upperdir=/overlay/upper", "upperdir=/tmp/upper"),
                ACTUAL.replace("workdir=/overlay/work", "workdir=/tmp/work"),
                ACTUAL.replace("overlayfs:/overlay / overlay", "overlayfs:/overlay / ext4"),
                ACTUAL.replace("overlayfs:/overlay / ", "unknown:/overlay / "),
                ACTUAL.replace(",workdir=/overlay/work", ""),
                "\n".join(line for line in ACTUAL.splitlines() if " /rom " not in line),
                ACTUAL.replace("/dev/ubi0_1 /overlay ubifs", "/dev/ubi0_1 /overlay ext4")):
            put("proc/mounts", broken)
            self.assertEqual(execute()["storage"], "unknown", broken)
        put("proc/mounts", ROOT + "\n" + PRIVATE + " /opt overlay rw 0 0")
        self.assertFalse(execute(lost="ql_netd")["modem"]["self_check"])
        self.assertFalse(execute(lost="rpcd")["checks"]["management"])
        self.assertFalse(execute(policy="accept")["checks"]["firewall"])
        self.assertFalse(execute(lost="rules")["checks"]["firewall"])
        put(compat, "softdog\0")
        self.assertFalse(execute()["checks"]["watchdog"])
        put(compat, "mediatek,mt6880-wdt\0")
        put("proc/net/tcp", "0: 0100007F:01BB 00000000:0000 0A")
        self.assertFalse(execute()["checks"]["management"])
        put("proc/net/tcp", "0: 014EA8C0:01BB 00000000:0000 0A\n1: 014DA8C0:01BB 00000000:0000 0A")
        self.assertTrue(execute()["checks"]["management"])
        self.assertEqual(execute(state=PRIVATE)["network"]["state"], "unknown")
        put("etc/rg500l-trial", "RAM")
        put("rom/etc/rg500l-trial", "RAM")
        put("proc/mounts", TRIAL)
        put(u + "/ro_mode", 1)
        put("sys/class/mtd/mtd29/flags", "0x0")
        self.assertTrue(execute()["verified_readonly_trial"])
        # The same marker on a writable UBIFS is a timed trial, never residency.
        put("proc/mounts", ACTUAL)
        put(u + "/ro_mode", 0)
        put("sys/class/mtd/mtd29/flags", "0x400")
        result, sample = execute(raw=True)
        self.assertEqual(result["storage"], "ubifs_trial")
        self.assertFalse(result["verified_readonly_trial"])
        result = window([sample, sample.replace(b"123.45", b"153.45"),
                         sample.replace(b"123.45", b"183.45")])
        self.assertFalse(result["resident_candidate"])
        self.assertIn("persistent_root", result["blockers"])
        for cmd in ("bootslot=a bootslot=a", "bootslot=a bootslot=b", "bootslot=a ubi.mtd=28",
                    "bootslot=a rgtest=qemu", "serial=" + PRIVATE):
            put("proc/cmdline", cmd)
            self.assertEqual(execute()["slot"], "unknown")
        put("proc/cmdline", "bootslot=b ubi.mtd=42")
        put(u + "/mtd_num", 42)
        result = execute()
        self.assertEqual(result["storage"], "fallback_b")
        self.assertEqual(result["signature"], "unverified")
        put("proc/cmdline", "bootslot=a")
        (root / u / "mtd_num").unlink()
        put("proc/mounts", "rootfs / rootfs rw 0 0")
        self.assertEqual(execute()["storage"], "ram_trial")
        put("tmp/sysinfo/board_name", PRIVATE)
        execute(code=42)


if __name__ == "__main__":
    unittest.main()
