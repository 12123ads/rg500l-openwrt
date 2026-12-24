// SPDX-License-Identifier: GPL-2.0-only
/* Optional, single shared MT6880 CPU domain. The controller chooses voltage.
 * No raw voltage interface, arbitrary OPP or direct access to MCUPM SRAM. */
#include <linux/cpufreq.h>
#include <linux/iopoll.h>
#include <linux/module.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include <linux/pm_qos.h>
#include <linux/thermal.h>
#include <linux/workqueue.h>
#include "board.h"
#include "frequency.h"

#if IS_ENABLED(CONFIG_ARM_MEDIATEK_CPUFREQ_HW)
#error "Never compete with the upstream CPUFreq driver"
#endif

#ifdef MODULE
static bool activate;
module_param(activate, bool, 0400);
MODULE_PARM_DESC(activate, "Permit the verified CPU frequency table and temperature limit");
#else
#include "../rg500l-thermal.h"
#define activate true
#endif

struct rg_domain {
	void __iomem *base;
	struct platform_device *lvts;
	struct module *lvts_owner;
	struct rg_freq_state initial;
	struct cpufreq_frequency_table table[RG_LEVELS + 1];
	struct freq_qos_request ceiling;
	struct delayed_work monitor;
	bool limited;
};

/* There is only one physical domain shared by the four Cortex-A55s. */
static struct rg_domain *domain;

static int rg_peak(struct rg_domain *d, int *mc)
{
	struct device *dev = &d->lvts->dev;
	struct thermal_zone_device *zone;
	int err = -ENODEV;

	/* Serialize with unbind/removal of the owner of soc_max. */
	device_lock(dev);
	if (dev->driver && !strcmp(dev->driver->name, "rg500l-soc-ro")) {
		zone = thermal_zone_get_zone_by_name("soc_max");
		if (!IS_ERR(zone))
			err = thermal_zone_get_temp(zone, mc);
	}
	device_unlock(dev);
	return err;
}

static void rg_watch(struct work_struct *work)
{
	struct rg_domain *d = container_of(to_delayed_work(work), struct rg_domain, monitor);
	int temp = 0, err = rg_peak(d, &temp);
	bool limit = rg_limit(d->limited, err, temp);

	if (limit != d->limited) {
		int cap = limit ? rg_mhz[RG_LEVELS-1] * 1000 : FREQ_QOS_MAX_DEFAULT_VALUE;

		if (freq_qos_update_request(&d->ceiling, cap) < 0)
			pr_err_ratelimited("rg500l: CPU thermal limit update failed\n");
		else {
			d->limited = limit;
			if (err)
				pr_warn_ratelimited("rg500l: CPU capped at %u MHz, LVTS unavailable (%d)\n",
						    rg_mhz[RG_LEVELS - 1], err);
			else
				pr_info_ratelimited("rg500l: CPU cap %s at %d mC\n",
						    limit ? "applied" : "released", temp);
		}
	}
	schedule_delayed_work(&d->monitor, msecs_to_jiffies(100));
}

static unsigned int rg_get(unsigned int cpu)
{
	struct rg_domain *d = domain;
	unsigned int index;

	if (!d || !rg_hw_ready(d->base))
		return 0;
	index = readl(d->base + 0x88);
	return index < RG_LEVELS ? rg_mhz[index] * 1000 : 0;
}

static int rg_target(struct cpufreq_policy *policy, unsigned int index)
{
	struct rg_domain *d = policy->driver_data;

	return rg_select(d->base, index);
}

static int rg_restore_domain(struct rg_domain *d)
{
	int err = rg_freq_restore(d->base, &d->initial);

	if (err)
		pr_err("rg500l: CPU controller restore failed (%d)\n", err);
	else
		pr_info("rg500l: CPU controller restored enable=%u request=%u\n",
			d->initial.enabled, d->initial.index);
	return err;
}

static int rg_init_policy(struct cpufreq_policy *policy)
{
	struct rg_domain *d = domain;
	unsigned int status, i;
	int temp, err;

	if (!d)
		return -ENODEV;
	err = rg_freq_capture(d->base, &d->initial);
	if (err)
		return err;
	if (rg_peak(d, &temp) || rg_limit(1, 0, temp))
		return -EAGAIN;

	pr_info("rg500l: CPU controller initial enable=%u request=%u status=%#x\n",
		d->initial.enabled, d->initial.index, readl(d->base + 0x8c));
	writel(1, d->base + 0x84);
	err = readl_poll_timeout(d->base + 0x8c, status, (status & 3) == 3, 1000, 300000);
	if (err || !rg_get(policy->cpu) || !rg_table_ok(d->base))
		return rg_restore_domain(d) ?: -EHOSTDOWN;
	pr_info("rg500l: CPU controller ready status=%#x\n", status);
	for (i = 0; i < RG_LEVELS; i++)
		d->table[i].frequency = rg_mhz[i] * 1000;
	d->table[i].frequency = CPUFREQ_TABLE_END;
	policy->freq_table = d->table;
	policy->driver_data = d;
	policy->cpuinfo.transition_latency = CPUFREQ_DEFAULT_TRANSITION_LATENCY_NS;
	cpumask_copy(policy->cpus, cpu_possible_mask);
	d->limited = false;
	INIT_DELAYED_WORK(&d->monitor, rg_watch);
	err = freq_qos_add_request(&policy->constraints, &d->ceiling, FREQ_QOS_MAX,
				   FREQ_QOS_MAX_DEFAULT_VALUE);
	if (err < 0)
		return rg_restore_domain(d) ?: err;
	schedule_delayed_work(&d->monitor, msecs_to_jiffies(100));
	return 0;
}

