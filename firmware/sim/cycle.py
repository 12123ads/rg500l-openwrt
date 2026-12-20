"""A to trial B to recovery A on one disposable QEMU NAND including OOB."""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import struct
import subprocess
import tempfile
import time

from kernel.mtk import require
from firmware import (HERE, TOP, WORK, abpair, abupdate, dual, fullimage, migrate, mtdpolicy,
                      ubi, ubiprobe, upgrade)
from firmware.full import install
from firmware.sim import ab

SRC = HERE / "sim"
PAGE, PAGES = 4096, 262144
META = 0x50000000
SIZE = META + 4096 + PAGES // 8
NAND_ARGS = ("id_bytes=0xad,0xa3,0x81,0x16,0x20 overridesize=12 bch=12 cache_file=/dev/vda "
             "parts=" + ",".join(map(str, ab.PEBS[:-1])))
STAGES = ("current", "pending", "recovery")
CONFIGS = ("system", "network", "dhcp", "firewall")


class Medium:
    """Read the host-side page map independently of all guest results."""

    def __init__(self, disk, token):
        self.disk = disk
        require(disk.stat().st_size == SIZE and not disk.is_symlink(), "wrong virtual disk")
        with disk.open("rb") as f:
            f.seek(META)
            header = f.read(4096)
            require(header[:len(token)+1] == token.encode()+b"\0", "disk identity mismatch")
            page, block, pages, self.stride = struct.unpack_from("<4I", header, 64)
            require((page, block, pages) == (PAGE, 64, PAGES) and PAGE < self.stride <= 5120,
                    "wrong virtual flash geometry")
            self.bitmap = f.read(PAGES//8)
            require(len(self.bitmap)==PAGES//8, "short page map")

    def read(self, offset, length):
        require(0 <= offset and offset+length <= PAGE*PAGES and length > 0, "bad read range")
        data = bytearray()
        with self.disk.open("rb") as f:
            while length:
                page, col = divmod(offset, PAGE)
                n = min(PAGE-col, length)
                if self.bitmap[page//8] & (1 << (page % 8)):
                    f.seek(page*self.stride + col)
                    chunk = f.read(n)
                    require(len(chunk)==n, "short page")
                    data += chunk
                else:
                    data += b"\xff"*n
                offset += n
                length -= n
        return bytes(data)

    def control(self):
        records = [self.read(28*ubi.PEB + i*ubi.PEB + 2048, 32) for i in range(4)]
        head = records[0]
        require(len(set(records))==1 and head[:8] == b"\0AB0"+b"\xff"*4 and
                head[16:]==b"\xff"*16, "control records disagree")
        return head[8:16]

    def verify_loader_input(self, bundle):
        """Read the simulated boot and signature at the pinned physical offsets.
        Compare padding too. Identity of the signed volume is enforced by PID 1
        after the real UBI driver has reconstructed the logical mapping.
        """
        require(bundle.slot in abupdate.SLOTS, "invalid boot slot")
        geo = mtdpolicy.geometry()
        _, sig, boot = abupdate.SLOTS[bundle.slot]
        for index, data in ((sig, bundle.signature), (boot, bundle.boot)):
            label, offset, capacity = geo[index]
            require(label.endswith("_" + bundle.slot) and 0 < len(data) <= capacity,
                    "mismatched logical slot")
            for off in range(0, capacity, ubi.PEB):
                expected = data[off:off+ubi.PEB].ljust(ubi.PEB, b"\xff")
                require(self.read(offset + off, ubi.PEB) == expected, "wrong virtual " + label)

    def extent_hash(self, first, count):
        require(first >= 0 and count > 0 and first + count <= 4096, "invalid NAND extent")
        start = first*64
        size = count*64
        digest = hashlib.sha256(self.bitmap[start//8:(start+size)//8])
        with self.disk.open("rb") as f:
            f.seek(start*self.stride)
            left = size*self.stride
            while left:
                chunk = f.read(min(left, 1 << 20))
                require(chunk, "truncated raw NAND")
                digest.update(chunk)
                left -= len(chunk)
        return digest.hexdigest()

    def immutable(self, slot):
        return self.extent_hash(sum(ab.PEBS[:(5 if slot=="a" else 9)]), 132)

    def slot(self, slot):
        return self.extent_hash(sum(ab.PEBS[:(5 if slot=="a" else 9)]), 132+1024)


def lose_table(folder, token, pending):
    """Hide one layout block in the disposable simulator bitmap only."""
    path = folder / "flash"
    disk = Medium(path, token)
    require(disk.control() == pending == bytes.fromhex("0e0001000f050000"),
            "expected an untried B")
    first = sum(ab.PEBS[:11])
    require((first * ubi.PEB, ab.PEBS[11] * ubi.PEB) == mtdpolicy.geometry()[42][1:],
            "wrong virtual B geometry")
    tables = {}
    for peb in range(first, first + ab.PEBS[11]):
        vid = disk.read(peb * ubi.PEB + PAGE, 64)
        if vid == b"\xff" * 64:
            continue
        require(vid.startswith(b"UBI!\x01\x01") and ubi.check_crc(vid), "bad virtual VID")
        volume, number = struct.unpack_from(">II", vid, 8)
        if volume == ubi.LAYOUT:
            require(number in (0, 1) and number not in tables, "unexpected layout copies")
            tables[number] = peb
    require(len(tables) == 2, "missing layout before fault")
    # Remove the 64 page-valid bits. Do not modify any user data, ECC,
    # package, signature, control page or raw page in the backing file.
    offset = tables[1] * 8
    expected = disk.bitmap[:offset] + bytes(8) + disk.bitmap[offset+8:]
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_size == SIZE and st.st_nlink == 1 and
                os.pread(fd, len(token)+1, META) == token.encode()+b"\0" and
                os.pread(fd, len(disk.bitmap), META + 4096) == disk.bitmap, "unexpected simulator")
        require(os.pwrite(fd, bytes(8), META + 4096 + offset) == 8, "short fault injection")
        os.fsync(fd)
    finally:
        os.close(fd)
    after = Medium(path, token)
    require(after.bitmap == expected != disk.bitmap, "incorrect fault location")
    print("CYCLE virtual B layout LEB 1 unavailable at PEB", tables[1] - first, flush=True)
    return after.slot("b")


def early_rejection(output):
    lines = output.splitlines()
    markers = (b"RG-OVERLAY uninitialized", b"RG-OVERLAY FAIL")
    require(all(lines.count(m) == 1 for m in markers) and
            lines.index(markers[0]) + 1 == lines.index(markers[1]) and
            b"Restarting system" in b"\n".join(lines[lines.index(markers[1])+1:]) and
            not any(x in output for x in (b"CYCLE ", b"CYCLE-", b"RG-OVERLAY rejected",
                                          b"RG-OVERLAY root mismatch", b"RG-AB STOP", b"Kernel panic")),
            "unexpected early boot verdict: " + output[-1200:].decode(errors="replace"))


def prepare_simulator(d, linux, token, *, factory=False):
    config = (linux/".config").read_text().splitlines()
    require("CONFIG_MTD_NAND_NANDSIM=m" in config and "CONFIG_MTD_UBI_BLOCK=y" in config and
            "CONFIG_VIRTIO_BLK=y" in config and "CONFIG_MODULES=y" in config,
            "need a modular nandsim simulation kernel")
    _, env = ubiprobe.toolchain()
    shutil.copyfile(linux/"drivers/mtd/nand/raw/nandsim.c", d/"nandsim.c")
    subprocess.run(["patch","--fuzz=0","--batch","-p1","-s","-i",SRC/"cycle-cache.patch"],
                   cwd=d, check=True)
    src = d/"nandsim.c"
    src.write_text(src.read_text().replace('MODULE_DESCRIPTION ("The NAND flash simulator");',
                   'MODULE_INFO(description, "QEMU persistent NAND lab");'))
    flags = "ccflags-y += -DCONFIG_NANDSIM_MAX_PARTS=64\n" if factory else ""
    (d/"Makefile").write_text("obj-m := nandsim.o\n" + flags)
    (d/"disk-id.h").write_text(f'#define RG_TOKEN "{token}"\n#define RG_META {META}ULL\n')
    subprocess.run(["make","-s","-C",linux,"M="+str(d),"modules"],env=env,check=True,timeout=90)
    with (d/"flash").open("xb") as f:
        f.truncate(SIZE)
        f.seek(META)
        f.write(token.encode()+b"\0")
        f.flush()
        os.fsync(f.fileno())


def scanners(folder, candidates):
    """Link the very same pre-attach checks used by the two signed initramfs."""
    paths = []
    for slot, (bundle, data) in enumerate(candidates):
        require(bundle.slot == "ab"[slot], "scanner slot mismatch")
        mask = "0x0000040000000000ULL" if slot else mtdpolicy.mask(dual.policy())
        volume = ubi.root_volume(bundle.media)
        path = folder / ("scan-" + bundle.slot + ".c")
        defines = f"""#define RESIDENT
#define RESIDENT_WRITABLE_MASK {mask}
#define ROOT_BYTES {len(volume)}
#define ROOT_DIGEST "{fullimage.sha(volume)}"
#define main unused_resident_init_{slot}
"""
        # Keep these functions in a separate translation unit. No device
        # selection, reset or mount paths from resident PID 1 are entered.
        wrapper = f"""
#undef main
void scan_{bundle.slot}(int fd)
{{
    log_fd = STDERR_FILENO;
    check_root_mtd(fd);
    check_initialized(fd);
}}
"""
        path.write_bytes(defines.encode() + data["scanner"] + wrapper.encode())
        paths.append(path)
    return paths


def boot(d, linux, token, stage, candidates, factory, records, manifest, signature, public, *,
         corrupt_config=False, missing_table=False):
    """Only the first guest receives a provisioner and the payloads."""
    cc, env = ubiprobe.toolchain()
    usr = upgrade.HOST.parent.parent / install.TARGET / "usr"
    sub = d/STAGES[stage]
    sub.mkdir(mode=0o700)
    slot = int(stage == 1)
    cmdline = (f"console=ttyAMA0 panic=1 loglevel=5 rgtest={token} bootslot={'ab'[slot]} "
               f"rgstage={STAGES[stage]}")
    damaged = corrupt_config and stage == 1
    if damaged:
        cmdline += " rgfault=config"
    rows = [f'#define DAMAGED_CONFIG {int(damaged)}', f'#define EXPECTED_CMD "{cmdline}\\n"', f'#define STAGE {stage}',
            f'#define NAND_ARGS "{NAND_ARGS}"',
            "static const unsigned sizes[] = {" + ",".join(map(str, ab.PEBS)) + "};",
            "static const unsigned char transitions[][8] = {"]
    rows.extend("{" + ",".join(map(str,r)) + "}," for r in records[:4])
    rows.append("};")
    require(set(CONFIGS) <= migrate.CONFIGS, "unexpected migration policy")
    rows.append("static const char *selected[] = {" + ",".join(f'"{v}"' for v in CONFIGS) + "};")
    cpio = [f"dir /{n} 755 0 0" for n in ("dev","proc","sys","mnt","base","rw","new")]
    cpio += ["nod /dev/console 600 0 0 c 5 1",f"file /init {sub}/init 755 0 0",
             f"file /sim.ko {d}/nandsim.ko 400 0 0", f"file /probe {SRC}/cycle-check 700 0 0"]
    if slot:
        cpio.append(f"file /mnt/diagnose {SRC}/cycle-watch 700 0 0")
        cpio.append(f"file /migrate {SRC}/cycle-migrate 700 0 0")
    (sub/"hook").write_bytes(candidates[slot][1]["hook"])
    (sub/"token").write_text(token+"\n")
    cpio += [f"file /hook {sub}/hook 444 0 0", f"file /mnt/token {sub}/token 400 0 0"]

    def member(name, data):
        if stage == 0:
            (sub/name).write_bytes(data)
            cpio.append(f"file /mnt/{name} {sub}/{name} 400 0 0")
        return f'{{"/mnt/{name}",{len(data)},"{fullimage.sha(data)}"}}'

    def pieces(tag, bundle):
        return "{" + ",".join(member(f"{tag}{i}",raw) for i, raw in enumerate(bundle.parts())) + "}"

    rows.append("static const struct piece parts[2][3] = {" +
                ",".join(pieces(b.slot,b) for b, data in candidates) + "};")
    rows.append("static const struct piece factory[] = " + pieces("orig",factory) + ";")
    rows.append("static const char *roots[] = {" +
                ",".join(f'"{fullimage.sha(ubi.root_volume(b.media))}"' for b, data in candidates) + "};")
    rows.append("static const struct piece manifest = " + member("manifest.json", manifest) + ";")
    if not stage:
        member("manifest.sig", signature)
        member("lab.pub", public)
        cpio.append(f"file /mnt/upgrade {sub}/init 700 0 0")
    if not stage:
        scanners(d, candidates)
    (sub/"inputs.h").write_text("\n".join(rows)+"\n")
    subprocess.run([cc,"-std=gnu11","-Os","-static","-s","-Wall","-Wextra","-Werror",
                    "-ffunction-sections","-fdata-sections","-Wl,--gc-sections",
                    "-I",sub,"-I",d,"-I",usr/"include","-I",ubiprobe.SRC,SRC/"cycle.c",
                    d/"scan-a.c",d/"scan-b.c","-L",usr/"lib","-lmbedcrypto",
                    "-o",sub/"init"], env=env, check=True, timeout=45)
    (sub/"list").write_text("\n".join(cpio)+"\n")
    raw = subprocess.check_output([linux/"usr/gen_init_cpio","-t","0",sub/"list"])
    require(not stage or len(raw) < 4 << 20, "payloads present in later guest")
    (sub/"rd").write_bytes(gzip.compress(raw,compresslevel=1,mtime=0))
    local = TOP/"work/qemu/usr"
    cmd = ["qemu-system-aarch64"]
    env = dict(os.environ)
    if (local/"bin/qemu-system-aarch64").is_file():
        cmd = [local/"bin/qemu-system-aarch64","-L",local/"share/qemu"]
        env["LD_LIBRARY_PATH"] = str(local/"lib")
    cmd += ["-no-user-config","-nodefaults","-nographic","-no-reboot","-monitor","none",
            "-serial","stdio","-machine","virt,gic-version=3","-cpu","cortex-a55","-smp","4",
            "-m","1536","-kernel",linux/"arch/arm64/boot/Image","-initrd",sub/"rd","-append",cmdline,
            "-drive",f"file={d}/flash,format=raw,if=none,id=nand","-device","virtio-blk-device,drive=nand"]
    for i in (0,1):
        cmd += ["-netdev",f"user,id=n{i},restrict=on,ipv6=off","-device",
                f"virtio-net-device,netdev=n{i},mac=02:00:00:00:07:0{i}"]
    start = time.monotonic()
    with (sub/"serial").open("wb") as log:
        result = subprocess.run(cmd,env=env,cwd=sub,stdin=subprocess.DEVNULL,stdout=log,
                                stderr=subprocess.STDOUT,timeout=410 if stage==1 else 180)
    elapsed = time.monotonic()-start
    output = (sub/"serial").read_bytes()
    for line in output.splitlines():
        if line.startswith(b"CYCLE ") and not line.startswith(b"CYCLE host"):
            print(line.decode(),flush=True)
    if missing_table and stage == 1:
        require(result.returncode == 0 and elapsed < 300, "early failure did not reboot promptly")
        early_rejection(output)
        print("PASS B uninitialized before UBI attach, reboot after", round(elapsed, 1), "s", flush=True)
        return None
    marker = (b"CYCLE-INSTALLED", b"CYCLE-PENDING", b"CYCLE-RECOVERED")[stage]
    if damaged:
        marker = b"CYCLE damaged configuration rejected"
        require(b"CYCLE management unavailable" in output and
                not any(s in output for s in (b"CYCLE-PENDING", b"CYCLE services",
                                              b"CYCLE restored", b"CYCLE-MIGRATION-FAILED")),
                "expected a blocked migration before management startup")
    require(result.returncode == 0 and marker in output and b"CYCLE-STOP" not in output and
            b"Kernel panic" not in output and b"RG-AB STOP" not in output and
            (b"Restarting system" if stage<2 else b"Power down") in output and
            (stage!=1 or elapsed>=300), output[-4000:].decode(errors="replace"))
    expected_scans = (["a", "b"], ["b"], ["a"])[stage]
    require(re.findall(r"^CYCLE pre-attach ([ab]) OK\r?$", output.decode(errors="replace"), re.M)
            == expected_scans, "missing signed pre-attach check")
    proof = re.findall(rb"CYCLE (?:config|host) ([a-f0-9]{64})",output)
    if damaged:
        require(not proof, "unexpected B service identity")
        print("PASS B migration stopped before services, reboot after", round(elapsed, 1), "s", flush=True)
        return None
    require(len(proof)==2, "missing identity proof")
    print("PASS",STAGES[stage],"after",round(elapsed,1),"s",flush=True)
    return proof


def run(opts):
    require(not (opts.lose_table and opts.corrupt_config), "select only one fault")
    a, b = abpair.check(opts.a,opts.pin_a,opts.b,opts.pin_b,opts.pair,opts.public)
    original = abupdate.Bundle("b", *(upgrade.read(opts.factory/p, native_limit)
        for p,native_limit in zip(abupdate.NAMES,(ubi.ROOT_LIMIT,3680,32<<20),strict=True)))
    original.validate()
    message = abpair.record((a,b),(opts.pin_a,opts.pin_b))
    signature = upgrade.read(opts.pair/"manifest.sig",256)
    upgrade.check_signature(message, signature, opts.public)
    public = upgrade.read(opts.public,4096)
    with tempfile.TemporaryDirectory(dir=WORK,prefix="cycle.") as name:
        folder = Path(name)
        token = "ab-"+secrets.token_hex(12)
        records = ab.preloader(folder,opts.program)[1]
        prepare_simulator(folder,opts.linux,token)
        proofs = []
        for stage in range(3):
            if stage:
                next_boot = Medium(folder/"flash",token)
                actual = next_boot.control()
                next_boot.verify_loader_input(b[0] if stage==1 else a[0])
                decision = ab.selection(folder,actual,"b" if stage==1 else "a")
                require(decision==records[stage+1],"preloader disagrees with on-disk state")
                print("Preloader",actual.hex(),"->",decision.hex(),flush=True)
            if stage == 1 and opts.lose_table:
                failed_b = lose_table(folder, token, actual)
            proofs.append(boot(folder, opts.linux, token, stage, (a,b), original, records,
                               message, signature, public, corrupt_config=opts.corrupt_config,
                               missing_table=opts.lose_table))
            disk = Medium(folder/"flash",token)
            require(disk.control()==records[stage+1],"unexpected NAND state after shutdown")
            hashes=tuple(disk.immutable(s) for s in ("a","b"))
            if stage==0:
                initial=hashes
                untouched_a=disk.slot("a")
            else:
                require(hashes==initial,"boot or root signature changed")
                if stage==1:
                    require(disk.slot("a")==untouched_a,"A changed while running B")
                    untouched_b=disk.slot("b")
                    if opts.lose_table:
                        require(untouched_b == failed_b, "B changed before rejection")
                else:
                    require(disk.slot("b")==untouched_b,"B changed after returning to A")
        require(proofs[0] == proofs[2], "A configuration or management identity changed")
        if opts.lose_table:
            require(proofs[1] is None, "damaged trial unexpectedly started")
            print("PASS shared NAND A -> lost B layout -> A, original identity and inactive extents")
            return
        if opts.corrupt_config:
            require(proofs[1] is None, "damaged trial unexpectedly started")
            print("PASS shared NAND A -> invalid B configuration -> A, original identity and inactive extents")
            return
        require(proofs[1][0]==proofs[0][0] and
                proofs[1][1]!=proofs[0][1],"configuration or SSH identity mismatch")
        print("PASS shared NAND A -> B timeout -> A, UCI, MACs, independent host keys and inactive extents")


if __name__=="__main__":
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for p in ("a","pin_a","b","pin_b","pair","public","factory","program","linux"):
        parser.add_argument(p,type=str if p.startswith("pin_") else lambda s: Path(s).absolute())
    fault = parser.add_mutually_exclusive_group()
    fault.add_argument("--lose-table", action="store_true",
                       help="hide one B layout block in the disposable NAND page map before preinit")
    fault.add_argument("--corrupt-config", action="store_true",
                        help="damage only the staged network file on the disposable B in QEMU")
    run(parser.parse_args())
