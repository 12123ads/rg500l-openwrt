"""Check a privately pinned AB256 model 7 build in isolated ARM64 guests."""
import argparse
import gzip
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from kernel.mtk import require
from firmware import (HERE, TOP, WORK, abupdate, adb, dual, fullimage, image, mtdpolicy,
                      native, ubi, ubiprobe, upgrade)
from firmware.full import early, inputs
from firmware.sim import ab
from firmware.sim.expanded import LINUX

FILES = {upgrade.BOOT: 32 << 20, upgrade.SIG: 3680, upgrade.ROOT: ubi.ROOT_LIMIT,
         "kernel.sha256": 65, "rg-abhealth": 1 << 20, "abhealth.sig": 256}


def read_candidate(directory, pin, *, peer=False):
    """Trust only the independently supplied build receipt, never a sidecar alone."""
    mtdpolicy.private_dir(directory)
    sums = upgrade.read(directory / "SHA256SUMS", 1024)
    require(fullimage.sha(sums) == pin, "wrong private build receipt")
    wanted = set(FILES)
    if peer:
        wanted -= {"rg-abhealth", "abhealth.sig"}
    require({p.name for p in directory.iterdir()} == wanted | {"SHA256SUMS"},
            "unexpected private build contents")
    data = {p: upgrade.read(directory / p, FILES[p]) for p in sorted(wanted)}
    require(sums == "".join(f"{fullimage.sha(v)}  {p}\n" for p, v in data.items()).encode(),
            "private build differs from manifest")
    kernel = data["kernel.sha256"]
    require(re.fullmatch(rb"[0-9a-f]{64}\n", kernel), "bad kernel pin")
    bundle = abupdate.Bundle("b" if peer else "a", *(data[p] for p in abupdate.NAMES))
    volume = ubi.root_volume(bundle.media)
    key = kernel[:-1].decode()
    policy = mtdpolicy.peer_policy() if peer else dual.policy()
    tree = early.resident_tree(key, volume, policy, peer=peer)
    signed = image.validated(bundle.boot, tree)
    require(fullimage.sha(signed) == key, "kernel mismatch")
    require(len(bundle.signature) == 3680, "wrong root signature size")
    ubi.verify_original(volume, bundle.signature, fullimage.sha(volume))
    squash = ubi.payload(volume)
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        tmp = Path(name)
        (tmp / "media").write_bytes(bundle.media)
        dual.verify_media(tmp / "media", volume)
        ramdisk = dual.initramfs(tmp, squash, volume, clean=True, peer=peer)
        ubiprobe.check_kernel(signed, ramdisk, policy=policy, peer=peer)
        # This is the source used to reconstruct the authenticated initramfs.
        # Never compile a C file supplied by a candidate package.
        data["scanner"] = upgrade.read(tmp / "model.c", 128 << 10)
        data["hook"] = upgrade.read(tmp / "preinit", 16384)
        with upgrade.memory(squash) as fd:
            require(not set(inputs._entries(fd, native.FORBIDDEN)) & set(native.FORBIDDEN),
                    "forbidden profile")
            data["dev_usb"] = adb.DAEMON in inputs._entries(fd, (adb.DAEMON,))
            if data["dev_usb"]:
                adb.check_root(fd)
                image.check_adb(signed, tree)
            else:
                require("CONFIG_USB_CONFIGFS_F_FS=y" not in image.image_config(signed),
                        "FunctionFS without the factory daemon")
            ui = set(inputs._entries(fd, native.SLOT_FILES)) & set(native.SLOT_FILES)
            require(not ui or ui == set(native.SLOT_FILES), "partial maintenance UI")
            data["slots"] = bool(ui)
            pub = inputs._read(fd, "etc/rg500l/maintenance.pub", 4096)
            if peer:
                paths = ("etc/init.d/rg-abhealth", "etc/rc.d/S99rg-abhealth", "lib/rg500l/download-check")
                require(not set(inputs._entries(fd, paths)) & set(paths), "A maintenance on B")
        if not peer:
            (tmp / "maintenance.pub").write_bytes(pub)
            upgrade.check_signature(data["rg-abhealth"], data["abhealth.sig"], tmp / "maintenance.pub")
    return bundle, data


