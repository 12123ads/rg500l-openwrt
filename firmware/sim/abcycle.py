"""Host and guest adapters for the AB256 shared-NAND factory simulation."""
import gzip
import tempfile
import hashlib
import json
import os
import shutil
import struct
import subprocess
import time

from kernel.mtk import require, boot_tree
from firmware import HERE, TOP, abbuild, abmedia, abseed, abrelease as ar, check, fullimage, image, mtdpolicy, ubi, upgrade
from firmware.sim import abpreloader

SRC = HERE / "sim"
PAGE, PAGES = 4096, 262144
META = 0x50000000
SIZE = META + 4096 + PAGES // 8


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


def prepare_simulator(d, linux, token):
    config = (linux/".config").read_text().splitlines()
    require("CONFIG_MTD_NAND_NANDSIM=m" in config and "CONFIG_MTD_UBI_BLOCK=y" in config and
            "CONFIG_VIRTIO_BLK=y" in config and "CONFIG_MODULES=y" in config,
            "need a modular nandsim simulation kernel")
    _, env = image.toolchain()
    shutil.copyfile(linux/"drivers/mtd/nand/raw/nandsim.c", d/"nandsim.c")
    subprocess.run(["patch","--fuzz=0","--batch","-p1","-s","-i",SRC/"cycle-cache.patch"],
                   cwd=d, check=True)
    src = d/"nandsim.c"
    src.write_text(src.read_text().replace('MODULE_DESCRIPTION ("The NAND flash simulator");',
                   'MODULE_INFO(description, "QEMU persistent NAND lab");'))
    flags = "ccflags-y += -DCONFIG_NANDSIM_MAX_PARTS=64\n"
    (d/"Makefile").write_text("obj-m := nandsim.o\n" + flags)
    (d/"disk-id.h").write_text(f'#define RG_TOKEN "{token}"\n#define RG_META {META}ULL\n')
    subprocess.run(["make","-s","-C",linux,"M="+str(d),"modules"],env=env,check=True,timeout=90)
    with (d/"flash").open("xb") as f:
        f.truncate(SIZE)
        f.seek(META)
        f.write(token.encode()+b"\0")
        f.flush()
        os.fsync(f.fileno())


def digest(path):
    with upgrade.regular(path, SIZE) as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def publish(path, obj):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(abseed._json(obj))
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def decide(folder, control):
    require(len(control) == 8 and {control[0], control[4]} == {14, 15}
            and all(control[i+1] <= 6 and control[i+2] <= 1 and not control[i+3]
                    for i in (0, 4)), "invalid AB0 state")
    active = 0 if control[0] == 15 else 1
    if control[4*active+1] == 6:
        active ^= 1
    slot = "ab"[active]
    selected = abpreloader.selection(folder, control, slot)
    require(selected[4*active] == 15, "loader priority mismatch")
    return slot, selected


class Partition:
    def __init__(self, medium, slot):
        self.medium = medium
        self.start = mtdpolicy.geometry()[abmedia.SLOTS[slot][0]][1]
        self.offset = 0

    def read(self, size):
        require(self.offset + size <= ubi.ROOT_LIMIT, "read outside root")
        data = self.medium.read(self.start + self.offset, size)
        self.offset += size
        return data


def records(medium):
    start = mtdpolicy.geometry()[3][1] + 2048
    copies = [medium.read(start + i * ubi.PEB, 32) for i in range(4)]
    require(all(c[:8] == b"\0AB0" + b"\xff"*4 and c[16:] == copies[0][16:]
                for c in copies), "bad AB0 envelope")
    return [c[8:16] for c in copies]


def scanner(folder, candidate, serial):
    b = candidate.bundle
    tmp = folder / ("scanner-" + b.slot)
    tmp.mkdir()
    abbuild.release_initramfs(tmp, ubi.payload(candidate.volume), candidate.volume, b.slot,
                             serial=serial, med=image.MED_RESIDENT_DT in boot_tree(b.boot))
    # The physical boot hook includes OpenWrt's original set_state definition.
    # Keep it in the guest too, after adapting only the early ROM path and I/O.
    prefix = (abbuild.NAND / "01_rg500l_ab").read_bytes()
    mode = mtdpolicy.release_action(b.slot)
    prefix = prefix.replace(b"@SLOT@", b.slot.encode()).replace(b"@ACTION@", mode.encode())
    script = (tmp / "preinit").read_bytes()
    require(script.startswith(prefix + b"\n") and b"set_state" in script[len(prefix):],
            "incomplete OpenWrt preinit")
    with (folder / "hook").open("ab") as out:
        out.write(script[len(prefix):])
    src = folder / ("scan-" + b.slot + ".c")
    src.write_text(f"""#define RESIDENT
#define RESIDENT_WRITABLE_MASK RG_EXPECTED_MASK
#define ROOT_BYTES {len(candidate.volume)}
#define ROOT_DIGEST "{fullimage.sha(candidate.volume)}"
#define main unused_init_{b.slot}
#include "{tmp}/persistboot.c"
#undef main
void scan_{b.slot}(int fd)
{{
    log_fd = STDERR_FILENO;
    check_root_mtd(fd);
    check_initialized(fd);
}}
""")
    return src


