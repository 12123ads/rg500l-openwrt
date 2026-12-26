/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_MD_RAILS_H
#define RG500L_MD_RAILS_H

#include <linux/regulator/driver.h>
#include <linux/regulator/machine.h>
#include <linux/regulator/of_regulator.h>

/* MT6330-P, SID 4. Stock mt6330_p_regulator_probe uses these VSEL bytes
 * for both setting and getting the configured voltage. */
#define RG_MD_VMD11	0x1ad
#define RG_MD_VSRAM_MD	0x1af
#define RG_MD_VRFDIG	0x1b0
#define RG_MD_ENABLE	0x1a0
#define RG_MD_VSEL_MASK	0x7f

/* A single extended-long byte on P's SWINF channel. The regulator holds
 * the channel lock across the whole read/modify/write and confirmation. */
static int rg_md_byte_locked(struct rg_bus *bus, unsigned int reg, bool write, u8 *byte)
{
	u32 request, status, data = 0;
	int err;

	lockdep_assert_held(&bus->lock);
	if (reg != RG_MD_VMD11 && reg != RG_MD_VSRAM_MD && reg != RG_MD_VRFDIG &&
	    (write || reg != RG_MD_ENABLE))
		return -EACCES;
	err = rg_ready(bus);
	if (err)
		return err;
	if (readl(bus->base + RG_STATUS) & RG_FSM)
		return -EBUSY;

	request = (3U << 30) | (RG_MT6330 << 24) | reg;
	if (write) {
		writel(*byte, bus->base + RG_ACCESS + 4);
		request |= BIT(29);
	}
	writel(request, bus->base + RG_ACCESS);
	if (!write) {
		err = readl_poll_timeout(bus->base + RG_STATUS, status,
					 (status & RG_FSM) == RG_VALID, 5, 10000);
		if (err)
			goto failed;
		data = readl(bus->base + RG_RDATA);
		writel(1, bus->base + RG_CLEAR);
	}
	err = readl_poll_timeout(bus->base + RG_STATUS, status, !(status & RG_FSM), 5, 10000);
	if (err)
		goto failed;
	if (!write)
		*byte = data;
	return 0;
failed:
	bus->failed = true;
	return err;
}

static int rg_md_read_locked(struct rg_bus *bus, unsigned int reg)
{
	u8 byte;
	int err = rg_md_byte_locked(bus, reg, false, &byte);

	return err ? err : byte;
}

static int rg_md_read_field(struct rg_bus *bus, unsigned int reg, unsigned int mask)
{
	int value;

	mutex_lock(&bus->lock);
	value = rg_md_read_locked(bus, reg);
	mutex_unlock(&bus->lock);
	if (value < 0)
		return value;
	return value & mask;
}

static int rg_md_get_selector(struct regulator_dev *rdev)
{
	return rg_md_read_field(rdev_get_drvdata(rdev), rdev->desc->vsel_reg, RG_MD_VSEL_MASK);
}

static int rg_md_is_enabled(struct regulator_dev *rdev)
{
	/* All three P descriptors use bit zero of the same byte. */
	return rg_md_read_field(rdev_get_drvdata(rdev), RG_MD_ENABLE, BIT(0));
}

static int rg_md_set_selector(struct regulator_dev *rdev, unsigned int sel)
{
	struct rg_bus *bus = rdev_get_drvdata(rdev);
	unsigned int reg = rdev->desc->vsel_reg;
	int old, seen, err = 0;
	u8 wanted;

	if (sel > RG_MD_VSEL_MASK)
		return -EINVAL;
	mutex_lock(&bus->lock);
	old = rg_md_read_locked(bus, reg);
	if (old < 0) {
		err = old;
		goto out;
	}
	wanted = (old & ~RG_MD_VSEL_MASK) | sel;
	if (old == wanted)
		goto out;
	err = rg_md_byte_locked(bus, reg, true, &wanted);
	if (err)
		goto out;
	/* Confirm the entire byte. Only the read is polled; never issue a
	 * second write when the first may already have reached the PMIC. */
	err = read_poll_timeout(rg_md_read_locked, seen, seen < 0 || seen == wanted,
				5, 10000, false, bus, reg);
	if (seen < 0)
		err = seen;
	if (err)
		bus->failed = true;
out:
	mutex_unlock(&bus->lock);
	return err;
}

