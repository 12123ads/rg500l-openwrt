"""Exercise the DPMAIF MED queue and mailbox lifecycle in a disconnected ARM64 guest."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from firmware import TOP, WORK, ramcheck
from firmware.sim.fixture import run_fixture
from kernel.mtk import require


def board(d, base, case):
    # The test region belongs only to guest RAM and is never mapped.
    prop = "01" if case == "mismatch" else "00"
    overlay = """/dts-v1/; /plugin/;
&{/} {
    #address-cells = <2>;
    #size-cells = <2>;
    medmcu@15f00000 {
        compatible = "mediatek,medmcu";
        mbox_count = <5>;
        scp_sramSize = <0x20000>;
        send_table = <TXPINS>;
        recv_table = <RXPINS>;
        reserve_memory_medmcu_desc = [00 00 XX 61 00 00 00 00 00 00 33 00 00 00 00 00];
    };
    reserved-memory {
        #address-cells = <2>;
        #size-cells = <2>;
        ranges;
        mblock-23-lk_medmcu_reserved {
            reg = <0 0x62000000 0 0x40000>;
            no-map;
        };
        mblock-24-lk_medmcu_reserved_desc {
            reg = <0 0x61000000 0 0x330000>;
            no-map;
        };
    };
};
"""
    board_dtb = d / "rg500l.dtb"
    board_dtb.write_bytes(ramcheck.canonical_tree("ppe-forward"))
    for tag, table in (("TXPINS", "send_table"), ("RXPINS", "recv_table")):
        cells = subprocess.check_output(["fdtget", "-t", "u", board_dtb, "/medmcu@15f00000", table],
                                        text=True, timeout=5).strip()
        overlay = overlay.replace(tag, cells)
    if case == "foreign":
        overlay += """&{/reserved-memory} { foreign@60000000 {
            reg = <0 0x60000000 0 0x10000>, <0 0x6132ffff 0 0x10000>; }; };"""
    if case == "firmware":
        overlay = overlay.replace("0x62000000", "0x60ff0000")
    if case == "missing-firmware":
        overlay = overlay.replace("mblock-23-lk_medmcu_reserved", "unrelated")
    if case == "sram":
        overlay = overlay.replace("0x20000", "0x10000")
    if case == "wrong-ready":
        overlay = overlay.replace("29 3 1 0", "29 1 1 0")
    if case == "pin":
        overlay = overlay.replace("11 2 18", "11 2 17")
    if case == "ack":
        overlay = overlay.replace("14 2 2 0", "14 2 2 1")
    if case == "alias":
        overlay = overlay.replace("11 2 18", "11 0 18 11 2 18")
    if case == "absent":
        overlay = re.sub(r" *reserve_memory_medmcu_desc = .*;", "", overlay)
    if case == "reusable":
        overlay = overlay.replace("no-map;", "reusable;")
    if case == "duplicate":
        overlay += """&{/reserved-memory} { mblock-25-lk_medmcu_reserved_desc {
            reg = <0 0x63000000 0 0x330000>; no-map; }; };"""
    if case != "match":
        overlay += '&{/chosen} { rg500l,expect-rejection; };'
    target = d / "med.dtb"
    subprocess.run(["dtc", "-q", "-@", "-I", "dts", "-O", "dtb", "-o", d/"med.dtbo", "-"],
                   input=overlay.replace("XX", prop), text=True, timeout=10, check=True)
    subprocess.run(["fdtoverlay", "-i", base, "-o", target, d/"med.dtbo"], timeout=10, check=True)
    return target


def run(d, linux, case):
    src = TOP / "kernel/src"
    hif = src / "drivers/misc/mediatek/eccci/hif"
    code = (hif / "ccci_hif_dpmaif.c").read_text()
    header = (hif / "ccci_hif_dpmaif.h").read_text()

    def part(text, begin, end):
        start = text.index(begin)
        return text[start:text.index(end, start)]

    # Extract the real stop, pre-stop, transition and notifier code.
    # IRQ, hardware, clock and buffer operations are trace-only substitutes.
    driver = part(header, "enum CCCI_DPMAIF_NOTIFY_EVENT", "#endif")
    driver += part(code, "#ifdef _DPMAIF_MED_SUPPORT_\n/* Match the existing QDONE", "static unsigned int  ringbuf_get_next_idx")
    driver += part(code, "int hif_empty_query(", "static int dpmaif_tx_release")
    driver += part(code, "static void dpmaif_ipi_rx_request(void)\n{", "static struct rg_med_mailbox *med_mailbox(")
    driver += part(code, "static struct rg_med_mailbox *med_mailbox(", "/* A successful claim")
    driver += part(code, "int rg_med_register_owner(", "\n#endif\n#endif")
    driver += part(code, "static int dpmaif_give_more(", "#ifdef _DPMAIF_MED_SUPPORT_\n/* Match")
    driver += part(code, "static void *med_queue_base(", "\n#endif")
    driver += part(code, "static int med_enable_clocks(", "static int med_start_locked")
    driver += part(code, "#ifdef _DPMAIF_MED_SUPPORT_\nstatic int med_stop_locked", "/* ===")
    driver += part(code, "#ifdef _DPMAIF_MED_SUPPORT_\nstatic int med_transition", "static struct ccci_hif_ops")
    require(not any(s in driver for s in ("writel(", "readl(", "ioremap(", "dma_unmap_")),
            "unexpected device operation")
    (d / "med-driver.h").write_text(driver)
    pool = (src / "include/linux/rg500l_med_pool.h").read_text()
    require(pool.count("rc = rg_med_map_one(pool);") == 1, "unexpected mapping loop")
    # Inject a single failed mapping at the end of the real allocation
    # loop. All successful buffers still use the guest Linux DMA API.
    (d/"rg500l_med_pool.h").write_text(pool.replace("rc = rg_med_map_one(pool);",
        "rc = pool->mapped == fail_map ? -EIO : rg_med_map_one(pool);"))
    for name in ("rg500l_med.h", "rg500l_med_of.h", "rg500l_med_stop.h", "rg500l_med_link.h", "rg500l_med_mbox.h", "rg500l_med_dma.h"):
        shutil.copyfile(src / "include/linux" / name, d / name)
    out = run_fixture(d, linux, "med.c", lambda folder, base: board(folder, base, case))
    require("Power down" in out and not any(s in out for s in
            ("RG-MED-FAIL", "WARNING:", "Oops:", "Kernel panic")), out[-1600:])
    if case != "match":
        require("RG-MED-REJECT" in out and "RG-MED-PASS" not in out, out[-1200:])
        print("PASS QEMU rejected", case)
        return
    require("RG-MED-READY" in out and "RG-MED-QUEUES" in out and "RG-MBOX-PASS ready=18 stop=1 irq=rx,late,both,foreign" in out,
            out[-1200:])
    require("RG-DMA-PASS rollback=4199 maps=4200 release=4200 fields=9" in out, out[-1400:])
    require("RG-DMA-BUSY retained=4200 rearm=blocked" in out, out[-1400:])
    print("PASS QEMU MDMA last-map rollback, 4200 mapped buffers, 9 FE fields, "
          "acknowledged release and retention on busy DMA")
    print("PASS QEMU MED ready IPI 9/29, SRAM size, single-use and source checks")
    print("PASS QEMU MED MBOX2 payload, busy, stale reply, RX, simultaneous and foreign IRQ")
    cases = re.findall(r"RG-MED case=(\d+) rc=(-?\d+) trace=(\d+)", out)
    require(cases == [("0", "0", "123456"), ("1", "0", "123456"),
                      ("2", "-110", "12"), ("3", "-110", "12"), ("4", "-5", "12"),
                      ("5", "-16", "12"), ("6", "-5", "12"), ("7", "-110", "12"),
                      ("8", "-5", "0"), ("9", "-5", "0"), ("10", "0", "123456"),
                      ("11", "-110", "12"), ("12", "-5", "0"), ("13", "-5", "0"),
                      ("14", "-16", "12")] and
            out.count("RG-MED-PASS") == 1 and "Power down" in out and
            not any(s in out for s in ("RG-MED-FAIL", "WARNING:", "Oops:", "Kernel panic")),
            out[-1600:])
    print("PASS QEMU MED ownership, IRQ coalescing, ACK and failure handling (15 cases)")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("linux", type=Path)
    args = parser.parse_args()
    for case in ("match", "mismatch", "absent", "reusable", "duplicate",
                 "foreign", "firmware", "missing-firmware", "pin", "ack", "alias", "sram", "wrong-ready"):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            run(Path(tmp), args.linux.absolute(), case)
