"""Exercise OpenWrt fstools on an isolated simulated NAND, never a physical slot."""
import gzip
import hashlib
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

from kernel.mtk import require
from firmware import HERE, WORK, check, disk, image, install, persistcheck, ubi

SIM = WORK / "sim"
DEFAULT = "192.168.78.1"
CHANGED = "192.168.78.9"
APPEND = (" rdinit=/persist nandsim.id_bytes=0xad,0xa3,0x81,0x16,0x20 "
          "nandsim.overridesize=10 nandsim.bch=12")

# These commands run only inside the local guest. Refuse a RAM fallback.
GUARD = r"""
set -eu
grep -qw rgtest=qemu /proc/cmdline
grep -qw rdinit=/persist /proc/cmdline
test "$(cat /tmp/sysinfo/board_name)" = linux,dummy-virt
test "$(cat /sys/class/mtd/mtd0/name)" = 'NAND simulator partition 0'
test ! -e /sys/class/mtd/mtd1
test "$(cat /sys/class/ubi/ubi0/mtd_num)" = 0
test "$(cat /sys/class/ubi/ubi0/ro_mode)" = 0
test "$(cat /sys/class/ubi/ubi0_1/name)" = rootfs_data
test -f /rom/etc/rg500l-trial
test -f /etc/rg500l-trial
grep -q '^/dev/ubiblock0_0 /rom squashfs ro,' /proc/mounts
grep -q '^/dev/ubi0_1 /overlay ubifs rw,' /proc/mounts
grep -q '^overlayfs:/overlay / overlay rw,.*lowerdir=/,upperdir=/overlay/upper,workdir=/overlay/work' /proc/mounts
test "$(readlink /overlay/.fs_state)" = 2
test "$(cat /sys/class/mtd/mtd0/ecc_failures)" = 0
test "$(cat /sys/class/mtd/mtd0/corrected_bits)" = 0
"""
CONFIGURE = """
uci set network.lan.ipaddr=%s
uci set network.wan.apn=persist.invalid
uci set firewall.rgtest=rule
uci set firewall.rgtest.name=RG-PERSIST
uci set firewall.rgtest.src=lan
uci set firewall.rgtest.proto=tcp
uci set firewall.rgtest.dest_port=65432
uci set firewall.rgtest.target=REJECT
uci commit network
uci commit firewall
fw4 check
""" % CHANGED


def initrd(folder, signed_initrd):
    """Add a QEMU-only rdinit. Use switch_root from the verified boot, never from overlay."""
    staging = image.TREE / "staging_dir"
    (gcc,) = staging.glob("toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc")
    subprocess.run([gcc, "-Os", "-s", "-static", "-Wall", "-Wextra", "-Werror",
                    HERE / "sim/persistent.c", "-o", folder / "persist"],
                   env=dict(os.environ, STAGING_DIR=str(staging)), check=True)
    listing = folder / "persist.list"
    listing.write_text(f"file /persist {folder}/persist 755 0 0\n")
    extra = subprocess.check_output([SIM / "linux/usr/gen_init_cpio", listing])
    path = folder / "initrd"
    path.write_bytes(signed_initrd + gzip.compress(extra, mtime=0))
    return path


def check_reference(state, volume, *, initialized=False):
    """Never use bytes from the writable medium as the trust anchor."""
    with state.open("rb") as stream:
        if initialized:
            report = persistcheck.verify_stream(stream, volume)
            require(stream.tell() == ubi.ROOT_LIMIT, "wrong simulated partition length")
        else:
            stream.seek(ubi.ROOT_LIMIT)
        require(stream.read(len(volume) + 1) == volume, "simulated reference changed")
    if initialized:
        print("PASS: UBI snapshot, signed root and", report["rootfs_data_leb"],
              "rootfs_data LEBs", flush=True)


def snapshot(run, reset):
    # Do not cleanly unmount. The next nandsim must replay the UBIFS journal.
    script = GUARD
    if reset:
        # factoryreset sets PENDING then overlay_delete removes .fs_state too.
        # The next mount must initialize an empty, unmarked volume again.
        script += """
factoryreset -y
test ! -L /overlay/.fs_state && test ! -e /overlay/.fs_state || exit 41
test ! -e /overlay/upper/etc/config/network || exit 42
test ! -e /overlay/upper/etc/config/firewall || exit 43
test ! -e /overlay/upper/etc/shadow || exit 44
"""
    run(script + """
sync
dd if=/dev/mtd0ro of=/dev/vda bs=262144 count=1024 2>/tmp/rg-snapshot
grep -q "^1024+0 records out" /tmp/rg-snapshot || exit 45
sync
test "$(cat /sys/class/mtd/mtd0/ecc_failures)" = 0
test "$(cat /sys/class/mtd/mtd0/corrected_bits)" = 0
""", timeout=100)


def guest_command(state, init, address):
    cmd, env, ssh, https = check.qemu_command(
        SIM / "linux/arch/arm64/boot/Image", lan_ip=address, append=APPEND)
    cmd += ["-initrd", init, "-drive", f"file={state},format=raw,if=none,id=flash",
            "-device", "virtio-blk-device,drive=flash"]
    return cmd, env, ssh, https


