"""Run the native MT6330-P provider against a SWINF channel with fault injection."""
import unittest

from firmware import HERE


class MdRails(unittest.TestCase):
    def test_p_binding_selectors_and_channel_failures(self):
        from tests.test_pmif import Snapshot

        pmif = (HERE / "pmif/rg500l-pmif.c").read_text()
        registers = pmif[pmif.index("#define RG_ACCESS"):pmif.index("struct rg_bus {")]
        ready = pmif[pmif.index("static int rg_ready("):pmif.index("static int rg_rail_report(")]
        header = (HERE / "pmif/md-rails.h").read_text()
        provider = header[header.index("#define RG_MD_VMD11"):
                          header.index("static const struct of_device_id rg_md_p_ids")]
        Snapshot.run_c(r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include "snapshot.h"
typedef uint8_t u8;
typedef uint32_t u32;
#define BIT(n) (1U << (n))
#define ARRAY_SIZE(a) ((int)(sizeof(a) / sizeof((a)[0])))
#define P_BASE 0x10027000u

struct clock { bool on; unsigned rate; };
struct rg_bus {
    uintptr_t base;
    struct { struct clock *clk; } clocks[4];
    int lock;
    bool failed;
};
static struct clock clk;
static struct rg_bus bus;
static unsigned epochs;
#define __clk_is_enabled(c) ((c)->on)
#define clk_get_rate(c) ((c)->rate)
#define mutex_lock(p) do { assert(++*(p) == 1); epochs++; } while (0)
#define mutex_unlock(p) assert(--*(p) == 0)
#define lockdep_assert_held(p) assert(*(p) == 1)

enum fault { OK, READ_VALID_TIMEOUT, READ_CLEAR_TIMEOUT, WRITE_TIMEOUT,
             CONFIRM_READ_TIMEOUT, WRONG_RESERVED_BIT };
static struct hw {
    u8 reg[0x1b1], wdata, rdata;
    unsigned state, commands, clears, writes, confirmations, last_write, delay;
    bool on, data_loaded, pending;
    enum fault fault;
} hw;
""" + registers + r"""
static u32 readl(uintptr_t address)
{
    assert(bus.lock == 1);
    if (address == P_BASE) return hw.on;
    if (address == P_BASE + RG_STATUS) return hw.state;
    assert(address == P_BASE + RG_RDATA && hw.state == RG_VALID);
    return hw.rdata;
}
static void writel(u32 value, uintptr_t address)
{
    assert(bus.lock == 1);
    if (address == P_BASE + RG_CLEAR) {
        assert(hw.state == RG_VALID && value == 1);
        hw.clears++;
        hw.state = hw.fault == READ_CLEAR_TIMEOUT ? 2 : 0;
        return;
    }
    assert(hw.state == 0);
    if (address == P_BASE + RG_ACCESS + 4) {
        assert(!hw.data_loaded && value <= 255);
        hw.data_loaded = true;
        hw.wdata = value;
        return;
    }
    assert(address == P_BASE + RG_ACCESS);
    unsigned reg = value & 0xffff;
    bool write = value & BIT(29);
    assert(value == ((write ? 0xe4000000U : 0xc4000000U) | reg));
    assert(reg == 0x1ad || reg == 0x1af || reg == 0x1b0 || (!write && reg == 0x1a0));
    hw.commands++;
    if (write) {
        assert(hw.data_loaded);
        hw.data_loaded = false;
        hw.pending = true;
        hw.last_write = reg;
        hw.writes++;
        hw.state = hw.fault == WRITE_TIMEOUT ? 2 : 0;
        return;
    }
    assert(!hw.data_loaded);
    if (hw.fault == READ_VALID_TIMEOUT || (hw.pending && hw.fault == CONFIRM_READ_TIMEOUT)) {
        hw.state = 2;
        return;
    }
    if (hw.pending && reg == hw.last_write) {
        hw.confirmations++;
        if (hw.delay) {
            hw.delay--;
        } else if (hw.fault == WRONG_RESERVED_BIT) {
            hw.reg[reg] = hw.wdata ^ 0x80;
        } else {
            hw.reg[reg] = hw.wdata;
            hw.pending = false;
        }
    }
    hw.rdata = hw.reg[reg];
    hw.state = RG_VALID;
}

/* Advance a bounded virtual clock; never wait for wall time in this fixture. */
#define poll(val, op, cond, delay, limit) ({                          \
    int rc = -ETIMEDOUT;                                              \
    assert((delay) > 0 && (limit) >= (delay) && (limit) <= 10000);   \
    for (unsigned tick = 0; tick < 4; tick++) {                      \
        (val) = (op); if (cond) { rc = 0; break; }                   \
    } rc; })
#define readl_poll_timeout(addr,val,cond,delay,limit) \
    poll(val, readl(addr), cond, delay, limit)
#define read_poll_timeout(fn,val,cond,delay,limit,first,...) \
    poll(val, fn(__VA_ARGS__), cond, delay, limit)
