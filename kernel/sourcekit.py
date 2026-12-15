"""Reproducible source-only archive, independent of Git and private build inputs."""
import gzip
import hashlib
from pathlib import Path
import tarfile

ROOT = Path(__file__).resolve().parents[1]
NAME = "rg500l-linux-6.18.67"

# Keep explicit inputs grouped by directory. Never walk the whole checkout.
TOP = """
.gitignore
COPYING
Makefile
README.md
ROADMAP.md

firmware/HEALTH.md
firmware/INSTALL.md
firmware/MIGRATE.md
firmware/PERSISTENCE.md
firmware/README.md
firmware/SOAK.md
firmware/UPGRADE.md
firmware/UPGRADE_SIM.md
firmware/__init__.py
firmware/aonly.py
firmware/backup.py
firmware/bench.py
firmware/board.sh
firmware/check.py
firmware/config
firmware/disk.py
firmware/early.c
firmware/exercise.py
firmware/feed.py
firmware/health.py
firmware/identity.py
firmware/image.py
firmware/install.py
firmware/live.py
firmware/migrate.py
firmware/mtdpolicy.py
firmware/nandprobe.py
firmware/nfitrial.py
firmware/persistcheck.py
firmware/persistimage.py
firmware/persisttrial.py
firmware/persistusb.py
firmware/prepare.py
firmware/resident.py
firmware/residentaccept.py
firmware/residentcell.py
firmware/residentstate.py
firmware/residentupgrade.py
firmware/residentusb.py
firmware/returnb.py
firmware/root.py
firmware/soak.py
firmware/split.py
firmware/stage.py
firmware/trial.py
firmware/ubi.py
firmware/ubiprobe.py
firmware/ubitrial.py
firmware/upgrade.py
firmware/upgrade_sim.py
firmware/vendor.py

firmware/files/etc/init.d/rg-status
firmware/files/etc/init.d/rg-usb
firmware/files/etc/rg500l-trial
firmware/files/etc/uci-defaults/98-rg500l
firmware/files/lib/preinit/01_rg500l_trial
firmware/files/lib/preinit/05_set_preinit_iface
firmware/files/lib/upgrade/platform.sh

firmware/nand/01_rg500l_resident
firmware/nand/confirm.c
firmware/nand/mt6880-pio.patch
firmware/nand/mt6880-resident.patch
firmware/nand/mt6880-ubi.patch
firmware/nand/persistboot.c
firmware/nand/probe.c
firmware/nand/returnb.c
firmware/nand/ubiprobe.c

firmware/packages/luci-app-rg500l/Makefile
firmware/packages/luci-app-rg500l/files/usr/share/luci/menu.d/luci-app-rg500l.json
firmware/packages/luci-app-rg500l/files/usr/share/rpcd/acl.d/rg500l-upgrade.json
firmware/packages/luci-app-rg500l/files/www/luci-static/resources/protocol/rg500l.js
firmware/packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/status.js
firmware/packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/upgrade.js

firmware/packages/rg500l-modem/Makefile
firmware/packages/rg500l-modem/files/etc/init.d/rg-modem
firmware/packages/rg500l-modem/files/lib/netifd/proto/rg500l.sh
firmware/packages/rg500l-modem/files/usr/libexec/rg500l/modem
firmware/packages/rg500l-modem/files/usr/libexec/rg500l/mount
firmware/packages/rg500l-modem/files/usr/libexec/rg500l/radio
firmware/packages/rg500l-modem/files/usr/libexec/rg500l/session
firmware/packages/rg500l-modem/files/usr/libexec/rpcd/rg500l
firmware/packages/rg500l-modem/files/usr/share/rpcd/acl.d/rg500l.json

firmware/sim/common.h
firmware/sim/init.c
firmware/sim/medium.h
firmware/sim/migration.py
firmware/sim/persistent.c
firmware/sim/persistent.py
firmware/sim/prepare.sh
firmware/sim/replay.c
firmware/sim/replay.py
firmware/sim/test.sh

firmware/target/base-files/etc/board.d/02_network
firmware/target/config-6.18
firmware/target/mt6890.mk
firmware/target/ppe-api.diff
firmware/target/prepare-network.sh
firmware/target/prepare.mk
firmware/target/target.mk

kernel/README.md
kernel/ab256.dtsi
kernel/check_5g.py
kernel/check_ports.py
kernel/configure.sh
kernel/device
kernel/env.sh
kernel/fetch.py
kernel/image.sh
kernel/init.c
kernel/inputs.sha256
kernel/mt6890-usb.h
kernel/mt6890.dtsi
kernel/mtk.py
kernel/openwrt-snapshots.pub
kernel/pack.py
kernel/packages.sh
kernel/phy13.dtsi
kernel/prepare.sh
kernel/qemu.sh
kernel/ramfs.sh
kernel/rg500l.dts
kernel/sourcekit.py
kernel/trial.py

kernel/files/dial
kernel/files/etc/config/network
kernel/files/etc/config/rg
kernel/files/etc/group
kernel/files/etc/inittab
kernel/files/etc/passwd
kernel/files/etc/rc.d/S10kernelcheck
kernel/files/forward
kernel/files/modem
kernel/files/ports
kernel/files/report
kernel/files/storage
kernel/files/usb

tests/__init__.py
tests/test_aonly.py
tests/test_bench.py
tests/test_boot.py
tests/test_firmware_native.py
tests/test_health.py
tests/test_install.py
tests/test_kernel_5g.py
tests/test_migrate.py
tests/test_modem.py
tests/test_nand_driver.py
tests/test_nand_ubi.py
tests/test_nandprobe.py
tests/test_persistboot_init.py
tests/test_persistcheck.py
tests/test_persistent.py
tests/test_persisttrial.py
tests/test_persistusb.py
tests/test_resident.py
tests/test_residentupgrade.py
tests/test_residentusb.py
tests/test_returnb.py
tests/test_returnb_host.py
tests/test_sim_migration.py
tests/test_soak.py
tests/test_trial.py
tests/test_ubiprobe.py
tests/test_ubiprobe_init.py
tests/test_ubitrial.py
tests/test_upgrade.py
tests/test_upgrade_sim.py
""".split()


