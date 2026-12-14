"""Create the RG500L root image, using only the read-only volume of each dump."""
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
from zlib import crc32

from . import ROOT

PAGE, PEB = 4096, 262144
LEB = PEB - 2 * PAGE
LAYOUT = 0x7fffefff
SOURCE = {
    'rootfs_a': 'ab6160e689cdeee93d42fadf9f352481dba7cb6bf86785d586053459be6eff81',
    'rootfs_b': 'e5f5d3b029b880158a1e4df4f41b257779ccc99486cf4a70239c3691478232c1',
    'boot_a': 'dc95b724c74fb8f44f53a227603b12f4d4febc37a731f6c7e0b28617bcbb9468',
}
def require(condition, message):
    if not condition:
        raise ValueError(message)


def run(*args):
    return subprocess.check_output(args, text=True)


def checked(path):
    data = path.read_bytes()
    require(sha256(data).hexdigest() == SOURCE[path.name], f'Unexpected source: {path}')
    return data


def check_crc(record):
    return (crc32(record[:-4]) ^ 0xffffffff) == int.from_bytes(record[-4:], 'big')


def read_ubi(data, *, fresh=False):
    """Accept the two known volume types only. Never import writable data."""
    require(len(data) % PEB == 0, 'Truncated PEB')
    blocks, tables = {}, {}
    for offset in range(0, len(data), PEB):
        ec = data[offset:offset+64]
        require(ec[:5] == b'UBI#\x01' and check_crc(ec)
                and struct.unpack_from('>II', ec, 16) == (PAGE, PAGE*2), f'EC at {offset}')
        vid = data[offset+PAGE:offset+PAGE+64]
        if not fresh and vid == b'\xff' * 64:
            continue
        require(vid[:6] == b'UBI!\x01\x01' and check_crc(vid), f'VID at {offset}')
        vol, number = struct.unpack_from('>II', vid, 8)
        if vol == 1 and not fresh:
            continue
        require(vol in (0, LAYOUT), f'Unexpected volume {vol}')
        target = blocks if vol == 0 else tables
        require(number not in target, f'Duplicate block {vol}/{number}')
        target[number] = data[offset+2*PAGE:offset+PEB]
    require(set(tables) == {0, 1} and tables[0][:128*172] == tables[1][:128*172],
            'UBI layout copies disagree')
    for idx, name in enumerate((b'rootfs', b'rootfs_data')):
        record = tables[0][idx*172:(idx+1)*172]
        size, align, pad, kind, updating, length = struct.unpack_from('>IIIBBH', record)
        require(check_crc(record) and (align, pad, kind, updating) == (1, 0, 1, 0)
                and record[16:16+length] == name, f'Bad volume record {name}')
        if idx == 0:
            require(set(blocks) == set(range(size)), 'Incomplete read-only rootfs')
        elif fresh:
            require(size == 5 and record[144] == 1, 'Missing rootfs_data autoresize')
    return b''.join(blocks[n] for n in range(len(blocks)))


def prune(root):
    database = root / "usr/lib/opkg"
    status = database / "status"
    records = status.read_text().strip().split("\n\n")
    by_name = {rec.splitlines()[0].split(": ", 1)[1]: rec for rec in records}
    require(len(by_name) == len(records), "ambiguous opkg database")
    remove = {n for n in by_name if n.startswith(("shadowsocks", "v2ray-", "xray-", "ruby", "libruby", "kmod-mt7")) or
              n in {"tuic-client", "trojan-plus", "haproxy", "chinadns-ng", "dns2socks", "microsocks"} or
              n in {"sing-box", "hysteria", "geoview", "naiveproxy", "lucky", "dnsproxy", "shadow-tls"} or
              re.fullmatch(r"luci-(app|i18n)-(homeproxy|lucky|openclash|passwall)(-zh-cn)?", n)}
    keep = by_name.keys() - remove
    require({"luci", "luci-app-webui", "ql-datacall", "led_controller", "mipc"} <= keep, "board packages")
    files = set()
    retained = set()
    info = database / "info"
    for name, record in by_name.items():
        listing = info / (name + ".list")
        if name in keep:
            depends = re.findall(r"^Depends: (.*)$", record, re.M)
            for line in depends:
                require(not (set(re.split(r"[, ]+", line)) & remove), "retained dependency: " + name)
        if listing.is_file():
            (files if name in remove else retained).update(listing.read_text().splitlines())
    for item in sorted(files-retained):
        require(item.startswith("/") and ".." not in Path(item).parts, "unsafe file list")
        path = root / item.lstrip("/")
        require(path.parent.resolve().is_relative_to(root), "unsafe symlink: " + item)
        if path.is_symlink() or path.is_file():
            path.unlink()
    for name in remove:
        for path in info.glob(name + ".*"):
            path.unlink()
    status.write_text("\n\n".join(r for n, r in by_name.items() if n in keep) + "\n\n")
    for link in (root / "etc/rc.d").iterdir():
        if link.is_symlink() and (not link.exists() or link.name.endswith(("auto_adapt", "wfa_dut", "sigma"))):
            link.unlink()
    return sorted(remove)


