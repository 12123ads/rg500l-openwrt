"""Exercise the fixed VUSB supplier through the M controller's actual SWINF transactions."""
import unittest

from firmware import HERE
from tests.test_dpmaif_tx import definition


class UsbRail(unittest.TestCase):
    def test_m_only_enable_status_and_failures(self):
        from tests.test_pmif import Snapshot

        pmif = (HERE / "pmif/rg500l-pmif.c").read_text()
        regs = pmif[pmif.index("#define RG_ACCESS"):pmif.index("struct rg_bus {")]
        header = (HERE / "pmif/usb-rail.h").read_text()
        provider = header[header.index("#define RG_VUSB_ENABLE"):header.rindex("#endif")]
        Snapshot.run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "snapshot.h"
typedef uint8_t u8;
typedef uint32_t u32;
#define BIT(n) (1U << (n))
#define RG_NATIVE_RTC
#define IS_ENABLED(option) 1
#define M_BASE 0x10026000u
struct rg_bus { uintptr_t base; unsigned lock; bool failed; };
static struct rg_bus bus = { .base = M_BASE };
#define mutex_lock(p) assert(++*(p) == 1)
#define mutex_unlock(p) assert(--*(p) == 0)
static int rg_ready(struct rg_bus *b) { assert(b == &bus && b->lock); return b->failed ? -EIO : 0; }
enum fault { HEALTHY, STUCK_STATUS, WRONG_CONTROL, READ_TIMEOUT, WRITE_TIMEOUT };
static struct hw {
    u8 control, status, wdata, rdata;
    unsigned state, commands, writes, status_reads, delay;
    bool pending, loaded;
    enum fault fault;
} hw;
""" + regs + r"""
static u32 readl(uintptr_t address)
{
    assert(bus.lock == 1);
    if (address == M_BASE + RG_STATUS) return hw.state;
    assert(address == M_BASE + RG_RDATA && hw.state == RG_VALID);
    return hw.rdata;
}
static void writel(u32 value, uintptr_t address)
{
    assert(bus.lock == 1);
    if (address == M_BASE + RG_CLEAR) {
        assert(value == 1 && hw.state == RG_VALID);
        hw.state = 0;
        return;
    }
    assert(!hw.state);
    if (address == M_BASE + RG_ACCESS + 4) {
        assert(!hw.loaded && value <= 0xff);
        hw.loaded = true;
        hw.wdata = value;
        return;
    }
    assert(address == M_BASE + RG_ACCESS);
    hw.commands++;
    if (hw.loaded) {
        assert(value == 0xe4001c97U);
        assert(!((hw.wdata ^ hw.control) & 0xfe));
        hw.loaded = false;
        hw.pending = true;
        hw.writes++;
        hw.control = hw.wdata ^ (hw.fault == WRONG_CONTROL ? 0x80 : 0);
        hw.state = hw.fault == WRITE_TIMEOUT ? 2 : 0;
        return;
    }
    assert(value == 0xc4001c97U || value == 0xc4001c9aU);
    hw.state = hw.fault == READ_TIMEOUT ? 2 : RG_VALID;
    if (value == 0xc4001c9aU) {
        hw.status_reads++;
        if (hw.pending && hw.fault != STUCK_STATUS) {
            if (hw.delay) hw.delay--;
            else { hw.status = (hw.status & 0xfe) | (hw.control & 1); hw.pending = false; }
        }
        hw.rdata = hw.status;
    } else hw.rdata = hw.control;
}
#define poll(val, op, cond, us, limit) ({                            \
    int rc = -ETIMEDOUT;                                             \
    assert((us) > 0 && (limit) >= (us) && (limit) <= 10000);         \
    for (unsigned i = 0; i < 4; i++) {                              \
        (val) = (op); if (cond) { rc = 0; break; }                   \
    } rc; })