""" + ready + r"""
struct regulator_dev;
struct regulator_ops {
    void *list_voltage, *map_voltage;
    int (*get_voltage_sel)(struct regulator_dev *);
    int (*set_voltage_sel)(struct regulator_dev *, unsigned);
    int (*is_enabled)(struct regulator_dev *);
    int (*enable)(struct regulator_dev *), (*disable)(struct regulator_dev *);
};
struct regulator_desc {
    const char *name;
    int id, type;
    void *owner;
    const struct regulator_ops *ops;
    unsigned min_uV, uV_step, n_voltages, vsel_reg;
};
struct regulator_dev { const struct regulator_desc *desc; struct rg_bus *bus; };
#define rdev_get_drvdata(r) ((r)->bus)
#define regulator_list_voltage_linear NULL
#define regulator_map_voltage_linear NULL
#define REGULATOR_VOLTAGE 1
#define THIS_MODULE NULL

struct regulator_init_data { struct { int min_uV, max_uV, uV_offset; bool apply_uV; } constraints; };
struct device_node { const char *name, *compatible; bool available; int refs; struct regulator_init_data init; };
struct device { struct device_node *of_node; struct device *parent; int *driver; };
struct spmi_controller { struct device dev; struct rg_bus *bus; };
struct spmi_device { struct device dev; struct spmi_controller *ctrl; unsigned usid; };
struct regulator_config {
    struct device *dev;
    void *driver_data;
    struct device_node *of_node;
    const struct regulator_init_data *init_data;
};
static struct { int driver; } rg_pmif;
static struct device_node rails[3];
static unsigned registered;
#define spmi_controller_get_drvdata(c) ((c)->bus)
#define dev_info(...) ((void)0)
#define dev_err_probe(dev,err,...) (err)
#define PTR_ERR_OR_ZERO(ptr) ((ptr) ? 0 : -ENOMEM)
static bool of_device_is_compatible(struct device_node *n, const char *compat)
{
    return n && n->compatible && !strcmp(n->compatible, compat);
}
static struct device_node *of_get_child_by_name(struct device_node *n, const char *name)
{
    assert(of_device_is_compatible(n, "mediatek,mt6330_p-regulator"));
    for (unsigned i = 0; i < 3; i++)
        if (!strcmp(rails[i].name, name)) { rails[i].refs++; return &rails[i]; }
    return NULL;
}
static bool of_device_is_available(struct device_node *n) { return n && n->available; }
static void of_node_put(struct device_node *n) { if (n) assert(--n->refs == 0); }
static struct regulator_init_data *of_get_regulator_init_data(struct device *dev,
        struct device_node *n, const struct regulator_desc *desc)
{
    assert(dev && n->refs == 1 && !strcmp(n->name, desc->name));
    return &n->init;
}
static const struct regulator_desc *devm_regulator_register(struct device *dev,
        const struct regulator_desc *desc, const struct regulator_config *cfg)
{
    assert(registered < 3 && cfg->of_node == &rails[registered++]);
    assert(cfg->dev == dev && cfg->driver_data == &bus);
    assert(cfg->init_data == &cfg->of_node->init && !cfg->init_data->constraints.apply_uV);
    assert(cfg->init_data->constraints.min_uV == 400000 && cfg->init_data->constraints.max_uV == 1193000);
    return desc;
}
""" + provider + r"""
static void reset(void)
{
    bus = (struct rg_bus){ .base = P_BASE };
    clk = (struct clock){ .on = true, .rate = 1 };
    for (unsigned i = 0; i < 4; i++) bus.clocks[i].clk = &clk;
    hw = (struct hw){ .on = true };
}
static void binding(void)
{
    const char *names[] = { "buck_vmd11", "buck_vsram_md", "buck_vrfdig" };
    struct device_node child = { .compatible = "mediatek,mt6330_p-regulator" };
    struct device_node p = { .compatible = "mediatek,mt6880-pmif-p" };
    struct device platform = { .of_node = &p };
    struct spmi_controller ctrl = { .dev.parent = &platform, .bus = &bus };
    struct spmi_device sdev = { .dev.of_node = &child, .ctrl = &ctrl, .usid = 4 };

    reset();
    for (unsigned i = 0; i < 3; i++)
        rails[i] = (struct device_node){ .name = names[i], .available = true,
            .init.constraints = { .min_uV = 400000, .max_uV = 1193000, .apply_uV = true } };
    assert(rg_md_p_probe(&sdev) == -ENODEV);
    platform.driver = &rg_pmif.driver;
    p.compatible = "mediatek,mt6880-pmif-m";
    assert(rg_md_p_probe(&sdev) == -ENODEV);
    p.compatible = "mediatek,mt6880-pmif-p";
    sdev.usid = 5;
    assert(rg_md_p_probe(&sdev) == -ENODEV);
    sdev.usid = 4;
    child.compatible = "mediatek,mt6330";
    assert(rg_md_p_probe(&sdev) == -ENODEV);
    child.compatible = "mediatek,mt6330_p-regulator";
    rails[0].available = false;
    assert(rg_md_p_probe(&sdev) == -ENODEV && !registered && !hw.commands);
    rails[0].available = true;
    hw.reg[0x1ad] = 0xff; /* selector 127 is above the stock DT ceiling */
    assert(!rg_md_p_probe(&sdev) && registered == 3 && hw.commands == 3 && !hw.writes);
}
static void selectors(void)
{
    const unsigned regs[] = { 0x1ad, 0x1af, 0x1b0 }, sels[] = { 0x44, 0x44, 0x30 };
    for (unsigned i = 0; i < 3; i++) {
        struct regulator_dev r = { &rg_md_rails[i], &bus };
        const struct regulator_ops *ops = r.desc->ops;
        unsigned reg = regs[i], sel = sels[i], high = i == 1 ? 0 : 0x80;
        unsigned cmd;

        reset();
        assert(rg_read_request(4, reg, 1, &cmd) == -EACCES);
        assert(r.desc->n_voltages == 128 && r.desc->min_uV + sel * r.desc->uV_step == (i == 2 ? 700000 : 825000));
        assert(!ops->enable && !ops->disable);
        hw.reg[0x1a0] = 0x01;
        assert(ops->is_enabled(&r) == 1);
        hw.reg[0x1a0] = 0xfe;
        assert(!ops->is_enabled(&r));
        hw.reg[reg] = high | 0x20;
        assert(ops->get_voltage_sel(&r) == 0x20);
        unsigned before = hw.commands;
        assert(ops->set_voltage_sel(&r, 128) == -EINVAL && hw.commands == before);
        hw.delay = 2;
        before = epochs;
        assert(!ops->set_voltage_sel(&r, sel) && epochs == before + 1 && !bus.lock);
        assert(hw.writes == 1 && hw.last_write == reg && hw.confirmations == 3);
        assert(hw.reg[reg] == (high | sel) && hw.reg[0x1a0] == 0xfe);
        assert(ops->get_voltage_sel(&r) == (int)sel);
        assert(!ops->set_voltage_sel(&r, sel) && hw.writes == 1);
        hw.reg[reg] = (high ^ 0x80) | 1;
        assert(!ops->set_voltage_sel(&r, sel) && hw.writes == 2);
        assert(hw.reg[reg] == ((high ^ 0x80) | sel));
    }
}
static void errors(void)
{
    struct regulator_dev r = { &rg_md_rails[0], &bus };
    const struct regulator_ops *ops = r.desc->ops;
    const unsigned forbidden[] = { 0x1ac, 0x1ae, 0x1b1, 0x151e, 0x161e, 0x169e, 0x101ad };
    u8 byte = 0x77;

    reset();
    mutex_lock(&bus.lock);
    for (unsigned i = 0; i < ARRAY_SIZE(forbidden); i++) {
        assert(rg_md_byte_locked(&bus, forbidden[i], true, &byte) == -EACCES);
        assert(rg_md_byte_locked(&bus, forbidden[i], false, &byte) == -EACCES);
    }
    assert(rg_md_byte_locked(&bus, 0x1a0, true, &byte) == -EACCES);
    mutex_unlock(&bus.lock);
    assert(!hw.commands && !hw.data_loaded && byte == 0x77);
    hw.state = RG_VALID;
    assert(ops->set_voltage_sel(&r, 68) == -EBUSY && !hw.clears && !hw.commands && !bus.failed);
    hw.state = 0;
    clk.on = false;
    assert(ops->set_voltage_sel(&r, 68) == -EHOSTDOWN && !hw.commands);
    clk.on = true;
    clk.rate = 0;
    assert(ops->set_voltage_sel(&r, 68) == -EHOSTDOWN && !hw.commands);
    clk.rate = 1;
    hw.on = false;
    assert(ops->set_voltage_sel(&r, 68) == -EHOSTDOWN && !hw.commands);

    for (enum fault fault = READ_VALID_TIMEOUT; fault <= WRONG_RESERVED_BIT; fault++) {
        reset();
        hw.fault = fault;
        assert(ops->set_voltage_sel(&r, 68) == -ETIMEDOUT);
        assert(bus.failed && !bus.lock && hw.writes == (unsigned)(fault >= WRITE_TIMEOUT));
        if (fault == READ_VALID_TIMEOUT) assert(!hw.clears);
        if (fault == READ_CLEAR_TIMEOUT) assert(hw.clears == 1);
        if (fault == WRONG_RESERVED_BIT) assert(hw.confirmations == 4);
        unsigned commands = hw.commands;
        assert(ops->set_voltage_sel(&r, 68) == -EIO && ops->get_voltage_sel(&r) == -EIO);
        assert(hw.commands == commands && !bus.lock);
    }
}
int main(void)
{
    binding();
    selectors();
    errors();
}
""")