PLATFORM = ROOT / "openwrt/package/rg500l/platform/files"


def configure(root, compiled):
    """Install reviewed platform sources without touching local credentials."""
    etc = root / "etc"
    for path in (etc / "dropbear").glob("*_host_key"):
        path.unlink()
    for name in ("nginx.key", "nginx.cer"):
        (etc / "nginx" / name).unlink()
    from .userspace import platform_payload
    for rel, content in sorted(platform_payload(compiled, PLATFORM).items()):
        dest = root / rel
        require(not dest.is_symlink() and dest.parent.resolve().is_relative_to(root),
                "unsafe board destination: "+str(rel))
        require(dest.parent.is_dir(), "unknown base directory: "+str(rel))
        dest.write_bytes(content)
        # Git preserves executable bits only. Keep original modes on vendor files.
        if str(rel) in {"etc/uci-defaults/98-rg500l", "usr/sbin/rg500l-check",
                        "etc/board.d/01_leds", "etc/init.d/0mount_all", "etc/restart_usb.sh"}:
            dest.chmod(0o755)
    for name in ("ql_key_controller", "switch_otg_daemon", "led_ctrld.init", "mipc_wan.init"):
        require(any((etc/"rc.d").glob("S[0-9]*" + name)), name)
    return (etc/"openwrt_release").read_text()


def extract(squash, root):
    # Recreate the sole special inode through mksquashfs without host device access.
    subprocess.run(['unsquashfs', '-no-progress', '-strict-errors', '-d', root,
                    '-excludes', squash, 'dev/console'], check=True, umask=0,
                   stdout=subprocess.DEVNULL)


def modes(squash):
    listing = run('unsquashfs', '-lln', squash)
    return {name: mode for mode, name in re.findall(
        r'^(\S+\s+\S+)\s+.*?(squashfs-root.*)$', listing, re.M)}


def contents(root):
    result = {}
    for path in root.rglob('*'):
        if path.is_symlink():
            identity = str(path.readlink())
        elif path.is_file():
            identity = sha256(path.read_bytes()).hexdigest()
        else:
            identity = None
        result[str(path.relative_to(root))] = (path.lstat().st_mode, identity)
    return result


