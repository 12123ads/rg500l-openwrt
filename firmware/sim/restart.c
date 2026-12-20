// SPDX-License-Identifier: GPL-2.0-only
/* Only for the QEMU virt guest. No MMIO, even in the guest: the address
 * gives the DT node its platform name; every access uses a RAM regmap. */
#include <linux/mfd/syscon.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include <linux/reboot.h>
#include <linux/regmap.h>

static unsigned int word = 0xa5a5b6c0;
static unsigned int writes;

static int load_word(void *ctx, unsigned int offset, unsigned int *value)
{
	if (offset != 0x24)
		return -EINVAL;
	*value = word;
	return 0;
}

static int save_word(void *ctx, unsigned int offset, unsigned int value)
{
	if (offset != 0x24)
		return -EINVAL;
	word = value;
	writes++;
	return 0;
}

static const struct regmap_config sim_map = {
	.reg_bits = 32, .val_bits = 32, .reg_stride = 4, .max_register = 0x24,
	.reg_read = load_word, .reg_write = save_word,
};

/* Run after reboot-mode's priority-zero notifier. */
static int capture(struct notifier_block *nb, unsigned long action, void *cmd)
{
	pr_notice("RG-RESTART event=%lu command=%s value=%08x writes=%u\n",
		  action, cmd ? (char *)cmd : "-", word, writes);
	return NOTIFY_DONE;
}

static struct notifier_block receipt = { .notifier_call = capture, .priority = -100 };

static int __init sim_init(void)
{
	struct device_node *node;
	struct platform_device *parent;
	struct regmap *map;
	int ret;
	u32 initial;

	if (!of_machine_is_compatible("linux,dummy-virt"))
		return -ENODEV;
	node = of_find_node_by_path("/watchdog@10007000");
	if (!node || !of_device_is_compatible(node, "rg500l,ram-regmap"))
		return -ENODEV;
	parent = of_find_device_by_node(node);
	if (!parent)
		return -ENODEV;
	if (of_property_read_u32(node, "rg500l,initial", &initial) || initial > 15)
		return -EINVAL;
	word |= initial;
	map = regmap_init(&parent->dev, NULL, NULL, &sim_map);
	if (IS_ERR(map))
		return PTR_ERR(map);
	ret = of_syscon_register_regmap(node, map);
	if (ret) {
		regmap_exit(map);
		return ret;
	}
	/* syscon retains this map until guest exit. Never unload its callbacks. */
	ret = of_platform_populate(node, NULL, NULL, &parent->dev);
	if (!ret)
		ret = register_reboot_notifier(&receipt);
	if (ret)
		pr_err("RG-RESTART registration failed %d\n", ret);
	return 0;
}
module_init(sim_init);
MODULE_DESCRIPTION("RAM regmap for QEMU-only RG500L reboot mode checks");
MODULE_LICENSE("GPL");
