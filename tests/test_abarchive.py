"""Boot the real OTA receiver with loopback HTTP/TLS, a fixture modem and no disk or NIC."""
import copy
import gzip
import io
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import time
import unittest

from firmware import TOP, WORK, abbuild, abrelease, absysupgrade, image, upgrade
from tests import test_abrelease


def damaged_archives(raw, compressed):
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        items = {item.name: item for item in archive}
    payload = items["payload/MCF_OTA_1.img"]

    def flip(pos):
        return raw[:pos] + bytes([raw[pos] ^ 1]) + raw[pos + 1:]

    # A sound gzip/traversal-free tar can still contain the wrong signed bytes.
    yield gzip.compress(flip(payload.offset_data), mtime=0)
    yield flip(items["manifest.sig"].offset_data)
    yield flip(items["vendor_info"].offset_data)
    yield flip(payload.offset_data + payload.size)
    yield raw[:-512]
    yield raw + bytes(512)
    yield compressed[:-1]
    yield compressed[:-8] + bytes([compressed[-8] ^ 1]) + compressed[-7:]
    yield compressed + b"x"
    yield compressed + gzip.compress(b"", mtime=0)
    for name, kind in (("../escaped", tarfile.REGTYPE), ("/escaped", tarfile.REGTYPE),
                       ("a/rootfs.ubi", tarfile.REGTYPE), (payload.name, tarfile.SYMTYPE)):
        item = copy.copy(payload)
        item.name, item.type = name, kind
        if kind == tarfile.SYMTYPE:
            item.linkname = "/escaped"
        yield raw[:item.offset] + item.tobuf(tarfile.USTAR_FORMAT) + raw[item.offset_data:]


def tls_files(d):
    (d / "extensions").write_text("subjectAltName=DNS:ota.test\nbasicConstraints=critical,CA:FALSE\n"
                                  "extendedKeyUsage=serverAuth\n")
    for args in (["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
                  "-subj", "/CN=Archive fixture CA", "-addext", "basicConstraints=critical,CA:TRUE",
                  "-keyout", "ca.key", "-out", "ca.crt"],
                 ["req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=ota.test",
                  "-keyout", "server.key", "-out", "server.csr"],
                 ["x509", "-req", "-in", "server.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
                  "-set_serial", "2", "-days", "1", "-extfile", "extensions", "-out", "server.crt"]):
        subprocess.run(["openssl", *args], cwd=d, check=True, capture_output=True, timeout=15)