def pack(root, source, temp):
    """Rebuild a clean UBI and compare the unpacked result with the input tree."""
    squash = temp / 'root.sqfs'

    rebuilt = temp / 'compact.sqfs'
    epoch = struct.unpack_from('<I', source, 8)[0]
    run('mksquashfs', root, rebuilt, '-noappend', '-no-progress', '-all-root',
        '-no-xattrs', '-processors', '4', '-always-use-fragments', '-nopad', '-comp', 'xz', '-b', str(PEB), '-repro-time', str(epoch),
        '-p', 'dev/console c 600 0 0 5 1')
    payload = rebuilt.read_bytes()
    # OCPU and Backup both zero-fill the last SquashFS page before UBI FF padding.
    require(len(payload) == struct.unpack_from('<Q', payload, 40)[0], 'SquashFS length')
    packed = payload.ljust((len(payload) + PAGE - 1) // PAGE * PAGE, b'\0')
    rebuilt.write_bytes(packed)
    digest = sha256(payload).hexdigest()
    config = temp / 'volumes.ini'
    config.write_text(f"""[rootfs]
mode=ubi
vol_id=0
vol_type=dynamic
vol_name=rootfs
image={rebuilt}
vol_size={len(packed)}

[rootfs_data]
mode=ubi
vol_id=1
vol_type=dynamic
vol_name=rootfs_data
vol_size={5*LEB}
vol_flags=autoresize
""")
    image = temp / 'rootfs.unsigned.ubi'
    run('ubinize', '-p', str(PEB), '-m', str(PAGE), '-O', str(PAGE),
        '-Q', str(int(digest[:8], 16)), '-o', image, config)
    data = image.read_bytes()
    require(len(data) < 32 * 1024**2, 'UBI must stay below 32 MiB')
    recovered = read_ubi(data, fresh=True)
    require(recovered == packed.ljust(len(recovered), b'\xff'), 'UBI round-trip failed')
    squash.write_bytes(recovered)
    verify = temp / 'check'
    extract(squash, verify)
    require(contents(root) == contents(verify), 'SquashFS content or mode changed')
    return data, packed[:(len(payload) + 15) // 16 * 16], digest


def build(backup, output, temp, compiled, edits=None, *, finalize=None):
    boot = checked(backup / 'boot_a')
    require(b'cyber,rg500l-eu-aa\0' in boot and b'5g_evb_wifi_mesh\0' in boot,
            'Board ID or status LED missing')
    source = read_ubi(checked(backup / 'rootfs_a'))
    require(source == read_ubi(checked(backup / 'rootfs_b')), 'A/B read-only mismatch')
    squash = temp / 'root.sqfs'
    squash.write_bytes(source)
    root = temp / 'root'
    original_modes = modes(squash)
    extract(squash, root)
    removed = prune(root)
    configure(root, compiled)
    from .userspace import deploy
    changed = deploy(compiled, root)
    from .editable import apply_text
    local_changes = apply_text(root, edits, matched=finalize is not None) if edits is not None else {}
    if finalize is not None:
        finalize(root)
    data, signed, digest = pack(root, source, temp)
    verify = temp / 'check'
    image = temp / 'rootfs.unsigned.ubi'
    final_modes = modes(squash)
    additions = {"squashfs-root/etc/uci-defaults/98-rg500l", "squashfs-root/usr/sbin/rg500l-check"}
    require(len(final_modes) > 3000 and all(
        mode == original_modes.get(key) or (key in additions and mode == "-rwxr-xr-x 0/0")
        or (key in {"squashfs-root/etc/board.d/01_leds", "squashfs-root/etc/init.d/0mount_all",
                    "squashfs-root/etc/restart_usb.sh"}
            and mode == "-rwxr-xr-x 0/0") for key, mode in final_modes.items()),
            'Retained inode modes or ownership differ from backup')
    require(re.search(r'crw-------\s+0/0\s+5,\s*1\s+', run(
        'unsquashfs', '-lln', squash, 'dev/console')), 'Missing console device')
    required = ['sbin/init', 'bin/busybox', 'etc/board.d/99-default_network',
                'lib/modules/5.15.150/realtek.ko', 'etc/modules.d/18-phy-realtek',
                'etc/restart_usb.sh', 'sbin/adbd_usb', 'etc/init.d/mipc_wan.init', 'etc/init.d/usb.init', 'etc/rc.button/reset',
                'usr/bin/switch_otg_daemon', 'usr/bin/ql_key_controller', 'usr/bin/led_ctrld']
    for name in required:
        require((verify / name).is_file(), f'Missing {name}')
    require(b'RTL8221B' in (verify / required[3]).read_bytes(), 'Wrong Realtek driver')
    require("usb_net" in (verify/"etc/modules.d/99-usb_net").read_text() and
            b"rndis_bind" in (verify/"lib/modules/5.15.150/usb_net.ko").read_bytes(),
            "vendor RNDIS module missing")
    board_profile = (verify / required[2]).read_text().split("cyber,rg500l-eu-aa)", 1)[1].split(";;", 1)[0]
    require("ucidef_set_interface_lan 'eth0 eth1 rndis0'" in board_profile and
            "uci delete network.@device" not in (verify / "etc/init.d/mipc_wan.init").read_text(),
            'Wrong LAN defaults or APN overwrites LAN')
    require('5g_evb_wifi_mesh' in (verify / 'etc/diag.sh').read_text(), 'Wrong LED')
    for link in (verify / 'etc/rc.d').iterdir():
        require(link.exists(), f'Dangling service link: {link}')
    report = dict(status='UNSIGNED / OFFLINE ONLY', base='OpenWrt 23.05.3, MT6890',
                  source_sha256=SOURCE, source_ro_sha256=sha256(source).hexdigest(),
                  removed_packages=removed, compiled_files=changed, text_edits=local_changes, verified_files=required,
                  status_led='5g_evb_wifi_mesh', ubi_bytes=len(data),
                  ubi_sha256=sha256(data).hexdigest(), squashfs_sha256=digest,
                  peb_bytes=PEB, page_bytes=PAGE, leb_bytes=LEB,
                  rootfs_data='empty, 5 LEB, autoresize', copied_user_overlay=False)
    output.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(image, output / image.name)
    (output / 'build.json').write_text(json.dumps(report, indent=2) + '\n')
    return data, signed, report
