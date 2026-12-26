"""Reproducible source-only archive, independent of Git and private build inputs."""
import argparse
import os
import tempfile
import gzip
import hashlib
from pathlib import Path
import tarfile

ROOT = Path(__file__).resolve().parents[1]
NAME = "rg500l-linux-6.18.67"

# Public top-level files and source subtrees. Never walk work/, private/ or dist/.
DOCUMENTS = (
    ".gitignore", "COPYING", "Makefile", "AGENTS.md", "README.md", "ROADMAP.md", "DESIGN.md",
    "firmware/COMPARISON.md", "firmware/EL2_FAILURE.md", "firmware/INSTALL.md",
    "firmware/RECOVERY.md", "firmware/QEMU.md", ".githooks/pre-commit",
)
SOURCE_PATTERNS = {
    "LICENSES": "*",
    "kernel": """
        *.py *.dts *.dtsi *.h inputs.sha256
        clock/*.[ch] patches/*.patch src/**/*.[ch] src/**/Kconfig src/**/Makefile
    """,
    "firmware": """
        *.py *.sh config adb/*.sh full/spflash.py history/*.md
        experiments/med-pit-credit.patch experiments/med-rails.patch experiments/med_peer.py experiments/med_peer_kernel.py
        pmif/*.[ch] pmif/*.py pmif/*.init pmif/Makefile
        nand/*.[ch] nand/01_rg500l_ab nand/01_rg500l_peer nand/persistboot-peer.patch nand/persistboot-med.patch
        sim/*.py sim/*.[ch] sim/*.sh sim/*-check sim/cycle-cache.patch
        target/*.mk target/*.sh target/*.diff target/*.patch target/config-6.18
        target/base-files/etc/board.d/02_network
    """,
    "firmware/files": """
        etc/config/rg_ports etc/config/rg_panel etc/config/ttyd etc/config/librespeed-go etc/hotplug.d/*/90-rg-controls
        etc/init.d/rg-status etc/init.d/rg-usb etc/init.d/rg-usb-at etc/init.d/rg-panel
        etc/init.d/rg-identity etc/init.d/rg-ab
        etc/rc.button/power etc/rc.button/reset etc/rc.button/wps etc/rg-led-status
        etc/uci-defaults/98-rg500l etc/uci-defaults/99-rg500l-ppe etc/uci-defaults/99-rg500l-upnp
        etc/uci-defaults/99-rg500l-webui lib/preinit/05_set_preinit_iface
        lib/rg500l/download-check lib/rg500l/config.sh lib/rg500l/usb-management-only lib/upgrade/platform.sh
        etc/hotplug.d/ntp/91-rg-schedule etc/init.d/rg-schedule usr/libexec/rg-schedule
        usr/libexec/rg-usb-at usr/libexec/rpcd/rgusb usr/libexec/rg-panel usr/sbin/rg-ports
    """,
    "firmware/packages": """
        */Makefile */*.c rg500l-modem/telemetry.h */files/etc/config/rg500l
        */files/etc/init.d/rg-history */files/etc/init.d/rg-modem
        */files/lib/netifd/proto/*.sh */files/lib/upgrade/keep.d/rg500l
        */files/usr/share/luci/menu.d/*.json */files/usr/share/rpcd/acl.d/*.json
        */files/www/luci-static/resources/**/*.js
    """,
    "firmware/packages/rg500l-modem/files/etc/uci-defaults": "99-rg500l-stats 99-rg500l-pio 99-rg500l-lan-slaac 99-rg500l-quota",
    "firmware/packages/rg500l-modem/files/usr/libexec/rg500l":
        "history history.awk modem mount power quota radio reselect rf sensors session",
    "firmware/packages/rg500l-modem/files/etc/config": "rg_cell_schedule",
    "firmware/packages/rg500l-modem/files/usr/share/ucode/rg500l": "*.uc",
    "firmware/packages/rg500l-modem/files/usr/libexec/rpcd":
        "rg500l rg500l.mobile rgboard rgstats",
    "firmware/packages/luci-app-rg500l/files/usr/libexec/rpcd": "rgslots rgmodule",
    "firmware/packages/rg500l-webui": """
        API.md LICENSE* NOTICE* home-index.uc legacy-index.sh ap/ap-status-export ap/ap-wifi-control ap/ap-wifi-control.init files/usr/libexec/rpcd/rgapwifi
        files/www/cgi-bin/rg500l-hostname files/usr/share/rg500l-webui/uhttpd.json
        files/etc/config/rg_ap_status files/lib/upgrade/keep.d/rg-ap-wifi files/usr/libexec/ap-status-receive files/usr/share/rpcd/ucode/luci.apstatus
        files/usr/share/ucode/luci/controller/*.uc files/usr/share/ucode/rg500l/*.uc
        frontend/LICENSE* frontend/NOTICE* frontend/*.md frontend/*.json frontend/*.ts frontend/*.html
        frontend/src/**/* frontend/public/**/* frontend/scripts/* frontend/licenses/**/* frontend/tests/*.ts
    """,
    "firmware/packages/rg500l-ratelimit/files": """
        etc/config/rg_ratelimit etc/init.d/rg-ratelimit etc/hotplug.d/iface/93-rg-ratelimit
        usr/libexec/rg500l/ratelimit usr/libexec/rpcd/rg500l.ratelimit usr/share/ucode/rg500l/rate*.uc
    """,
    "tests": "*.py *.c *.h *.S *.mjs carrier-detail.json",
}
LOCAL_PARTS = {"work", "private", "dist", "__pycache__", "node_modules"}
LOCAL_SUFFIXES = {
    ".apk", ".bin", ".img", ".ipk", ".key", ".ko", ".log", ".o", ".pcap",
    ".pcapng", ".pem", ".pfx", ".p12", ".pyc", ".sig", ".squashfs", ".ubi",
}


