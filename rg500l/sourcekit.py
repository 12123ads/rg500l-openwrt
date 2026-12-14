"""Source-only distribution for the RG500L reference build. No work trees or vendor keys."""
from pathlib import Path
import hashlib
import os
import gzip
import tarfile

from . import ROOT

NAME = "rg500l-openwrt-23.05.3"
TOP = """
.gitignore Makefile README.md config/inputs.json
docs/BUILD.md docs/FLASH.md docs/MAINLINE.md
kernel/README.md kernel/check_5g.py kernel/check_ports.py kernel/pack.py kernel/trial.py
kernel/configure.sh kernel/env.sh kernel/image.sh kernel/packages.sh kernel/prepare.sh kernel/qemu.sh kernel/ramfs.sh
kernel/init.c kernel/mt6890-usb.h kernel/rg500l.dts tests/test_kernel_5g.py
kernel/files/dial kernel/files/forward kernel/files/modem kernel/files/ports kernel/files/report kernel/files/storage kernel/files/usb
kernel/files/etc/config/network kernel/files/etc/config/rg kernel/files/etc/group kernel/files/etc/inittab
kernel/files/etc/passwd kernel/files/etc/rc.d/S10kernelcheck
mainline/accept.py mainline/check_elf.py mainline/compile.sh mainline/device mainline/feeds.buildinfo
mainline/files/etc/init.d/rg500l_trial mainline/files/etc/init.d/switch_otg_daemon mainline/files/etc/init.d/zmtk_boot_done
mainline/files/etc/rc.d/S01rg500l_trial mainline/files/etc/uci-defaults/14_rg500l mainline/files/lib/rg500l/sim.sh
mainline/image.py mainline/inputs.sha256 mainline/install.sh mainline/keys/openwrt-snapshots.pub
mainline/mt6890.config mainline/mt6890.mk mainline/packages mainline/packages.mk mainline/prepare.py
mainline/revision mainline/target.mk mainline/target.patch mainline/trial.py
mainline/test-call.sh mainline/test-network.sh mainline/upstream-settings.json mainline/upstream.py mainline/verify.py tests/test_mainline.py
files/phy13/zmtk_boot_done
rg500l/__init__.py rg500l/board.py rg500l/current.py rg500l/devicecheck.py rg500l/editable.py
rg500l/firmware.py rg500l/layout.py rg500l/mtk.py rg500l/phy13.py
rg500l/phy13_boot.py rg500l/phy13_root.py rg500l/release.py rg500l/rootfs.py
rg500l/sourcekit.py rg500l/userspace.py rg500l/vendor.py rg500l/fixed.py rg500l/matched.py port/mt6890/running.json
port/mt6890.patch port/rg500l.config port/rg500l.mk port/mt6890.mk
port/mt6890/target.mk port/mt6890/sgmii.inc port/mt6890/boot-v2.json
scripts/check-local.sh scripts/compile.sh scripts/host.sh scripts/preflight.sh scripts/smoke.sh scripts/upstream.py
tests/__init__.py tests/test_current.py tests/test_firmware.py tests/test_matched.py
""".split()


def selected():
    # Upstream distribution file list excludes generated .config, private keys, feeds and tools.
    names = set(TOP)
    # Explicit list keeps all private inputs, keys and simulation files out.
    names.update('recovery/'+s for s in """README.md build.sh pack.py qemu-linux.sh qemu.py
                 test.py handoff.py uboot.sh tools.json flash.c http.c index.html init.c rescue.h
                 board/Makefile board/Kconfig board/target board/rg500l_defconfig
                 board/rg500l.c board/rg500l.h""".split())
    # Include board sources only. Generated images, logs and SDK stay in work/.
    for pattern in ("src/**/*.c", "src/**/*.h", "src/**/Makefile", "src/**/Kconfig",
                    "clock/*.c", "clock/*.h", "patches/*.patch"):
        for path in (ROOT / "kernel").glob(pattern):
            names.add(path.relative_to(ROOT).as_posix())
    # Only the recipes, package sources, board files and license notices
    # needed by this port are kept locally. The build fetches the base tree.
    names.update(("openwrt/Makefile", "openwrt/COPYING", "openwrt/include/rg-local.mk"))
    for subdir in ("LICENSES", "package", "target/linux/gem6xxx", "sources"):
        for f in (ROOT / "openwrt" / subdir).rglob("*"):
            if f.is_symlink() or f.is_file():
                names.add(f.relative_to(ROOT).as_posix())
    return sorted(names)


def digest(path):
    if path.is_symlink():
        return hashlib.sha256(os.fsencode(path.readlink())).hexdigest()
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def manifest():
    result = {}
    for name in selected():
        p = ROOT/name
        if (Path(name).is_absolute() or '..' in Path(name).parts or
                not p.resolve().is_relative_to(ROOT) or not (p.is_file() or p.is_symlink())):
            raise ValueError('unsafe or missing source: '+name)
        if p.is_symlink() and p.readlink().is_absolute():
            raise ValueError('absolute link: '+name)
        if not p.is_symlink():
            with p.open("rb") as fp:
                if fp.read(4) == b"\x7fELF":
                    raise ValueError("compiled binary in source tree: "+name)
            if p.suffix in (".pem", ".key", ".ipk", ".img", ".ko", ".ubi", ".pyc"):
                raise ValueError("unexpected non-source input: "+name)
        result[name] = digest(p)
    return result


def pack(directory, sources=None):
    if sources is None:
        sources = manifest()
    directory.mkdir(exist_ok=True, parents=True)
    out = directory / (NAME+'-source.tar.gz')
    tmp = out.with_name(out.name+'.tmp')
    def clean(info):
        info.uid = info.gid = 0
        info.uname = info.gname = ''
        info.mtime = 1711152000
        info.mode = 0o777 if info.issym() else (0o755 if info.mode & 0o111 else 0o644)
        info.pax_headers.clear()
        return info
    with tmp.open("wb") as out_file, gzip.GzipFile(
            filename="", mode="wb", compresslevel=5, fileobj=out_file, mtime=0) as gz, \
            tarfile.open(fileobj=gz, mode="w") as archive:
        for name in sources:
            archive.add(ROOT/name, arcname=NAME+'/'+name, recursive=False, filter=clean)
    with tarfile.open(tmp,'r:gz') as archive:
        seen = {}
        for m in archive:
            name = m.name.removeprefix(NAME+'/')
            if m.issym():
                h = hashlib.sha256(os.fsencode(m.linkname)).hexdigest()
            else:
                with archive.extractfile(m) as f:
                    h = hashlib.file_digest(f,'sha256').hexdigest()
            seen[name] = h
        if seen != sources:
            raise ValueError("source archive content mismatch")
    tmp.replace(out)
    out.with_name(out.name+'.sha256').write_text(f'{digest(out)}  {out.name}\n')
    print(f'{len(sources)} source entries verified: {out}')


if __name__ == '__main__':
    pack(ROOT/'dist')
