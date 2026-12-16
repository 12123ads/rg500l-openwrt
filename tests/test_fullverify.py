"""Scoped checks for the signed single-slot verifier.

Every case compiles ``firmware/full/verify.c`` verbatim against a generated
simulation layout, runs the real ``fwtool``/``ucert``/``usign`` on a package
produced by ``firmware.fullimage`` and tampers with one signed field or one
tar member at a time.  A private bubblewrap root provides the compiled
``/etc/rg500l/release-keys`` path; ``/tmp`` is a host directory so a failed or
successful check can prove that every temporary file was removed.  No real
MTD, UBI or /rom is touched.
"""
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tarfile
import tempfile
import unittest

from firmware import HERE, WORK, fullimage as full, ubi, upgrade
from tests.test_fullinputs import MACS, make_root, _populate, _squash, _write

VERIFY = HERE / "full" / "verify.c"
HEADER = HERE / "full" / "rgfull.h"
HARNESS = HERE.parent / "tests" / "fullverify.c"
SIM_IMAGE = WORK / "sim" / "linux" / "arch" / "arm64" / "boot" / "Image"
CC = shutil.which("cc")
BWRAP = shutil.which("bwrap")
TOOLCHAIN = sorted((WORK / "openwrt" / "staging_dir").glob(
    "toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc"))
READY = bool(CC and BWRAP and SIM_IMAGE.is_file() and upgrade.USIGN.is_file() and
             (upgrade.HOST / "ucert").is_file() and
             (upgrade.HOST / "fwtool").is_file() and
             (upgrade.HOST / "mksquashfs4").is_file())
FLAGS = ["-std=gnu11", "-Wall", "-Wextra", "-Werror"]


def canonical(record):
    return (json.dumps(record, sort_keys=True, separators=(",", ":")) +
            "\n").encode("ascii")