def selected():
    names = set(DOCUMENTS)
    for directory, patterns in SOURCE_PATTERNS.items():
        for pattern in patterns.split():
            for path in (ROOT / directory).glob(pattern):
                relative = path.relative_to(ROOT)
                if (any(part.startswith(".") or part in LOCAL_PARTS for part in relative.parts)
                        or path.suffix.lower() in LOCAL_SUFFIXES or path.is_dir()):
                    continue
                names.add(relative.as_posix())
    # The private SF Symbols artwork shares a source directory with MIT assets.
    names.discard("firmware/packages/rg500l-webui/frontend/src/assets/symbols.json")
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
            header = fp.readline(128)
            if header.startswith(b"\x7fELF") or b"\0" in header:
                raise ValueError("compiled binary in source tree: " + name)
            if header.startswith(b"-----BEGIN ") and b"PRIVATE KEY-----" in header:
                raise ValueError("private key in source tree: " + name)
            fp.seek(0)
            result[name] = hashlib.file_digest(fp, "sha256").hexdigest()
    return result


def pack(directory):
    sources = manifest()
    directory.mkdir(exist_ok=True, parents=True)
    out = directory / (NAME+'-source.tar.gz')
    checksum = out.with_name(out.name + ".sha256")
    if os.path.lexists(out) or os.path.lexists(checksum):
        raise FileExistsError("Choose a new SOURCE_OUT directory: " + str(directory))
    with tempfile.TemporaryDirectory(dir=directory) as tmpdir:
        tmp = Path(tmpdir) / out.name
        _archive(tmp, sources)
        receipt = Path(tmpdir) / checksum.name
        receipt.write_text(f'{digest(tmp)}  {out.name}\n')
        os.link(tmp, out)
        try:
            os.link(receipt, checksum)
        except OSError:
            out.unlink()
            raise
    print(f'{len(sources)} source entries verified: {out}')


def _archive(tmp, sources):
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


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT/"dist")
    try:
        pack(parser.parse_args().output)
    except (ValueError, OSError) as error:
        parser.error(str(error))
