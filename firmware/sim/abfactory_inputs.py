"""Create two throwaway signed AB256 factory releases and source configuration media."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import uuid

from kernel.mtk import require
from firmware import TOP, WORK, abhealth, abrelease as ar, abseed, fullimage, mtdpolicy, ubi, upgrade
from firmware.full import inputs, install


def build(folder, package, accepted, backup):
    """No signing keys, plain credentials or simulated components leave the fixture directory."""
    mtdpolicy.private_dir(folder)
    pub = folder / "public"
    with tempfile.TemporaryDirectory(dir=folder) as name:
        transient = Path(name)
        key = transient / "test.key"
        subprocess.run([upgrade.USIGN, "-G", "-s", key, "-p", pub], check=True)
        component = transient / "MCF_OTA_1.img"
        content = b"QEMU-only AB256 MCF fixture\n" + secrets.token_bytes(4096)
        install.put(component, content, 0o600)
        login = secrets.token_hex(24)
        def produce(serial):
            dest = folder / f"{serial}.ota"
            cmd = [sys.executable, "-B", "-m", "firmware.abrelease", "build", package, accepted,
                   backup, pub, key, dest, "--serial", str(serial)]
            if serial == 12:
                cmd += ["--payload", component, fullimage.sha(content)]
            trace = folder / f"build-{serial}.log"
            with trace.open("xb") as log:
                rc = subprocess.run(cmd, cwd=TOP, env=dict(os.environ, JOBS="8", RG500L_TRIAL_SECRET=login),
                                    stdout=log, stderr=subprocess.STDOUT).returncode
            if rc:
                with trace.open("rb") as log:
                    log.seek(max(0, trace.stat().st_size - 4096))
                    lines = log.read().decode(errors="replace").splitlines()
                reason = lines[-1] if lines else f"exit {rc}"
                raise ValueError(f"release {serial} build failed: {reason}")
            print("Verified simulation release", serial, flush=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(produce, (10, 12)))


def config_seed(root, volume):
    """Prepare fresh per-lab service identities and a validated keep-mode snapshot."""
    etc = root / "etc"
    root.mkdir(mode=0o700)
    etc.mkdir(mode=0o755)
    etc.chmod(0o755)
    for name in ("config", "rg500l", "dropbear"):
        (etc / name).mkdir(mode=0o700)
    macs = ("02:00:00:00:78:01", "02:00:00:00:78:02", "02:00:00:00:77:01", "02:00:00:00:77:02")
    system = "config system\n option hostname 'AB256-factory-test'\n option timezone 'UTC'\n"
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
        install.put(etc / name, data.encode(), 0o600)
    with upgrade.memory(ubi.payload(volume)) as fd:
        shadow = inputs._read(fd, "etc/shadow", 8192)
    account, = [line.split(b":") for line in shadow.splitlines() if line.startswith(b"root:")]
    require(len(account) == 9 and account[1].startswith(b"$6$"), "invalid test root credential")
    install.put(etc / "shadow.root", account[1]+b"\n", 0o600)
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
    install.put(root / "SHA256SUMS", data, 0o600)
    return fullimage.sha(data)


def load(folder, package, accepted, backup):
    refs = abhealth.references(package, accepted, backup)
    pins = ar.pins_from_backup(backup)
    def read(serial):
        archive = folder / f"{serial}.ota"
        pin = ar._read(folder / f"{serial}.ota.pin", 65).decode().strip()
        return ar.verify(archive, folder/"public", pin, backup)
    old, new = read(10), read(12)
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
        abseed._cache(folder / "10.ota", state / "current", raw, old)
        (state / "previous").mkdir(mode=0o700)
        for leaf in ("manifest.json", "manifest.sig"):
            install.put(state / "previous" / leaf, (state / "current" / leaf).read_bytes(), 0o600)
        digest = config_seed(state / "config", pair[0].volume)
        for slot, candidate in zip("ab", pair, strict=True):
            source = "b" if slot == "a" else "a"
            t = dict(serial=10, batch=manifest["batch"], manifest_sha256=fullimage.sha(raw),
                     purpose="mirror", phase="standby", source=source, target=slot,
                     control="0e0001000f000100" if slot == "a" else "0f0001000e000100",
                     boot_id=str(uuid.uuid4()), config_sha256=digest)
            install.put(state / "transaction.json", abseed._json(t), 0o600)
            # Keep the output outside the input tree given to mkfs.ubifs.
            with tempfile.TemporaryDirectory(dir=folder) as output:
                media = Path(output) / "rootfs.ubi"
                ar.materialize(old, slot, seed, media)
                seeded.append(replace(candidate, bundle=replace(candidate.bundle, media=media.read_bytes())))
    return dict(refs=refs, pins=pins, old=old, new=new, seeded=seeded, archive=folder/"12.ota")


def prepare(folder, package, accepted, backup):
    build(folder, package, accepted, backup)
    return load(folder, package, accepted, backup)
