/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_USB_RAIL_H
#define RG500L_USB_RAIL_H

#include <linux/regulator/driver.h>
#include <linux/regulator/machine.h>
#include <linux/regulator/of_regulator.h>

/* Stock MT6330-M VUSB descriptor and get_status, SID 4. */
#define RG_VUSB_ENABLE	0x1c97
#define RG_VUSB_STATUS	0x1c9a
#define RG_VUSB_UV	3000000
#define RG_VUSB_RAMP_US	720

static int rg_vusb_read(struct rg_bus *bus, unsigned int reg)
{
	u8 value;
	int err;

	if (reg != RG_VUSB_ENABLE && reg != RG_VUSB_STATUS)
		return -EACCES;
	err = rg_bus_read_request(bus, (3U << 30) | (RG_MT6330 << 24) | reg, &value, 1);
	return err ? err : value;
}

static int rg_vusb_wait(struct rg_bus *bus, unsigned int reg, int mask, int wanted)
{
	int seen, err;

	err = read_poll_timeout(rg_vusb_read, seen, seen < 0 || (seen & mask) == wanted,
				5, 10000, false, bus, reg);
	return seen < 0 ? seen : err;
}

static int rg_vusb_is_enabled(struct regulator_dev *rdev)
{
	int value = rg_vusb_read(rdev_get_drvdata(rdev), RG_VUSB_ENABLE);

	return value < 0 ? value : value & 1;
}

static int rg_vusb_status(struct regulator_dev *rdev)
{
	int value = rg_vusb_read(rdev_get_drvdata(rdev), RG_VUSB_STATUS);

	if (value < 0)
		return value;
	return value & 1 ? REGULATOR_STATUS_ON : REGULATOR_STATUS_OFF;
}

static int rg_vusb_switch(struct regulator_dev *rdev, bool on)
{
	struct rg_bus *bus = rdev_get_drvdata(rdev);
	int old, wanted, err;

	/* The regulator core serializes the only writer of this byte.
	 * Each SWINF transaction takes the shared M channel lock. */
	old = rg_vusb_read(bus, RG_VUSB_ENABLE);
	if (old < 0)
		return old;
	wanted = (old & ~1) | on;
	if (old != wanted) {
		err = rg_bus_store(bus, RG_VUSB_ENABLE, 1, wanted);
		if (err)
			return err;
		err = rg_vusb_wait(bus, RG_VUSB_ENABLE, 0xff, wanted);
		if (err)
			return err;
	}
	return rg_vusb_wait(bus, RG_VUSB_STATUS, 1, on);
}

static int rg_vusb_enable(struct regulator_dev *rdev)
{
	return rg_vusb_switch(rdev, true);
}

static int rg_vusb_disable(struct regulator_dev *rdev)
{
	/* The stock driver leaves an unclaimed firmware rail alone. */
	if (!rdev->use_count)
		return -EIO;
	return rg_vusb_switch(rdev, false);
}

static const struct regulator_ops rg_vusb_ops = {
	.enable = rg_vusb_enable,
	.disable = rg_vusb_disable,
	.is_enabled = rg_vusb_is_enabled,
	.get_status = rg_vusb_status,
};

static const struct regulator_desc rg_vusb_desc = {
	.name = "ldo_vusb", .type = REGULATOR_VOLTAGE, .owner = THIS_MODULE,
	.n_voltages = 1, .fixed_uV = RG_VUSB_UV, .ops = &rg_vusb_ops,
};

static int rg_vusb_register(struct spmi_device *sdev)
{
	struct device *dev = &sdev->dev;
	struct rg_bus *bus = spmi_controller_get_drvdata(sdev->ctrl);
	struct regulator_config config = { .dev = dev, .driver_data = bus };
	struct device_node *regulators, *node;
	int err = -ENODEV;

	if (!of_device_is_compatible(sdev->ctrl->dev.of_node, "mediatek,mt6880-pmif-m") ||
	    !of_device_is_compatible(dev->of_node, "mediatek,mt6330"))
		return -ENODEV;
	regulators = of_get_compatible_child(dev->of_node, "mediatek,mt6330-regulator");
	if (!of_device_is_available(regulators)) {
		of_node_put(regulators);
		return -ENODEV;
	}
	node = of_get_child_by_name(regulators, rg_vusb_desc.name);
	of_node_put(regulators);
	if (!of_device_is_available(node))
		goto out;
	config.of_node = node;
	config.init_data = of_get_regulator_init_data(dev, node, &rg_vusb_desc);
	if (!config.init_data ||
	    config.init_data->constraints.min_uV != RG_VUSB_UV ||
	    config.init_data->constraints.max_uV != RG_VUSB_UV ||
	    config.init_data->constraints.uV_offset ||
	    config.init_data->constraints.enable_time != RG_VUSB_RAMP_US) {
		err = -EINVAL;
		goto out;
	}
	/* For an inherited enable bit, the core can skip the enable callback. */
	err = rg_vusb_read(bus, RG_VUSB_ENABLE);
	if (err < 0)
		goto out;
	if (err & 1) {
		err = rg_vusb_wait(bus, RG_VUSB_STATUS, 1, 1);
		if (err)
			goto out;
	}
	err = PTR_ERR_OR_ZERO(devm_regulator_register(dev, &rg_vusb_desc, &config));
out:
	of_node_put(node);
	return err;
}

#endif
