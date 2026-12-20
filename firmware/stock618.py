"""Verify the fixed 500L 6.18.55 OTA without extracting or publishing it.

Every check reads the original OTA or its SquashFS through an anonymous memfd.
The selected ``rootfs-src`` copy is deliberately not an input here: it lacks
most files and may have local edits.  ``inspect`` keeps the original five
members and the verified SquashFS in memory so subsequent build steps can use
them without another read of the package.
"""
import argparse
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import struct
import tarfile
from typing import Mapping
import zlib

from kernel import mtk, pack
from kernel.mtk import require
from . import PRIVATE, ubi
from .full.inputs import _entries, _file, _read
from .upgrade import inflate, memory

OTA = PRIVATE / "reference-500l-6.18.55/ota/Cyber500L_cpe_op618_1019-ota.bin"
MODULE_INDEX = PRIVATE / "reference-500l-6.18.55/modules/SHA256SUMS"

OTA_BYTES = 117367937
OTA_SHA256 = "d85c3078950e67a3023383bebd211183c3c622a312ca52c8416d6dc0ba406bf1"
MEMBER_BYTES = {
    "vendor_info": 275,
    "lk-verified.img": 774432,
    "boot-verified.img": 7491200,
    "root.squashfs": 113770496,
    "root_ro.sig": 3680,
}
LK_SHA256 = "fe10faba75ef2dc6d52d1b49df13b623b93c81c82d9a1a4b8699d348cb397b1b"
VENDOR_MARKERS = (
    b"PLATFORM=mt6890\n",
    b"SUBTARGET=evb6890v1_64_cpe\n",
    b"MD_LABEL=MOLY.NR15.R3.MD700.MP.V177.3_MT6890.EVB\n",
)

PAGE = pack.PAGE
KERNEL_ADDR = 0x40200000
BOOT_BYTES = 7491200
KERNEL_BYTES = 7379297
KERNEL_GZIP_SHA256 = "29edd5b7216c240794e97ea1e607a80ff5a17cc284fc6d66f10acf9bf1dac8e6"
IMAGE_BYTES = 19589128
IMAGE_SHA256 = "d898e962a1329c0569868f3f4a82681bee0171128a9a2d7a00f69e202fddad33"
DTB_BYTES = 102960
DTB_SHA256 = "6f56ac2b1efb4b606d37edcbd403b0dd3048b889705d8d4edff0e6cd32551471"
BOOT_ID = bytes.fromhex("72d3e1adb551503ff12503618b1205a7eec14fad")
BOOT_SIGNATURE_BYTES = 3712
BOOT_CMD = b"bootopt=64S3,32N2,64N2 "

ROOT_BYTES = 113770496
ROOT_CONTAINER_SHA256 = "eca79a7cdc9e71abc79840e93bf31ddfc78058cc2a350a71e796d79597568f2a"
ROOT_VOLUME_BYTES = 432 * ubi.LEB
ROOT_VOLUME_SHA256 = "7159f8f18bf4a4729c67a5f61a12933acfe77e83e7c30880aaf833f777a08b2e"
ROOT_PAYLOAD_BYTES = 109504096
ROOT_PAYLOAD_SHA256 = "ed5b30637b81893a803f7ebcc6fafdf152968f38cea67288396b976047fea2d8"
ROOT_BYTES_USED = 109504088
ROOT_IMAGE_SHA256 = "fd2460ead5c9a1eb7fb6df44580858b7dff4a1b41de13c72c7974b504247d3ad"
ROOT_SIGNATURE_BYTES = 3680
ROOT_SIGNATURE_SHA256 = "56b92e703465370c9100f42246dab705fb847825abcffcaafcec8e722c6e2965"

NATIVE_INDEX_SHA256 = "f68138db6165da195c2b8347ebdfa43b1c1a13e1c96386d2abed09578cb06b30"
LEGACY_INDEX_SHA256 = "f378c0e7b5364c960cdb075d39bbbb31e1b338e72ca21310ba525005007795d8"
INDEX_TARGET = b'content="0; URL=cgi-bin/luci/"'
INDEX_LINK = b'href="cgi-bin/luci/"'
PANEL_TEMPLATE = "usr/share/ucode/luci/template/rg500l/panel.ut"
PANEL_RESOURCES = "www/luci-static/resources/rg500l-panel"