static const struct regulator_ops rg_md_ops = {
	.list_voltage = regulator_list_voltage_linear,
	.map_voltage = regulator_map_voltage_linear,
	.get_voltage_sel = rg_md_get_selector,
	.set_voltage_sel = rg_md_set_selector,
	.is_enabled = rg_md_is_enabled,
};

#define RG_MD_DESC(_id, _node, _reg) { .id = _id, .name = _node, \
	.type = REGULATOR_VOLTAGE, .owner = THIS_MODULE, .ops = &rg_md_ops, \
	.min_uV = 400000, .uV_step = 6250, .n_voltages = RG_MD_VSEL_MASK + 1, \
	.vsel_reg = _reg }

static const struct regulator_desc rg_md_rails[] = {
	RG_MD_DESC(0, "buck_vmd11", RG_MD_VMD11),
	RG_MD_DESC(1, "buck_vsram_md", RG_MD_VSRAM_MD),
	RG_MD_DESC(2, "buck_vrfdig", RG_MD_VRFDIG),
};

static int rg_md_register_rail(struct device *dev, struct rg_bus *bus,
			       const struct regulator_desc *desc)
{
	struct regulator_config config = { .dev = dev, .driver_data = bus };
	struct device_node *node = of_get_child_by_name(dev->of_node, desc->name);
	struct regulator_init_data *init;
	int err;

	if (!of_device_is_available(node)) {
		err = -ENODEV;
		goto out;
	}
	init = of_get_regulator_init_data(dev, node, desc);
	if (!init || !init->constraints.min_uV || !init->constraints.max_uV ||
	    init->constraints.uV_offset) {
		err = -EINVAL;
		goto out;
	}
	err = rg_md_read_field(bus, desc->vsel_reg, RG_MD_VSEL_MASK);
	if (err < 0)
		goto out;
	dev_info(dev, "%s initial configured VSEL %#x\n", desc->name, err);

	/* DT's 1193000 uV ceiling is below selector 127. Keep the DT
	 * limits for consumers, but leave the first write to modem start. */
	init->constraints.apply_uV = false;
	config.init_data = init;
	config.of_node = node;
	err = PTR_ERR_OR_ZERO(devm_regulator_register(dev, desc, &config));
out:
	of_node_put(node);
	return err;
}

#define RG_MD_P_COMPATIBLE "mediatek,mt6330_p-regulator"

static int rg_md_p_probe(struct spmi_device *sdev)
{
	struct device *dev = &sdev->dev;
	struct device *parent = sdev->ctrl->dev.parent;
	struct rg_bus *bus;
	unsigned int i;
	int err;

	if (sdev->usid != RG_MT6330 || !of_device_is_compatible(dev->of_node, RG_MD_P_COMPATIBLE) ||
	    !parent || parent->driver != &rg_pmif.driver ||
	    !of_device_is_compatible(parent->of_node, "mediatek,mt6880-pmif-p"))
		return -ENODEV;
	bus = spmi_controller_get_drvdata(sdev->ctrl);
	for (i = 0; i < ARRAY_SIZE(rg_md_rails); i++) {
		err = rg_md_register_rail(dev, bus, &rg_md_rails[i]);
		if (err)
			return dev_err_probe(dev, err, "cannot register %s\n", rg_md_rails[i].name);
	}
	return 0;
}

static const struct of_device_id rg_md_p_ids[] = {
	{ .compatible = RG_MD_P_COMPATIBLE }, {}
};

static struct spmi_driver rg_md_p_driver = {
	.driver = { .name = "rg500l-mt6330-p-regulator", .of_match_table = rg_md_p_ids },
	.probe = rg_md_p_probe,
};

static int __init rg_md_p_init(void)
{
	return spmi_driver_register(&rg_md_p_driver);
}
device_initcall(rg_md_p_init);

#endif
