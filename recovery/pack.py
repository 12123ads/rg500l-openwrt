"""Build signed, board-specific offline images. Never opens a device."""
import argparse
import gzip
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

TOP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOP))
from rg500l import INPUTS, board, firmware, layout, mtk
from rg500l.rootfs import read_ubi, require

SRC = TOP / 'recovery'
WORK = TOP / 'work/uboot'
SDK = TOP / 'work/sdk/staging_dir'
OUT = TOP / 'dist/recovery'
BASE = Path(os.getenv('RG_INPUT', firmware.DEFAULT))
KEY = TOP / 'private/rg500l-recovery'
MAGIC = b'RG500L-EU/AB256\0'
USIGN = SDK / 'host/bin/usign'
ENTRY = 0x40080000
LIMIT = 0x41e00000


def keys():
    KEY.mkdir(exist_ok=True, parents=True, mode=0o700)
    priv, pub = KEY/'secret', KEY/'public'
    if not priv.exists() and not pub.exists():
        subprocess.run([USIGN, '-G', '-s', priv, '-p', pub, '-c', 'RG500L-EU'], check=True)
    require(priv.is_file() and pub.is_file() and not priv.stat().st_mode & 0o077, 'check recovery key pair / permissions')
    return priv, pub


def update(pkg):
    """Authenticate the inner MTK pair and pin board, kernel, geometry and destination."""
    require((pkg/layout.SCATTER).read_bytes() == layout.render(BASE/firmware.FACTORY/layout.SCATTER), 'AB256 only')
    approved = json.loads(INPUTS.read_text())
    require(firmware.digest(pkg/'boot-verified.img') == approved[str(firmware.OCPU/layout.SIGNED['boot'])],
            'unexpected kernel')
    root = (pkg/'root.squashfs').read_bytes()
    sig = (pkg/'root_ro.sig').read_bytes()
    require(len(sig) == 3680 and 0 < len(root) <= 32 << 20, 'invalid payload lengths')
    payload = firmware.squash_payload(root)
    mtk.check_pair(sig, payload, b'')
    check = WORK/'update.sqfs'
    check.write_bytes(payload)
    release = subprocess.check_output(['unsquashfs', '-cat', check, 'etc/openwrt_release'], text=True)
    require("DISTRIB_RELEASE='23.05.3'" in release and "DISTRIB_TARGET='gem6xxx/evb6890v1_64_cpe'" in release,
            'wrong OpenWrt release or target')
    msg = MAGIC + struct.pack('<I', len(root)) + sig + root
    secret, public = keys()
    body, detached = WORK/'body', WORK/'signature'
    body.write_bytes(msg)
    subprocess.run([USIGN, '-S', '-s', secret, '-m', body, '-x', detached, '-c', 'RG500L-EU'], check=True)
    subprocess.run([USIGN, '-V', '-p', public, '-m', body, '-x', detached], check=True)
    header = detached.read_bytes()
    require(len(header) < 256, 'usign length')
    file = OUT/'RG500L-AB256-A.rgu'
    file.write_bytes(header.ljust(256, b'\0') + msg)
    print(file, firmware.digest(file))


def initramfs():
    """newc with deterministic metadata, no host device nodes or secret keys."""
    archive = bytearray()
    ino = 0

    def add(name, mode, data=b'', major=0, minor=0):
        nonlocal ino
        ino += 1
        label = name.encode() + b'\0'
        fields = (ino, mode, 0, 0, 1, 0, len(data), 0, 0, major, minor, len(label), 0)
        archive.extend(b'070701' + b''.join(b'%08x' % f for f in fields) + label)
        archive.extend(bytes(-len(archive) % 4) + data)
        archive.extend(bytes(-len(archive) % 4))

    for d in 'dev lib proc sys tmp rom'.split():
        add(d, 0o040755)
    add('dev/console', 0o020600, major=5, minor=1)
    add('lib/ld-musl-aarch64.so.1', 0o120777, b'libc.so')
    # Extract only the pinned executables from the OCPU UBI, never from live data.
    original = BASE/firmware.OCPU/'root.squashfs'
    require(firmware.digest(original) == '1a336ef025c884a4c713df40ce25ffeed75084104c775b68ed644fbeefe1d535',
            'unknown OCPU root')
    sq = WORK/'ocpu.sqfs'
    sq.write_bytes(read_ubi(original.read_bytes()))
    for name, digest in json.loads((SRC/'tools.json').read_text()).items():
        data = subprocess.check_output(['unsquashfs', '-cat', sq, name])
        require(mtk.sha(data).hex() == digest, name)
        add(name if name.startswith('lib/') else Path(name).name, 0o100755, data)
    add('public', 0o100444, keys()[1].read_bytes())
    page = (SRC/'index.html').read_bytes()
    require(0 < len(page) < 16384, 'rescue page size')
    add('index.html', 0o100444, page)
    add('init', 0o100755, (WORK/'init').read_bytes())
    add('TRAILER!!!', 0)
    archive.extend(bytes(-len(archive) % 512))
    ram = gzip.compress(archive, mtime=0)
    (WORK/'rescue.cpio.gz').write_bytes(ram)
    return ram


