"""Replay the 013424 NAND Preloader option in an isolated QEMU guest."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa

from kernel import mtk, trial
from kernel.mtk import require
from firmware import HERE, TOP, WORK, abbackup, backup, mtdpolicy, ubi, ubiprobe, upgrade
from firmware.full import inputs
from firmware.sim import ab
from firmware.sim.expanded import LINUX

MANIFEST = "e1d94a18fa42ece3b0fb657a34507963b4c87c45a600bdb5a3b260c2631e7f81"
FACTORY_PROGRAM = "d0b23aad86edc85fd5961e3589f19aa806bb78fd40cf789d4b7ef16f9f932ac6"
FACTORY_WINDOW = "2867e36098778d9d94e9909c75cf9a463493a87e0ec3b25e02b53941670600dc"
FACTORY_ROOT = "69fcf8bf704f0c31285d4149c00ccfc29e1592be13d1d3946b6588facb91a3be"
OLD_B_POLICY = "327eeef31c175541e5dcc2cc3bfe70b8a2051d5516fc53019824955b04ca1c9d"
AB256_ARCHIVE = "bb97383de5808b971b911ba38cff12b628f480c508ae396cde0d0e3cf860549b"
AB256_SUMS = "1dcc687cc8c7481e4f13ca4c5b90007e475fdde4aaca4a4902b317930b0740ec"
AB256_WINDOW = "fda557a4b4a238a2bf368410816d24217815af6ebf41cbb11415def5b3e0d7b6"
OLD_B_S99 = "60cce95b852168283af3d9271dfd1d59e89b6b3295ffe964737082992f5d651e"
PROGRAM_NAME = "preloader_evb6890v1_64_cpe.bin"
GUEST_FILES = ("bin/busybox", "sbin/mtd", "sbin/dd-nand", "usr/sbin/nanddump",
               "usr/sbin/nandwrite", "usr/sbin/flash_erase", "lib/libc.so", "lib/libgcc_s.so.1",
               "lib/libubox.so.20230523", "usr/lib/libnandapi.so",
               "lib/upgrade/bootctrl.sh", "lib/upgrade/platform.sh",
               "etc/init.d/zmtk_boot_done")


def check_gfh(program, length, digest, keys):
    """Check the two MT6890 GFH certificates and the signed image digest."""
    require(len(program) == length and program[:8] == b"MMM\x018\0\0\0"
            and program[8:20] == b"FILE_INFO\0\0\0"
            and struct.unpack_from("<4I", program, 32) == (length, 0x80000, 320, 1644),
            "unexpected GFH header or length")
    chain = program[-1644:]
    require(mtk.u32(chain, 0) == 2, "expected two GFH certificates")
    for i, (meta, signed, signature, key_record) in enumerate(
            ((0x10100, 4, 0x430, 0x14), (0x20100, 0x530, 0x56c, 0x220))):
        require(struct.unpack_from("<4I", chain, signed) ==
                (0xe291f358, 0x10002, signature + 256 - signed, meta), "invalid GFH certificate")
        require(struct.unpack_from("<3I", chain, key_record) == (3, 256, 0)
                and chain[key_record+12:key_record+268] == b"\x01\0\x01" + bytes(253),
                "unexpected GFH public key format")
        modulus = int.from_bytes(chain[key_record+268:key_record+524], "big")
        key = rsa.RSAPublicNumbers(65537, modulus).public_key()
        require(mtk.fingerprint(key) == keys[i], "wrong GFH signing key")
        key.verify(chain[signature:signature+256], chain[signed:signature], mtk.PSS, hashes.SHA256())
    require(chain[0x54c:0x56c] == mtk.sha(program[:-1644]), "GFH content digest mismatch")
    require(mtk.sha(program).hex() == digest, "unapproved Preloader")


def checked_file(directory, sums, name, size):
    data = upgrade.read(directory / name, size)
    require(len(data) == size and mtk.sha(data).hex() == sums[name], "changed 013424 " + name)
    return data


def signed_guest(factory, sums):
    # The original roots are 280 MiB. Verify each whole raw snapshot while
    # selecting its immutable UBI blocks for the existing volume/CRC checks.
    files = {}
    for slot, prefix in (("a", "03_Slot_A/"), ("b", "04_Slot_B/")):
        name = prefix + "rootfs_" + slot
        size = 280 << 20
        blocks = bytearray()
        digest = hashlib.sha256()
        with upgrade.regular(factory / name, size) as stream:
            require(os.fstat(stream.fileno()).st_size == size, "short factory root")
            for block in iter(lambda: stream.read(ubi.PEB), b""):
                digest.update(block)
                if struct.unpack_from(">I", block, ubi.PAGE + 8)[0] in (0, ubi.LAYOUT):
                    blocks.extend(block)
        require(digest.hexdigest() == sums[name], "changed " + name)
        volume = ubi.root_volume(blocks)
        require(mtk.sha(volume).hex() == FACTORY_ROOT, "wrong factory read-only root")
        squash = ubi.payload(volume)
        sig = checked_file(factory, sums, prefix + "rootfs_sig_" + slot, 1 << 20)
        require(sig.count(b"\xff", 3680) == len(sig)-3680, "factory root signature trailer")
        mtk.check_013424_pair(sig[:3680], squash, b"")
        if slot == "a":
            with upgrade.memory(squash) as fd:
                inputs._link(inputs._entries(fd, ["etc/rc.d/S99zmtk_boot_done"]),
                             "etc/rc.d/S99zmtk_boot_done", "../init.d/zmtk_boot_done")
                files = {name: inputs._read(fd, name, 1 << 20) for name in GUEST_FILES}
    return files


def window_images(program, snapshots, window_sha):
    window = program.ljust(ubi.PEB, b"\xff")
    require(mtk.sha(window).hex() == window_sha, "unrecognized Preloader erase block")
    for label, raw in zip(("primary", "backup"), snapshots, strict=True):
        require(raw[ubi.PEB:2*ubi.PEB] == window, "Preloader disagrees with " + label)
    return dict(program=program, window=window, mtd0=snapshots[0], mtd1=snapshots[1])


def legacy_inputs(archive, program_path, old_policy):
    mtdpolicy.check_factory()
    abbackup._verify_boot_b(upgrade.read(backup.ORIGINAL / "mtd40", 32 << 20))
    volume, _ = ubi.original("b", backup.ORIGINAL)
    with upgrade.memory(ubi.payload(volume)) as fd:
        require(mtk.sha(inputs._read(fd, "etc/init.d/zmtk_boot_done", 4096)).hex() == OLD_B_S99,
                "unexpected signed old B boot service")
    policy = upgrade.read(old_policy, 8192)
    require(mtk.sha(policy).hex() == OLD_B_POLICY, "unrecognized old B permission capture")
    require(all(row[3] for row in mtdpolicy.validate(json.loads(policy))), "unexpected old B flags")
    program = upgrade.read(program_path, 228500)
    check_gfh(program, 228500, ab.GFH, (mtk.ROOT, mtk.IMAGE))

    # Stream just these three regular archive members, in the pinned archive
    # order. Keep the pre-bootfix partition table distinct from the 21-file
    # recovery capture, which does not include mtd1.
    names = ("preloader", "preloader_backup")
    with upgrade.regular(archive, 128 << 20) as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == AB256_ARCHIVE,
                "unrecognized AB256 archive")
        fd = stream.fileno()
        raw = subprocess.check_output(["tar", "-xOf", upgrade.proc(fd), "partitions.sha256",
                                       *("check/" + name for name in names)], pass_fds=(fd,), timeout=30)
    table = raw[:-(6 << 20)]
    require(mtk.sha(table).hex() == AB256_SUMS, "unexpected AB256 partition manifest")
    sums = {name: digest for digest, name in (line.split("  ") for line in table.decode().splitlines())}
    require(sums["pmt"] == trial.PMT, "archive does not describe the same AB256 PMT")
    snapshots = (raw[len(table):-(2 << 20)], raw[-(2 << 20):])
    for name, data in zip(names, snapshots, strict=True):
        require(mtk.sha(data).hex() == sums[name], "changed historical " + name)
    return window_images(program, snapshots, AB256_WINDOW)


def inputs_for_guest(factory, payload):
    raw = upgrade.read(factory / "SHA256SUMS.txt", 8192)
    require(mtk.sha(raw).hex() == MANIFEST, "unrecognized 013424 capture manifest")
    sums = {name: digest for digest, name in (line.split("  ") for line in raw.decode().splitlines())}
    pmt = checked_file(factory, sums, "02_Common/pmt", 2 * ubi.PEB)
    geometry = mtdpolicy.geometry()
    entry = struct.Struct("<64sQ8xQ8x")
    for base in (0, ubi.PEB):
        for i, (label, start, size) in enumerate(geometry[:4]):
            require(entry.unpack_from(pmt, base+8+i*entry.size) ==
                    (label.encode().ljust(64, b"\0"), size, start), "factory early PMT mismatch")

    require(payload.name == PROGRAM_NAME, "unexpected Preloader filename")
    program = upgrade.read(payload, 228516)
    check_gfh(program, 228516, FACTORY_PROGRAM, (mtk.FACTORY_013424, mtk.FACTORY_013424))
    snapshots = [checked_file(factory, sums, "02_Common/" + label, size)
                 for label, _, size in geometry[:2]]
    media = window_images(program, snapshots, FACTORY_WINDOW)

    # Authenticate the factory extensions without importing them into AB256.
    for slot, prefix in (("a", "03_Slot_A/"), ("b", "04_Slot_B/")):
        ext = checked_file(factory, sums, prefix + "loader_ext_" + slot, 1 << 20)
        require(ext[:4] == mtk.MARK and ext[8:40] == b"loader_ext_dram".ljust(32, b"\0")
                and mtk.u32(ext, 52) == 512, "unexpected factory loader extension")
        cert = 512 + mtk.align(mtk.u32(ext, 4))
        end = cert
        for _ in range(2):
            end += 512 + mtk.align(mtk.u32(ext, end+4))
        require(end <= len(ext) and ext.count(b"\xff", end) == len(ext)-end, "bad extension trailer")
        mtk.check_013424_pair(ext[cert:end], ext[512:cert], ext[:512])

    return signed_guest(factory, sums), media


def rehearse(data, *, vendor=False, fault=None):
    faults = {None: "", "bad": " nandsim.badblocks=17", "erase": " nandsim.weakblocks=17:1"}
    require(fault in faults and (not fault or not vendor), "invalid simulator fault")
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        folder = Path(tmp)
        cc, cross_env = ubiprobe.toolchain()
        subprocess.run([cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror", "-static",
                        f"-DPROGRAM_BYTES={len(data['program'])}", HERE/"sim/abpreloader-window.c",
                        "-o", folder/"write-window"], env=cross_env, check=True, timeout=30)
        lines = ["dir /" + path + " 755 0 0" for path in
                 ("dev", "proc", "sys", "tmp", "bin", "sbin", "usr", "usr/sbin", "usr/lib",
                  "lib", "lib/upgrade", "etc", "etc/init.d", "data")]
        lines += ["nod /dev/console 600 0 0 c 5 1", "slink /bin/sh busybox 777 0 0",
                  "slink /lib/ld-musl-aarch64.so.1 libc.so 777 0 0",
                  f"file /init {HERE}/sim/abpreloader-init 700 0 0",
                  f"file /write-window {folder}/write-window 500 0 0"]
        applets = "awk cat cmp cp dd grep gzip hexdump ln mkdir mount poweroff rm sed tar tr"
        lines += [f"slink /bin/{name} busybox 777 0 0" for name in applets.split()]
        for name, blob in data.items():
            path = folder / Path(name).name
            path.write_bytes(blob)
            dest = "/" + name if name in GUEST_FILES else "/data/" + name
            lines.append(f"file {dest} {path} 500 0 0")
        (folder/"list").write_text("\n".join(lines)+"\n")
        cpio = subprocess.check_output([LINUX/"usr/gen_init_cpio", "-t", "0", folder/"list"])
        (folder/"rd").write_bytes(gzip.compress(cpio, compresslevel=1, mtime=0))
        local = TOP/"work/qemu/usr"
        cmd = ["qemu-system-aarch64"]
        env = os.environ.copy()
        if (local/"bin/qemu-system-aarch64").is_file():
            cmd = [local/"bin/qemu-system-aarch64", "-L", local/"share/qemu"]
            env["LD_LIBRARY_PATH"] = str(local/"lib")
        cmd += ["-no-user-config", "-nodefaults", "-no-reboot", "-nographic", "-nic", "none",
                "-monitor", "none", "-serial", "stdio", "-machine", "virt,gic-version=3",
                "-cpu", "cortex-a55", "-m", "384", "-kernel", LINUX/"arch/arm64/boot/Image",
                "-initrd", folder/"rd", "-append", "console=ttyAMA0 panic=1 loglevel=4 rdinit=/init "
                "rgtest=013424-preloader nandsim.id_bytes=0xad,0xa3,0x81,0x16,0x20 "
                "nandsim.overridesize=12 nandsim.bch=12 nandsim.parts=16,8,4,4"]
        cmd[-1] += (" rgwriter=vendor" if vendor else " rgwriter=window") + faults[fault]
        result = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, env=env, timeout=120)
        output = result.stdout.decode(errors="replace").replace("\r", "")
        expected = [f"RG-PL PASS {s} {option}" for s in "ab" for option in ("with", "without")]
        if fault:
            expected = ["RG-PL REJECT " + {"bad": "bad block mtd1", "erase": "S99 erase"}[fault]]
        require(result.returncode == 0 and [x for x in output.splitlines() if x.startswith("RG-PL")] ==
                expected and "Kernel panic" not in output, output[-2500:])
        return expected


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("factory", type=Path, help="013424 backup directory")
    cli.add_argument("payload", type=Path, help="013424-matched 228516-byte restore GFH")
    cli.add_argument("ab256_program", type=Path, help="historically matched AB256 GFH")
    cli.add_argument("--old-policy", type=Path, default=WORK/"resident/policy.json")
    cli.add_argument("--ab256-archive", type=Path,
                     default=TOP/"private/archives/AB256-pre-bootfix-20261213.tar.zst")
    args = cli.parse_args()
    guest, factory = inputs_for_guest(args.factory.resolve(), args.payload.resolve())
    historical = legacy_inputs(args.ab256_archive.resolve(), args.ab256_program.resolve(),
                               args.old_policy.absolute())
    for capture, media, vendor in (("013424 original", factory, True),
                                   ("013424 window", factory, False), ("AB256 window", historical, False)):
        for case in rehearse(guest | media, vendor=vendor):
            print(capture, case)
    for fault in ("bad", "erase"):
        print(*rehearse(guest | historical, fault=fault), sep="\n")


if __name__ == "__main__":
    main()
