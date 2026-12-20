"""Run the PPE diagnostic handlers with synthetic packets on an isolated QEMU kernel."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from firmware import TOP, WORK, ppe
from firmware.sim.fixture import run_fixture
from kernel.mtk import require


def extract(d):
    sources = TOP / "kernel/src/drivers/net/ethernet/mediatek"
    for name in ("mt6890_probe.h", "mt6890_foe.h"):
        shutil.copyfile(sources / name, d / name)
    src = (sources / "mt6890_ppe.c").read_text()

    def part(start, end):
        begin = src.index(start)
        return src[begin:src.index(end, begin)]

    (d / "ppe-types.h").write_text(part("struct rg_slot {", "/* Every software table write"))
    # Use the real diagnostic receive branch. Never compile the branch
    # that can deliver to live interfaces, or any register/queue accessor.
    rx = part("void mt6890_ppe_rx(", "\n\tif (!p->running || skb->len")
    inner = rx[rx.index("\trcu_read_lock();"):]
    handlers = part("static void rg_publish(", "static struct attribute *rg_attrs[]")
    handlers = re.sub(r"^static DEVICE_ATTR_.*$", "", handlers, flags=re.M)
    handlers += """static void test_rx(struct mtk_eth *eth, struct sk_buff *skb, u32 rxd4)
{
    struct rg_ppe *p = eth->rg_ppe;
""" + inner + "\n BUG();\n}\n"
    require("dev_queue_xmit" not in handlers and "writel(" not in handlers, "unexpected device calls")
    (d / "ppe-handlers.h").write_text(handlers)


def static_result(out, mode):
    if mode == "noqueue":
        require("RG-STATIC-ROLLBACK" in out, "missing static entry rollback")
        print("PASS synthetic static enqueue rollback")
        return
    expected = {"keep": "static-snat-tag-preserved", "strip": "static-snat-tag-stripped",
                "miss": "translation-mismatch"}[mode]
    checks = [("WAIT", "no-return"),
              ("STILL", "translation-mismatch" if mode == "miss" else "counter-unconfirmed"),
              ("RESULT", expected)]
    if mode == "keep":
        checks.append(("EXTRA", "ambiguous"))
    for label, status in checks:
        records = re.findall("RG-STATIC-" + label + " (.*)", out)
        require(len(records) == 1, f"missing static {label} receipt")
        result = ppe.snapshot(records[0])
        require(result["result"] == status and result["bound_slot"] == 18656 and
                result["prebind_vid"] == 7, f"inconsistent static result: {result}")
        if label == "RESULT":
            require(result["delta"] == 1 and result["packets"] == 0, "wrong 40-bit MIB delta")
    print("PASS synthetic", mode, expected)


def run(d, linux):
    extract(d)
    for mode in ("plain", "vlan", "stripped", "static-keep", "static-strip", "static-miss", "static-noqueue"):
        def board(_, base):
            if mode.startswith("static-"):
                subprocess.run(["fdtput", "-t", "s", base, "/chosen", "rg500l,test-static-probe",
                                mode.removeprefix("static-")], check=True)
                return base
            subprocess.run(["fdtput", base, "/chosen", "rg500l,test-probe-vlan"], check=True)
            if mode == "stripped":
                subprocess.run(["fdtput", base, "/chosen", "rg500l,test-strip-vlan"], check=True)
            return base

        out = run_fixture(d, linux, "ppe.c", None if mode == "plain" else board)
        require("RG-PPE-PASS" in out and "Power down" in out and
                not any(v in out for v in ("RG-PPE-FAIL", "Kernel panic", "WARNING:", "Oops:")),
                out[-2000:])
        if mode.startswith("static-"):
            static_result(out, mode.removeprefix("static-"))
            continue
        label = "STRIPPED" if mode == "stripped" else "LEARN"
        records = re.findall("RG-" + label + " (.*)", out)
        require(len(records) == 1, f"missing {mode} learning receipt")
        learned = ppe.snapshot(records[0])
        require(learned["tx_vid"] == (0 if mode == "plain" else 7), "wrong tested VLAN")
        if mode == "stripped":
            require(learned["result"] == "ambiguous" and learned["discarded"] == 1 and
                    "return" not in learned and learned["other_vid"] == 0 and
                    learned["other_return"]["reason"] == "miss",
                    "missing or misclassified untagged return")
        else:
            require(learned["result"] == "same-bucket" and not learned["discarded"] and
                    learned["return"]["reason"] == "miss", "missing fixed sample or learned row")
        print("PASS synthetic", mode, learned["result"])
        if mode == "plain":
            pair = [records[0]]
            for step, expected in (("WAIT", "no-return"), ("STILL", "counter-unconfirmed"),
                                   ("RESULT", "fixed-snat-verified")):
                records = re.findall("RG-" + step + " (.*)", out)
                require(len(records) == 1 and ppe.snapshot(records[0])["result"] == expected,
                        f"unexpected simulated {step} receipt: {records}")
                if step == "RESULT":
                    pair.append(records[0])
                print("PASS synthetic", expected)
            result = ppe.probe_pair("\n".join(pair))["result"]
            require(result == "fixed-snat-at-expected-bucket", "inconsistent probe sequence")
            print("PASS synthetic", result)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("linux", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        run(Path(tmp), args.linux.absolute())