#define readl_poll_timeout(addr,val,cond,us,limit) poll(val,readl(addr),cond,us,limit)
#define read_poll_timeout(fn,val,cond,us,limit,first,...) poll(val,fn(__VA_ARGS__),cond,us,limit)
""" + definition(pmif, "rg_bus_read_request") + "\n" + definition(pmif, "rg_bus_store") + r"""

struct regulator_dev { struct rg_bus *bus; unsigned use_count; };
struct regulator_ops {
    int (*enable)(struct regulator_dev *), (*disable)(struct regulator_dev *);
    int (*is_enabled)(struct regulator_dev *), (*get_status)(struct regulator_dev *);
};
struct regulator_desc {
    const char *name;
    int type, n_voltages, fixed_uV;
    void *owner;
    const struct regulator_ops *ops;
};
struct regulator_init_data { struct { int min_uV, max_uV, uV_offset, enable_time; } constraints; };
struct device_node { const char *compatible; bool available; int refs; };
struct device { struct device_node *of_node; };
struct spmi_controller { struct device dev; struct rg_bus *bus; void (*read_cmd)(void); };
struct spmi_device { struct device dev; struct spmi_controller *ctrl; unsigned usid; };
struct regulator_config {
    struct device *dev;
    void *driver_data;
    struct device_node *of_node;
    const struct regulator_init_data *init_data;
};
#define REGULATOR_VOLTAGE 0
#define REGULATOR_STATUS_ON 9
#define REGULATOR_STATUS_OFF 8
#define THIS_MODULE NULL
#define rdev_get_drvdata(r) ((r)->bus)
#define spmi_controller_get_drvdata(c) ((c)->bus)
#define PTR_ERR_OR_ZERO(ptr) ((ptr) ? 0 : -ENOMEM)
#define dev_err_probe(dev,err,...) (err)
static struct device_node m = { "mediatek,mt6880-pmif-m", true, 0 };
static struct device_node chip = { "mediatek,mt6330", true, 0 };
static struct device_node regulators = { "mediatek,mt6330-regulator", true, 0 };
static struct device_node ldo = { .available = true };
static struct regulator_init_data init = { { 3000000, 3000000, 0, 720 } };
static const struct regulator_desc *registered;
static int attach_error;
static void rg_read(void) {}
static int rg_attach_pmic(struct device *dev, void *ctx) { assert(dev && ctx); return attach_error; }
static bool of_device_is_compatible(struct device_node *n, const char *c)
{ return n && n->compatible && !strcmp(n->compatible, c); }
static struct device_node *of_get_compatible_child(struct device_node *n, const char *c)
{
    assert(n == &chip && of_device_is_compatible(&regulators, c));
    regulators.refs++;
    return &regulators;
}
static struct device_node *of_get_child_by_name(struct device_node *n, const char *name)
{
    assert(n == &regulators && n->refs == 1 && !strcmp(name, "ldo_vusb"));
    ldo.refs++;
    return &ldo;
}
static bool of_device_is_available(struct device_node *n) { return n && n->available; }
static void of_node_put(struct device_node *n) { if (n) assert(--n->refs == 0); }
static struct regulator_init_data *of_get_regulator_init_data(struct device *dev,
        struct device_node *node, const struct regulator_desc *desc)
{
    assert(dev->of_node == &chip && node == &ldo && node->refs && desc);
    return &init;
}
static const struct regulator_desc *devm_regulator_register(struct device *dev,
        const struct regulator_desc *desc, const struct regulator_config *cfg)
{
    assert(dev == cfg->dev && cfg->driver_data == &bus && cfg->of_node == &ldo);
    assert(cfg->init_data->constraints.enable_time == 720);
    return registered = desc;
}
""" + provider + "\n" + definition(pmif, "rg_pmic_probe") + r"""
static void bind(void)
{
    struct spmi_controller ctrl = { .dev.of_node = &m, .bus = &bus, .read_cmd = rg_read };
    struct spmi_device s = { .dev.of_node = &chip, .ctrl = &ctrl, .usid = 5 };
    assert(rg_pmic_probe(&s) == -ENODEV);
    s.usid = 4;
    ctrl.read_cmd = NULL;
    assert(rg_pmic_probe(&s) == -ENODEV);
    ctrl.read_cmd = rg_read;
    m.compatible = "mediatek,mt6880-pmif-p";
    assert(rg_pmic_probe(&s) == -ENODEV);
    m.compatible = "mediatek,mt6880-pmif-m";
    chip.compatible = "mediatek,mt6330_p-regulator";
    assert(rg_pmic_probe(&s) == -ENODEV);
    chip.compatible = "mediatek,mt6330";
    attach_error = -EIO;
    assert(rg_pmic_probe(&s) == -EIO);
    attach_error = 0;
    ldo.available = false;
    assert(rg_pmic_probe(&s) == -ENODEV);
    ldo.available = true;
    init.constraints.max_uV = 3300000;
    assert(rg_pmic_probe(&s) == -EINVAL && !hw.commands && !registered);
    init.constraints.max_uV = 3000000;
    hw.control = 1;
    assert(rg_pmic_probe(&s) == -ETIMEDOUT && !registered && !hw.writes);
    hw.status = 1;
    assert(!rg_pmic_probe(&s) && registered && !ldo.refs && !regulators.refs && !hw.writes);
    assert(registered->fixed_uV == 3000000 && registered->n_voltages == 1);
}
static void operations(void)
{
    struct regulator_dev r = { .bus = &bus };
    const struct regulator_ops *ops = registered->ops;
    unsigned cmd;
    hw = (struct hw){ .control = 0xb4, .status = 0x81 };
    assert(!ops->is_enabled(&r) && ops->get_status(&r) == REGULATOR_STATUS_ON);
    hw.status = 0x80;
    assert(ops->get_status(&r) == REGULATOR_STATUS_OFF);
    unsigned count = hw.commands;
    assert(rg_vusb_read(&bus, 0x1c98) == -EACCES && rg_vusb_read(&bus, 0x1ad) == -EACCES);
    assert(rg_read_request(4, 0x1c97, 1, &cmd) == -EACCES && rg_read_request(4, 0x1c9a, 1, &cmd) == -EACCES);
    assert(ops->disable(&r) == -EIO && hw.commands == count && !hw.writes);
    hw.delay = 2;
    count = hw.status_reads;
    assert(!ops->enable(&r) && hw.status_reads == count + 3);
    assert(hw.writes == 1 && hw.control == 0xb5 && hw.status == 0x81);
    assert(!ops->enable(&r) && hw.writes == 1);
    r.use_count = 1;
    assert(!ops->disable(&r) && hw.control == 0xb4 && hw.status == 0x80 && hw.writes == 2);
    assert(!ops->disable(&r) && hw.writes == 2 && !bus.lock);

    for (enum fault fault = STUCK_STATUS; fault <= WRITE_TIMEOUT; fault++) {
        bus.failed = false;
        hw = (struct hw){ .control = 0xb4, .fault = fault };
        assert(ops->enable(&r) == -ETIMEDOUT && !bus.lock);
        assert(hw.writes == (unsigned)(fault != READ_TIMEOUT));
        assert(bus.failed == (fault == READ_TIMEOUT || fault == WRITE_TIMEOUT));
        if (fault == STUCK_STATUS) {
            assert(hw.status_reads == 4 && hw.control == 0xb5 && !hw.status);
            assert(ops->get_status(&r) == REGULATOR_STATUS_OFF);
        }
        if (bus.failed) {
            count = hw.commands;
            assert(ops->get_status(&r) == -EIO && hw.commands == count);
        }
    }
    bus.failed = false;
    hw = (struct hw){ .state = RG_VALID };
    assert(ops->enable(&r) == -EBUSY && !hw.commands && !hw.writes && !bus.failed);
}
int main(void) { bind(); operations(); }
""")
