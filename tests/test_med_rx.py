"""Exercise the real MED receive loop with explicit hardware-credit accounting."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import TOP, WORK
from tests.test_dpmaif_tx import definition, structure


def enum_definition(source, name):
    start = source.index(f"enum {name} {{")
    return source[start:source.index("};", start) + 2]


def build_receive(directory, vendor):
    hif = TOP / "kernel/src/drivers/misc/mediatek/eccci/hif/ccci_hif_dpmaif"
    source = hif.with_suffix(".c").read_text()
    header = hif.with_suffix(".h").read_text()
    includes = TOP / "kernel/src/include"
    link = (includes / "linux/rg500l_med_link.h").read_text()
    types = ("dpmaifq_normal_pit", "dpmaifq_msg_pit", "dpmaif_bat_t",
             "dpmaif_bat_skb_t", "dpmaif_bat_page_t", "dpmaif_bat_request")
    (directory / "med-rx-types.h").write_text(
        enum_definition(header, "error_num") + "\n" +
        "\n".join(structure(header, name) for name in types) + "\n" +
        structure(source, "dpmaif_rx_hw_notify") + "\n" +
        structure(link, "rg_med_owner") + "\n" + structure(link, "rg_med_link"))
    hw = (hif.parent / "dpmaif_drv.c").read_text()
    (directory / "med-rx-registers.h").write_text("\n".join(definition(hw, n) for n in (
        "drv_dpmaif_dl_get_med_wridx", "dpmaif_med_post_credit", "drv_dpmaif_med_return_host",
        "drv_dpamif_med_bat_recycle_cmd", "drv_dpamif_med_dl_pit_nat_release")))
    shared = ("ringbuf_get_next_idx", "ringbuf_readable", "ringbuf_releasable",
              "dpmaif_rx_msg_pit", "dpmaif_rx_set_data_to_skb",
              "dpmaif_set_rx_frag_to_skb", "ccci_skb_to_list")
    start = source.index(definition(source, "dpmaifq_poll_med_rx_pit"))
    end = source.index("/*Communication functions with MEDMCU part*/", start)
    (directory / "med-rx-driver.h").write_text(
        "\n".join(definition(source, name) for name in shared) + "\n" +
        source[start:end] + "\n" +
        "\n".join((definition(link, "rg_med_poison"), definition(link, "rg_med_reset_request"),
                   definition(link, "rg_med_receive"),
                   *(definition(source, name) for name in (
                       "dpmaif_ipi_rx_request", "med_rx_complete", "med_wake_tx_waiters",
                       "rg_med_irq", "dpmaif_rxq0_run",
                       "dpmaif_rxq0_work", "dpmaif_rxq0_tasklet", "dpmaif_stop_rxq")))))
    exe = directory / ("vendor" if vendor else "software")
    flags = ["-DCONFIG_HW_NAT=1"] if vendor else []
    subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-fno-strict-aliasing",
                    "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                    *flags, "-I", str(includes), "-I", str(directory),
                    Path(__file__).with_name("med_rx_fixture.c"),
                    "-o", str(exe)], check=True, timeout=15)
    return exe


def build_start(directory, direct=False):
    hif = TOP / "kernel/src/drivers/misc/mediatek/eccci/hif"
    driver = (hif / "ccci_hif_dpmaif.c").read_text()
    hw = (hif / "dpmaif_drv.c").read_text()
    link = (TOP / "kernel/src/include/linux/rg500l_med_link.h").read_text()
    command = hw[hw.index("int drv_dpmaif_dl_bat_init_done("):
                 hw.index("void drv_dpmaif_dl_set_bat_base_addr(")]
    (directory / "med-init-driver.h").write_text(
        command + definition(driver, "dpmaif_rx_hw_init") + "\n" +
        definition(link, "rg_med_poison") + "\n" + definition(link, "rg_med_finish") +
        "\n#ifdef _DPMAIF_MED_SUPPORT_\n" +
        definition(driver, "med_start_locked") + "\n#ifdef _DPMAIF_MED_SUPPORT_\n" +
        definition(driver, "med_transition") + "\n#endif\n")
    exe = directory / ("direct-init" if direct else "med-init")
    flags = ["-DRG_TEST_DIRECT", "-DCONFIG_RG500L_MED=0"] if direct else ["-DCONFIG_RG500L_MED=1"]
    subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-O1",
                    "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                    *flags, "-I", str(directory), Path(__file__).with_name("med_init_fixture.c"),
                    "-o", str(exe)], timeout=15, check=True)
    return exe


class MedReceive(unittest.TestCase):
    def test_fdma_start_precedes_mdma_idle_and_ring_install(self):
        includes = TOP / "kernel/src/include"
        box = (includes / "linux/rg500l_med_mbox.h").read_text()
        handle = (includes / "linux/rg500l_med_fe.h").read_text()
        supplier = (TOP / "kernel/src/drivers/net/ethernet/mediatek/mt6890_med.c").read_text()
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            directory = Path(name)
            (directory / "med-fe-driver.h").write_text("\n".join([
                structure(handle, "rg_med_fe_handle"), structure(supplier, "mt6890_med_fe"),
                "static struct mt6890_med_fe *med_fe;",
                *(definition(box, fn) for fn in ("rg_med_fe_ready", "rg_med_fe_initial", "rg_med_fe_start")),
                *(definition(supplier, fn) for fn in ("med_identity", "rg_med_fe_grant", "rg_med_fe_stopped"))]))
            exe = directory / "fe"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-I", str(includes),
                            "-I", name, Path(__file__).with_name("med_fe_fixture.c"),
                            "-o", str(exe)], check=True, timeout=15)
            for case in ("tx-busy", "rx-busy", "settles"):
                with self.subTest(case=case):
                    subprocess.run([exe, case], check=True, timeout=3)

    def test_stop_ack_requires_independent_dma_release(self):
        includes = TOP / "kernel/src/include"
        link = (includes / "linux/rg500l_med_link.h").read_text()
        stop = (includes / "linux/rg500l_med_stop.h").read_text()
        mbox = (includes / "linux/rg500l_med_mbox.h").read_text()
        eccci = TOP / "kernel/src/drivers/misc/mediatek/eccci"
        hif = (eccci / "hif/ccci_hif_dpmaif.c").read_text()
        dispatcher = (eccci / "hif/ccci_hif.c").read_text()
        fsm = (eccci / "fsm/ccci_fsm.c").read_text()
        modem_header = (eccci / "inc/ccci_modem.h").read_text()
        fsm_header = (eccci / "fsm/ccci_fsm_internal.h").read_text()
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            directory = Path(name)
            (directory / "med-stop-types.h").write_text("\n".join((
                structure(link, "rg_med_owner"), structure(link, "rg_med_link"),
                structure(stop, "rg_med_stop"), enum_definition(modem_header, "MD_FORCE_ASSERT_TYPE"),
                enum_definition(fsm_header, "CCCI_FSM_COMMAND"))))
            (directory / "med-stop-driver.h").write_text("\n".join([
                *(definition(stop, n) for n in ("rg_med_signal", "rg_med_dispatch",
                                                "rg_med_stop_init", "rg_med_quiesce")),
                *(definition(link, n) for n in ("rg_med_poison", "rg_med_bind", "rg_med_announce",
                                                "rg_med_unchanged", "rg_med_arm", "rg_med_freeze",
                                                "rg_med_send", "rg_med_reset_request", "rg_med_receive",
                                                "rg_med_finish", "rg_med_restart_begin", "rg_med_restart_finish")),
                definition(mbox, "rg_med_fe_ready"), definition(mbox, "rg_med_pin_idle"),
                definition(mbox, "rg_med_post"),
                *(definition(hif, n) for n in ("med_mailbox", "med_prepare_dma", "med_post", "med_stop_ack",
                                               "rg_med_firmware_ready", "med_wake_tx_waiters", "rg_med_irq",
                                               "rg_med_watchdog", "dpmaif_stop_tx_sw", "dpmaif_stop_rx_sw")),
                "#ifdef _DPMAIF_MED_SUPPORT_", definition(hif, "med_start_locked"),
                definition(hif, "med_send_stop"), "#ifdef _DPMAIF_MED_SUPPORT_",
                definition(hif, "med_stop_locked"), "#ifdef _DPMAIF_MED_SUPPORT_",
                definition(hif, "med_pre_stop_locked"), definition(hif, "med_transition")]))
            (directory / "med-stop-fsm.h").write_text("\n".join((
                definition(dispatcher, "ccci_hif_start"),
                definition(dispatcher, "ccci_hif_state_notification"),
                definition(fsm, "fsm_broadcast_state"), definition(fsm, "fsm_med_can_assert"),
                definition(fsm, "rg_med_request_md_assert"), definition(fsm, "fsm_routine_med_assert"))))
            (directory / "med-stop-lifecycle.h").write_text("\n".join(definition(fsm, fn) for fn in (
                "fsm_queue_command", "fsm_append_command", "fsm_finish_command", "fsm_finish_event", "fsm_append_event",
                "fsm_check_for_ee", "fsm_routine_zombie", "force_md_stop", "fsm_routine_start",
                "fsm_routine_stop", "fsm_main_thread")))
            (directory / "med-stop-assert.h").write_text("\n".join((
                definition((eccci / "modem_sys1.c").read_text(), "md_cd_force_assert"),
                definition((eccci / "ccci_modem.c").read_text(), "ccci_md_force_assert"))))
            (directory / "med-stop-mbox.h").write_text("\n".join((
                definition(mbox, "rg_med_box_failure"), definition(mbox, "rg_med_box_interrupt"))))
            exe = directory / "stop"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-O1",
                            "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-I", str(includes),
                            "-I", name, Path(__file__).with_name("med_stop_fixture.c"),
                            "-o", str(exe)], check=True, timeout=15)
            for case in ("clean-session", "rearm-incomplete-pool", "rearm-changed-ring", "synchronous-ready",
                         "missing-restart", "restart-busy", "restart-error", "ready-before-error", "restart-positive",
                         "missing-ready", "restart-fault", "ready-then-fault",
                         "changed-mapping", "changed-restart", "changed-size-during", "changed-restart-during",
                         "short-reply", "nonzero-first", "nonzero-second", "pre-timeout", "no-reply", "reset-reply",
                         "no-pre-stop", "no-pre-clean", "no-pre-timeout", "no-hif", "up-reset", "rx-reset",
                         "late-zero", "stop-race",
                         "stopping-reset", "foreign-fault", "busy-clears", "busy-stuck",
                         "posted-timeout", "stale-reply", "force-hs1", "force-hs2", "force-dma-busy",
                         "force-pre-timeout", "force-enqueue-failed"):
                with self.subTest(case=case):
                    subprocess.run([exe, case], check=True, timeout=3)

    def test_start_requires_init_ack_and_buffers(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            exe = build_start(Path(name))
            for case in ("ready", "missing-ready", "bat-before", "bat-after", "pit-before", "pit-after",
                         "frag-before", "frag-after", "head-map", "frag-alloc"):
                with self.subTest(case=case):
                    subprocess.run([exe, case], check=True, timeout=3)

    def test_direct_start_preserves_init_and_allocation_outcomes(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            exe = build_start(Path(name), direct=True)
            for case in ("bat-before", "pit-after", "frag-after", "head-map", "frag-alloc"):
                with self.subTest(case=case):
                    subprocess.run([exe, case], check=True, timeout=3)

    def test_deferred_rx_after_async_fault(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            exe = build_receive(Path(name), False)
            for case in ("queued-tasklet", "queued-work", "fault-budget", "fault-memory",
                         "fault-refill", "fault-between-refills", "fault-frag-map", "fault-head-done",
                         "fault-handoff", "stopped-queue", "healthy-retry"):
                with self.subTest(case=case):
                    subprocess.run([exe, "deferred-" + case, "0"], check=True, timeout=3)

    def test_ccmni_checksum_at_network_delivery(self):
        mtk = TOP / "kernel/src/drivers/misc/mediatek"
        port = (mtk / "eccci/port/port_net.c").read_text()
        ccmni = (mtk / "ccmni/ccmni.c").read_text()
        common = (mtk / "include/mt-plat/mtk_ccci_common.h").read_text()
        headers = common[common.index("struct ccci_header {"):common.index("struct md_check_header {")]
        receive = port[port.index("static int port_net_recv_skb("):port.index("static void port_net_queue_state_notify(")]
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            directory = Path(name)
            (directory / "ccmni-rx-driver.h").write_text("\n".join((
                headers, definition(ccmni, "ccmni_is_skb_gro"), definition(ccmni, "ccmni_rx_callback"),
                receive)))
            for med in (False, True):
                with self.subTest(med=med):
                    exe = directory / ("med" if med else "direct")
                    flags = ["-D_DPMAIF_MED_SUPPORT_", "-DCONFIG_RG500L_MED=1"] if med else []
                    subprocess.run(["cc", "-std=gnu11", "-Wall", "-Werror", "-O1",
                                    "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                                    *flags, "-I", name, Path(__file__).with_name("med_ccmni_fixture.c"),
                                    "-o", str(exe)], check=True, timeout=15)
                    subprocess.run([exe, str(int(med))], check=True, timeout=3)

    def test_metadata_credit_after_complete_packet(self):
        cases = ("deliver", "drop", "head-refill", "drop-refill", "frag-refill",
                 "split", "list-full", "fifo-timeout", "pit-timeout", "pit-credit",
                 "invalid-producer", "producer-at-end", "bad-packet", "prefix-timeout",
                 "stop-partial", "fragment-bid", "detached-page", "partial-head", "frag-fifo-timeout",
                 "frag-prefix-refill", "checksum-1", "checksum-2", "checksum-3", "checksum-missing")
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            for vendor in (False, True):
                exe = build_receive(Path(name), vendor)
                for hook in ([False, True] if vendor else [False]):
                    hook_cases = ("taken", "taken-refill", "taken-full", "hook-negative",
                                  "drop-zero", "taken-reset") if hook else ()
                    for case in (*cases, *hook_cases):
                        with self.subTest(vendor=vendor, hook=hook, case=case):
                            subprocess.run([exe, case, str(int(hook))], check=True, timeout=3)