def runtime_libraries(root, programs):
    # libuclient and uhttpd both dlopen libustream-ssl. Install its actual
    # backend and dependencies, preserving the SONAMEs from this toolchain.
    libraries = {"libustream-ssl.so": root / "lib/libustream-ssl.so"}
    pending = [*programs, *libraries.values()]
    while pending:
        path = pending.pop()
        headers = subprocess.check_output(["readelf", "-dW", path], timeout=5)
        for dep in re.findall(rb"\(NEEDED\).*?\[(.*?)\]", headers):
            name = dep.decode("ascii")
            if name in libraries:
                continue
            library, = [p.resolve(strict=True) for folder in ("lib", "usr/lib")
                        if (p := root / folder / name).is_file()]
            if not library.is_relative_to(root):
                raise ValueError(f"library outside fixture root: {name}")
            libraries[name] = library
            pending.append(library)
    return libraries


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_abrelease.Release.setUpClass.__func__(cls)

    def test_local_and_remote_intake(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            d = Path(tmp).resolve()
            key, secret = d / "key.pub", d / "key.sec"
            subprocess.run([upgrade.USIGN, "-G", "-p", key, "-s", secret], check=True)
            tree, ota, current = d / "release", d / "ota", d / "current"
            vendor = b"BRANCH_INFO=archive-fixture\r\nQL_ENDC=ENDC_211028\r\n"
            abrelease.publish(current, key, secret, 10, "cd"*16, self.candidates, self.pins,
                              {}, vendor_info=vendor)
            pin = abrelease.publish(tree, key, secret, 11, "ab"*16, self.candidates, self.pins,
                                    {"MCF_OTA_1.img": b"shared payload"}, vendor_info=vendor)
            abrelease.pack(tree, key, pin, ota)
            abrelease.pack(tree, key, pin, d / "raw", compressed=False)
            compressed, raw = ota.read_bytes(), (d / "raw").read_bytes()
            self.assertEqual(gzip.decompress(compressed), raw)
            (d / "container").write_bytes(absysupgrade.container(compressed))
            tls_files(d)
            (d / "hosts").write_text("127.0.0.1 localhost ota.test wrong.test\n")
            (d / "abparts.h").write_bytes(abrelease.header(self.pins))
            abbuild.program(d, "init", (TOP / "tests/abarchive_guest.c", "abarchive.c", "abinput.c",
                                        "abcache.c", "abmanifest.c", "abtxn.c"),
                            flags=(f"-DTEST_EPOCH={int(time.time()) + 3}",), libs=("-lz",))

            names = ("dev", "proc", "sys", "tmp", "overlay", "modemroot", "www", "etc",
                     "rom", "rom/bin", "rom/sbin", "rom/lib", "rom/etc", "rom/etc/rg500l",
                     "rom/etc/ssl", "rom/etc/ssl/certs", "rom/usr", "rom/usr/lib", "rom/usr/bin",
                     "rom/usr/sbin", "rom/opt", "rom/opt/rg500l", "rom/opt/rg500l/vendor",
                     "rom/opt/rg500l/vendor/usr", "rom/opt/rg500l/vendor/usr/bin")
            entries = [f"dir /{name} 755 0 0" for name in names]
            entries += ["dir /overlay/rg-ab 700 0 0", "slink /sbin /rom/sbin 777 0 0",
                        "slink /rom/bin/sh busybox 777 0 0", "slink /lib /rom/lib 777 0 0",
                        "slink /rom/lib/ld-musl-aarch64.so.1 libc.so 777 0 0",
                        "nod /dev/console 600 0 0 c 5 1", "nod /dev/null 666 0 0 c 1 3",
                        "nod /dev/urandom 444 0 0 c 1 9", "nod /dev/random 444 0 0 c 1 8"]
            root = (image.TREE / "build_dir" / image.TARGET / "root-mediatek").resolve()
            tools = ("usr/bin/usign", "bin/uclient-fetch", "bin/busybox", "usr/sbin/uhttpd")
            files = [(f"/rom/{name}", root / name, "755") for name in tools]
            for name, library in runtime_libraries(root, [root / name for name in tools]).items():
                files.append((f"/rom/lib/{name}", library, "755"))
            files += [("/init", d / "init", "755"), ("/raw", d / "raw", "600"),
                      ("/ota", ota, "600"), ("/www/ota", ota, "644"),
                      ("/container", d / "container", "600"),
                      ("/rom/usr/sbin/rg-ab", d / "init", "700"),
                      ("/rom/opt/rg500l/vendor/usr/bin/mipc_wan_cli", d / "init", "755"),
                      ("/rom/etc/rg500l/maintenance.pub", key, "444"),
                      ("/rom/etc/ssl/certs/ca-certificates.crt", d / "ca.crt", "444"),
                      ("/server.crt", d / "server.crt", "444"), ("/server.key", d / "server.key", "600"),
                      ("/etc/hosts", d / "hosts", "644")]
            for path in [current, *sorted(current.rglob("*"))]:
                dest = "/overlay/rg-ab/" + str(path.relative_to(d))
                if path.is_dir():
                    entries.append(f"dir {dest} 700 0 0")
                else:
                    files.append((dest, path, "600"))
            for i, broken in enumerate(damaged_archives(raw, compressed)):
                name = "changed" if i == 0 else f"bad{i - 1}"
                (d / name).write_bytes(broken)
                files.append((f"/{name}", d / name, "600"))
            files.append(("/www/changed", d / "changed", "644"))
            entries.extend(f"file {dest} {source} {mode} 0 0" for dest, source, mode in files)

            linux = Path(os.environ.get("SIM_KERNEL", WORK / "sim/ab256")).resolve()
            listing = d / "list"
            listing.write_text("\n".join(entries) + "\n")
            data = subprocess.check_output([linux / "usr/gen_init_cpio", "-t", "0", listing])
            (d / "rd").write_bytes(gzip.compress(data, mtime=0))
            local = TOP / "work/qemu/usr"
            env = os.environ.copy()
            cmd = ["qemu-system-aarch64"]
            if (local / "bin/qemu-system-aarch64").is_file():
                cmd = [local / "bin/qemu-system-aarch64", "-L", local / "share/qemu"]
                env["LD_LIBRARY_PATH"] = str(local / "lib")
            cmd += ["-no-user-config", "-nodefaults", "-no-reboot", "-nographic", "-nic", "none",
                    "-monitor", "none", "-serial", "stdio", "-machine", "virt,gic-version=3",
                    "-cpu", "cortex-a55", "-m", "384", "-kernel", linux / "arch/arm64/boot/Image",
                    "-initrd", d / "rd", "-append", "rdinit=/init console=ttyAMA0 panic=1 loglevel=3"]
            out = subprocess.check_output(cmd, cwd=d, env=env, stdin=subprocess.DEVNULL,
                                          stderr=subprocess.STDOUT, timeout=45)
            self.assertIn(b"AB archive guest PASS", out, out[-3000:])
