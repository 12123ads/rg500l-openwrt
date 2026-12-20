"""QEMU-only nftables to PPE trial: signed OpenWrt userland, no host networking."""
import argparse
import gzip
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from firmware import HERE, TOP, WORK, adb, fullimage, image, ppe, ramcheck, ubiprobe, upgrade
from kernel import pack
from kernel.mtk import require

SRC = HERE / "sim"
DRIVER = Path("drivers/net/ethernet/mediatek")


def prepare(d, linux):
    """Only replace physical adapters and DMA. Keep the signed nftables module."""
    require("rg_ppe_accounted" in (linux / "include/linux/skbuff.h").read_text() and
            "mt6890_ppe_xmit" not in (linux / "net/netfilter/nf_flow_table_ip.c").read_text(),
            "need a plain firmware-sim-flows kernel with the accounting flag")
    net = d / "device"
    net.mkdir()
    platform = TOP / "kernel/src" / DRIVER
    for name in ("mt6890_foe.h", "mt6890_probe.h"):
        shutil.copyfile(platform / name, net / name)
    shutil.copyfile(linux / DRIVER / "mtk_ppe.h", net / "mtk_ppe.h")
    shutil.copyfile(SRC / "flows.c", net / "flows.c")
    driver = (platform / "mt6890_ppe.c").read_text()
    (net / "types.h").write_text(driver[driver.index("struct rg_slot {"):driver.index("/* Every software table write")])
    path = (driver[driver.index("static ssize_t rg_ppe_show"):driver.index("/* Caller holds RTNL")] +
            driver[driver.index("static struct rg_tuple rg_key"):])
    require("writel(" not in path and "readl(" not in path and "dma_alloc" not in path,
            "unexpected hardware access in selected data path")
    (net / "path.h").write_text(path)
    (net / "Makefile").write_text("obj-m := flows.o\n")
    _, env = ubiprobe.toolchain()
    subprocess.run(["make", "-s", "-C", linux, "M=" + str(net), "modules"],
                   env=env, check=True, timeout=100)
    return net / "flows.ko"


def run(d, linux, boot, pin, *, withdraw=False):
    original = upgrade.read(boot, pack.BOOT_SIZE)
    require(fullimage.sha(original) == pin, "unexpected RAM receipt")
    kernel = image.validated(original, ramcheck.canonical_tree("ppe-forward"))
    image.check_kernel(kernel)
    require(b"mt6890_ppe_xmit" in kernel, "missing PPE kernel")
    archive = ramcheck.archive(kernel)
    dest = "lib/modules/6.18.67/nf_flow_table.ko"
    tracking = "lib/modules/6.18.67/nf_conntrack.ko"
    names = (dest, tracking, ramcheck.TRIAL, ramcheck.PPE, ramcheck.MODEM, "etc/rg500l/model")
    files = adb.members(archive, names)
    require(files.get(ramcheck.TRIAL) == b"RAM\n" and ramcheck.PPE in files and tracking in files and
            ramcheck.MODEM in files and "etc/rg500l/model" not in files and
            all(sym in files.get(dest, b"") for sym in (b"mt6890_ppe_xmit", b"mt6890_ppe_forget")),
            "need the PPE forwarding RAM trial with its own netfilter hooks")
    print("Signed nf_flow_table.ko SHA256", fullimage.sha(files[dest]), flush=True)
    print("Signed nf_conntrack.ko SHA256", fullimage.sha(files[tracking]), flush=True)
    module = prepare(d, linux)
    (d / "autoload").write_text("flows\n")
    (d / "list").write_text(f"file /lib/modules/6.18.67/flows.ko {module} 644 0 0\n"
                            f"file /etc/modules-boot.d/05-flow-test {d}/autoload 644 0 0\n"
                            f"file /etc/rc.d/S99zz-flows {SRC}/flows-check 755 0 0\n")
    extra = subprocess.check_output([linux / "usr/gen_init_cpio", "-t", "0", d / "list"])
    (d / "rd").write_bytes(gzip.compress(archive + bytes(-len(archive) % 4) + extra, mtime=0))
    local = TOP / "work/qemu/usr"
    env = os.environ.copy()
    cmd = ["qemu-system-aarch64"]
    if (local / "bin/qemu-system-aarch64").is_file():
        cmd = [local / "bin/qemu-system-aarch64", "-L", local / "share/qemu"]
        env["LD_LIBRARY_PATH"] = str(local / "lib")
    cmd += ["-no-user-config", "-nodefaults", "-no-reboot", "-nographic", "-nic", "none",
            "-monitor", "none", "-serial", "stdio", "-cpu", "cortex-a55", "-m", "1024", "-smp", "4",
            "-kernel", linux / "arch/arm64/boot/Image", "-initrd", d / "rd",
            "-append", "console=ttyAMA0 panic=1 loglevel=7 rgtest=qemu", "-machine"]
    machine = "virt,gic-version=3"
    subprocess.run([*cmd, machine + ",dumpdtb=" + str(d / "board.dtb")], env=env,
                   stdin=subprocess.DEVNULL, check=True, timeout=15)
    subprocess.run(["fdtput", d / "board.dtb", "/chosen", "rg500l,flow-simulation"], check=True)
    if withdraw:
        subprocess.run(["fdtput", d / "board.dtb", "/chosen", "rg500l,withdraw"], check=True)
    for proto in ("udp", "tcp"):
        if proto == "tcp":
            subprocess.run(["fdtput", d / "board.dtb", "/chosen", "rg500l,flow-tcp"], check=True)
        console = d / (proto + ".log")
        with console.open("wb") as log:
            subprocess.run([*cmd, machine, "-dtb", d / "board.dtb"], env=env, stdin=subprocess.DEVNULL,
                           stdout=log, stderr=subprocess.STDOUT, timeout=130, check=True)
        validate(proto, console.read_text(errors="replace"), withdraw=withdraw)