def reject_corruption(state, init, logs, volume):
    """Damage a byte of volume zero only in the disposable simulator input."""
    check_reference(state, volume)
    with state.open("r+b") as stream:
        for pos in range(0, ubi.ROOT_LIMIT, ubi.PEB):
            stream.seek(pos + ubi.PAGE)
            vid = stream.read(16)
            if vid.startswith(b"UBI!") and vid[8:16] == bytes(8):
                offset = pos + 2 * ubi.PAGE
                stream.seek(offset)
                require(stream.read(4) == b"hsqs", "expected SquashFS on UBI 0:0")
                stream.seek(offset)
                stream.write(b"i")
                break
        else:
            raise ValueError("missing first rootfs block")
    cmd, env, _, _ = guest_command(state, init, DEFAULT)
    path = logs / "bad-root.log"
    with path.open("wb") as log:
        subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=log,
                       stderr=subprocess.STDOUT, check=True, timeout=60)
    output = path.read_bytes()
    require(b"RG-NAND FAIL" in output and b"RG-NAND root volume content mismatch" in output
            and b"RG-PERSIST verified" not in output and b"Kernel panic" not in output,
            f"did not reject damaged root before switch_root, see {path}")
    print("PASS: simulated root corruption rejected before OpenWrt preinit", flush=True)


def boot(state, init, step, password, logs, *, marker=b"RG-PERSIST verified logical root",
         exercise=None):
    changed = step == 2
    address = CHANGED if changed else DEFAULT
    path = logs / f"boot-{step}.log"
    cmd, env, ssh, https = guest_command(state, init, address)
    with check.guest(cmd, env, ssh, path) as run:
        run('for i in $(seq 1 30); do [ "$(readlink /overlay/.fs_state)" = 2 ] && exit 0; '
            'sleep 1; done; exit 1', timeout=40)
        print(run("awk '$2 == \"/\" || $2 == \"/rom\" || $2 == \"/overlay\"' /proc/mounts"),
              flush=True)
        run(GUARD)
        check.service_checks(run, lan_ip=address)
        run("! sysupgrade -T /etc/banner >/dev/null 2>&1")
        check.login(https, secret=password if changed else None)
        if changed:
            run(GUARD + """
test "$(uci get network.wan.apn)" = persist.invalid
test "$(uci get firewall.rgtest.dest_port)" = 65432
nft list table inet fw4 | grep -Fq RG-PERSIST
""")
        else:
            run(GUARD + """
if uci -q get network.wan.apn || uci -q get firewall.rgtest; then exit 1; fi
if nft list table inet fw4 | grep -Fq RG-PERSIST; then exit 1; fi
""")
        if exercise is not None:
            exercise(run, step)
        if step == 1:
            run(GUARD + CONFIGURE)
            run("passwd root", stdin=f"{password}\n{password}\n")
        if step < 3:
            snapshot(run, reset=changed)
    check_log(path, step, marker=marker)
    print(f"PASS: OpenWrt nandsim boot {step}", flush=True)


def check_log(path, step, *, marker=b"RG-PERSIST verified logical root"):
    """Distinguish retained overlay state from a first mount or reset."""
    require(step in (1, 2, 3), "unexpected simulated boot number")
    output = path.read_bytes()
    verified = output.find(marker)
    mounted = output.find(b"mount_root: switching to ubifs overlay")
    require(0 <= verified < mounted and not any(error in output for error in
            (b"RG-NAND FAIL", b"RG-OVERLAY FAIL", b"Kernel panic", b"UBIFS error",
             b"Oops:", b"fallback to ramoverlay")),
            f"guest failure, see {path}")
    uninitialized = b"mount_root: overlay filesystem has not been fully initialized yet"
    require((uninitialized in output) == (step != 2), f"unexpected fstools state, see {path}")
    recovered = output.find(b"UBIFS (ubi0:1): recovery completed")
    require((verified < recovered < mounted) if step > 1 else recovered < 0,
            f"unexpected journal recovery, see {path}")


def main():
    os.umask(0o077)
    signed_initrd = (disk.KERNEL / "usr/initramfs_inc_data").read_bytes()
    parts = install.candidate(disk.OUTPUT)
    kernel = image.validated(parts[27], image.device_tree())
    require(kernel.count(signed_initrd) == 1, "unexpected initramfs")
    raw = parts[29]
    volume = ubi.root_volume(raw, fresh=True)
    require(len(raw) <= ubi.ROOT_LIMIT, "oversize UBI")
    logs = Path(tempfile.mkdtemp(prefix="persistent-", dir=SIM))
    print("Private QEMU logs:", logs, "logical root SHA256:", hashlib.sha256(volume).hexdigest(),
          flush=True)
    with tempfile.TemporaryDirectory(dir=SIM) as tmp:
        folder = Path(tmp)
        init = initrd(folder, signed_initrd)
        state = folder / "state"
        with state.open("xb") as stream:
            stream.write(raw)
            erased = b"\xff" * ubi.PEB
            for _ in range((ubi.ROOT_LIMIT - len(raw)) // ubi.PEB):
                stream.write(erased)
            stream.write(volume)
        password = secrets.token_hex(24)
        for step in (1, 2, 3):
            check_reference(state, volume, initialized=step > 1)
            boot(state, init, step, password, logs)
        reject_corruption(state, init, logs, volume)
    print("PASS: fstools UBIFS, credentials, LAN, APN, firewall4 and factory reset")


if __name__ == "__main__":
    main()