def chain(kernel, ram):
    loader = bytearray((WORK/'rg/u-boot.bin').read_bytes())
    require(loader[56:60] == kernel[56:60] == b'ARMd' and
            struct.unpack_from('<Q', loader, 8)[0] == 0x80000, 'ARM64 load address')
    require(max(len(loader), struct.unpack_from('<Q', loader, 16)[0]) <= 0x100000 - 16, 'U-Boot too large')
    span = struct.unpack_from('<Q', kernel, 16)[0]
    require(0 < span < LIMIT - ENTRY, 'kernel runtime footprint')
    offset = mtk.align(max(span, 0x100000 + len(kernel)), 65536)
    require(ENTRY + offset + len(ram) < LIMIT, 'overlap with U-Boot stack')
    struct.pack_into('<Q', loader, 16, offset + len(ram))
    meta = struct.pack('<4sIII', b'RGB1', len(kernel), ENTRY + offset, len(ram))
    return (loader.ljust(0x100000 - 16, b'\0') + meta + kernel).ljust(offset, b'\0') + ram


def board_image(ram):
    original = firmware.template(BASE, 'boot')
    lk = firmware.template(BASE, 'lk')
    approved = json.loads(INPUTS.read_text())
    for name, raw in [('boot', original), ('lk', lk)]:
        require(mtk.sha(raw).hex() == approved[str(firmware.OCPU/layout.SIGNED[name])], name)
    board.check_current(original, lk)
    (header, _, pair), = mtk.segments(original, 'boot')
    table, kernel, _ = board.kernel_info(original, board.OCPU_CONFIG)
    raw = gzip.decompress(kernel)
    require(mtk.u32(header, 12) == ENTRY and mtk.u32(header, 32) == 0x42f00000, 'LK load map')
    payload = chain(raw, ram)
    gz = gzip.compress(payload, compresslevel=9, mtime=0)
    hdr = bytearray(header)
    struct.pack_into('<I', hdr, 8, len(gz))
    hdr[576:596] = board.boot_id(gz, table)
    data = gz.ljust(mtk.align(len(gz), 2048), b'\0') + table.ljust(mtk.align(len(table), 2048), b'\0')
    signed = bytes(hdr) + data + mtk.TestSigner(firmware.KEYS).sign_pair(pair, data, bytes(hdr))
    require(len(signed) < 32 << 20, 'boot_a size')
    (newhdr, newdata, _), = mtk.segments(signed, 'boot')
    check = gzip.decompress(newdata[:mtk.u32(newhdr, 8)])
    require(check == payload and check[0x100000:0x100000+len(raw)] == raw and check.endswith(ram)
            and mtk.boot_tree(signed) == mtk.boot_tree(original), 'embedded image verification')
    path = OUT/'boot_a-LAB-UNTESTED.img'
    path.write_bytes(signed)
    print(path, firmware.digest(path))


if __name__ == '__main__':
    os.umask(0o077)
    cli = argparse.ArgumentParser()
    cli.add_argument('--package', type=Path)
    cli.add_argument('--qemu', action='store_true')
    cli.add_argument('--board', action='store_true')
    args = cli.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    if args.package:
        update(args.package)
    if args.board or args.qemu:
        ram = initramfs()
        if args.board:
            board_image(ram)
        if args.qemu:
            test = (WORK/'linux-6.12.112/arch/arm64/boot/Image').read_bytes()
            (WORK/'qemu.Image').write_bytes(chain(test, ram))