@unittest.skipUnless(READY, "requires host tools, gcc, bwrap and the simulation Image")
class Verify(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        probe = subprocess.run(
            [BWRAP, "--unshare-user", "--uid", "0", "--gid", "0", "--bind", "/",
             "/", "--tmpfs", "/etc", "--proc", "/proc", "--dev-bind", "/dev",
             "/dev", "--", "/bin/true"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        if probe.returncode:
            raise unittest.SkipTest("bwrap cannot build the private root")
        cls.fixture = Fixture()

    @classmethod
    def tearDownClass(cls):
        cls.fixture.close()

    def run_package(self, raw, unit=None, keydir=None, extra=None):
        return self.fixture.run(raw, unit=unit, keydir=keydir, extra=extra)

    def stopped(self, raw, phase, unit=None, keydir=None, extra=None):
        result, leftovers = self.run_package(raw, unit=unit, keydir=keydir,
                                             extra=extra)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout, "")
        self.assertIn(f"RG-FULL STOP {phase}", result.stderr)
        self.assertEqual(leftovers, [], "temporary directory was not cleaned")
        return result

    def test_success(self):
        result, leftovers = self.run_package(self.fixture.raw)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(leftovers, [], "temporary directory was not cleaned")
        fields = result.stdout.split()
        self.assertEqual(fields[0], "PASS")
        self.assertEqual(len(fields), 11, result.stdout)
        self.assertEqual([int(value) for value in fields[1:]],
                         self.fixture.expected)

    def test_model_protocol(self):
        f = self.fixture
        folder = f.folder / "model-root"
        _populate(folder, f.name, f.pub_bytes, version="new")
        for port in ("usb0", "host"):
            (folder / "etc/rg500l" / port).unlink()
        shadow = "$6$test$" + "A" * 86
        _write(folder, "etc/shadow", f"root:{shadow}:0:0:99999:7:::\n".encode())
        policy = full.ModelPolicy("management", "generic", 3, shadow, installed_version=2)
        binary = f.build / "model-verify"
        subprocess.run([CC, *FLAGS, "-O2", '-DRG_MODEL_PROFILE="management"',
                        "-DRG_MODEL_VERSION=2", "verify.c", "harness.c", "-o", binary],
                       cwd=f.build, check=True)

        def package(model):
            _write(folder, "etc/rg500l/model",
                   f"{model.profile}\n{model.mode}\n{model.version}\n".encode())
            _write(folder, "sbin/rgfull",
                   b"\x7fELF" + f"RG500L-v2:{model.profile}:{model.version}\0".encode(), 0o755)
            squash = _squash(folder)
            volume = squash.ljust(f.layout.capacity(len(squash))[0] * ubi.LEB, b"\xff")
            out = f.path("model.bin")
            full.publish(out, f.secret, f.public, f.layout, f.boot,
                         upgrade.sign(volume, f.secret), squash, model=model)
            with full.workspace(f.public, f.folder) as (_, pub), self.assertRaises(ValueError):
                full.verify_file(out, pub, f.layout)
            return out.read_bytes()

        def check(raw, success=False, runner=binary):
            result, leftovers = f.run(raw, runner=[runner])
            self.assertEqual(leftovers, [])
            self.assertEqual(result.returncode == 0, success, result.stderr)

        raw = package(policy)
        check(raw, True)
        check(raw, runner=f.binary)
        check(f.raw)
        tar, info = full.split(full.split(raw, 0)[0], 1)
        self.assertNotIn(b"unit_sha256", info)
        for key, value in (("release", 2), ("release", 1), ("release", 2147483648),
                           ("release", "*"), ("hardware", "AB"), ("format", 1),
                           ("profile", "cellular"), ("runtime", "rg500l-eu-mt6890-musl-v1"),
                           ("minimum_upgrader", 3), ("boot", "auto"),
                           ("layout_sha256", "0" * 64), ("unit_sha256", f.unit)):
            with self.subTest(key=key, value=value):
                record = json.loads(info)
                record["rg500l"][key] = value
                check(f.reseal(tar, canonical(record)))
        addresses = {name: f"02:00:00:00:00:{i:02x}"
                     for i, name in enumerate(("usb0", "host", "eth0", "eth1"), 1)}
        for name, value in addresses.items():
            _write(folder, "etc/rg500l/" + name, (value + "\n").encode())
        migration = package(full.ModelPolicy("management", "migrate", 2, shadow, addresses))
        check(migration, True, f.binary)
        check(migration)

    def test_inputs(self):
        self.stopped(self.fixture.raw, "input", unit="A" * 64)
        self.stopped(self.fixture.raw, "input", unit="abc")
        self.stopped(self.fixture.raw, "input", extra="plain")
        self.stopped(self.fixture.raw, "input", extra="short")

    def test_unit_binding(self):
        self.stopped(self.fixture.raw, "metadata", unit="0" * 64)

    def test_release_key(self):
        bad = self.fixture.folder / "bad-keys"
        bad.mkdir(mode=0o700)
        (bad / self.fixture.name).write_bytes(b"not the pinned release key\n")
        self.stopped(self.fixture.raw, "key", keydir=bad)
        empty = self.fixture.folder / "empty-keys"
        empty.mkdir(mode=0o700)
        self.stopped(self.fixture.raw, "key", keydir=empty)

    def test_other_signing_key(self):
        secret = self.fixture.folder / "other.secret"
        public = self.fixture.folder / "other.public"
        full.run("usign", "-G", "-s", secret, "-p", public)
        with full.workspace(public, self.fixture.folder) as (folder, pub):
            squash = make_root(folder / "root", pub)
        sig = upgrade.sign(
            squash.ljust(self.fixture.layout.capacity(len(squash))[0] * ubi.LEB,
                         b"\xff"), secret)
        output = self.fixture.path("other-package.bin")
        full.publish(output, secret, public, self.fixture.layout,
                     self.fixture.boot, sig, squash)
        self.stopped(output.read_bytes(), "package")

    def test_tampered_package(self):
        raw = self.fixture.raw
        flipped = bytearray(raw)
        flipped[600] ^= 0x40
        for candidate in (bytes(flipped), raw[:-1], raw + b"\0", raw[:700]):
            self.stopped(candidate, "package")

    def test_tampered_metadata(self):
        record = json.loads(self.fixture.info)
        cases = (
            ("metadata_version", "1.0"),
            ("compat_version", "2.0"),
            ("supported_devices", ["rg500l-other"]),
            ("version.board", "other"),
            ("version.dist", "Other"),
            ("version.revision", "r1-deadbeef"),
            ("version.target", "mediatek/other"),
            ("version.version", "1.0"),
            ("rg500l.layout_sha256", "0" * 64),
            ("rg500l.unit_sha256", "0" * 64),
            ("rg500l.kernel_sha256", "1" * 64),
            ("rg500l.root_sha256", "2" * 64),
            ("rg500l.root_lebs", record["rg500l"]["root_lebs"] + 1),
            ("rg500l.data_lebs", record["rg500l"]["data_lebs"] + 1),
        )
        for path, value in cases:
            item = json.loads(self.fixture.info)
            parent, _, key = path.rpartition(".")
            (item[parent] if parent else item)[key] = value
            self.stopped(self.fixture.reseal(self.fixture.tar, canonical(item)),
                         "metadata")
        extra = json.loads(self.fixture.info)
        extra["unknown"] = 1
        self.stopped(self.fixture.reseal(self.fixture.tar, canonical(extra)),
                     "metadata")
        spaced = (json.dumps(json.loads(self.fixture.info)) + "\n").encode()
        self.stopped(self.fixture.reseal(self.fixture.tar, spaced), "metadata")

    def test_tampered_tar(self):
        control = self.fixture.PREFIX + "CONTROL"
        changed = b"X" + self.fixture.CONTROL[1:]
        self.stopped(self.fixture.reseal(
            self.fixture.replace(control, changed), self.fixture.info), "tar")
        extra = self.fixture.tar + bytes(10240)
        self.stopped(self.fixture.reseal(extra, self.fixture.info), "tar")
        self.stopped(self.fixture.reseal(
            self.fixture.header(self.fixture.PREFIX + "kernel",
                                typeflag=ord("2")), self.fixture.info), "tar")
        self.stopped(self.fixture.reseal(
            self.fixture.header(self.fixture.PREFIX + "kernel",
                                newname=self.fixture.PREFIX + "kernal"),
            self.fixture.info), "tar")

    def test_boot_magic(self):
        kernel = bytearray(self.fixture.boot)
        kernel[56] ^= 0xff
        record = json.loads(self.fixture.info)
        record["rg500l"]["kernel_sha256"] = hashlib.sha256(kernel).hexdigest()
        tar = self.fixture.replace(self.fixture.PREFIX + "kernel", bytes(kernel))
        self.stopped(self.fixture.reseal(tar, canonical(record)), "boot")

    def test_root_structure(self):
        root = bytearray(self.fixture.root)
        root[0] = ord("x")
        volume = bytes(root).ljust(self.fixture.root_lebs * ubi.LEB, b"\xff")
        record = json.loads(self.fixture.info)
        record["rg500l"]["root_sha256"] = hashlib.sha256(volume).hexdigest()
        tar = self.fixture.replace(self.fixture.PREFIX + "root", bytes(root))
        tar = self.fixture.replace(self.fixture.PREFIX + "root_ro.sig",
                                   upgrade.sign(volume, self.fixture.secret))
        self.stopped(self.fixture.reseal(tar, canonical(record)), "root")

    def test_root_signature(self):
        for signature in (upgrade.sign(b"other volume", self.fixture.secret),
                          b"A" * 151):
            tar = self.fixture.replace(self.fixture.PREFIX + "root_ro.sig",
                                       signature)
            self.stopped(self.fixture.reseal(tar, self.fixture.info), "root")

    def test_production(self):
        import gzip
        from kernel import mtk, pack

        qemu = shutil.which("qemu-aarch64")
        if not TOOLCHAIN or not qemu or not (pack.ROOT / "private/vendor/boot.cert").is_file():
            self.skipTest("requires target SDK, qemu-user and board signing fixtures")
        f = self.fixture
        layout = full.load_layout()
        folder = f.build / "production"
        folder.mkdir(mode=0o700)
        for src in (VERIFY, HEADER, VERIFY.with_name("lkverify.h"), HARNESS):
            shutil.copy(src, folder)
        (folder / "layout.h").write_text(
            layout.header() + "#define RG_SIMULATED 0\n"
            f'#define RG_KEY_NAME "{f.name}"\n'
            f'#define RG_KEY_SHA256 "{full.sha(f.pub_bytes)}"\n'
            f'#define RG_REVISION "{upgrade.VERSION}"\n')
        sdk, = (WORK / "openwrt/staging_dir").glob("target-aarch64_*/usr")
        subprocess.run([TOOLCHAIN[0], *FLAGS, "-Os", "-static", "-I", sdk / "include",
                        "verify.c", "fullverify.c", sdk / "lib/libmbedcrypto.a",
                        sdk / "lib/libz.a", "-o", "verify"], cwd=folder, check=True)
        signer = mtk.TestSigner(pack.ROOT / "private/keys")
        template = (pack.ROOT / "private/vendor/boot.cert").read_bytes()
        root_template = (ubi.PRIVATE / "original/mtd28").read_bytes()[:3680]
        sig = signer.sign_pair(root_template, ubi.payload(f.volume), b"")
        r, d = layout.capacity(len(f.squash))
        native = bytearray(f.boot[:4096])
        struct.pack_into("<QQQ", native, 8, 0, len(native), 2)
        record = json.loads(f.info)
        record["supported_devices"] = [layout.board]
        record["rg500l"].update(layout_sha256=layout.digest, kernel_sha256=full.sha(native),
                                root_lebs=r, data_lebs=d)
        info = canonical(record)

        def boot(action="aonly", extra=b""):
            dt = f"""/dts-v1/;
            / {{
                chosen {{
                    rg500l,action = "{action}";
                    rg500l,kernel-sha256 = "{full.sha(native)}";
                    rg500l,layout-sha256 = "{layout.digest}";
                    rg500l,root-sha256 = "{full.sha(f.volume)}";
                    rg500l,root-lebs = "{r}";
                    rg500l,data-lebs = "{d}";
                }};
                nfi@11005000 {{ nand@0 {{ rg500l,aonly; }}; }};
            }};"""
            tree = subprocess.check_output(["dtc", "-q", "-I", "dts", "-O", "dtb"],
                                           input=dt.encode())
            header, payload = pack.unsigned(gzip.compress(native) + extra, tree)
            return header + payload + signer.sign_pair(template, payload, header)

        valid = boot()
        for phase, image, signature in [
                (None, valid, sig), ("tar", valid, f.sig), ("boot", native, sig),
                ("root", valid, root_template), ("boot", boot("aonly-bridge"), sig),
                ("boot", boot(extra=b"x"), sig),
                ("boot", valid[:100] + b"x" + valid[101:], sig),
                ("boot", valid[:2050] + b"x" + valid[2051:], sig)]:
            with self.subTest(phase=phase), tempfile.TemporaryDirectory(dir=folder) as tmp:
                tar = full.archive(Path(tmp), image, signature, f.squash).read_bytes()
                result, leftovers = f.run(f.reseal(tar, info), runner=[qemu, folder / "verify"])
                self.assertEqual(leftovers, [])
                if phase:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("RG-FULL STOP " + phase, result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(int(result.stdout.split()[6]), 3680)

    def test_target_build(self):
        if not TOOLCHAIN:
            self.skipTest("requires the OpenWrt aarch64 toolchain")
        output = self.fixture.build / "verify-target"
        subprocess.run([str(TOOLCHAIN[0])] + FLAGS +
                       ["-Os", "-static", "-s", "verify.c", "harness.c",
                        "-o", str(output)],
                       cwd=self.fixture.build, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                       timeout=120)
        head = output.read_bytes()[:20]
        self.assertEqual(head[:4], b"\x7fELF")
        self.assertEqual(struct.unpack_from("<H", head, 18)[0], 183)


class Fixture:
    PREFIX = full.PREFIX
    CONTROL = full.CONTROL

    def __init__(self):
        self.folder = Path(tempfile.mkdtemp(dir=WORK, prefix="fullverify-"))
        try:
            self.build_fixture()
        except BaseException:
            self.close()
            raise

    def build_fixture(self):
        self.counter = itertools.count(1)
        self.secret = self.folder / "secret"
        self.public = self.folder / "public"
        full.run("usign", "-G", "-s", self.secret, "-p", self.public)
        self.layout = full.simulation_layout()
        self.boot = SIM_IMAGE.read_bytes()
        with full.workspace(self.public, self.folder) as (folder, pub):
            self.name = pub.name
            self.pub_bytes = pub.read_bytes()
            self.squash = make_root(folder / "root", pub)
        self.root_lebs, self.data_lebs = self.layout.capacity(len(self.squash))
        self.volume = self.squash.ljust(self.root_lebs * ubi.LEB, b"\xff")
        self.sig = upgrade.sign(self.volume, self.secret)
        self.output = self.path("release.bin")
        full.publish(self.output, self.secret, self.public, self.layout,
                     self.boot, self.sig, self.squash)
        self.raw = self.output.read_bytes()
        signed, _ = full.split(self.raw, 0)
        self.tar, self.info = full.split(signed, 1)
        self.root = self.member(full.PREFIX + "root")
        self.unit = hashlib.sha256(MACS[0] + MACS[1]).hexdigest()
        self.keys = self.folder / "keys"
        self.keys.mkdir(mode=0o700)
        (self.keys / self.name).write_bytes(self.pub_bytes)
        self.build = self.build_tree()
        self.binary = self.build / "verify"
        with tarfile.open(fileobj=io.BytesIO(self.tar), mode="r:") as archive:
            self.members = {item.name: item for item in archive.getmembers()}
        self.expected = self.output_fields()

    def path(self, name):
        target = self.folder / f"{next(self.counter)}-{name}"
        return target

    def close(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def build_tree(self):
        folder = self.folder / "build"
        folder.mkdir(mode=0o700)
        shutil.copy(VERIFY, folder / "verify.c")
        shutil.copy(HEADER, folder / "rgfull.h")
        (folder / "layout.h").write_text(
            self.layout.header() +
            "#define RG_SIMULATED 1\n"
            f'#define RG_KEY_NAME "{self.name}"\n'
            f'#define RG_KEY_SHA256 "{hashlib.sha256(self.pub_bytes).hexdigest()}"\n'
            f'#define RG_REVISION "{upgrade.VERSION}"\n')
        shutil.copy(HARNESS, folder / "harness.c")
        subprocess.run([CC] + FLAGS + ["-O2", "verify.c", "harness.c",
                                       "-o", "verify"],
                       cwd=folder, check=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE, timeout=60)
        return folder

    def output_fields(self):
        kernel = self.members[self.PREFIX + "kernel"]
        root = self.members[self.PREFIX + "root"]
        signature = self.members[self.PREFIX + "root_ro.sig"]
        return [kernel.offset_data, kernel.size, root.offset_data, root.size,
                signature.offset_data, signature.size, self.root_lebs,
                self.data_lebs, 1, 1]

    def run(self, raw, unit=None, keydir=None, extra=None, runner=None):
        package = self.path("candidate.bin")
        package.write_bytes(raw)
        package.chmod(0o600)
        temporary = self.folder / f"tmp-{next(self.counter)}"
        temporary.mkdir(mode=0o700)
        command = [
            BWRAP, "--unshare-user", "--uid", "0", "--gid", "0",
            "--bind", "/", "/", "--tmpfs", "/etc", "--proc", "/proc",
            "--dev-bind", "/dev", "/dev",
            "--bind", str(keydir or self.keys),
            "/etc/rg500l/release-keys",
            "--bind", str(temporary), "/tmp",
            "--", *(runner or [self.binary]), str(package),
            self.unit if unit is None else unit,
        ]
        if extra:
            command.append(extra)
        environment = dict(os.environ)
        environment["PATH"] = f"{upgrade.HOST}:{environment.get('PATH', '')}"
        result = subprocess.run(command, capture_output=True, text=True,
                                timeout=120, env=environment)
        leftovers = sorted(item.name for item in temporary.iterdir())
        return result, leftovers

    def reseal(self, tar, info):
        package = self.path("sealed.bin")
        package.write_bytes(tar)
        with full.workspace(self.public, self.folder) as (folder, pub):
            full.seal(folder, package, info, self.secret, pub)
        return package.read_bytes()

    def replace(self, name, data):
        member = self.members[name]
        if len(data) != member.size:
            raise ValueError(f"unexpected replacement length for {name}")
        start = member.offset_data
        end = start + member.size
        return self.tar[:start] + data + self.tar[end:]

    def header(self, member, *, typeflag=None, newname=None):
        item = self.members[member]
        start = item.offset
        block = bytearray(self.tar[start:start + 512])
        if typeflag is not None:
            block[156] = typeflag
        if newname is not None:
            block[:100] = newname.encode().ljust(100, b"\0")
        block[148:156] = b"        "
        checksum = sum(block)
        block[148:156] = f"{checksum:06o}\0 ".encode()
        return self.tar[:start] + bytes(block) + self.tar[start + 512:]

    def member(self, name):
        with tarfile.open(fileobj=io.BytesIO(self.tar), mode="r:") as archive:
            return archive.extractfile(name).read()