def make_inputs(opts, folder, pair, initial, active, before, selected, cmd, cpio):
    pm = mtdpolicy.geometry()
    end = 0
    for _, offset, size in pm:
        require(offset == end and size % ubi.PEB == 0, "noncontiguous factory NAND geometry")
        end += size
    require(0 < end < PAGE * PAGES, "missing NAND spare tail")
    pebs = (*[size // ubi.PEB for _, _, size in pm], (PAGE * PAGES - end) // ubi.PEB)
    nand_args = "id_bytes=0xad,0xa3,0x81,0x16,0x20 overridesize=12 bch=12 cache_file=/dev/vda parts=" + ",".join(map(str, pebs[:-1]))
    rows = [f'#define EXPECTED_CMD "{cmd}\\n"', f'#define INITIAL {int(initial)}',
            f'#define ACTIVE {active}',
            f'#define ROOT_LEBS {len(pair[active].volume)//ubi.LEB}',
            f'#define NAND_ARGS "{nand_args}"',
            "static const unsigned sizes[] = {" + ",".join(map(str, pebs)) + "};",
            "static const unsigned char transitions[][8] = {" +
            ",".join("{" + ",".join(map(str, v)) + "}" for v in (before, selected)) + "};"]


    def member(name, data):
        if initial:
            (folder / name).write_bytes(data)
            cpio.append(f"file /mnt/{name} {folder}/{name} 400 0 0")
        return f'{{"/mnt/{name}",{len(data)},"{fullimage.sha(data)}"}}'

    parts = ["{" + ",".join(member(f"{c.bundle.slot}{i}", raw)
             for i, raw in enumerate(c.bundle.parts())) + "}" for c in pair]
    rows += ["static const struct piece parts[2][3] = {" + ",".join(parts) + "};",
             "static const char *roots[] = {" +
             ",".join(f'"{fullimage.sha(c.volume)}"' for c in pair) + "};"]
    if initial:
        layout = mtdpolicy.geometry()
        items = sorted((index, name, b) for name, (a, b) in ar.slot_pairs().items()
                       if name not in ar.SYSTEM for index in (a, b))
        blobs, offsets, shared = [], [], {}
        for index, name, source in items:
            _, offset, size = layout[index]
            key = source
            if key not in shared:
                data = upgrade.read(opts.backup / f"mtd{source}", size)
                require(len(data) == size and fullimage.sha(data) == opts.pins[name],
                        "wrong simulated baseline " + name)
                shared[key] = member(f"mtd{key}", data)
            blobs.append(shared[key])
            offsets.append(str(offset))
        rows += ["static const struct piece pinned[] = {" + ",".join(blobs) + "};",
                 "static const unsigned offsets[] = {" + ",".join(offsets) + "};"]
    (folder / "inputs.h").write_text("\n".join(rows) + "\n")


def ramdisk(opts, disk, tmp, pair, initial, active, before, selected, cmd, action, serial):
    mode = mtdpolicy.release_action("ab"[active])
    probe = SRC / "abfactory-check"
    subprocess.run(["bash", SRC / "abcycle-check", "--prepare-factory", tmp, "ab"[active], mode],
                   cwd=TOP, check=True)
    cpio = [f"dir /{n} 755 0 0" for n in ("dev", "proc", "sys", "mnt", "base", "rw", "new")]
    cpio += ["nod /dev/console 600 0 0 c 5 1", f"file /init {tmp}/init 755 0 0",
             f"file /sim.ko {disk}/nandsim.ko 400 0 0", f"file /probe {probe} 700 0 0",
             f"file /hook {tmp}/hook 444 0 0", f"file /mnt/manager {tmp}/rg-ab 700 0 0"]
    fields = {"token": opts.token, "action": action}
    for name, value in fields.items():
        (tmp / name).write_text(value + "\n")
        cpio.append(f"file /mnt/{name} {tmp}/{name} 400 0 0")
    abbuild.program(tmp, "modem-cli", (SRC / "abfactory-modem.c",),
                    flags=(f"-DSIM_ENDC={json.dumps(opts.endc)}",))
    cpio.append(f"file /mnt/modem-cli {tmp}/modem-cli 500 0 0")
    if action == "factory-submit":
        cpio.append(f"file /mnt/ota.tar {opts.archive} 400 0 0")
    make_inputs(opts, tmp, pair, initial, active, before, selected, cmd, cpio)
    abbuild.headers(tmp, opts.pins, opts.backup)
    flags = ("-I", disk, "-I", SRC, "-Wno-unused-function", "-Wno-unused-const-variable")
    runtime = tuple(n for n in abbuild.RUNTIME if n not in ("abboard.c", "abio.c"))
    # Only annotate refusals in the disposable copy. Do not log host keys,
    # snapshots, CLI arguments, or the trial login.
    manager = tmp / "guest-manager.c"
    source = (abbuild.NAND / "abmanager.c").read_text()
    manager.write_text(source.replace("return -1;",
        r'do { dprintf(2,"ABCYCLE manager refused line %d errno %d\n",__LINE__,errno); return -1; } while (0);'))
    entry = SRC / "abfactory-entry.c"
    abbuild.manager(tmp, entry, flags=flags, sources=(*runtime, SRC / "abvirtual.c"))
    scan = scanner(tmp, pair[active], serial)
    abbuild.program(tmp, "init", (SRC / "abcycle.c", scan), flags=flags)
    (tmp / "list").write_text("\n".join(cpio) + "\n")
    with (tmp / "rd").open("wb") as dest, gzip.GzipFile(fileobj=dest, mode="wb", compresslevel=1,
                                                       mtime=0) as archive:
        with subprocess.Popen([opts.linux / "usr/gen_init_cpio", "-t", "0", tmp / "list"],
                              stdout=subprocess.PIPE) as p:
            shutil.copyfileobj(p.stdout, archive, 1 << 20)
            require(p.wait() == 0, "initramfs generation failed")
    require(initial or (tmp / "rd").stat().st_size < 5 << 20,
            "unexpected recovery payload")


def execute(opts, disk, tmp, folder, cmdline, mode):
    cmd, env, ssh, https = check.qemu_command(opts.linux / "arch/arm64/boot/Image")
    cmd[-1] = cmdline
    cmd[cmd.index("-m")+1] = "2048"
    # virtio discovery order is not stable across QEMU machine versions.
    cmd[cmd.index("-netdev")+1] = "user,id=lan,restrict=on,ipv6=off"
    cmd[cmd.index("virtio-net-device,netdev=lan")] += ",mac=02:00:00:00:78:01"
    mgmt = ("user,id=usb,restrict=on,ipv6=off,net=192.168.77.0/24,host=192.168.77.2,"
            f"hostfwd=tcp:127.0.0.1:{ssh}-192.168.77.1:22,"
            f"hostfwd=tcp:127.0.0.1:{https}-192.168.77.1:443")
    cmd += ["-no-user-config", "-initrd", tmp / "rd", "-drive",
            f"file={disk}/flash,format=raw,if=none,id=nand", "-device", "virtio-blk-device,drive=nand",
            "-netdev", mgmt, "-device", "virtio-net-device,netdev=usb,mac=02:00:00:00:77:01"]
    dtb = tmp / "virt.dtb"
    subprocess.run([*cmd, "-machine", f"dumpdtb={dtb}"], env=env, cwd=tmp, check=True, timeout=20)
    subprocess.run(["fdtput", "-t", "s", dtb, "/chosen", "rg500l,action", mode], check=True)
    cmd.extend(("-dtb", dtb))
    start = time.monotonic()
    trace = folder / "serial"
    with trace.open("xb") as log:
        proc = subprocess.run(cmd, env=env, cwd=tmp, stdin=subprocess.DEVNULL, stdout=log,
                              stderr=subprocess.STDOUT, timeout=600)
    output = trace.read_bytes().replace(b"\r", b"")
    require(proc.returncode == 0 and b"Kernel panic" not in output, f"guest failed, see {trace}")
    return output, round(time.monotonic()-start, 3)
