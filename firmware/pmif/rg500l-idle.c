// SPDX-License-Identifier: GPL-2.0-only
/* Optional cpuidle accounting for the RG500L's existing ARM64 WFI path. */
#include <linux/cpuidle.h>
#include <linux/module.h>
#include <asm/barrier.h>
#include <asm/cpuidle.h>

#include "board.h"

#if !defined(CONFIG_ARM64) || !defined(CONFIG_CPU_IDLE) || !defined(CONFIG_SYSFS)
#error "RG500L idle requires ARM64, CPU_IDLE and SYSFS"
#endif

static int rg_enter_wfi(struct cpuidle_device *dev, struct cpuidle_driver *drv,
			int index)
{
	/* 6.18.67 does not export cpu_do_idle(). Keep its IRQ handling. */
	struct arm_cpuidle_irq_context context;

	arm_cpuidle_save_irq_context(&context);
	dsb(sy);
	wfi();
	arm_cpuidle_restore_irq_context(&context);
	return index;
}

/* Same state 0 hints as cpuidle-psci. Never parse DT suspend parameters. */
static struct cpuidle_driver rg_idle = {
	.name = "rg500l-wfi",
	.owner = THIS_MODULE,
	.state_count = 1,
	.states[0] = {
		.name = "WFI",
		.desc = "ARM WFI",
		.enter = rg_enter_wfi,
		.exit_latency = 1,
		.target_residency = 1,
		.power_usage = -1,
	},
};

static int __init rg_idle_init(void)
{
	int cpu, ret;

	ret = rg_check_board();
	if (ret)
		return ret;
	if (IS_ENABLED(CONFIG_ARM_PSCI_CPUIDLE))
		return -EBUSY;
	if (num_possible_cpus() != 4)
		return -ENODEV;

	for_each_possible_cpu(cpu) {
		struct device_node *node = of_get_cpu_node(cpu, NULL);
		bool matched = node && of_device_is_compatible(node, "arm,cortex-a55");

		of_node_put(node);
		if (!matched)
			return -ENODEV;
	}

	/* The core claims all possible CPUs atomically against other drivers. */
	return cpuidle_register(&rg_idle, NULL);
}
module_init(rg_idle_init);

static void __exit rg_idle_exit(void)
{
	cpuidle_unregister(&rg_idle);
}
module_exit(rg_idle_exit);

MODULE_INFO(description, "RG500L-EU AA WFI residency accounting");
MODULE_LICENSE("GPL");