RELEASE_FIELDS = {
    "ID": "OpenWrt",
    "RELEASE": "SNAPSHOT",
    "REVISION": "t750-main-port5-e4974473dbae",
    "TARGET": "gem6xxx/evb6890v1_64_cpe",
    "ARCH": "aarch64_cortex-a55_neon-vfpv4",
}
PACKAGE_COUNT = 509
COMPONENT_PACKAGES = (
    "ccci_mdinit", "ccci_fsd", "libccci",
    "mipc", "libql_mipc", "mipc-wan", "mipc_submonitor", "luci-proto-mipc",
    "luci-app-cmodem", "modem_tools", "medmcu",
    "ql-datacall", "ql-ril-service", "ql-netd", "mtk_netagent",
    "libmodemafectrl",
)
COMPONENT_FILES = {
    "ccci_mdinit": ("usr/bin/ccci_mdinit", "etc/init.d/3ccci_mdinit"),
    "ccci_fsd": ("usr/bin/ccci_fsd", "etc/init.d/2ccci_fsd"),
    "libccci": ("usr/lib/libccci.so",),
    "mipc": ("usr/lib/libmipc_msg.so",),
    "libql_mipc": ("usr/lib/libql_mipc.so",),
    "mipc-wan": ("usr/bin/mipc_wan_cli", "lib/netifd/proto/mipc.sh"),
    "mipc_submonitor": ("usr/bin/mipc_submonitor", "etc/init.d/mipc_submonitor.init"),
    "luci-proto-mipc": ("usr/lib/lua/luci/controller/admin/telephony.lua",
                        "usr/lib/lua/luci/view/admin_telephony/overview.htm"),
    "luci-app-cmodem": ("usr/share/luci/menu.d/luci-app-cmodem.json",
                        "www/luci-static/resources/view/modem/cmodem-home.js",
                        "etc/init.d/cmodem-smsd"),
    "modem_tools": ("bin/modem_status", "bin/modem_webapi", "bin/cmodem_sms_api",
                    "etc/init.d/modem-webapi", "etc/init.d/cmodem-sms-api"),
    "medmcu": (),
    "ql-datacall": ("usr/bin/ql_datacall", "usr/bin/ql_datacall.bin",
                    "usr/lib/ql_datacall_compat.so"),
    "ql-ril-service": ("usr/bin/ql_ril_service", "usr/lib/libqlril.so",
                       "etc/init.d/ql_ril_service"),
    "ql-netd": ("usr/bin/ql_netd", "usr/lib/libqlnet.so",
                "lib/netifd/proto/ql_datacall.sh"),
    "mtk_netagent": ("usr/bin/mtk_netagent", "usr/bin/mtk_act_data_call",
                     "etc/init.d/mtk_netagent"),
    "libmodemafectrl": ("usr/bin/libmodem-afe-ctrl-server-bin",
                        "usr/lib/libmodemafectrl.so", "usr/include/modem_afe_ctrl.h",
                        "etc/init.d/libmodem_afe_service"),
}
MODULE_DIR = "lib/modules/6.18.55"
MODULE_COUNT = 177
MAX_INSTALLED = 1 << 20
MAX_RELEASE = 4096
MAX_INDEX = 4096


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path=OTA):
    """Read the fixed OTA exactly once, without following links or writing."""
    path = Path(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise ValueError(f"missing fixed 500L OTA: {path}") from None
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not stat.S_ISLNK(info.st_mode), f"unsafe fixed OTA: {path.name}")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        actual = os.fstat(stream.fileno())
        require(os.path.samestat(info, actual) and actual.st_size == OTA_BYTES,
                f"changed fixed OTA: {path.name}")
        data = stream.read(OTA_BYTES + 1)
    require(len(data) == OTA_BYTES, f"truncated fixed OTA: {path.name}")
    return data


