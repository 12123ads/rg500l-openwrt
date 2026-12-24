"""Seed the virtual NAND from a verified v2 release and private guest settings."""
from dataclasses import replace
from pathlib import Path
import subprocess
import tempfile
import uuid

from kernel.mtk import require
from firmware import WORK, abrelease as ar, abseed, absysupgrade, fullimage, ubi, upgrade
from firmware.root import read_file


def config_seed(root, volume):
    """Prepare fresh per-lab service identities and a validated keep-mode snapshot."""
    etc = root / "etc"
    root.mkdir(mode=0o755, exist_ok=True)
    etc.mkdir(mode=0o755)
    etc.chmod(0o755)
    for name in ("config", "rg500l", "dropbear"):
        (etc / name).mkdir(mode=0o700)
    macs = ("02:00:00:00:78:01", "02:00:00:00:78:02", "02:00:00:00:77:01", "02:00:00:00:77:02")
    system = "config system\n option rg500l_defaults '1'\n option hostname 'AB256-factory-test'\n option timezone 'UTC'\n"
    network = """config interface 'loopback'
 option device 'lo'
 option proto 'static'
 option ipaddr '127.0.0.1'
 option netmask '255.0.0.0'
config device
 option name 'br-lan'
 option type 'bridge'
 list ports 'eth0'
config interface 'lan'
 option device 'br-lan'
 option proto 'static'
 option ipaddr '192.168.78.1'
 option netmask '255.255.255.0'
config interface 'usb'
 option device 'usb0'
 option proto 'static'
 option ipaddr '192.168.77.1'
 option netmask '255.255.255.0'
"""
    network += "".join(f"config device 'eth{i}'\n option name 'eth{i}'\n option macaddr '{mac}'\n"
                       for i, mac in enumerate(macs[:2]))
    dhcp = "config dnsmasq\n option domainneeded '1'\nconfig dhcp 'usb'\n option interface 'usb'\n"
    firewall = ("config defaults\n option input 'REJECT'\n option output 'ACCEPT'\n option forward 'REJECT'\n"
                "config zone 'usb'\n option name 'usb'\n list network 'usb'\n option input 'ACCEPT'\n"
                " option output 'ACCEPT'\n option forward 'REJECT'\n")
    dropbear = ("config dropbear 'main'\n option Port '22'\n option PasswordAuth 'on'\n"
                " option RootPasswordAuth 'on'\n option RootLogin 'on'\n")
    for name, data in (("config/system", system), ("config/network", network), ("config/dhcp", dhcp),
                       ("config/firewall", firewall), ("config/dropbear", dropbear),
                       ("rg500l/macs", " ".join(macs)+"\n")):
        upgrade.put(etc / name, data.encode(), 0o600)
    with upgrade.memory(ubi.payload(volume)) as fd:
        shadow = read_file(fd, "etc/shadow", 8192)
    account, = [line.split(b":") for line in shadow.splitlines() if line.startswith(b"root:")]
    require(len(account) == 9 and account[1].startswith(b"$6$"), "invalid test root credential")
    upgrade.put(etc / "shadow", shadow, 0o600)
    tree, = (WORK / "openwrt/build_dir").glob("target-aarch64*/root-mediatek")
    qemu = ["qemu-aarch64", "-L", tree, "-E", f"LD_LIBRARY_PATH={tree}/usr/lib:{tree}/lib"]
    subprocess.run([*qemu, tree / "usr/bin/dropbearkey", "-t", "ed25519", "-f",
                    etc / "dropbear/dropbear_ed25519_host_key"], stdout=subprocess.DEVNULL,
                   stderr=subprocess.PIPE, check=True, timeout=30)
    (etc / "dropbear/dropbear_ed25519_host_key.pub").unlink(missing_ok=True)
    subprocess.run([*qemu, tree / "usr/sbin/px5g", "selfsigned", "-der", "-days", "30",
                    "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-384", "-keyout", etc/"uhttpd.key",
                    "-out", etc/"uhttpd.crt", "-subj", "/CN=AB256-test"], stdout=subprocess.DEVNULL,
                   stderr=subprocess.PIPE, check=True, timeout=30)
    sums = []
    for path in sorted(p for p in etc.rglob("*") if p.is_file()):
        path.chmod(0o600)
        sums.append(f"{fullimage.sha(path.read_bytes())}  {path.relative_to(root)}\n")
    data = "".join(sums).encode()
    return fullimage.sha(data)


def load(folder, old_path, old_pin, new_path, new_pin, public, backup):
    pins = ar.pins_from_backup(backup)
    old = ar.verify(old_path, public, old_pin, backup)
    new = ar.verify(new_path, public, new_pin, backup)
    manifest, pair = old
    raw = abseed._json(manifest)
    seeded = []
    with tempfile.TemporaryDirectory(dir=folder) as name:
        seed = Path(name)
        for leaf in ("upper", "work"):
            (seed / leaf).mkdir(mode=0o755)
            (seed / leaf).chmod(0o755)
        (seed / ".fs_state").symlink_to("2")
        state = seed / "rg-ab"
        state.mkdir(mode=0o700)
        abseed._cache(old_path, state / "current", raw, old)
        (state / "previous").mkdir(mode=0o700)
        for leaf in ("manifest.json", "manifest.sig"):
            upgrade.put(state / "previous" / leaf, (state / "current" / leaf).read_bytes(), 0o600)
        digest = config_seed(seed / "upper", pair[0].volume)
        upgrade.put(state / "applied", f'{manifest["batch"]} {digest}\n'.encode(), 0o600)
        for slot, candidate in zip("ab", pair, strict=True):
            source = "b" if slot == "a" else "a"
            t = dict(serial=manifest["serial"], batch=manifest["batch"], manifest_sha256=fullimage.sha(raw),
                     purpose="mirror", phase="standby", source=source, target=slot,
                     control="0e0001000f000100" if slot == "a" else "0f0001000e000100",
                     boot_id=str(uuid.uuid4()), config_sha256=digest)
            upgrade.put(state / "transaction.json", abseed._json(t), 0o600)
            # Keep the output outside the input tree given to mkfs.ubifs.
            with tempfile.TemporaryDirectory(dir=folder) as output:
                media = Path(output) / "rootfs.ubi"
                ar.materialize(old, slot, seed, media)
                seeded.append(replace(candidate, bundle=replace(candidate.bundle, media=media.read_bytes())))
    container = folder / "sysupgrade.bin"
    if not container.exists():
        absysupgrade.wrap(new_path, container)
    require(absysupgrade.verify(container) == (new_path).read_bytes(),
            "changed simulation sysupgrade container")
    return dict(pins=pins, old=old, new=new, seeded=seeded, archive=container)
