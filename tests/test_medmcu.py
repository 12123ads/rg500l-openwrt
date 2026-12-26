import struct
import subprocess
from pathlib import Path
import tempfile
import unittest

from firmware import TOP, WORK, image
from tests.test_dpmaif_tx import definition, structure
from tests.test_med_peer_kernel import compile_c, patched
from firmware.experiments import med_peer_kernel as peer


class MedABI(unittest.TestCase):
    def exercise_provider(self, cases, *, resident):
        includes = TOP / "kernel/src/include"
        headers = includes / "linux"
        soc = (TOP / "kernel/src/drivers/soc/mediatek/rg500l-med.c").read_text()
        fe = (headers / "rg500l_med_fe.h").read_text()
        link = (headers / "rg500l_med_link.h").read_text()
        pool = (headers / "rg500l_med_pool.h").read_text()
        mbox = (headers / "rg500l_med_mbox.h").read_text()
        hif_name = "drivers/misc/mediatek/eccci/hif/ccci_hif_dpmaif.c"
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            directory = Path(name)
            original = TOP / "kernel/src" / hif_name
            hif = original.read_text() if resident else patched(directory, original, hif_name, peer.PATCH)
            (directory / "med-provider-types.h").write_text("\n".join((
                structure(fe, "rg_med_fe_handle"), structure(link, "rg_med_owner"),
                structure(link, "rg_med_link"), structure(pool, "rg_med_pool"),
                structure(mbox, "rg_med_mailbox"), structure(soc, "rg_med_trial"),
                "" if resident else structure(hif, "rg_med_peer_sample"))))
            functions = (
                (pool, ("rg_med_pool_clear", "rg_med_map_one", "rg_med_pool_stage")),
                (mbox, ("rg_med_fe_ready", "rg_med_fe_initial", "rg_med_fe_start", "rg_med_activate",
                        "rg_med_pin_idle", "rg_med_post")),
                (hif, () if resident else ("rg_med_peer_sample_locked", "rg_med_peer_latch_fault", "rg_med_peer_rx_show")),
                (link, ("rg_med_poison", "rg_med_bind", "rg_med_unchanged", "rg_med_arm", "rg_med_freeze",
                        "rg_med_send", "rg_med_reset_request", "rg_med_receive", "rg_med_announce",
                        "rg_med_restart_begin", "rg_med_restart_finish")),
                (hif, ("med_mailbox", "med_prepare_dma", "med_retire_dma", "med_post",
                       "rg_med_irq", "rg_med_watchdog", "rg_med_firmware_ready")),
                (mbox, ("rg_med_box_failure", "rg_med_box_interrupt")),
                (hif, ("rg_med_register_mbox",)),
                (soc, ("rg_med_trial_chosen", "rg_med_set_state", "rg_med_get_state", "rg_med_fault_work",
                       "rg_med_fault_locked", "rg_med_fault", "rg_med_trial_active",
                       "rg_med_claim_idle", "rg_med_grant_fe", "rg_med_stopped",
                       "rg_med_status", "rg_med_copy_pin", "rg_med_record_error",
                       "rg_med_record_unknown", "rg_med_send_pin", "rg_med_handle_error",
                       "rg_med_handle_ready", "rg_med_ready_timeout", "rg_med_logger_register",
                       "rg_med_handle_logger", "rg_med_fault_notify", "rg_med_mbox1_irq",
                       "rg_med_mbox3_irq", "rg_med_restart_mailboxes_idle", "rg_med_drain_raw_tx",
                       "rg_med_restart_smc", "rg_med_restart", "rg_med_trial_probe",
                       *(("rg_med_start_result",) if resident else ()), "rg_med_start_store")))
            config = soc[soc.index("#ifdef CONFIG_RG500L_MED_RESIDENT"):soc.index("/* One wake drains")]
            (directory / "med-provider-driver.h").write_text("\n".join((
                config, *(definition(source, func) for source, names in functions for func in names))))
            exe = directory / "provider"
            modes = ["-DCONFIG_RG500L_MED_RESIDENT=1"] if resident else [
                "-DCONFIG_RG500L_MED_TRIAL=1", "-DCONFIG_RG500L_MED_PEER=1"]
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-O1", "-DCONFIG_RG500L_MED=1", *modes,
                            "-fsanitize=undefined", "-fno-sanitize-recover=all",
                            "-I", str(includes), "-I", name,
                            Path(__file__).with_name("med_provider_fixture.c"), "-o", str(exe)],
                           check=True, timeout=15)
            for case in cases:
                with self.subTest(case=case):
                    subprocess.run([exe, case], check=True, timeout=3)

    def test_provider_cold_probe_and_mailbox_irqs(self):
        self.exercise_provider((
            "peer-admit", "peer-snapshot", "core-missing", "core-disabled", "core-mismatch", "mask-failure",
            "map-rollback", "28-before-9", "29-before-28", "timeout-after-28",
            "fault-before-work", "fault-and-ready", "reply-busy", "restart-repeat",
            "restart-tx-backlog", "restart-tx-busy", "restart-rx-busy",
            "restart-invalid-ctx", "restart-invalid-dtx", "restart-moving-ctx",
            "restart-fe-drift", "restart-pending-stop", "restart-stale-ready", "restart-fault-during-reset",
            "restart-error-and-ready", "restart-no-ready",
            "restart-smc-1", "restart-smc-12", "restart-smc-3", "restart-smc-2"), resident=False)

    def test_resident_admission_and_fresh_firmware_ready(self):
        self.exercise_provider((
            "resident-a", "resident-b", "resident-inline", "resident-early", "resident-fault",
            "resident-ready-then-fault", "resident-logger-only", "resident-timeout",
            "resident-no-device", "resident-probe-error", "resident-registration-error",
            "resident-map-fault"), resident=True)

    def test_resident_registers_and_services_the_inherited_watchdog(self):
        path = image.kernel_dir() / "linux-6.18.67/drivers/watchdog/mtk_wdt.c"
        if not path.is_file():
            self.skipTest("requires the prepared kernel watchdog source")
        src = path.read_text()
        driver = "\n".join([
            *(line for line in src.splitlines() if line.startswith("#define WDT_")),
            *(definition(src, f) for f in ("mtk_wdt_ping", "mtk_wdt_set_timeout", "mtk_wdt_init",
                                           "mtk_wdt_probe"))])
        harness = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define CONFIG_RG500L_MED 1
