"""Run the A-only sysupgrade on disposable OpenWrt nandsim guests only."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import gzip
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import time

from firmware import HERE, PRIVATE, TOP, WORK, check, fullimage, image, persistcheck, root, ubi
from firmware import ubiprobe, upgrade
from firmware.full import build
from firmware.sim import fullguest, fullweb, migration, persistent
from kernel.mtk import require

LINUX = WORK / "sim/linux"
LAYOUT = fullimage.simulation_layout()
REF = LAYOUT.parts[3][1] + ubi.PEB
APPEND = (" rdinit=/fullinit nandsim.id_bytes=0xad,0xa3,0x81,0x16,0x20 "
          "nandsim.overridesize=12 nandsim.parts=1024,4,128 nandsim.bch=12 loglevel=7")
STAGES = (b"RG-FULL preflight complete", b"RG-FULL RAM verified", b"RG-FULL root ready",
          b"RG-FULL signature ready", b"RG-FULL boot ready", b"RG-FULL media exported",
          b"reboot: Restarting system")


@dataclass(frozen=True)
class Release:
    boot: bytes
    squash: bytes
    volume: bytes
    signature: bytes


def initrd(folder, tree):
    gcc, env = ubiprobe.toolchain()
    for name, flags in (("fullinit", []), ("rg-save", ["-DRG_SAVE"])):
        subprocess.run([gcc, "-std=gnu11", "-Os", "-s", "-static", "-Wall", "-Wextra",
                        "-Werror", *flags, HERE / "sim/fullinit.c", "-o", folder / name],
                       env=env, check=True)
    listing = folder / "init.list"
    lines = [f"dir /{name} 755 0 0" for name in ("bin", "dev", "sys", "proc", "lib", "new")]
    # BusyBox switch_root requires a regular /init even with an explicit rdinit.
    lines.extend(["nod /dev/console 600 0 0 c 5 1", f"file /fullinit {folder}/fullinit 755 0 0 /init",
                  "slink /lib/ld-musl-aarch64.so.1 libc.so 777 0 0"])
    for name in ("bin/busybox", "lib/libc.so", "lib/libgcc_s.so.1"):
        lines.append(f"file /{name} {tree}/{name} 755 0 0")
    listing.write_text("\n".join(lines) + "\n")
    result = folder / "initrd"
    cpio = subprocess.check_output([LINUX / "usr/gen_init_cpio", listing])
    result.write_bytes(gzip.compress(cpio, mtime=0))
    return result


def kernel(tree, version):
    gcc, env = ubiprobe.toolchain()
    env.update(ARCH="arm64", CROSS_COMPILE=str(gcc)[:-3], LC_ALL="C",
               PATH=str(upgrade.HOST) + ":" + os.environ["PATH"])
    make = ["make", "-s", "-C", LINUX, "-j" + os.environ["JOBS"]]
    subprocess.run(["scripts/config", "--set-str", "LOCALVERSION", "-rg-" + version,
                    "-d", "LOCALVERSION_AUTO"], cwd=LINUX, check=True, env=env)
    subprocess.run([*make, "olddefconfig"], env=env, check=True)
    subprocess.run([*make, "Image", "modules"], env=env, check=True)
    release = (LINUX / "include/config/kernel.release").read_text().strip()
    require(release == "6.18.67-rg-" + version, "unexpected kernel release")
    # Ship the modules of the running kernel, including nftables, with each root.
    modules = tree / "lib/modules"
    original, = modules.iterdir()
    target = original.rename(modules / release)
    gpio = fullimage.TREE / "package/kernel/gpio-button-hotplug/src"
    external = tree.parent / ("gpio-" + version)
    shutil.copytree(gpio, external)
    subprocess.run([*make, f"M={external}", "modules"], env=env, check=True)
    built = {p.name: p for p in LINUX.rglob("*.ko")}
    built["gpio-button-hotplug.ko"] = external / "gpio-button-hotplug.ko"
    for path in target.glob("*.ko"):
        subprocess.run([str(gcc)[:-3] + "strip", "--strip-debug", "-o", path, built[path.name]],
                       env=env, check=True)
    for name in ("modules.builtin", "modules.builtin.modinfo"):
        shutil.copyfile(LINUX / name, target / name)
    return (LINUX / "arch/arm64/boot/Image").read_bytes()


def release(folder, source, version, secret):
    tree = folder / version
    shutil.copytree(source, tree, symlinks=True)
    boot = kernel(tree, version)
    (tree / "etc/rg500l-test-version").write_text(version + "\n")
    if version == "new":
        (tree / "etc/rg500l-test-growth").write_bytes(secrets.token_bytes(2 * ubi.LEB))
    shutil.copy(folder / "rg-save", tree / "sbin/rg-save")
    return _pack(folder, tree, version, boot, secret)


def _pack(folder, tree, version, boot, secret):
    output = folder / (version + ".squashfs")
    subprocess.run([upgrade.HOST / "mksquashfs4", tree, output, "-comp", "xz", "-b", "256k",
                    "-all-root", "-noappend", "-no-progress", "-no-xattrs",
                    "-processors", os.environ["JOBS"]], check=True)
    squash = root.aligned_squash(output.read_bytes())
    r, d = LAYOUT.capacity(len(squash))
    volume = squash.ljust(r * ubi.LEB, b"\xff")
    print(f"Built {version} kernel and root, {r} + {d} LEB", flush=True)
    return Release(boot, squash, volume, upgrade.sign(volume, secret))


def create_state(folder, name, old, sentinel):
    raw = root.make_ubi(old.squash)
    require(ubi.root_volume(raw, fresh=True) == old.volume, "wrong initial logical root")
    path = migration.create_state(folder, name, raw, b"")
    with path.open("ab") as stream:
        for data, index in ((old.signature, 1), (old.boot, 2)):
            stream.write(data.ljust(LAYOUT.parts[index][2], b"\xff"))
        stream.write(sentinel)
        require(stream.tell() == REF, "bad simulator layout")
        stream.write(old.volume)
    return path


def select_kernel(state, expected, reference, sentinel, public, *, fresh=False):
    """Boot only bytes exported by this medium. Never substitute the expected Image."""
    with state.open("r+b") as disk:
        if fresh:
            disk.seek(ubi.ROOT_LIMIT)
        else:
            report = persistcheck.verify_stream(disk, expected.volume)
            require(report["mapped_data_leb"] > 0, "configuration volume uninitialized")
        signature = disk.read(len(expected.signature))
        require(signature == expected.signature, "wrong virtual signature")
        upgrade.check_signature(expected.volume, signature, public)
        disk.seek(LAYOUT.parts[2][1])
        actual = disk.read(len(expected.boot))
        require(actual == expected.boot, "wrong virtual boot")
        disk.seek(REF - ubi.PEB)
        require(disk.read(ubi.PEB) == sentinel and disk.read(len(reference) + 1) == reference,
                "sentinel or external reference changed")
        if reference != expected.volume:
            disk.seek(REF)
            disk.write(expected.volume)
            disk.truncate()
    path = state.with_suffix(".Image")
    path.write_bytes(actual)
    return path


def guest_command(kernel_path, state, init, address):
    args, env, ssh, https = check.qemu_command(kernel_path, lan_ip=address, append=APPEND)
    args[args.index("-append") + 1] = args[-1].replace("rgtest=qemu", "rgtest=full")
    args[args.index("-m") + 1] = "1536"
    # The host executable is not copied into the source export or into the guest.
    local = TOP.parents[4] / "work/qemu/usr"
    if (local / "bin/qemu-system-aarch64").is_file():
        args[:1] = [local / "bin/qemu-system-aarch64", "-L", local / "share/qemu"]
        env["LD_LIBRARY_PATH"] = str(local / "lib")
    args.extend(["-initrd", init, "-drive", f"file={state},format=raw,if=none,id=flash",
                 "-device", "virtio-blk-device,drive=flash"])
    return args, env, ssh, https


def verify_log(log, upgrade_boot):
    data = log.read_bytes()
    require(b"RG-FULL verified logical root" in data and b"switching to ubifs overlay" in data
            and not any(word in data for word in (b"Kernel panic", b"RG-FULL STOP",
                        b"RG-FULL media STOP", b"RG-FULL restore failed", b"UBIFS error",
                        b"fallback to ramoverlay", b"Oops:")), "guest boot or upgrade failure")
    if upgrade_boot:
        order = [data.find(stage) for stage in STAGES]
        require(order == sorted(order) and all(data.count(stage) == 1 for stage in STAGES),
                "missing, repeated or unordered upgrade stage")


@contextmanager
def boot(folder, label, state, init, kernel_path, address, *, upgrading=False, transport=None):
    command, env, ssh, https = guest_command(kernel_path, state, init, address)
    log = folder / (label + ".log")
    try:
        with check.guest(command, env, ssh, log, transport=transport) as run:
            # No RTC or external NTP. ucert checks the certificate's valid-from time.
            run(f"grep -qw rgtest=full /proc/cmdline && date -u -s @{int(time.time())} >/dev/null")
            yield run, ssh, https
        verify_log(log, upgrading)
    except (ValueError, OSError, subprocess.SubprocessError):
        if log.exists():
            for line in log.read_bytes().splitlines():
                if b"RG-FULL" in line or b"Kernel panic" in line or b"UBIFS error" in line:
                    print(line.decode(errors="replace"), flush=True)
        raise


def acl(run, digest):
    # Exercise the installed file plugin with a real session, without a firmware file.
    login = json.dumps({"username": "root", "password": (PRIVATE / "admin.pass").read_text().strip()})
    session = json.loads(run('ubus call session login "$(cat)"', stdin=login))["ubus_rpc_session"]
    arg = "--rg-sha256=" + digest
    path = "/tmp/firmware.bin"
    run("test ! -e /tmp/firmware.bin")
    for args, allowed in ((["--test", path], True), ([arg, path], True), (["-n", arg, path], True),
                          ([arg[:-1] + "z", path], False), ([arg, path, "extra"], False),
                          ([path], False), (["--force", path], False)):
        message = json.dumps(dict(ubus_rpc_session=session, command="/sbin/sysupgrade", params=args))
        response = run('ubus call file exec "$(cat)" 2>&1 || echo denied', stdin=message)
        if allowed:
            require(json.loads(response)["code"] != 0, "missing package not rejected")
        else:
            require("Permission denied" in response and response.endswith("denied\n"),
                    "unexpected rpcd file ACL result")
    print("PASS: rpcd accepted only the three supported firmware argument lists", flush=True)


def preview(run, ssh, package, digest):
    probe = ("set -e; pidof rpcd uhttpd; cat /proc/sys/kernel/random/boot_id; "
             "sha256sum /dev/ubi0_0 /dev/mtd1ro /dev/mtd2ro")
    with package.open("rb") as source:
        subprocess.run(["ssh", *check.ssh_options(package.parent / "transfer-hosts",
                        host_key_mode="accept-new"), "-p", str(ssh), "root@127.0.0.1",
                        "umask 077; cat >/tmp/firmware.bin"], stdin=source, timeout=120, check=True)
    before = run(probe, timeout=120)
    tested = run("sysupgrade -T /tmp/firmware.bin", timeout=120)
    require(tested.splitlines() == ["RG-FULL SHA256=" + digest], "wrong preview digest")
    require(before == run(probe, timeout=120), "preview changed processes, boot or media")
    run("test ! -e /tmp/rg500l-full && test ! -e /tmp/sysupgrade.tgz")
    print("PASS: sysupgrade -T, unchanged boot, services and three targets", flush=True)


def scenario(folder, init, old, new, public, package, digest, keep):
    mode = "keep" if keep else "reset"
    case = folder / mode
    case.mkdir()
    sentinel = secrets.token_bytes(ubi.PAGE).ljust(ubi.PEB, b"\xff")
    state = create_state(case, "nand", old, sentinel)
    selected = select_kernel(state, old, old.volume, sentinel, public, fresh=True)
    with boot(case, "upgrade", state, init, selected, persistent.DEFAULT, upgrading=True) as guest:
        run, ssh, https = guest
        saved = fullguest.configure(ssh, https)
        if keep:
            acl(run, digest)
        preview(run, ssh, package, digest)
        if keep:
            run("rm /tmp/firmware.bin")
            fullweb.exercise(ssh, package, run)
        else:
            run("sysupgrade -n /tmp/firmware.bin </dev/null >/dev/console 2>&1 &")
            require(run.wait_for_exit(timeout=240) == 0, "upgrade did not reboot cleanly")
    address = persistent.CHANGED if keep else persistent.DEFAULT
    for again in (False, True):
        selected = select_kernel(state, new, new.volume if again else old.volume, sentinel, public)
        with boot(case, "again" if again else "new", state, init, selected, address) as guest:
            run, ssh, https = guest
            fullguest.accept(ssh, https, saved, keep, again)
            if not again:
                saved_media = run("set -e; sync; mount -o remount,ro /; "
                                  "mount -o remount,ro /overlay; /sbin/rg-save", timeout=150)
                require("RG-FULL media saved" in saved_media, "snapshot was not synchronized")
                run("reboot")
                require(run.wait_for_exit(timeout=90) == 0, "ordinary reboot failed")
    print(f"PASS: {mode}, new kernel, root, identity, settings and second boot", flush=True)


def exercise(folder):
    build.guard()
    require(os.environ.get("RG_FULL_PROFILE") == "sim", "isolated simulation only")
    public, secret = TOP.parent / "release.pub", TOP.parent / "release.sec"
    tree = image.kernel_dir().parent / "root-mediatek"
    init = initrd(folder, tree)
    old, new = (release(folder, tree, version, secret) for version in ("old", "new"))
    require(len(new.volume) >= len(old.volume) + ubi.LEB and old.boot != new.boot,
            "simulation images must differ")
    package = folder / "sysupgrade.bin"
    digest = fullimage.publish(package, secret, public, LAYOUT, new.boot, new.signature, new.squash)
    for keep in (True, False):
        scenario(folder, init, old, new, public, package, digest, keep)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--exercise", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    os.umask(0o077)
    require(args.jobs > 0, "positive job count required")
    require(os.environ.get("ORCA_CLI_COMMAND"), "Orca browser CLI required for LuCI")
    if args.exercise:
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            exercise(Path(folder))
        return
    WORK.mkdir(exist_ok=True, parents=True)
    base = upgrade.directory(WORK) / "full"
    base.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=upgrade.directory(base), prefix="run-") as folder:
        build.build(Path(folder), args.jobs)


if __name__ == "__main__":
    main()
