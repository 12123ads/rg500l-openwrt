"""Exercise the resident upgrade CLI with private synthetic host inputs."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from firmware import (TOP, WORK, backup, disk, install, migrate, mtdpolicy, persistusb, resident,
                      residentaccept, residentstate, residentupgrade, residentusb, upgrade)
from firmware.sim import migration
from kernel import trial
from tests import test_install
from tests.test_residentusb import BOOT, REBOOT, REJECTED, response


SOURCE = residentusb.INITIAL_KEY
TARGET = hashlib.sha256(b"new kernel").hexdigest()


class UploadPermissions(unittest.TestCase):
    def test_upload_view(self):
        root = TOP / "firmware/packages/luci-app-rg500l/files"
        menu = json.loads((root / "usr/share/luci/menu.d/luci-app-rg500l.json").read_text())
        page = menu["admin/system/rg500l-upgrade"]
        self.assertEqual(page["depends"]["acl"], ["rg500l-upgrade"])
        self.assertEqual(page["action"], {"type": "view", "path": "rg500l/upgrade"})
        self.assertTrue((root / "www/luci-static/resources/view/rg500l/upgrade.js").is_file())
        acl = json.loads((root / "usr/share/rpcd/acl.d/rg500l-upgrade.json").read_text())
        self.assertEqual(set(acl), {"rg500l-upgrade"})
        group = acl["rg500l-upgrade"]
        self.assertEqual(group["read"], {"file": {"/tmp/rg500l-upgrade": ["list"]},
                                         "ubus": {"file": ["stat"]}})
        self.assertEqual(group["write"], {
            "cgi-io": ["upload"],
            "file": {"/tmp/rg500l-upgrade/boot-verified.img": ["write"]},
        })


class ResidentUpgrade(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        WORK.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        builds = self.root / "resident"
        builds.mkdir()
        for module, name, value in (
            (resident, "WORK", self.root), (residentstate, "WORK", self.root),
            (resident, "RESIDENT", builds), (backup, "ORIGINAL", self.root / "original"),
        ):
            self.enterContext(patch.object(module, name, value))
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("process")))
        self.enterContext(patch.object(backup, "snapshot", side_effect=AssertionError("snapshot")))
        self.enterContext(patch.object(residentusb, "remote", side_effect=AssertionError("USB")))
        self.enterContext(patch.object(resident.trial, "shell", side_effect=AssertionError("ADB")))

        backup.ORIGINAL.mkdir()
        self.manifest = backup.ORIGINAL / "SHA256SUMS"
        names = [f"mtd{i}" for i in backup.SIZES] + ["b-config.tar.gz"]
        self.manifest.write_text("".join("a" * 64 + "  " + name + "\n" for name in names))
        self.config = backup.ORIGINAL / "b-config.tar.gz"
        with tarfile.open(self.config, "w:gz") as archive:
            item = tarfile.TarInfo("etc/config/system")
            item.size = 1
            archive.addfile(item, BytesIO(b"x"))
        self.verify = self.enterContext(patch.object(backup, "verify", return_value=None))

        policy = [[*part, True] for part in mtdpolicy.geometry()]
        parts = {27: b"trial", 28: b"signature", 29: b"ubi"}
        self.old = resident._Package(SOURCE, parts, policy, b"root", b"old boot", b"helper")
        self.new = self.old._replace(key=TARGET, boot=b"new boot")
        self.packages = {SOURCE: self.old, TARGET: self.new}
        self.load = self.enterContext(patch.object(resident, "_package", side_effect=self.package))
        self.enterContext(patch.object(install, "candidate", side_effect=lambda directory: {
            i: (directory / name).read_bytes() for i, name in install.SLOTS.items()
        }))

        self.parent = self.root / "log/resident-a-1"
        (self.parent / "1").mkdir(parents=True)
        (self.parent / "known_hosts").write_bytes(b"pinned")
        self.source = self.parent / "2"
        self.source.mkdir()
        self.state = dict(key=SOURCE, phase="verified", original_hostname="RG500L",
                          target_hostname="RG500L-A", ctrl=residentusb.CONFIRMED,
                          b_ctrl="0e0001000f000100", a_boot_id=BOOT,
                          b_boot_id="aaaaaaaa-bbbb-4ccc-8ddd-000000000001")
        (self.source / "state.json").write_text(json.dumps(self.state))
        (self.source / "install").mkdir()
        for i, name in install.SLOTS.items():
            (self.source / "install" / name).write_bytes(parts[i])
        mtdpolicy.save(self.source, policy)
        (self.source / "kernel.sha256").write_text(SOURCE + "\n")
        (self.source / upgrade.BOOT).write_bytes(self.old.boot)
        (self.source / "confirm-a").write_bytes(self.old.helper)

    def package(self, key):
        if key not in self.packages:
            raise FileNotFoundError("private-build-path")
        return self.packages[key]

    def invoke(self, *args):
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = residentupgrade.main(list(args))
        return code, output.getvalue()

    def reject(self, key=TARGET):
        code, output = self.invoke("check", key)
        self.assertEqual(code, 1, output)
        self.assertRegex(output, r"(?m)^STOP: \S")
        self.assertNotIn("PASS:", output)
        self.assertNotIn("private-build-path", output)
        self.assertNotIn(str(self.root), output)

    def test_check_offline(self):
        before = {p: p.read_bytes() if p.is_file() else None for p in self.root.rglob("*")}
        code, output = self.invoke("check", TARGET)
        self.assertEqual(code, 0, output)
        self.assertEqual(output.splitlines(), [
            "PASS: resident boot upgrade", "KERNEL_SHA256=" + TARGET,
            "BOOT_SHA256=" + hashlib.sha256(self.new.boot).hexdigest(), "OFFLINE ONLY",
        ])
        self.assertEqual(before, {p: p.read_bytes() if p.is_file() else None
                                  for p in self.root.rglob("*")})

    def test_arguments(self):
        for args in ((), ("check",), ("check", TARGET, "label"),
                     ("check", TARGET, "--write-boot-and-reboot"), ("check", TARGET, "--he"),
                     ("resume", TARGET, "label"), ("resume", TARGET, "label", "--reuse-boot"),
                     ("resume", TARGET, "label", "--write-boot-and-reboot")):
            with self.subTest(args=args), self.assertRaises(SystemExit) as error:
                self.invoke(*args)
            self.assertEqual(error.exception.code, 2)

    def test_reject_non_keys_before_package_lookup(self):
        for key in ("27", "../" + TARGET, TARGET.upper(), TARGET + "\n", "trial.tar",
                    "boot-verified.img", "release.pub"):
            with self.subTest(key=key):
                self.load.reset_mock()
                self.reject(key)
                self.assertNotIn((key,), [call.args for call in self.load.call_args_list])

    def test_reject_same_or_missing_build(self):
        self.reject(SOURCE)
        self.reject("f" * 64)
        del self.packages[SOURCE]
        self.reject()

    def test_reject_incompatible_package(self):
        policy = [row.copy() for row in self.old.policy]
        policy[40][3] = False
        for change in (dict(parts=self.old.parts | {28: b"other signature"}),
                       dict(volume=b"other root"), dict(policy=policy), dict(boot=self.old.boot)):
            with self.subTest(field=next(iter(change))):
                self.packages[TARGET] = self.new._replace(**change)
                self.reject()

    def test_reject_bad_signature(self):
        self.load.side_effect = subprocess.CalledProcessError(1, ["verify", "private-build-path"])
        self.reject()

    def test_reject_invalid_recovery(self):
        self.verify.side_effect = ValueError("backup digest mismatch")
        self.reject()
        self.verify.side_effect = None
        manifest = self.manifest.read_bytes()
        self.manifest.unlink()
        self.reject()
        self.manifest.write_bytes(manifest)
        with tarfile.open(self.config, "w:gz") as archive:
            archive.addfile(tarfile.TarInfo("etc/config/system"))
        self.reject()

    def test_reject_changed_state(self):
        path = self.source / "state.json"
        for change in (dict(phase="confirmed"), dict(key=TARGET)):
            with self.subTest(change=change):
                path.write_text(json.dumps(self.state | change))
                self.reject()
        path.write_text(json.dumps(self.state))
        path.chmod(0o644)
        self.reject()

    def test_reject_later_verified_attempt(self):
        self.source.rename(self.parent / "3")
        self.source.mkdir()
        self.reject()

    def test_reject_unsafe_attempt(self):
        saved = self.source.rename(self.root / "saved")
        self.source.symlink_to(saved)
        self.reject()

    def test_reject_changed_copy(self):
        for name in ("kernel.sha256", upgrade.BOOT, "confirm-a", "policy.json",
                     "install/" + install.SLOTS[29]):
            with self.subTest(name=name):
                path = self.source / name
                original = path.read_bytes()
                path.write_bytes(b"changed")
                self.reject()
                path.write_bytes(original)

    def prepare_source(self):
        self.label = "upgrade-test"
        self.stage = resident.RESIDENT / ("upgrade-" + self.label)
        self.hosts = self.parent / "known_hosts"
        self.state["a_boot_id"] = "aaaaaaaa-bbbb-4ccc-8ddd-000000000003"
        (self.source / "state.json").write_text(json.dumps(self.state))
        inputs = self.source / "install"
        (inputs / "SHA256SUMS").write_bytes(b"synthetic manifest\n")
        self.enterContext(patch.object(disk, "OUTPUT", inputs))
        self.enterContext(patch.dict(backup.SIZES, {i: 64 for i in install.SLOTS}))
        self.enterContext(patch.object(persistusb, "_usb_link", return_value="usb0"))
        residentusb.remote.side_effect = self.prepare_remote
        self.observations = [response(REJECTED), response(REJECTED)]
        self.files = {name: f"config {name} 'private-config'\n".encode()
                      for name in ("system", "firewall", "network", "dhcp")}
        self.exports = {name: f"package {name}\n\n".encode() + data + b"\n"
                        for name, data in self.files.items()}
        self.commands = []
        self.replies = {}

    def prepare_remote(self, dev, hosts, script, *, timeout=30, first=False, data=None):
        self.assertEqual((dev, hosts, first), ("usb0", self.stage / "known_hosts", False))
        self.assertEqual(hosts.read_bytes(), self.hosts.read_bytes())
        self.assertFalse(hosts.samefile(self.hosts))
        if script == residentusb.OBSERVE:
            return self.observations.pop(0)
        head = persistusb._head(BOOT)
        self.assertTrue(script.startswith(head), script)
        command = script[len(head):].strip()
        self.assertEqual(data, b"" if command.startswith("uci export ") else None)
        self.commands.append(command)
        if "# rg500l-upload-" in command:
            code, raw = self.upload_reply(command)
        elif command in self.replies:
            reply = self.replies[command].pop(0)
            if isinstance(reply, Exception):
                raise reply
            code, raw = reply
        else:
            code, raw = 0, self.config_reply(command)
        error = b"private-ssh-error" if code else b""
        if data is None:
            raw, error = raw.decode(), error.decode()
        else:
            self.assertIsInstance(data, bytes)
        return subprocess.CompletedProcess(["ssh"], code, raw, error)

    def config_reply(self, command):
        if command == "uci changes":
            return b""
        for name in migrate.CONFIGS:
            if command == migration.probe(name):
                return b"file\n" if name in self.files else b"absent\n"
            if command == "uci export " + name:
                return self.exports[name]
            if name not in self.files:
                continue
            data = self.files[name]
            if command == migration.details(name):
                digest = hashlib.sha256(data).hexdigest()
                return f"{len(data)}\n{digest}  /etc/config/{name}\n".encode()
            if command == migration.dump(name):
                return data.hex().encode() + b"\n"
        self.fail(f"unexpected SSH command: {command}")

    def prepare_cli(self, label=None, *, success=False, from_luci=False):
        label = self.label if label is None else label
        self.stage = resident.RESIDENT / ("upgrade-" + label)
        flags = ["--from-luci"] if from_luci else []
        code, output = self.invoke("prepare", TARGET, label, *flags)
        for secret in ("private-config", "private-ssh-error", "pinned", str(self.root)):
            self.assertNotIn(secret, output)
        message = "PREPARED: configuration saved, no flash write"
        if success:
            self.assertEqual(code, 0, output)
            self.assertEqual(output.splitlines()[-1], message)
        else:
            self.assertEqual(code, 1, output)
            self.assertRegex(output, r"(?m)^STOP: \S")
            self.assertNotIn(message, output)
            self.assertFalse(os.path.lexists(self.stage / "ready"))

    def upload_reply(self, command):
        action, = [line.removeprefix("# rg500l-upload-") for line in command.splitlines()
                   if line.startswith("# rg500l-upload-")]
        self.actions.append(action)
        if action == "create":
            return (1, b"") if self.failure == action else (0, b"17:1234\n")
        self.assertIn("expected=17:1234", command.splitlines())
        if self.failure == action:
            return 1, b""
        if action == "cleanup":
            return 0, b""
        self.assertEqual(action, "poll")
        return 0, self.polls.pop(0) if self.polls else b"absent\n"

    def upload_cli(self, label, *polls, failure=None, success=False):
        self.actions, self.polls, self.failure = [], list(polls), failure
        self.observations = [response(REJECTED), response(REJECTED)]
        self.commands.clear()
        elapsed = 0

        def advance(seconds):
            nonlocal elapsed
            self.assertGreater(seconds, 0)
            self.assertLessEqual(seconds, 3)
            elapsed += seconds
            self.assertLessEqual(elapsed, 300)

        with patch.object(residentupgrade.time, "monotonic", side_effect=lambda: elapsed), \
                patch.object(residentupgrade.time, "sleep", side_effect=advance):
            self.prepare_cli(label, success=success, from_luci=True)
        self.assertEqual(self.actions.count("create"), 1)
        if failure == "create":
            self.assertEqual(self.actions, ["create"])
        else:
            self.assertEqual(self.actions[-1], "cleanup")
            self.assertEqual(self.actions.count("cleanup"), 1)
        if not success:
            self.assertNotIn("uci changes", self.commands)
        return elapsed

    def test_upload_verified_before_capture(self):
        self.prepare_source()
        boot = self.new.boot
        complete = f"file {len(boot)} {hashlib.sha256(boot).hexdigest()}\n".encode()
        elapsed = self.upload_cli("uploaded", b"absent\n", b"file 1\n", complete, success=True)
        self.assertEqual(elapsed, 6)
        self.assertEqual((self.stage / upgrade.BOOT).read_bytes(), boot)
        with resident.exclusive():
            residentupgrade.load_prepared(TARGET, "uploaded")

    def test_upload_rejected_without_local_fallback(self):
        self.prepare_source()
        size = len(self.new.boot)
        replaced = hashlib.sha256(b"x" * size).hexdigest()
        for label, reply in (("replaced", f"file {size} {replaced}\n"),
                             ("oversize", f"file {size + 1}\n"),
                             ("malformed", f"file {size} bad\n")):
            with self.subTest(label=label):
                self.assertEqual(self.upload_cli(label, reply.encode()), 0)
        digest = hashlib.sha256(self.new.boot).hexdigest()
        for action in ("create", "poll", "cleanup"):
            with self.subTest(action=action):
                self.assertEqual(self.upload_cli(action, f"file {size} {digest}\n".encode(),
                                                 failure=action), 0)

    def test_upload_requires_confirmed_source(self):
        self.prepare_source()
        self.observations = [response("pending", residentusb.PENDING[0])]
        self.prepare_cli("unconfirmed", from_luci=True)
        self.assertFalse(self.commands)

    def test_upload_timeout(self):
        self.prepare_source()
        self.assertEqual(self.upload_cli("timeout"), 300)

    def test_prepare_legacy(self):
        self.prepare_source()
        self.prepare_cli(success=True)
        self.assertFalse(self.observations)
        self.assertFalse((self.root / "log" / self.label).exists())
        self.assertEqual(self.commands.count("uci changes"), 2)
        exports = [cmd for cmd in self.commands if cmd.startswith("uci export ")]
        self.assertEqual(exports, ["uci export " + n for n in sorted(self.files)] * 2)
        self.assertEqual(migration.load_bundle(self.stage / "config.tar.gz"),
                         {migration.config_name(k): v for k, v in self.files.items()})
        hashes = {k: hashlib.sha256(v).hexdigest() for k, v in self.exports.items()}
        self.assertEqual((self.stage / "uci.json").read_text(),
                         json.dumps(hashes, sort_keys=True, separators=(",", ":")) + "\n")
        resident._check_copy(self.stage, self.new)
        copied = self.stage / "known_hosts"
        self.assertEqual(copied.read_bytes(), self.hosts.read_bytes())
        self.assertFalse(copied.samefile(self.hosts))
        self.assertEqual(self.stage.stat().st_mode & 0o777, 0o700)
        ready = ""
        for name in (upgrade.BOOT, "config.tar.gz", "uci.json", "known_hosts"):
            path = self.stage / name
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.lstat().st_nlink, 1)
            ready += hashlib.sha256(path.read_bytes()).hexdigest() + "  " + name + "\n"
        marker = self.stage / "ready"
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        self.assertEqual(marker.read_text(), ready)
        self.assertFalse(any(p.name in migrate.CONFIGS for p in self.stage.rglob("*")))

    def test_prepare_reject_source_changes(self):
        self.prepare_source()
        reboot = response(REJECTED)
        reboot.stdout = reboot.stdout.replace(BOOT, "aaaaaaaa-bbbb-4ccc-8ddd-000000000004")
        for index, sample in enumerate((reboot, response(REJECTED, "0f0201000e000100"),
                                        response("confirmed", key=TARGET),
                                        response(REJECTED, fs="1"))):
            with self.subTest(index=index):
                self.observations = [response(REJECTED), sample]
                self.prepare_cli(f"changed-{index}")
        self.observations = [response("pending", residentusb.PENDING[0])]
        self.prepare_cli("pending")
        self.observations = [response(REJECTED, up="300.00")]
        self.prepare_cli("too-early")
        prior = response(REJECTED)
        prior.stdout = prior.stdout.replace(BOOT, self.state["a_boot_id"])
        self.observations = [prior]
        self.prepare_cli("prior-boot")

    def test_prepare_arguments(self):
        for args in (("prepare", TARGET), ("prepare", TARGET, "label", "--write")):
            with self.subTest(args=args), self.assertRaises(SystemExit) as error:
                self.invoke(*args)
            self.assertEqual(error.exception.code, 2)
        self.prepare_source()
        self.prepare_cli("../unsafe")
        residentusb.remote.assert_not_called()

    def test_prepare_reject_ssh_failure(self):
        self.prepare_source()
        for index, failure in enumerate((ValueError("USB SSH identity rejected: private-ssh-error"),
                                         ConnectionError("private-ssh-error"), (1, b""))):
            with self.subTest(index=index):
                self.observations = [response(REJECTED), response(REJECTED)]
                self.replies["uci changes"] = [(0, b""), failure]
                self.prepare_cli(f"ssh-{index}")

    def test_prepare_reject_uci_changes(self):
        self.prepare_source()
        self.exports["wireless"] = b"package wireless\n\nconfig wifi-device 'radio0'\n"
        for index, (cmd, replies) in enumerate((
            ("uci changes", [(0, b"system.name=private-config\n")]),
            ("uci changes", [(0, b""), (0, b"system.name=private-config\n")]),
            ("uci export network", [(0, self.exports["network"]), (0, b"changed\n")]),
            ("uci export network", [(1, b"private-config")]),
            (migration.probe("wireless"), [(0, b"absent\n")] * 2 + [(0, b"file\n")]),
            (migration.probe("dhcp"), [(0, b"file\n"), (0, b"absent\n"), (0, b"file\n")]),
            (migration.probe("network"), [(0, b"link\n")]),
            (migration.dump("system"), [(0, b"00\n")]),
        )):
            with self.subTest(index=index):
                self.observations = [response(REJECTED), response(REJECTED)]
                self.replies = {cmd: replies}
                self.prepare_cli(f"config-{index}")
                if cmd == migration.probe("wireless"):
                    self.assertIn("uci export wireless", self.commands)

    def test_prepare_requires_core_configs(self):
        self.prepare_source()
        for name in ("network", "firewall", "system"):
            with self.subTest(name=name):
                self.observations = [response(REJECTED), response(REJECTED)]
                data = self.files.pop(name)
                self.prepare_cli("missing-" + name)
                self.files[name] = data

    def test_prepare_reject_occupied_paths(self):
        self.prepare_source()
        for base in (self.root / "log" / self.label, self.stage):
            with self.subTest(base=base):
                base.symlink_to(self.root / "missing")
                self.prepare_cli()
                self.assertTrue(base.is_symlink())
                base.unlink()
                base.mkdir()
                self.prepare_cli()
                base.rmdir()
        self.prepare_cli(self.parent.name)
        residentusb.remote.assert_not_called()

    def test_prepare_reject_unsafe_hosts(self):
        self.prepare_source()
        self.hosts.chmod(0o644)
        self.prepare_cli()
        self.hosts.chmod(0o600)
        original = self.hosts.rename(self.root / "original-hosts")
        self.hosts.symlink_to(original)
        self.prepare_cli()
        residentusb.remote.assert_not_called()

    def test_prepare_partial_stage_cannot_resume(self):
        self.prepare_source()
        with patch.object(migration, "load_bundle", side_effect=ValueError("bad archive")):
            self.prepare_cli()
        self.assertTrue(self.stage.is_dir())
        before = set(self.stage.iterdir())
        residentusb.remote.reset_mock()
        self.prepare_cli()
        residentusb.remote.assert_not_called()
        self.assertEqual(set(self.stage.iterdir()), before)

    def prepare_apply(self):
        self.prepare_source()
        self.prepare_cli(success=True)
        self.log = self.root / "log" / self.label
        self.attempt = self.log / "1"
        residentusb.remote.side_effect = AssertionError("unexpected source SSH")
        # Use the install suite's simulated sysfs, transport and flash commands.
        dev = self.device = test_install.Install()
        dev.commands, dev.written, dev.upload = [], [], None
        dev.flash = {27: self.old.boot.ljust(64, b"\xff"),
                     28: self.old.parts[28].ljust(64, b"\xff"),
                     29: b"root with changed overlay".ljust(64, b"\xff")}
        dev.replies = {
            "cat /sys/class/mtd/mtd30/name ": f"md1img_b {0x23600000} {0x5000000} 0 0",
            "sha256sum /dev/mtd30ro": resident.NEIGHBOR + "  /dev/mtd30ro",
            "sha256sum /dev/mtd40ro": "a" * 64 + "  /dev/mtd40ro",
            "sha256sum /dev/mtd41ro": "a" * 64 + "  /dev/mtd41ro",
        }
        self.enterContext(patch.object(trial, "check_host"))
        self.boot_id = self.enterContext(patch.object(trial, "read", return_value=test_install.START))
        self.enterContext(patch.object(trial, "control", return_value=test_install.CONFIRMED))
        self.running = self.enterContext(patch.object(trial, "check_running"))
        self.enterContext(patch.object(trial, "shell", side_effect=dev.shell))
        dev.choose = self.enterContext(patch.object(trial, "choose_a"))
        self.transport = self.enterContext(patch.object(subprocess, "run", side_effect=dev.transport))
        self.enterContext(patch.object(resident.nfitrial, "WORK", self.root))
        baseline = {i: install.padded_digest(self.old.parts[i], 64) for i in (27, 28)}
        self.enterContext(patch.object(resident, "_baseline", side_effect=lambda *_: baseline.copy()))
        self.enterContext(patch.object(resident, "live_policy", return_value=self.old.policy))
        self.medium = self.enterContext(patch.object(
            resident.persisttrial, "current_medium",
            return_value=(test_install.digest(dev.flash[29]), {"verified": True})))
        pending = response("pending", residentusb.PENDING[0], key=TARGET, up="20")
        self.probe = self.enterContext(patch.object(
            residentusb, "probe", return_value=("usb0", residentusb._sample(pending))))
        self.wait_b = self.enterContext(patch.object(
            resident.nfitrial, "wait_b", return_value=b"b" * 36))

    def apply_cli(self, *, write=False, success=False):
        flags = ["--write-boot-and-reboot"] if write else []
        code, output = self.invoke("apply", TARGET, self.label, *flags)
        self.assertEqual(code, 0 if success else 1, output)
        if success and write:
            self.assertIn("READY: resident pending", output)
        elif success:
            self.assertEqual(output.splitlines()[-1], "READY: upgrade preflight only")
        else:
            self.assertIn("STOP:", output)
            self.assertNotIn("READY:", output)

    def test_apply_preflight_then_write_once(self):
        self.prepare_apply()
        dev = self.device
        self.apply_cli(success=True)
        self.assertFalse(self.log.exists())
        self.transport.assert_not_called()
        dev.choose.assert_not_called()
        self.running.assert_called_once()
        self.medium.assert_called_once_with(
            unittest.mock.ANY, self.old.parts[29], self.old.volume, test_install.START,
            test_install.CONFIRMED, test_install.digest(dev.flash[29]), resident=True)
        dev.commands.clear()
        self.apply_cli(write=True, success=True)
        self.assertEqual(self.running.call_count, 2)
        self.assertEqual(dev.written, [27])
        self.assertEqual(dev.flash[27], self.new.boot.ljust(64, b"\xff"))
        self.assertEqual([c.args[0][1] for c in self.transport.call_args_list], ["push", "reboot"])
        dev.choose.assert_called_once_with(test_install.CONFIRMED)
        write = next(i for i, cmd in enumerate(dev.commands) if "flash_erase" in cmd)
        self.assertIn("sha256sum /dev/mtd27ro", dev.commands[:write])
        self.assertNotIn("sha256sum /dev/mtd27ro", dev.commands[write + 1:])
        self.assertEqual(residentstate.load(self.attempt, TARGET)["phase"], "pending")
        resident._check_copy(self.attempt, self.new)
        hosts = self.log / "known_hosts"
        self.assertEqual(hosts.read_bytes(), self.hosts.read_bytes())
        self.assertEqual(hosts.stat().st_mode & 0o777, 0o600)
        self.assertFalse(hosts.samefile(self.stage / "known_hosts"))
        self.apply_cli(write=True)
        self.assertEqual(dev.written, [27])
        self.assertEqual(self.transport.call_count, 2)
        self.assertFalse((self.log / "2").exists())

    def test_apply_requires_unchanged_stage(self):
        self.prepare_apply()
        for path in (self.stage / "ready", self.stage / upgrade.BOOT, self.stage / "confirm-a",
                     self.stage / "config.tar.gz", self.stage / "uci.json",
                     self.stage / "known_hosts", self.hosts):
            with self.subTest(name=path):
                saved = path.read_bytes()
                path.write_bytes(saved + b"x")
                self.apply_cli(write=True)
                path.write_bytes(saved)
        self.boot_id.assert_not_called()
        self.transport.assert_not_called()
        self.assertFalse(self.log.exists())

    def test_apply_rejects_unverified_b_or_changed_a(self):
        self.prepare_apply()
        with patch.object(trial, "read", return_value=self.state["b_boot_id"].encode()):
            self.apply_cli(write=True)
        with patch.object(trial, "check_running", side_effect=ValueError("invalid B")):
            self.apply_cli(write=True)
        for i in (27, 28, 40, 41):
            with self.subTest(i=i), patch.dict(self.device.replies, {
                    f"sha256sum /dev/mtd{i}ro": "f" * 64 + f"  /dev/mtd{i}ro"}):
                self.apply_cli(write=True)
        self.medium.reset_mock()
        self.medium.side_effect = ValueError("invalid resident medium")
        self.apply_cli(write=True)
        self.medium.assert_called_once()
        self.assertFalse(self.log.exists())
        self.transport.assert_not_called()
        self.device.choose.assert_not_called()

    def test_apply_requires_consistent_confirmed_b_priority(self):
        self.prepare_apply()

        def block(ctrl):
            return (bytes(2048) + bytes.fromhex("00414230ffffffff" + ctrl)).ljust(262144, b"\xff")

        confirmed = block("0e0101000f000100")
        trial.control.side_effect = lambda: trial.decode_control(misc)
        for case, misc in (
            ("confirmed A after reboot", block(REBOOT) * 4),
            ("equal priorities", block("0f0101000f000100") * 4),
            ("unconfirmed B", block("0e0101000f000000") * 4),
            ("different fourth mirror", confirmed * 3 + block(self.state["b_ctrl"])),
        ):
            with self.subTest(case=case):
                trial.control.reset_mock()
                self.apply_cli(write=True)
                trial.control.assert_called()
                self.running.assert_not_called()

        misc = confirmed * 4
        self.apply_cli(success=True)
        self.running.assert_called_once()
        self.assertFalse(self.log.exists())
        self.transport.assert_not_called()
        self.assertFalse(self.device.written)
        self.device.choose.assert_not_called()

    def test_apply_label_taken_during_preflight(self):
        self.prepare_apply()

        def occupied(start, ctrl):
            self.log.mkdir()
            return self.old.policy

        with patch.object(resident, "live_policy", side_effect=occupied):
            self.apply_cli(write=True)
        self.assertFalse(self.attempt.exists())
        self.transport.assert_not_called()

    def test_apply_rechecks_old_boot_after_push(self):
        self.prepare_apply()
        dev = self.device

        def changed(args, *, check):
            dev.transport(args, check=check)
            if args[1] == "push":
                dev.flash[27] = b"changed during transfer"

        self.transport.side_effect = changed
        self.apply_cli(write=True)
        self.assertEqual(self.transport.call_count, 1)
        self.assertFalse(dev.written)
        dev.choose.assert_not_called()
        self.probe.assert_not_called()

    def test_apply_management_failure_checks_fallback_once(self):
        self.prepare_apply()
        self.probe.side_effect = ConnectionError("USB unavailable")
        self.apply_cli(write=True)
        self.wait_b.assert_called_once()
        self.assertEqual(self.running.call_count, 2)
        self.assertEqual(self.device.written, [27])
        self.device.choose.assert_called_once()
        self.assertEqual(residentstate.load(self.attempt, TARGET)["phase"], "prepared")

    def test_apply_sync_failure_never_switches_slots(self):
        self.prepare_apply()
        dev = self.device

        def fail_sync(cmd):
            result = dev.shell(cmd)
            if cmd.endswith(" && sync"):
                raise subprocess.CalledProcessError(1, ["sync"])
            return result

        with patch.object(trial, "shell", side_effect=fail_sync):
            self.apply_cli(write=True)
        self.assertEqual(dev.written, [27])
        self.assertEqual(dev.flash[27], self.new.boot.ljust(64, b"\xff"))
        self.assertEqual(residentstate.load(self.attempt, TARGET)["phase"], "prepared")
        self.apply_cli(write=True)
        self.assertEqual(dev.written, [27])
        self.assertEqual([c.args[0][1] for c in self.transport.call_args_list], ["push"])
        self.wait_b.assert_not_called()
        dev.choose.assert_not_called()
        self.probe.assert_not_called()

    def prepare_resume(self, *, maintenance=True):
        self.prepare_apply()
        self.evidence = self.stage / "returnb-verified"
        if maintenance:
            ctrl = "0e0101000f010100"
            (self.stage / "returnb-started").touch()
            self.evidence.write_bytes(residentupgrade._returnb_digest(
                TARGET, self.label, test_install.START, ctrl))
            trial.control.return_value = ctrl
        with patch.object(test_install, "CONFIRMED", trial.control.return_value):
            self.apply_cli(write=True, success=True)
        self.fallback = b"aaaaaaaa-bbbb-4ccc-8ddd-000000000005"
        self.boot_id.return_value = self.fallback
        trial.control.return_value = test_install.CONFIRMED
        self.pending = response("pending", residentusb.PENDING[1], key=TARGET, up="20")
        self.pending.stdout = self.pending.stdout.replace(BOOT, "aaaaaaaa-bbbb-4ccc-8ddd-000000000006")
        self.probe.return_value = ("usb0", residentusb._sample(self.pending))
        self.device.commands.clear()
        for mock in (self.device.choose, self.transport, self.running, self.medium, self.probe):
            mock.reset_mock()

    def resume_cli(self, *, success=False):
        code, output = self.invoke("resume", TARGET, self.label, "--reuse-boot-and-reboot")
        self.assertEqual(code, 0 if success else 1, output)
        self.assertEqual("READY: resident pending" in output, success, output)
        if not success:
            self.assertIn("STOP:", output)
        for secret in ("private-config", "pinned", str(self.root), self.fallback.decode(), BOOT):
            self.assertNotIn(secret, output)
        self.assertEqual(self.device.written, [27])

    def test_resume_reuses_installed_upgrade_once(self):
        self.prepare_resume()
        first = (self.attempt / "state.json").read_bytes()
        evidence = self.evidence.read_bytes()
        self.resume_cli(success=True)
        second = self.log / "2"
        state = residentstate.load(second, TARGET)
        self.assertEqual(state["phase"], "pending")
        self.assertEqual(state["b_boot_id"], self.fallback.decode())
        self.assertEqual(state["b_ctrl"], test_install.CONFIRMED)
        self.assertEqual(state["a_boot_id"], self.probe.return_value[1]["boot_id"])
        self.assertEqual(state["ctrl"], residentusb.PENDING[1])
        self.assertFalse((second / "confirm-started").exists())
        resident._check_copy(second, self.new)
        self.assertEqual(first, (self.attempt / "state.json").read_bytes())
        self.assertEqual(evidence, self.evidence.read_bytes())
        self.assertIn("sha256sum /dev/mtd27ro", self.device.commands)
        self.medium.assert_called_once_with(
            unittest.mock.ANY, self.new.parts[29], self.new.volume, self.fallback,
            test_install.CONFIRMED, test_install.digest(self.device.flash[29]), resident=True)
        self.resume_cli()
        self.running.assert_called_once()
        self.device.choose.assert_called_once_with(test_install.CONFIRMED)
        self.transport.assert_called_once_with([trial.DEV, "reboot"], check=True)
        self.probe.assert_called_once_with(TARGET, self.new.policy, second, confirmed=False)
        self.assertFalse((self.log / "3").exists())

    def test_resume_requires_unused_first_pending(self):
        self.prepare_resume()
        for name in ("confirm-started", "reboot-started", "failure-confirm-interrupted"):
            with self.subTest(name=name):
                marker = self.attempt / name
                marker.touch()
                self.resume_cli()
                marker.unlink()
        state = residentstate.load(self.attempt, TARGET)
        for changes in (dict(phase="prepared", a_boot_id="", ctrl=trial.TRY_A),
                        dict(original_hostname="RG500L", target_hostname="RG500L-A"),
                        dict(b_ctrl="0e0101000f020100"), dict(b_boot_id=self.fallback.decode())):
            with self.subTest(changes=changes):
                (self.attempt / "state.json").write_text(json.dumps(state | changes))
                self.resume_cli()
        self.running.assert_not_called()
        self.device.choose.assert_not_called()
        self.assertFalse((self.log / "2").exists())

    def test_resume_rejects_conflict_or_changed_inputs(self):
        self.prepare_resume()
        other = resident.RESIDENT / "upgrade-other"
        other.mkdir()
        conflict = other / "returnb-started"
        conflict.touch()
        self.resume_cli()
        conflict.unlink()
        for path in (self.attempt / upgrade.BOOT, self.log / "known_hosts", self.stage / "ready",
                     self.stage / "uci.json", self.evidence, self.source / upgrade.BOOT):
            with self.subTest(path=path):
                saved = path.read_bytes()
                path.write_bytes(saved + b"x")
                self.resume_cli()
                path.write_bytes(saved)
        self.running.assert_not_called()
        self.medium.side_effect = lambda *args, **kwargs: (
            self.evidence.write_bytes(bytes(32)) and self.medium.return_value)
        self.resume_cli()
        self.medium.assert_called_once()
        self.transport.assert_not_called()
        self.device.choose.assert_not_called()
        self.assertFalse((self.log / "2").exists())

    def test_resume_requires_new_fallback_and_new_boot_digest(self):
        self.prepare_resume()
        for boot in (test_install.START, BOOT.encode()):
            self.boot_id.return_value = boot
            self.resume_cli()
        self.boot_id.return_value = self.fallback
        trial.control.return_value = "0e0101000f010100"
        self.resume_cli()
        trial.control.return_value = test_install.CONFIRMED
        self.device.flash[27] = self.old.boot.ljust(64, b"\xff")
        self.resume_cli()
        self.device.choose.assert_not_called()
        self.transport.assert_not_called()
        self.assertFalse((self.log / "2").exists())

    def test_resume_rejects_stale_pending_without_ready_or_retry(self):
        self.prepare_resume(maintenance=False)
        self.probe.return_value[1]["boot_id"] = BOOT
        self.resume_cli()
        self.resume_cli()
        self.device.choose.assert_called_once()
        self.transport.assert_called_once()
        self.assertFalse((self.log / "2" / "upgrade-resume").exists())

    def prepare_verify(self, *, lost=False, resume=None):
        if resume:
            self.prepare_resume()
            if resume == "upgrade":
                self.resume_cli(success=True)
            else:
                with redirect_stdout(StringIO()):
                    resident.main(["resume", TARGET, self.label, "--reuse-boot-and-reboot"])
            self.attempt = self.log / "2"
        else:
            self.prepare_apply()
            self.apply_cli(write=True, success=True)
        self.transport.reset_mock()
        self.transport.side_effect = AssertionError("unexpected device operation")
        self.enterContext(patch.object(resident, "check_cellular",
                                       side_effect=AssertionError("public network")))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("network")))
        self.confirm_once = self.enterContext(patch.object(
            residentusb, "confirm_once", side_effect=ConnectionError("confirmation lost")))
        if resume:
            residentusb.remote.side_effect = [
                self.pending, subprocess.CompletedProcess([], 0, "RG500L\n"),
                subprocess.CompletedProcess([], 0, ""), subprocess.CompletedProcess([], 0, "")]
            self.confirm_once.side_effect = None
            self.confirm_once.return_value = self.probe.return_value[1] | dict(ctrl=residentusb.CONFIRMED)
            with redirect_stdout(StringIO()):
                resident.main(["confirm", TARGET, self.label, "--confirm-a"])
            self.confirm_once.assert_called_once()
            self.assertEqual(residentstate.load(self.attempt, TARGET)["phase"], "confirmed")
        elif lost:
            pending = response("pending", residentusb.PENDING[0], key=TARGET, up="20")
            residentusb.remote.side_effect = [
                pending, subprocess.CompletedProcess([], 0, "RG500L\n"),
                subprocess.CompletedProcess([], 0, ""), ConnectionError("offline")]
            with self.assertRaisesRegex(ValueError, "confirmation outcome unknown"):
                resident.confirm(TARGET, self.label)
            self.confirm_once.assert_called_once()
            self.assertEqual(residentstate.load(self.attempt, TARGET)["phase"], "pending")
        else:
            state = residentstate.load(self.attempt, TARGET)
            saved = state | dict(original_hostname="RG500L", target_hostname="RG500L-A")
            residentstate.publish(self.attempt, saved)
            residentstate.publish(self.attempt, saved | dict(phase="confirmed",
                                                             ctrl=residentusb.CONFIRMED))
        self.confirm_once.reset_mock()
        self.confirm_once.side_effect = AssertionError("unexpected repeat confirmation")
        self.reboot = "aaaaaaaa-bbbb-4ccc-8ddd-000000000004"
        self.observed = response("confirmed", key=TARGET, up="21")
        self.observed.stdout = self.observed.stdout.replace(BOOT, self.reboot)
        self.probe.reset_mock()
        self.probe.return_value = ("usb0", residentusb._sample(self.observed))
        self.hostname = self.runtime = "RG500L-A"
        self.conflict = False
        self.restores = 0
        self.commands.clear()
        residentusb.remote.reset_mock()
        residentusb.remote.side_effect = self.verify_remote

    def verify_remote(self, dev, hosts, script, *, timeout=30, first=False, data=None):
        self.assertEqual((dev, hosts, first), ("usb0", self.log / "known_hosts", False))
        if script == residentusb.OBSERVE:
            return self.observed
        head = persistusb._head(self.reboot)
        self.assertTrue(script.startswith(head), script)
        command = script[len(head):].strip()
        self.commands.append(command)
        code = 0
        if script == residentaccept._head(self.reboot) + residentaccept.GET + "cat /proc/sys/kernel/hostname\n":
            raw = f"{self.hostname}\n{self.runtime}\n"
        elif "commit system" in command:
            self.assertIn("guard RG500L-A RG500L-A", command)
            self.assertIn("system.@system[0].hostname=RG500L", command)
            self.assertIn("/etc/init.d/system reload", command)
            self.restores += 1
            if self.conflict:
                self.hostname = self.runtime = "user-change"
                code = 42
            else:
                self.hostname = self.runtime = "RG500L"
            raw = ""
        else:
            self.assertTrue(command == "uci changes" or command.startswith("uci export ") or
                            command in {migration.probe(n) for n in migrate.CONFIGS}, command)
            raw = self.config_reply(command)
            if data is None:
                raw = raw.decode()
        return subprocess.CompletedProcess(["ssh"], code, raw)

    def verify_cli(self, *, success=False):
        code, output = self.invoke("verify", TARGET, self.label)
        message = "PASS: resident upgrade verified, configuration preserved"
        self.assertEqual(code, 0 if success else 1, output)
        if success:
            self.assertEqual(output.splitlines()[-1], message)
        else:
            self.assertIn("STOP:", output)
            self.assertNotIn(message, output)
        self.assertNotIn("private-config", output)
        self.confirm_once.assert_not_called()
        self.transport.assert_not_called()
        return output

    def test_verify_resumed_upgrade_after_manual_confirmation(self):
        self.prepare_verify(resume="upgrade")
        self.verify_cli(success=True)
        self.probe.assert_called_once_with(TARGET, self.new.policy, self.log / "2", confirmed=True)
        self.assertEqual(residentstate.load(self.log / "1", TARGET)["phase"], "pending")
        self.assertEqual(residentstate.load(self.attempt, TARGET)["phase"], "verified")
        self.assertEqual((self.hostname, self.runtime), ("RG500L", "RG500L"))
        self.verify_cli(success=True)
        self.assertEqual(self.restores, 1)
        self.exports["network"] += b"private-config"
        self.verify_cli()
        self.assertEqual(self.restores, 1)

    def test_verify_rejects_generic_resume(self):
        self.prepare_verify(resume="generic")
        self.verify_cli()
        self.probe.assert_not_called()
        residentusb.remote.assert_not_called()

    def test_verify_rechecks_resume_provenance(self):
        self.prepare_verify(resume="upgrade")
        first = self.log / "1"
        for path in (first / upgrade.BOOT, self.attempt / "upgrade-resume", self.evidence,
                     self.attempt / "confirm-started"):
            with self.subTest(path=path):
                saved = path.read_bytes()
                path.write_bytes(bytes(32))
                self.verify_cli()
                path.write_bytes(saved)
        for directory, change in ((first, dict(ctrl=residentusb.PENDING[1])),
                                  (self.attempt, dict(b_ctrl="0e0600000f020100")),
                                  (self.attempt, dict(a_boot_id=BOOT))):
            with self.subTest(directory=directory, change=change):
                state = residentstate.load(directory, TARGET)
                path = directory / "state.json"
                path.write_text(json.dumps(state | change))
                self.verify_cli()
                path.write_text(json.dumps(state))
        (first / "confirm-started").touch()
        self.verify_cli()
        (first / "confirm-started").unlink()
        third = residentstate.create(self.log, self.attempt)
        resident._pin(third, self.new)
        for name in ("state.json", "confirm-started", "upgrade-resume"):
            (third / name).write_bytes((self.attempt / name).read_bytes())
        self.verify_cli()
        self.probe.assert_not_called()
        residentusb.remote.assert_not_called()

    def test_verify_counter_one_and_read_only_reentry(self):
        self.prepare_verify()
        self.verify_cli(success=True)
        self.probe.assert_called_once_with(TARGET, self.new.policy, self.attempt, confirmed=True)
        self.assertEqual(residentstate.load(self.attempt, TARGET)["phase"], "verified")
        self.assertEqual((self.hostname, self.runtime), ("RG500L", "RG500L"))
        self.assertEqual(self.restores, 1)
        self.probe.reset_mock()
        self.commands.clear()
        self.verify_cli(success=True)
        self.probe.assert_not_called()
        self.assertEqual(self.restores, 1)
        self.assertIn("uci export system", self.commands)

    def test_verify_lost_confirmation_without_resending(self):
        self.prepare_verify(lost=True)
        self.verify_cli(success=True)
        self.assertEqual(residentstate.load(self.attempt, TARGET)["phase"], "verified")
        self.assertEqual(self.restores, 1)

    def test_verify_rejects_unconfirmed_attempts(self):
        self.prepare_apply()
        self.apply_cli(write=True, success=True)
        self.probe.reset_mock()
        state = residentstate.load(self.attempt, TARGET)
        for phase in ("pending", "prepared"):
            with self.subTest(phase=phase):
                if phase == "prepared":
                    state.update(phase=phase, a_boot_id="", ctrl=trial.TRY_A)
                    (self.attempt / "state.json").write_text(json.dumps(state))
                code, output = self.invoke("verify", TARGET, self.label)
                self.assertEqual(code, 1, output)
                self.assertIn("STOP:", output)
                self.probe.assert_not_called()

    def test_verify_rejects_changed_identity_or_candidate(self):
        self.prepare_verify()
        for path in (self.log / "known_hosts", self.attempt / upgrade.BOOT, self.stage / "ready"):
            with self.subTest(path=path):
                saved = path.read_bytes()
                path.write_bytes(saved + b"x")
                self.verify_cli()
                path.write_bytes(saved)
        self.probe.assert_not_called()
        residentusb.remote.assert_not_called()

    def test_verify_ssh_rejection_and_missing_marker_after_restore(self):
        self.prepare_verify()
        self.probe.side_effect = ValueError("USB SSH identity rejected")
        self.verify_cli()
        self.assertEqual(residentstate.load(self.attempt, TARGET)["phase"], "confirmed")
        self.assertEqual(self.restores, 0)
        self.probe.side_effect = None
        self.observed = response("", key=TARGET)
        self.observed.stdout = self.observed.stdout.replace(BOOT, self.reboot)
        self.verify_cli()
        self.assertEqual(self.restores, 1)

    def test_verify_requires_current_confirmed_marker(self):
        self.prepare_verify()
        self.verify_cli(success=True)
        for marker, key, boot in (("", TARGET, self.reboot), (REJECTED, TARGET, self.reboot),
                                  ("confirmed", SOURCE, self.reboot), ("confirmed", TARGET, BOOT)):
            with self.subTest(marker=marker, key=key, boot=boot):
                self.observed = response(marker, key=key)
                self.observed.stdout = self.observed.stdout.replace(BOOT, boot)
                self.verify_cli()
        self.assertEqual(self.restores, 1)

    def test_verify_rechecks_live_configuration_on_reentry(self):
        self.prepare_verify()
        self.verify_cli(success=True)
        with patch.object(self, "config_reply", return_value=b"system.name=private-config\n") as reply:
            self.verify_cli()
            reply.assert_called_once_with("uci changes")
        with patch.dict(self.files):
            del self.files["dhcp"]
            self.verify_cli()
        self.assertEqual(self.restores, 1)

    def test_verify_preserves_hostname_conflict(self):
        self.prepare_verify()
        self.conflict = True
        self.verify_cli()
        self.assertEqual(residentstate.load(self.attempt, TARGET)["phase"], "verified")
        self.verify_cli()
        self.assertEqual((self.hostname, self.runtime), ("user-change", "user-change"))
        self.assertEqual(self.restores, 1)
        self.hostname = "RG500L"
        self.verify_cli()
        self.assertEqual(self.runtime, "user-change")

    def test_verify_preserves_changed_uci_and_backup(self):
        self.prepare_verify()
        backup_path = self.stage / "config.tar.gz"
        original = backup_path.read_bytes()
        changed = self.exports["network"] + b"option changed 'private-config'\n"
        self.exports["network"] = changed
        output = self.verify_cli()
        self.assertIn("STOP: resident confirmed, configuration differs", output)
        self.assertEqual(residentstate.load(self.attempt, TARGET)["phase"], "verified")
        self.verify_cli()
        self.assertEqual(self.exports["network"], changed)
        self.assertEqual(backup_path.read_bytes(), original)
        self.assertEqual(self.restores, 1)