#define CONFIG_RG500L_MED_RESIDENT 1
#define __iomem
#define EPROBE_DEFER 517
typedef uint32_t u32;
struct device { void *of_node; };
struct platform_device { struct device dev; };
struct watchdog_device {
    void *info, *ops, *data;
    struct device *parent;
    unsigned timeout, pretimeout, max_hw_heartbeat_ms, min_timeout, status;
};
struct mtk_wdt_dev {
    struct watchdog_device wdt_dev;
    void *wdt_base;
    bool has_swsysrst_en, disable_wdt_extrst, reset_by_toprgu;
};
struct mtk_wdt_data { int toprgu_sw_rst_num; bool has_swsysrst_en; };
static struct mtk_wdt_dev controller;
static struct watchdog_device *registered;
static u32 regs[3];
static int mtk_wdt_pt_info, mtk_wdt_info, mtk_wdt_ops, bark_irq;
#define devm_kzalloc(...) (&controller)
#define platform_set_drvdata(...) ((void)0)
#define devm_platform_ioremap_resource(...) regs
#define IS_ERR(p) false
#define PTR_ERR(p) (-EIO)
#define platform_get_irq_optional(...) bark_irq
#define devm_request_irq(...) 0
#define watchdog_init_timeout(...) ((void)0)
#define watchdog_set_nowayout(...) ((void)0)
#define watchdog_set_restart_priority(...) ((void)0)
#define watchdog_set_drvdata(w, d) ((w)->data = (d))
#define watchdog_get_drvdata(w) ((w)->data)
#define watchdog_stop_on_reboot(...) ((void)0)
#define devm_watchdog_register_device(dev, w) (registered = (w), 0)
#define unlikely(x) (x)
#define dev_info(...) ((void)0)
#define of_device_get_match_data(...) NULL
#define toprgu_register_reset_controller(...) 0
#define of_property_read_bool(...) false
#define WDOG_HW_RUNNING 0
#define set_bit(n, p) (*(p) |= 1U << (n))
#define readl(p) (*(u32 *)(p))
#define iowrite32(v, p) (*(u32 *)(p) = (v))
"""
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            exe = compile_c(Path(name), "resident-wdt", harness + driver + r"""
int main(void) {
    struct platform_device pdev = {};
    for (bark_irq = 0; bark_irq <= 1; bark_irq++) {
        controller = (struct mtk_wdt_dev){};
        registered = NULL;
        regs[0] = WDT_MODE_EN;
        regs[1] = regs[2] = 0;
        assert(mtk_wdt_probe(&pdev) == 0 && registered == &controller.wdt_dev);
        assert(registered->parent == &pdev.dev && registered->ops == &mtk_wdt_ops);
        assert(registered->timeout == 31 && registered->max_hw_heartbeat_ms == 31000);
        assert(registered->status && regs[0] == WDT_MODE_EN && regs[2] == WDT_RST_RELOAD);
        assert(regs[1] == (WDT_LENGTH_TIMEOUT((31 - registered->pretimeout) << 6) | WDT_LENGTH_KEY));
    }
}
""")
            subprocess.run([exe], check=True, timeout=3)

    def test_transport_not_publishable(self):
        for marker in (b"rg_med_register_owner", b"MED stop unconfirmed"):
            with self.assertRaisesRegex(ValueError, "unqualified MED-MCU"):
                image.check_kernel(marker)

    def test_ports_no_address_disclosure(self):
        script = (TOP / "firmware/files/usr/sbin/rg-ports").read_text()
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            root = Path(name)
            script = script.replace("/sys/", f"{root}/sys/").replace("/proc/", f"{root}/proc/")
            script = "ubus() { return 1; }\njsonfilter() { return 1; }\npidof() { return 1; }\n" + script
            dt = root / "sys/firmware/devicetree/base"
            node = dt / "medmcu@15f00000"
            desc = node / "reserve_memory_medmcu_desc"
            mem = dt / "reserved-memory"
            block = mem / "mblock-24-lk_medmcu_reserved_desc"

            def check(expected):
                data = subprocess.check_output(["sh", "-c", script], text=True, timeout=10)
                rows = [line for line in data.splitlines() if line.startswith("MEDMCU ")]
                self.assertEqual(rows, [f"MEDMCU descriptor={expected} mailbox=unverified forwarding=unverified"])

            node.mkdir(parents=True)
            (node / "compatible").write_bytes(b"mediatek,medmcu\0")
            (node / "status").write_bytes(b"okay\0")
            check("absent")
            raw = struct.pack("<QII", 0x61ab0000, 0x330000, 0)
            for bad in (raw[:-1], raw + b"\0", bytes(16), raw[::-1],
                        struct.pack("<QII", 0x6fce0000, 0x330000, 0)):
                desc.write_bytes(bad)
                check("invalid")
            desc.write_bytes(raw)
            check("unverified")
            block.mkdir(parents=True)
            (mem / "ranges").touch()
            for attr in ("#address-cells", "#size-cells"):
                (mem / attr).write_bytes(struct.pack(">I", 2))
            (block / "no-map").touch()
            (block / "reg").write_bytes(struct.pack(">QQ", 0x61ab0000, 0x330000))
            check("matched")
            (block / "reusable").touch()
            check("conflict")
            (block / "reusable").unlink()
            (block / "reg").write_bytes(struct.pack(">QQ", 0x61ab0000, 0x40000))
            check("conflict")
            self.assertEqual(desc.read_bytes(), raw)