def services(folder, bundle, data, *, control=None, gpio_linux=None, io=False):
    require(not io or gpio_linux, "the board guest is required for LEDs")
    linux = gpio_linux or LINUX
    probe = "native-check"
    cc, env = ubiprobe.toolchain()
    peer = bundle.slot == "b"
    flags = ["-DPEER_TRIAL"] if peer else []
    if gpio_linux:
        require(not peer and control is None, "GPIO trial requires isolated native A")
        flags.append("-DGPIO_TEST")
        probe = "lights-check" if io else "controls-check"
    args = "console=ttyAMA0 panic=2 loglevel=5 "
    if control is None:
        args += "rgtest=native"
    else:
        expected = ("0e0001000f060000",) if peer else ("0f0600000e000100", "0f0101000e060000")
        require(control.hex() in expected, "wrong replayed boot record")
        flags.append("-DTIMER_TEST")
        args += ("rgtest=timer bootslot=" + bundle.slot +
                 " nandsim.id_bytes=0xad,0xa3,0x81,0x16,0x20 nandsim.overridesize=10"
                 " nandsim.bch=12 nandsim.parts=16,8,4,4")
    subprocess.run([cc, "-std=gnu11", "-Os", "-static", "-Wall", "-Wextra", "-Werror",
                    *flags, HERE / "sim/nativeinit.c", "-o", folder / "init"], env=env, check=True, timeout=30)
    (folder / "volume").write_bytes(ubi.root_volume(bundle.media))
    cpio = [f"dir /{n} 755 0 0" for n in ("dev", "proc", "sys", "base", "new", "rw")]
    cpio += ["nod /dev/console 600 0 0 c 5 1", f"file /init {folder}/init 755 0 0",
             f"file /probe {HERE}/sim/{probe} 755 0 0"]
    if control is not None:
        (folder / "control").write_bytes(control)
        (folder / "hook").write_bytes(data["hook"])
        cpio += [f"file /{n} {folder}/{n} 444 0 0" for n in ("hook", "control")]
    helpers = () if peer else (("helper", "rg-abhealth"), ("signature", "abhealth.sig"))
    for label, filename in helpers:
        (folder / label).write_bytes(data[filename])
        cpio.append(f"file /{label} {folder}/{label} 400 0 0")
    (folder / "list").write_text("\n".join(cpio) + "\n")
    archive = subprocess.check_output([linux / "usr/gen_init_cpio", "-t", "0", folder / "list"])
    (folder / "rd").write_bytes(gzip.compress(archive, mtime=0))
    local = TOP / "work/qemu/usr"
    cmd = ["qemu-system-aarch64"]
    env = os.environ.copy()
    if (local / "bin/qemu-system-aarch64").is_file():
        cmd = [local / "bin/qemu-system-aarch64", "-L", local / "share/qemu"]
        env["LD_LIBRARY_PATH"] = str(local / "lib")
    cmd += ["-no-user-config", "-nodefaults", "-nographic", "-no-reboot",
            "-monitor", "none", "-serial", "stdio", "-machine", "virt,gic-version=3",
            "-cpu", "cortex-a55", "-m", "1024", "-smp", "4", "-kernel", linux / "arch/arm64/boot/Image",
            "-initrd", folder / "rd", "-append", args,
            "-drive", f"file={folder}/volume,format=raw,if=none,id=root,readonly=on",
            "-device", "virtio-blk-device,drive=root"]
    for i in (0, 1):
        cmd += ["-netdev", f"user,id=n{i},restrict=on,ipv6=off", "-device",
                f"virtio-net-device,netdev=n{i},mac=02:00:00:00:07:0{i}"]
    if gpio_linux:
        from firmware.sim.controls import overlay
        base = folder / "virt-base.dtb"
        dump = cmd.copy()
        dump[dump.index("-machine")+1] += ",dumpdtb=" + str(base)
        subprocess.run(dump, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, timeout=15, check=True)
        cmd.extend(["-dtb", overlay(folder, bundle, data, base, io=io)])
    wait_timer = control is not None and control[2 if not peer else 6] == 0
    start = time.monotonic()
    with (folder / "console").open("w+b") as log:
        try:
            result = subprocess.run(cmd, env=env, cwd=folder, stdin=subprocess.DEVNULL,
                                    timeout=380 if wait_timer else 135, stdout=log, stderr=subprocess.STDOUT)
        except subprocess.TimeoutExpired as exc:
            log.seek(0)
            raise ValueError("guest timed out: " + log.read()[-1800:].decode(errors="replace")) from exc
        elapsed = time.monotonic() - start
        log.seek(0)
        serial = log.read()
    valid = result.returncode == 0 and b"RG-NATIVE-STOP" not in serial and b"Kernel panic" not in serial
    if data.get("slots") and not gpio_linux:
        valid &= b"RG-NATIVE-SLOTS" in serial
    if wait_timer:
        valid &= (b"RG-NATIVE-TIMER-PENDING" in serial and b"Restarting system" in serial and
                  b"Power down" not in serial and elapsed >= 300)
    else:
        valid &= b"RG-NATIVE-PASS" in serial and (control is None or b"RG-NATIVE-RECOVERY" in serial)
    require(valid, serial[-2100:].decode(errors="replace"))
    if gpio_linux:
        if io:
            require(b"RG-LED-AND-SUPPLY" in serial, "missing board I/O proof")
            print("PASS model 7 four GPIO lights, three LED stand-ins and supply events")
            return
        print("PASS model 7 GPIO IRQ to procd: RESET short, WPS release, RESET long recovery simulated")
        return
    print("PASS model 7", bundle.slot, "procd, identity, USB policy on virtio, SSH/HTTPS, download refusal")
    if control is not None:
        print("PASS", bundle.slot.upper(), "pending reboot" if wait_timer else "recovery", round(elapsed, 1), "s")


