// SPDX-License-Identifier: GPL-2.0
#include <linux/errno.h>
#include <linux/kernel.h>
#include <linux/regulator/consumer.h>

#include "mtk_pmic_api_buck.h"

static struct regulator_bulk_data md_supplies[] = {
	{ .supply = "vmd11" },
	{ .supply = "vsram_md" },
	{ .supply = "vrfdig" },
};
static const int startup_uV[] = { 825000, 825000, 700000 };
static_assert(ARRAY_SIZE(md_supplies) == ARRAY_SIZE(startup_uV));

int vmd1_pmic_init(struct device *dev)
{
	return devm_regulator_bulk_get(dev, ARRAY_SIZE(md_supplies), md_supplies);
}

int vmd1_pmic_setting_on(void)
{
	size_t i;
	int ret;

	/* Stock programs the selectors while the MD domain is off. */
	for (i = 0; i < ARRAY_SIZE(md_supplies); i++) {
		struct regulator *reg = md_supplies[i].consumer;

		ret = regulator_set_voltage(reg, startup_uV[i], startup_uV[i]);
		if (ret)
			goto error;
		/* Firmware can change the rail while the consumer vote is cached. */
		ret = regulator_sync_voltage(reg);
		if (ret)
			goto error;
		ret = regulator_get_voltage(reg);
		if (ret < 0)
			goto error;
		if (ret != startup_uV[i]) {
			pr_err("ccci: %s selector reads %d uV, expected %d uV\n",
			       md_supplies[i].supply, ret, startup_uV[i]);
			return -EIO;
		}
		pr_info("ccci: %s startup selector = %d uV\n", md_supplies[i].supply, ret);
	}

	return 0;

error:
	pr_err("ccci: restoring %s to %d uV failed: %d\n",
	       md_supplies[i].supply, startup_uV[i], ret);
	return ret;
}

void vmd1_pmic_setting_off(void)
{
	/* Leave the modem rails at their current settings on domain power-off. */
}
