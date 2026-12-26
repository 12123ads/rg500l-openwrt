"""Run the MT6890 modem supply consumer, probe and power-on path against host C fixtures."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from firmware import TOP, WORK
from tests.test_dpmaif_tx import definition, structure


HARNESS = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <string.h>

#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define EPROBE_DEFER 517
#define pr_err(...) ((void)0)
#define pr_info(...) ((void)0)
#define __iomem
#define MD_SYS1 0

struct device_node { int unused; };
struct device { struct device_node *of_node; };
struct platform_device { struct device dev; };
struct ccci_modem { int index; struct platform_device *plat_dev; };
struct ccci_dev_cfg { int index, major, minor_base, capability; };
@HW_INFO@
static struct device_node md_node;
static struct platform_device pdev = { .dev.of_node = &md_node };
static struct ccci_modem md = { .index = MD_SYS1, .plat_dev = &pdev };

enum fault {
    NO_FAULT, SET_ERROR = -ERANGE, SYNC_ERROR = -ETIMEDOUT,
    READ_ERROR = -ENXIO, WRONG_SELECTOR = -EIO,
};
struct regulator {
    const char *name;
    int target, vote, selector;
    bool enabled;
    enum fault fault;
};
struct regulator_bulk_data { const char *supply; struct regulator *consumer; };
static struct regulator rails[] = {
    { .name = "vmd11", .target = 825000 },
    { .name = "vsram_md", .target = 825000 },
    { .name = "vrfdig", .target = 700000 },
};
static int missing, lookup_error, bulk_gets, pm_enables, domain_gets, clock_writes;
static unsigned int step, gate_changes;

static int devm_regulator_bulk_get(struct device *dev, int count, struct regulator_bulk_data *bulk)
{
    assert(dev == &pdev.dev && count == ARRAY_SIZE(rails));
    for (int i = 0; i < count; i++) {
        size_t j;
        for (j = 0; j < ARRAY_SIZE(rails); j++)
            if (!strcmp(rails[j].name, bulk[i].supply))
                break;
        assert(j < ARRAY_SIZE(rails));
        if (lookup_error && j == (size_t)missing)
            return lookup_error;
        bulk[i].consumer = &rails[j];
    }
    bulk_gets++;
    return 0;
}

static inline int regulator_is_enabled(struct regulator *rail) { return rail->enabled; }
static inline int regulator_enable(struct regulator *rail)
{
    gate_changes++;
    rail->enabled = true;
    return 0;
}
static inline int regulator_disable(struct regulator *rail)
{
    gate_changes++;
    rail->enabled = false;
    return 0;
}

enum operation { SET, SYNC, READ };
static void record(struct regulator *rail, enum operation op)
{
    /* Stock completes set, sync and readback on each rail before touching the next. */
    assert(step < 3 * ARRAY_SIZE(rails));
    assert(rail == &rails[step / 3] && op == step % 3);
    step++;
}
static int regulator_set_voltage(struct regulator *rail, int min, int max)
{
    record(rail, SET);
    assert(min == rail->target && max == min);
    if (rail->fault == SET_ERROR)
        return -ERANGE;
    if (rail->vote != min) {
        rail->vote = min;
        rail->selector = min;
    }
    return 0;
}
static int regulator_sync_voltage(struct regulator *rail)
{
    record(rail, SYNC);
    if (rail->fault == SYNC_ERROR)
        return -ETIMEDOUT;
    rail->selector = rail->vote;
    return 0;
}
static int regulator_get_voltage(struct regulator *rail)
{
    record(rail, READ);
    if (rail->fault == READ_ERROR)
        return -ENXIO;
    if (rail->fault == WRONG_SELECTOR)
        return rail->selector - 6250;
    return rail->selector;
}

@CONSUMER@

/* Supply lookup and the initial runtime-PM get run in the real platform probe. */
#define CCCI_ERROR_LOG(...) ((void)0)
#define CCCI_DEBUG_LOG(...) ((void)0)
#define CCCI_INIT_LOG(...) ((void)0)
#define CCCI_BOOTUP_LOG(...) ((void)0)
#define IRQF_TRIGGER_NONE 0
#define CCIF_SRAM_SIZE 0
#define MD_RGU_BASE 0
#define MD_BOOT_VECTOR_EN 0
#define get_modem_is_enabled(...) true
#define of_property_read_u32(...) ((void)0)
#define of_iomap(node, index) ((void *)(node))
#define irq_of_parse_and_map(node, index) ((index) + 1)
#define of_find_compatible_node(...) (&md_node)
#define IS_ERR(...) false
#define devm_clk_get(...) NULL
static struct { void *clk_ref; } clk_table[2];
#define pm_runtime_enable(dev) (assert(bulk_gets), pm_enables++)
#define device_init_wakeup(...) ((void)0)
#define dev_pm_syscore_device(...) ((void)0)
#define pm_runtime_disable(...) ((void)0)
#define dev_err_probe(dev, err, ...) (err)

static int pm_runtime_resume_and_get(struct device *dev)
{
    assert(dev == &pdev.dev && bulk_gets && pm_enables);
    if (domain_gets) {
        assert(step == 3 * ARRAY_SIZE(rails));
        for (size_t i = 0; i < ARRAY_SIZE(rails); i++)
            assert(rails[i].selector == rails[i].target);
    }
    domain_gets++;
    return 0;
}
#define ccci_read32(...) 0U
#define ccci_write32(base, addr, value) ((void)(value), clock_writes++)
#define mtk_ccci_cfg_srclken_o1_on(md) ((void)(md))

@PROBE@
@POWER_ON@

static int probe(void)
{
    struct ccci_dev_cfg cfg;
    struct md_hw_info hw = {0};
    return md_cd_get_modem_hw_info(&pdev, &cfg, &hw);
}

static void lower_selectors(void)
{
    step = 0;
    for (size_t i = 0; i < ARRAY_SIZE(rails); i++)
        rails[i].selector = rails[i].target - (int)(i + 1) * 6250;
}

int main(void)
{
    const int probe_errors[] = {-EPROBE_DEFER, -ENODEV};
    const struct { enum fault fault; enum operation last; } faults[] = {
        {SET_ERROR, SET}, {SYNC_ERROR, SYNC}, {READ_ERROR, READ}, {WRONG_SELECTOR, READ},
    };
    for (size_t e = 0; e < ARRAY_SIZE(probe_errors); e++) {
        lookup_error = probe_errors[e];
        for (missing = 0; missing < (int)ARRAY_SIZE(rails); missing++) {
            assert(probe() == lookup_error);
            assert(!pm_enables && !domain_gets);
        }
    }
    lookup_error = 0;
    assert(probe() == 0 && domain_gets == 1 && step == 0);

    for (int start = 0; start < 3; start++) {
        /* Change only hardware selectors between boots. Consumer votes stay cached. */
        lower_selectors();
        rails[1].enabled = start == 1;
        assert(md_cd_power_on(&md) == 0 && domain_gets == start + 2);
        vmd1_pmic_setting_off();
        assert(!gate_changes);
    }

    int successful_gets = domain_gets;
    int successful_writes = clock_writes;
    for (size_t i = 0; i < ARRAY_SIZE(rails); i++) {
        for (size_t j = 0; j < ARRAY_SIZE(faults); j++) {
            lower_selectors();
            rails[i].fault = faults[j].fault;
            assert(md_cd_power_on(&md) == (int)faults[j].fault);
            assert(step == 3 * i + faults[j].last + 1);
            assert(domain_gets == successful_gets && clock_writes == successful_writes);
            assert(!gate_changes);
        }
        rails[i].fault = NO_FAULT;
    }

    lower_selectors();
    assert(md_cd_power_on(&md) == 0 && domain_gets == successful_gets + 1);
    assert(!gate_changes);
}
"""


class ModemPower(unittest.TestCase):
    def test_probe_and_repeated_power_on(self):
        base = TOP / "kernel/src/drivers/misc/mediatek"
        platform = base / "eccci/mt6890"
        source = (platform / "md_sys1_platform.c").read_text()
        glue = (platform / "ccci_pmic_glue.c").read_text()
        harness = (HARNESS
                   .replace("@HW_INFO@", structure((platform / "md_sys1_platform.h").read_text(), "md_hw_info"))
                   .replace("@CONSUMER@", re.sub(r"^#include <linux/[^>]+>$", "", glue, flags=re.M))
                   .replace("@PROBE@", definition(source, "md_cd_get_modem_hw_info"))
                   .replace("@POWER_ON@", definition(source, "md_cd_power_on")))

        WORK.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            exe = Path(folder) / "md-power"
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Wno-sign-compare",
                            "-fsanitize=address,undefined", "-I", str(base / "pmic/include/mt6330"),
                            "-x", "c", "-", "-o", str(exe)], input=harness, text=True, check=True, timeout=10)
            subprocess.run([exe], check=True, timeout=3)
