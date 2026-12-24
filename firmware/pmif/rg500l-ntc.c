// SPDX-License-Identifier: GPL-2.0-only
/* The MT6880 board-NTC drivers in both reference kernels read exactly the
 * first 32-bit word of each platform resource. Do not configure SSPM or
 * access any other word of the shared page. */
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include <linux/spmi.h>
#include <linux/thermal.h>
#include "board.h"
#include "snapshot.h"
#include "ntc.h"

struct rg_ntc {
	void __iomem *base;
	struct thermal_zone_device *zone;
	unsigned trim[3];
	unsigned count;
	u32 table[];
};

static int rg_trim_read(void *ctx, unsigned reg, unsigned *value)
{
	u8 raw;
	int err;

	if (reg != RG_NTC_TRIM && reg != RG_NTC_LOW && reg != RG_NTC_HIGH)
		return -EACCES;
	err = spmi_ext_register_readl(ctx, reg, &raw, 1);
	if (!err)
		*value = raw;
	return err;
}

static int rg_ntc_calibration(struct device_node *adc, unsigned trim[3])
{
	struct device_node *chip = of_get_parent(adc);
	struct spmi_device *sdev;
	int err = -ENODEV;

	if (!of_device_is_compatible(chip, "mediatek,mt6330")) {
		of_node_put(chip);
		return -ENODEV;
	}
	sdev = spmi_find_device_by_of_node(chip);
	of_node_put(chip);
	if (!sdev)
		return -EPROBE_DEFER;
	/* Only the matched read-only bus can have passed our chip ID check.
	 * No dependency on the PMIC driver after the trim has been copied. */
	device_lock(&sdev->dev);
	if (!sdev->dev.driver)
		err = -EPROBE_DEFER;
	else if (sdev->usid == RG_MT6330 && !strcmp(sdev->dev.driver->name, "rg500l-mt6330-ro"))
		err = rg_ntc_trim(sdev, rg_trim_read, trim);
	device_unlock(&sdev->dev);
	spmi_device_put(sdev);
	return err;
}

static int rg_ntc_temp(struct thermal_zone_device *zone, int *temp)
{
	struct rg_ntc *ntc = thermal_zone_device_priv(zone);
	unsigned ohms;
	int err = rg_tia_ohms(readl(ntc->base), ntc->trim, &ohms);

	if (err)
		return err;
	return rg_ntc_mc(ntc->table, ntc->count, ohms, temp);
}

static const struct thermal_zone_device_ops rg_ntc_ops = { .get_temp = rg_ntc_temp };

static ssize_t tia_sample_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct rg_ntc *ntc = dev_get_drvdata(dev);
	u32 word = readl(ntc->base);

	if (!(word & BIT(15)))
		return -ENODATA;
	if (((word >> 16) & 3) == 3)
		return -ERANGE;
	return sysfs_emit(buf, "%u\n", (u32)(word & GENMASK(17, 0)));
}
static DEVICE_ATTR(tia_sample, 0400, tia_sample_show, NULL);

static int rg_ntc_probe(struct platform_device *pdev)
{
	static const char *const zones[] = {"soc_dram_ntc", "nrpa_ntc", "ltepa_ntc", "rf_ntc"};
	struct device *dev = &pdev->dev;
	struct rg_ntc *ntc;
	int count, err;
	struct device_node *provider, *other;
	struct platform_device *alias;
	struct resource *res;
	void __iomem *base;
	char name[20];
	bool ok;
	unsigned int i;

	res = platform_get_resource(pdev, IORESOURCE_MEM, 0);
	if (!res || res->start < 0x1001c0d4 || res->start > 0x1001c0e0 ||
	    !IS_ALIGNED(res->start, 4) || resource_size(res) != 4)
		return -EINVAL;
	i = (res->start - 0x1001c0d4) / 4 + 1;
	snprintf(name, sizeof(name), "thermal-ntc%u", i);
	if (!of_node_name_eq(dev->of_node, name))
		return -EINVAL;
	count = of_property_count_u32_elems(dev->of_node, "temperature-lookup-table");
	if (count < 4 || count > 1024)
		return -EINVAL;
	ntc = devm_kzalloc(dev, struct_size(ntc, table, count), GFP_KERNEL);
	if (!ntc)
		return -ENOMEM;
	ntc->count = count;
	if (of_property_read_u32_array(dev->of_node, "temperature-lookup-table", ntc->table, count) ||
	    rg_ntc_table(ntc->table, count))
		return -EINVAL;
	provider = of_parse_phandle(dev->of_node, "pmic_auxadc", 0);
	ok = provider && of_device_is_compatible(provider, "mediatek,mt6330-auxadc") &&
	     of_device_is_available(provider);
	err = ok ? rg_ntc_calibration(provider, ntc->trim) : -ENODEV;
	of_node_put(provider);
	if (err)
		return err;
	other = of_find_node_by_path("/devapc_ao_mm@1001c000");
	alias = other ? of_find_device_by_node(other) : NULL;
	of_node_put(other);
	if (!alias)
		return -ENODEV;
	ok = !READ_ONCE(alias->dev.driver);
	put_device(&alias->dev);
	if (!ok)
		return -EBUSY;
	base = devm_ioremap_resource(dev, res);
	if (IS_ERR(base))
		return PTR_ERR(base);
	ntc->base = base;
	platform_set_drvdata(pdev, ntc);
	err = device_create_file(dev, &dev_attr_tia_sample);
	if (err)
		return err;
	ntc->zone = thermal_tripless_zone_device_register(zones[i-1], ntc, &rg_ntc_ops, NULL);
	if (IS_ERR(ntc->zone)) {
		device_remove_file(dev, &dev_attr_tia_sample);
		return PTR_ERR(ntc->zone);
	}
	return 0;
}

static void rg_ntc_remove(struct platform_device *pdev)
{
	struct rg_ntc *ntc = platform_get_drvdata(pdev);

	thermal_zone_device_unregister(ntc->zone);
	device_remove_file(&pdev->dev, &dev_attr_tia_sample);
}

static const struct of_device_id rg_ntc_ids[] = {
	{ .compatible = "mediatek,mt6880-board-ntc" }, {}
};

static struct platform_driver rg_ntc_driver = {
	.probe = rg_ntc_probe,
	.remove = rg_ntc_remove,
	.driver = { .name = "rg500l-ntc-ro", .of_match_table = rg_ntc_ids },
};

static int __init rg_ntc_init(void)
{
	int err = rg_check_board();

	return err ? err : platform_driver_register(&rg_ntc_driver);
}
module_init(rg_ntc_init);

static void __exit rg_ntc_exit(void)
{
	platform_driver_unregister(&rg_ntc_driver);
}
module_exit(rg_ntc_exit);
MODULE_LICENSE("GPL");
MODULE_INFO(description, "RG500L-EU AA TIA read-only diagnostics");