def archive(data, expected: Mapping[str, int] = MEMBER_BYTES):
    """Return the unique regular members after a strict gzip+tar envelope check."""
    require(type(data) is bytes, "invalid OTA data")
    require(isinstance(expected, Mapping) and expected, "invalid member map")
    for name, size in expected.items():
        require(type(name) is str and type(size) is int and size > 0, "invalid member map")
    limit = sum(expected.values()) + (len(expected) + 4) * 512 + (1 << 16)
    stream = zlib.decompressobj(31)
    try:
        raw = stream.decompress(data, limit + 1)
    except zlib.error:
        raise ValueError("OTA is not a gzip stream") from None
    require(stream.eof and not stream.unused_data and len(raw) <= limit,
            "invalid gzip envelope")
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
            infos = tar.getmembers()
            names = [info.name for info in infos]
            require(len(set(names)) == len(names), "duplicate OTA member")
            require(len(names) == len(expected), "unexpected OTA member count")
            require(set(names) == set(expected), "unexpected OTA member names")
            values = {}
            for info in infos:
                require(info.isreg() and not info.issym() and not info.islnk(),
                        f"not a regular OTA member: {info.name}")
                require(info.size == expected[info.name], f"wrong OTA member size: {info.name}")
                stream = tar.extractfile(info)
                require(stream is not None, f"unreadable OTA member: {info.name}")
                value = stream.read(expected[info.name] + 1)
                require(len(value) == expected[info.name], f"short OTA member: {info.name}")
                values[info.name] = value
            require(tar.offset <= len(raw) and not any(raw[tar.offset:]),
                    "trailing OTA archive data")
    except (tarfile.TarError, OSError, EOFError) as error:
        raise ValueError("invalid OTA tar archive") from error
    return values


def _boot(boot):
    """Check the Android v2 envelope, payload, image and factory signature."""
    require(type(boot) is bytes and len(boot) == BOOT_BYTES, "unexpected boot size")
    require(boot[:8] == b"ANDROID!", "wrong Android boot magic")
    fields = struct.unpack_from("<10I", boot, 8)
    require(fields == (KERNEL_BYTES, KERNEL_ADDR, 0, 0x41000000, 0, 0x40f00000,
                       0x42f00000, PAGE, 2, 0x20000), "unexpected Android v2 header")
    require(boot[48:64] == b"mt6890".ljust(16, b"\0"), "wrong boot board name")
    require(boot[64:576] == BOOT_CMD.ljust(512, b"\0"), "wrong boot command line")
    require(boot[576:608] == BOOT_ID + b"\0" * 12, "wrong Android boot id")
    require(boot[608:1632] == b"\0" * 1024, "unexpected extra command line")
    require(struct.unpack_from("<IQIIQ", boot, 1632) ==
            (0, 0, 1660, DTB_BYTES + 64, 0x41f00000), "unexpected boot DT header")
    kernel = boot[PAGE:PAGE + KERNEL_BYTES]
    table_start = PAGE + mtk.align(KERNEL_BYTES, PAGE)
    require(not any(boot[PAGE + KERNEL_BYTES:table_start]), "dirty boot kernel padding")
    dtb = mtk.boot_tree(boot)
    require(len(dtb) == DTB_BYTES and _digest(dtb) == DTB_SHA256, "unexpected boot tree")
    header, payload = pack.unsigned(kernel, dtb, kernel_addr=KERNEL_ADDR)
    require(boot[:PAGE] == header, "Android v2 header does not reproduce")
    require(boot[PAGE:PAGE + len(payload)] == payload, "boot payload does not reproduce")
    signature = boot[PAGE + len(payload):]
    require(len(signature) == BOOT_SIGNATURE_BYTES, "unexpected boot signature length")
    mtk.check_013424_pair(signature, payload, header)
    image = inflate(kernel, IMAGE_BYTES)
    require(len(image) == IMAGE_BYTES and image[56:60] == b"ARM\x64",
            "unexpected ARM64 Image")
    require(_digest(image) == IMAGE_SHA256, "unexpected ARM64 Image digest")
    require(_digest(kernel) == KERNEL_GZIP_SHA256, "unexpected kernel gzip digest")
    return {
        "bytes": len(boot),
        "kernel_bytes": KERNEL_BYTES,
        "kernel_addr": KERNEL_ADDR,
        "ramdisk_bytes": 0,
        "ramdisk_addr": 0x41000000,
        "second_bytes": 0,
        "second_addr": 0x40f00000,
        "tags_addr": 0x42f00000,
        "page_size": PAGE,
        "header_version": 2,
        "os_version": 0x20000,
        "name": "mt6890",
        "cmdline": BOOT_CMD.decode().rstrip(),
        "boot_id": BOOT_ID.hex(),
        "header_size": 1660,
        "recovery_dtbo_size": 0,
        "recovery_dtbo_offset": 0,
        "dtb_bytes": DTB_BYTES,
        "dtb_addr": 0x41f00000,
        "dtb_sha256": DTB_SHA256,
        "kernel_gzip_sha256": KERNEL_GZIP_SHA256,
        "image_bytes": IMAGE_BYTES,
        "image_sha256": IMAGE_SHA256,
        "signature_bytes": len(signature),
    }