def validate(proto, contents, *, withdraw=False):
    require("RG-FLOW-PASS" in contents and "Power down" in contents and
            not any(x in contents for x in ("Kernel panic", "RG-FLOW-STOP", "WARNING:", "Oops:")),
            contents[-1800:])
    require("RG-FLOW fixture " + proto in contents and "RG-FLOW-RETIRED" in contents and
            "RG-FLOW-CLEAN " + proto in contents and
            contents.count("RG-ACCT ") == 3 and "server=12 client=12 invalid=0 " in contents and
            "RG-FLOW unexpected" not in contents, "incomplete end-to-end evidence")
    require(contents.count("RG-FLOW-WITHDRAW " + proto) == int(withdraw), "wrong withdrawal scenario")
    require(contents.count(f"RG-FLOW-LATE {proto} discarded=1") == int(withdraw),
            "missing late return or duplicate discard")
    lines = re.findall(r"^RG-ACCT (.*)$", contents, re.M)
    for line, count, endpoint in zip(lines, (5, 5, 7), (1, 3, 3), strict=True):
        size = 76 * count - (36 if proto == "tcp" else 0)
        require(line.count(f"packets={count} bytes={size} ") == 2 and
                f"dst=203.0.113.{endpoint} sport=54321 dport=41001" in line and
                f" {proto} " in line and ("[OFFLOAD]" in line) == (not withdraw or count != 7), "wrong guest conntrack accounting")
    samples = re.findall(r"^RG-COUNTERS (\w+)\n(running=.*?\nup .*?\ndown .*?)\n", contents, re.M)
    expected_tags = ["offload", "firstmiss", "redial"] + ([] if withdraw else ["fallback"])
    require([tag for tag, _ in samples] == expected_tags, "missing flow proof")
    for tag, snapshot in samples:
        parsed = ppe.snapshot(snapshot)
        fallback = tag in ("firstmiss", "fallback")
        expected = "software-fallback" if fallback else "flow-counter-advanced"
        require(parsed.get("same_flow") == 1 and parsed["bridge_submitted"] and not parsed["discarded"] and
                all(parsed[dir]["result"] == expected for dir in ("up", "down")),
                "wrong simulated flow verdict: " + snapshot)
        for direction in ("up", "down"):
            stats = parsed[direction]
            if fallback:
                misses = 1 if tag == "firstmiss" else 2
                require(stats["misses"] == stats["fallback"] == misses and stats["failed"] and
                        stats["return"]["reason"] == "miss", "unconfirmed miss")
            else:
                require(stats["ready"] and stats["delta"] == stats["flow_packets"] > 0 and
                        (direction == "down" or stats["translated"] == stats["delta"]),
                        "unconfirmed translation")
        print("PASS QEMU", proto, tag, expected, flush=True)
    if withdraw:
        print("PASS QEMU", proto, "in-flight miss after withdrawal, accounting exact", flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("linux", type=Path)
    parser.add_argument("boot", type=Path)
    parser.add_argument("pin")
    parser.add_argument("--withdraw", action="store_true", help="retire both slots before miss reinjection")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        run(Path(tmp), args.linux.absolute(), args.boot.absolute(), args.pin, withdraw=args.withdraw)