def run(directory, pin, original_b, program, *, peer_pin=None, timer=False):
    bundle, data = read_candidate(directory, pin)
    print("PASS private receipt, signed A, resident init and helper")
    # No alternate pins or signing mode in the normal model 6 bundle verifier.
    if peer_pin is None:
        original = abupdate.Bundle("b", *(upgrade.read(original_b / p, FILES[p]) for p in abupdate.NAMES))
        original.validate()
        check = bundle, data
    else:
        original, peer_data = read_candidate(original_b, peer_pin, peer=True)
        require(all(a != b for a, b in zip(bundle.parts(), original.parts(), strict=True)),
                "A and B must be separately bound")
        check = original, peer_data
        print("PASS separate signed B trial, root and read-only A/misc kernel")
    if timer:
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            _, _, attempt, rollback, _ = ab.preloader(Path(name), program)[int(peer_pin is not None)]
        if peer_pin is None:
            with tempfile.TemporaryDirectory(dir=WORK) as name:
                services(Path(name), *check, control=attempt)
            require(rollback == bytes.fromhex("0e0600000f010100"), "expected original B")
            print("PASS selected original B on replay, factory boot and root verified offline")
            return
        for pair, record in ((check, attempt), ((bundle, data), rollback)):
            with tempfile.TemporaryDirectory(dir=WORK) as name:
                services(Path(name), *pair, control=record)
        return
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        services(Path(name), *check)
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        folder = Path(name)
        ab.exercise(folder, [bundle, original], ab.preloader(folder, program), ab.config(folder),
                    peer=peer_pin is not None)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    parser.add_argument("pin")
    parser.add_argument("original_b", type=Path)
    parser.add_argument("program", type=Path)
    parser.add_argument("--peer-pin", help="use an independently pinned B trial directory instead of original B")
    parser.add_argument("--timer", action="store_true", help="exercise A expiry or B expiry and A recovery")
    args = parser.parse_args()
    run(args.directory.absolute(), args.pin, args.original_b.absolute(), args.program.absolute(), peer_pin=args.peer_pin,
        timer=args.timer)