def _root(container, signature):
    """Check the UBI container, signed logical volume and SquashFS payload."""
    require(type(container) is bytes and len(container) == ROOT_BYTES,
            "unexpected root container size")
    require(type(signature) is bytes and len(signature) == ROOT_SIGNATURE_BYTES
            and _digest(signature) == ROOT_SIGNATURE_SHA256,
            "unexpected root signature")
    require(_digest(container) == ROOT_CONTAINER_SHA256, "unexpected root container digest")
    volume = ubi.root_volume(container, fresh=True)
    require(len(volume) == ROOT_VOLUME_BYTES and _digest(volume) == ROOT_VOLUME_SHA256,
            "unexpected logical root volume")
    payload = ubi.payload(volume)
    require(len(payload) == ROOT_PAYLOAD_BYTES and _digest(payload) == ROOT_PAYLOAD_SHA256,
            "unexpected signed SquashFS payload")
    used = struct.unpack_from("<Q", payload, 40)[0]
    require(used == ROOT_BYTES_USED, "unexpected SquashFS bytes_used")
    require(_digest(payload[:used]) == ROOT_IMAGE_SHA256, "unexpected SquashFS digest")
    mtk.check_013424_pair(signature, payload, b"")
    return {
        "container_bytes": len(container),
        "container_sha256": ROOT_CONTAINER_SHA256,
        "volume_bytes": len(volume),
        "volume_sha256": ROOT_VOLUME_SHA256,
        "lebs": len(volume) // ubi.LEB,
        "payload_bytes": len(payload),
        "payload_sha256": ROOT_PAYLOAD_SHA256,
        "bytes_used": used,
        "image_sha256": ROOT_IMAGE_SHA256,
        "signature_bytes": len(signature),
        "signature_sha256": ROOT_SIGNATURE_SHA256,
    }, payload, used


def check_boot(boot):
    """Public boot-only check, useful for negative tests without the full archive."""
    return _boot(boot)


def check_root(container, signature):
    """Public root-only check, useful for negative tests without the full archive."""
    return _root(container, signature)[0]


def module_index(path=MODULE_INDEX):
    """Read the fixed 177-module manifest used only as the expected digest list."""
    path = Path(path)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not stat.S_ISLNK(info.st_mode), f"unsafe module manifest: {path.name}")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        data = stream.read((1 << 20) + 1)
    require(0 < len(data) <= 1 << 20, f"invalid module manifest: {path.name}")
    entries = {}
    for line in data.decode("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (lib/modules/6\.18\.55/"
                             r"[A-Za-z0-9][A-Za-z0-9._+-]*\.ko)", line)
        require(match is not None and match[2] not in entries,
                "unexpected module manifest line")
        entries[match[2]] = match[1]
    require(len(entries) == MODULE_COUNT, "unexpected module manifest count")
    return entries


def _release(data):
    fields = {}
    for line in data.decode("ascii").splitlines():
        match = re.fullmatch(r"DISTRIB_([A-Z0-9_]+)='([^']*)'", line)
        require(match is not None and match[1] not in fields,
                "unexpected release fields")
        fields[match[1]] = match[2]
    require(all(fields.get(name) == value for name, value in RELEASE_FIELDS.items()),
            "wrong release fields")
    return fields