static void rg_exit_policy(struct cpufreq_policy *policy)
{
	struct rg_domain *d = policy->driver_data;

	cancel_delayed_work_sync(&d->monitor);
	freq_qos_remove_request(&d->ceiling);
	rg_restore_domain(d);
}

static struct cpufreq_driver rg_driver = {
	.name = "rg500l-hw",
	.flags = CPUFREQ_NEED_INITIAL_FREQ_CHECK | CPUFREQ_HAVE_GOVERNOR_PER_POLICY,
	.init = rg_init_policy,
	.exit = rg_exit_policy,
	.get = rg_get,
	.target_index = rg_target,
	.verify = cpufreq_generic_frequency_table_verify,
};

static int rg_freq_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *sensor, *trip;
	struct resource *res;
	struct rg_domain *d;
	u32 limit, hysteresis;
	unsigned int i;
	int err;

	if (!activate || domain || num_possible_cpus() != 4 || cpufreq_get_current_driver())
		return -EBUSY;
	for_each_possible_cpu(i) {
		struct device_node *cpu = of_get_cpu_node(i, NULL);
		struct of_phandle_args args = {};

		if (!cpu || !of_device_is_compatible(cpu, "arm,cortex-a55")) {
			of_node_put(cpu);
			return -EINVAL;
		}
		err = of_parse_phandle_with_args(cpu, "performance-domains",
						 "#performance-domain-cells", 0, &args);
		of_node_put(cpu);
		if (err)
			return err;
		if (args.np != dev->of_node || args.args_count != 1 || args.args[0])
			err = -EINVAL;
		of_node_put(args.np);
		if (err)
			return err;
	}
	trip = of_find_node_by_path("/thermal-zones/soc_max/trips/cpu_trip-point@0");
	if (!trip)
		return -ENODEV;
	err = of_property_read_u32(trip, "temperature", &limit);
	if (!err)
		err = of_property_read_u32(trip, "hysteresis", &hysteresis);
	of_node_put(trip);
	if (err || limit != 95000 || hysteresis != 2000)
		return -EINVAL;
	res = platform_get_resource(pdev, IORESOURCE_MEM, 0);
	if (!res || res->start != 0x11bc10 || resource_size(res) != 0x120)
		return -EINVAL;
	d = devm_kzalloc(dev, sizeof(*d), GFP_KERNEL);
	if (!d)
		return -ENOMEM;
	d->base = devm_ioremap_resource(dev, res);
	if (IS_ERR(d->base))
		return PTR_ERR(d->base);
	sensor = of_find_node_by_path("/lvts@1100b000");
	d->lvts = sensor ? of_find_device_by_node(sensor) : NULL;
	of_node_put(sensor);
	if (!d->lvts)
		return -EPROBE_DEFER;
	device_lock(&d->lvts->dev);
	if (d->lvts->dev.driver && !strcmp(d->lvts->dev.driver->name, "rg500l-soc-ro") &&
	    try_module_get(d->lvts->dev.driver->owner)) {
		d->lvts_owner = d->lvts->dev.driver->owner;
		err = 0;
	} else {
		err = -EPROBE_DEFER;
	}
	device_unlock(&d->lvts->dev);
	if (err) {
		put_device(&d->lvts->dev);
		return err;
	}
	domain = d;
	err = cpufreq_register_driver(&rg_driver);
	if (err) {
		domain = NULL;
		module_put(d->lvts_owner);
		put_device(&d->lvts->dev);
	}
	return err;
}

static void rg_freq_remove(struct platform_device *pdev)
{
	cpufreq_unregister_driver(&rg_driver);
	module_put(domain->lvts_owner);
	put_device(&domain->lvts->dev);
	domain = NULL;
}

static const struct of_device_id rg_ids[] = {
	{ .compatible = "mediatek,cpufreq-hw" }, {}
};
static struct platform_driver rg_platform = {
	.probe = rg_freq_probe,
	.remove = rg_freq_remove,
	.driver = { .name = "rg500l-cpufreq", .of_match_table = rg_ids },
};

static int __init rg_freq_init(void)
{
	int err = rg_check_board();

	if (err || !activate)
		return err ? err : -EINVAL;
	return platform_driver_register(&rg_platform);
}
#ifdef MODULE
module_init(rg_freq_init);

static void __exit rg_freq_exit(void)
{
	platform_driver_unregister(&rg_platform);
}
module_exit(rg_freq_exit);
#else
/* Firmware has completed DVFSRC INIT and START before this registration. */
int __init rg500l_cpufreq_register(void)
{
	return rg_freq_init();
}
#endif
MODULE_INFO(description, "RG500L-EU AA shared CPUFreq with LVTS limit");
MODULE_LICENSE("GPL");