def selected():
    names = set(TOP)
    for pattern in ("LICENSES/*", "kernel/src/**/*.c", "kernel/src/**/*.h",
                    "kernel/src/**/Makefile", "kernel/src/**/Kconfig",
                    "kernel/clock/*.c", "kernel/clock/*.h", "kernel/patches/*.patch"):
        for path in ROOT.glob(pattern):
            names.add(path.relative_to(ROOT).as_posix())
    return sorted(names)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def manifest():
    result = {}
    for name in selected():
        path = ROOT / name
        if path.resolve() != path or not path.is_file():
            raise ValueError("unsafe or missing source: " + name)
        with path.open("rb") as fp:
            if fp.read(4) == b"\x7fELF":
                raise ValueError("compiled binary in source tree: " + name)
        if path.suffix in (".pem", ".key", ".apk", ".img", ".ko", ".ubi", ".pyc"):
            raise ValueError("unexpected non-source input: " + name)
        result[name] = digest(path)
    return result


def pack(directory):
    sources = manifest()
    directory.mkdir(exist_ok=True, parents=True)
    out = directory / (NAME+'-source.tar.gz')
    tmp = out.with_name(out.name+'.tmp')
    def clean(info):
        info.uid = info.gid = 0
        info.uname = info.gname = ''
        info.mtime = 1711152000
        info.mode = 0o755 if info.mode & 0o111 else 0o644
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
            with archive.extractfile(m) as f:
                seen[name] = hashlib.file_digest(f, "sha256").hexdigest()
        if seen != sources:
            raise ValueError("source archive content mismatch")
    tmp.replace(out)
    out.with_name(out.name+'.sha256').write_text(f'{digest(out)}  {out.name}\n')
    print(f'{len(sources)} source entries verified: {out}')


if __name__ == '__main__':
    pack(ROOT/'dist')