def _squash(squash, expected_modules):
    """Check the package rootfs and every module through one memfd."""
    paths = ["www/index.html", "etc/openwrt_release", "etc/openwrt_version",
             "lib/apk/db/installed", PANEL_TEMPLATE, PANEL_RESOURCES,
             "www/luci-static/resources/view/modem", MODULE_DIR,
             *(name for files in COMPONENT_FILES.values() for name in files)]
    with memory(squash) as fd:
        entries = _entries(fd, paths)
        require(PANEL_TEMPLATE not in entries, f"unexpected panel template: {PANEL_TEMPLATE}")
        require(PANEL_RESOURCES not in entries, f"unexpected panel resources: {PANEL_RESOURCES}")

        index = _read(fd, "www/index.html", MAX_INDEX)
        require(_digest(index) == NATIVE_INDEX_SHA256, "unexpected LuCI homepage")
        require(_digest(index) != LEGACY_INDEX_SHA256, "legacy panel homepage")
        require(INDEX_TARGET in index and INDEX_LINK in index,
                "homepage does not redirect to LuCI")

        release = _release(_read(fd, "etc/openwrt_release", MAX_RELEASE))
        version = _read(fd, "etc/openwrt_version", 64)
        require(version == b"t750-main-port5-e4974473dbae\n", "wrong OpenWrt version")

        installed = _read(fd, "lib/apk/db/installed", MAX_INSTALLED).decode(
            "utf-8", "surrogateescape")
        packages = re.findall(r"^P:(\S+)$", installed, re.M)
        require(len(packages) == PACKAGE_COUNT and len(set(packages)) == PACKAGE_COUNT,
                "unexpected package record count")
        require(all(name in packages for name in COMPONENT_PACKAGES),
                "missing package component")
        for name, files in COMPONENT_FILES.items():
            for path in files:
                _file(entries, path)
        require(entries["www/luci-static/resources/view/modem"][0][0] == "d",
                "missing CModem views")

        builtin = {MODULE_DIR + "/modules.builtin",
                   MODULE_DIR + "/modules.builtin.modinfo"}
        actual = {name for name in entries if name.startswith(MODULE_DIR + "/")}
        require(actual == set(expected_modules) | builtin, "unexpected module file set")
        total = 0
        for name, digest in expected_modules.items():
            size = _file(entries, name)
            value = _read(fd, name, size)
            require(len(value) == size and _digest(value) == digest,
                    f"unexpected module digest: {name}")
            total += size

    return {
        "homepage": {"bytes": len(index), "sha256": NATIVE_INDEX_SHA256,
                     "target": "cgi-bin/luci/"},
        "release": {f"DISTRIB_{name}": value for name, value in release.items()},
        "version": version.decode().strip(),
        "packages": {"count": len(packages), "components": list(COMPONENT_PACKAGES)},
        "panel": False,
        "modem_views": True,
    }, {
        "count": len(expected_modules),
        "bytes": total,
        "manifest_sha256": hashlib.sha256(
            "".join(f"{digest}  {name}\n" for name, digest in expected_modules.items())
            .encode()).hexdigest(),
    }


@dataclass(frozen=True)
class Release:
    """Verified original members plus the signed SquashFS payload."""
    members: dict
    squash: bytes
    bytes_used: int
    report: dict

    @property
    def boot(self):
        return self.members["boot-verified.img"]

    @property
    def container(self):
        return self.members["root.squashfs"]

    @property
    def signature(self):
        return self.members["root_ro.sig"]

    @property
    def image(self):
        return self.squash[:self.bytes_used]


def inspect(path=OTA):
    """Authenticate the fixed OTA and return reusable original bytes."""
    data = read(path)
    require(_digest(data) == OTA_SHA256, "unexpected fixed OTA digest")
    members = archive(data)
    require(_digest(members["lk-verified.img"]) == LK_SHA256, "unexpected LK image")
    require(all(marker in members["vendor_info"] for marker in VENDOR_MARKERS),
            "unexpected modem vendor info")
    boot = _boot(members["boot-verified.img"])
    root, squash, used = _root(members["root.squashfs"], members["root_ro.sig"])
    rootfs, modules = _squash(squash, module_index())
    report = {
        "ota": {
            "bytes": len(data),
            "sha256": OTA_SHA256,
            "members": {name: {"bytes": len(value), "sha256": _digest(value)}
                        for name, value in members.items()},
        },
        "boot": boot,
        "root": root,
        "rootfs": rootfs,
        "modules": modules,
    }
    return Release(members, squash, used, report)


def verify(path=OTA):
    """Verify the fixed package and return its report.  This never writes."""
    return inspect(path).report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("verify", help="verify the fixed OTA without writing")
    command.add_argument("package", nargs="?", type=Path, default=OTA)
    arguments = parser.parse_args(argv)
    print(json.dumps(verify(arguments.package), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
