// SPDX-License-Identifier: GPL-2.0-only
/* Same-unit LK calibration and idle controllers are required before sampling. */
#include <linux/thermal.h>
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/platform_device.h>
#include "board.h"
#include "soc.h"

#ifdef RG_LVTS_V5
#include <linux/delay.h>
#include <linux/mutex.h>
#include <linux/timekeeping.h>
#include "lvts-v5.h"
#ifdef MODULE
static bool measure;
module_param(measure, bool, 0400);
MODULE_PARM_DESC(measure, "Enable the 3 idle MT6880 LVTS controllers for this module lifetime");
#else
#define measure true
#endif
#endif

#if IS_ENABLED(CONFIG_ARM_MEDIATEK_CPUFREQ_HW)
#error "Do not bind alongside the hardware CPUFreq driver"
#endif

struct rg_sensor {
	struct rg_soc *soc;
	unsigned id;
	struct thermal_zone_device *zone;
};

struct rg_soc {
	void __iomem *base[2];
	struct clk *clk;
	struct rg_lvts_cal cal;
#ifdef RG_LVTS_V5
	struct rg_tc_owned owned;
	struct mutex sample_lock;
	struct rg_lvts last;
	u64 sampled_ns;
#endif
	struct rg_sensor sensors[RG_LVTS_CHANNELS + 1];
};

static ssize_t frequency_snapshot_show(struct device *dev, struct device_attribute *attr,
				       char *buf)
{
	struct rg_soc *soc = dev_get_drvdata(dev);
	struct rg_frequency f;
	int i, n = 0, err;

	err = rg_frequency_read(soc->base[0], &f);
	if (err)
		return err;
	for (i = 0; i < ARRAY_SIZE(f.lut); i++)
		n += sysfs_emit_at(buf, n, "%u ", f.lut[i]);
	return n + sysfs_emit_at(buf, n, "%u %u %u %u\n", f.enabled, f.index,
				 f.status, f.latency);
}
static DEVICE_ATTR(frequency_snapshot, 0400, frequency_snapshot_show, NULL);

static int rg_read_frame(struct rg_soc *soc, struct rg_lvts *frame)
{
	unsigned long rate;
	int err;

	if (!__clk_is_enabled(soc->clk))
		return -EHOSTDOWN;
	rate = clk_get_rate(soc->clk);
	if (!rate)
		return -EHOSTDOWN;
#ifdef RG_LVTS_V5
	if (rate != 136500000)
		return -EHOSTDOWN;
#endif
	err = rg_lvts_read(soc->base[0], soc->base[1], frame);
	if (!__clk_is_enabled(soc->clk) || clk_get_rate(soc->clk) != rate)
		return -EAGAIN;
	return err;
}

static int rg_sample(struct rg_soc *soc, struct rg_lvts *frame)
{
#ifdef RG_LVTS_V5
	struct rg_lvts next;
	unsigned seen = 0;
	int i, err = -ENODATA;
	u64 now, first;

	/* Collect all ready samples in one bounded interval and share
	 * the resulting validated frame across concurrent thermal readers. */
	mutex_lock(&soc->sample_lock);
	now = ktime_get_boottime_ns();
	if (soc->sampled_ns && now - soc->sampled_ns < 100 * NSEC_PER_MSEC &&
	    __clk_is_enabled(soc->clk) && clk_get_rate(soc->clk) == 136500000) {
		*frame = soc->last;
		err = 0;
		goto out;
	}
	if (!soc->sampled_ns)
		usleep_range(20000, 24000);
	first = ktime_get_boottime_ns();
	*frame = (struct rg_lvts){};
	for (i = 0; i < 24; i++) {
		err = rg_read_frame(soc, &next);
		if (err && err != -ENODATA)
			break;
		if (ktime_get_boottime_ns() - first > 50 * NSEC_PER_MSEC) {
			err = -ETIMEDOUT;
			break;
		}
		err = rg_tc_accumulate(&soc->cal, frame, &next, &seen);
		if (err != -ENODATA)
			break;
		usleep_range(1500, 2200);
	}
	if (!err) {
		int temp;

		err = rg_lvts_temperature(&soc->cal, frame, RG_LVTS_MAX, &temp);
		if (!err) {
			soc->last = *frame;
			soc->sampled_ns = first;
		}
	}
out:
	mutex_unlock(&soc->sample_lock);
	return err;
#else
	return rg_read_frame(soc, frame);
#endif
}

/* No calibration contents, raw measurements or proposed frequencies on errors. */
static ssize_t controller_state_show(struct device *dev, struct device_attribute *attr,
				     char *buf)
{
	struct rg_soc *soc = dev_get_drvdata(dev);
	struct rg_lvts frame;
	unsigned edata, ready, valid;
	int err;

	if (!soc->clk) {
		struct rg_frequency f = {};

		err = rg_frequency_read(soc->base[0], &f);
		if (err == -EHOSTDOWN)
			return sysfs_emit(buf, "enable=%u ready=unknown\n", f.enabled);
		if (err)
			return err;
		return sysfs_emit(buf, "enable=%u ready=%u\n", f.enabled, f.status & 3);
	}
	err = rg_sample(soc, &frame);
	if (err && err != -ENODATA)
		return err;
	valid = rg_lvts_validity(&frame, &edata, &ready);
	return sysfs_emit(buf, "edata_present=%03x ready=%03x valid=%03x\n", edata, ready, valid);
}
static DEVICE_ATTR(controller_state, 0400, controller_state_show, NULL);

#if IS_REACHABLE(CONFIG_THERMAL)
static int rg_get_temp(struct thermal_zone_device *zone, int *temp)
{
	struct rg_sensor *sensor = thermal_zone_device_priv(zone);
	struct rg_lvts frame;
	int err = rg_sample(sensor->soc, &frame);

	if (err)
		return err;
	return rg_lvts_temperature(&sensor->soc->cal, &frame, sensor->id, temp);
}

static const struct thermal_zone_device_ops rg_ops = {
	.get_temp = rg_get_temp,
};

static void rg_unregister_zones(struct rg_soc *soc)
{
	int i;

	for (i = ARRAY_SIZE(soc->sensors) - 1; i >= 0; i--) {
		if (soc->sensors[i].zone) {
			thermal_zone_device_unregister(soc->sensors[i].zone);
			soc->sensors[i].zone = NULL;
		}
	}
}

/* LK supplies the logical devinfo words. The NVMEM offset is relative
 * to that array, not a physical eFuse register address. */
static int rg_lvts_calibration(struct device_node *node, struct rg_lvts_cal *cal)
{
	struct device_node *cell, *provider, *chosen;
	const unsigned char *tag;
	u32 reg[2];
	int len, err = -EINVAL;

	if (of_property_match_string(node, "nvmem-cell-names", "e_data1") != 0 ||
	    of_property_count_u32_elems(node, "nvmem-cells") != 1)
		return -EINVAL;
	cell = of_parse_phandle(node, "nvmem-cells", 0);
	if (!cell)
		return -ENODEV;
	provider = of_get_parent(cell);
	if (!of_device_is_compatible(provider, "mediatek,devinfo") ||
	    !of_device_is_available(provider) || !of_device_is_available(cell) ||
	    of_property_count_u32_elems(cell, "reg") != 2 ||
	    of_property_read_u32_array(cell, "reg", reg, 2))
		goto out;

	chosen = of_find_node_by_path("/chosen");
	if (!chosen)
		goto out;
	tag = of_get_property(chosen, "atag,devinfo", &len);
	if (tag)
		err = rg_lvts_from_tag(tag, len, reg[0], reg[1], cal);
	of_node_put(chosen);
out:
	of_node_put(provider);
	of_node_put(cell);
	return err;
}

#ifdef RG_LVTS_V5
static void rg_tc_release(void *data)
{
	struct rg_soc *soc = data;

	if (rg_tc_stop(soc->base, &soc->owned))
		pr_err("rg500l: LVTS controller did not quiesce\n");
}
#endif

/* The firmware's LVTS input 0 denotes the maximum, 1..11 physical
 * channels. Require the running board to describe the same wiring before
 * assigning a CPU, GPU or modem name to any measurement. */
static const char *const rg_zones[] = {
	"cpu_little0", "cpu_little1", "cpu_little2", "cpu_little3",
	"gpu0", "gpu1", "dramc", "mmsys", "md_5g", "md_4g", "md_3g", "soc_max",
};

static int rg_sensor_names(struct device_node *controller)
{
	struct device_node *parent = of_find_node_by_path("/thermal-zones");
	unsigned int i;

	if (!parent)
		return -ENODEV;
	for (i = 0; i < ARRAY_SIZE(rg_zones); i++) {
		struct device_node *node = of_get_child_by_name(parent, rg_zones[i]);
		u32 cell[2];
		bool ok = node && of_device_is_available(node) &&
			of_property_count_u32_elems(node, "thermal-sensors") == 2 &&
			!of_property_read_u32_array(node, "thermal-sensors", cell, 2) &&
			cell[0] == controller->phandle &&
			cell[1] == (i == RG_LVTS_MAX ? 0 : i+1);

		of_node_put(node);
		if (!ok)
			break;
	}
	of_node_put(parent);
	return i == ARRAY_SIZE(rg_zones) ? 0 : -EINVAL;
}

static int rg_register_zones(struct device *dev, struct rg_soc *soc)
{
	struct rg_lvts frame;
	int err, temp, i;

	BUILD_BUG_ON(ARRAY_SIZE(rg_zones) != ARRAY_SIZE(soc->sensors));
	err = rg_sensor_names(dev->of_node);
	if (err)
		return err;
	err = rg_lvts_calibration(dev->of_node, &soc->cal);
	if (err)
		return err;
#ifdef RG_LVTS_V5
	if (!measure || !__clk_is_enabled(soc->clk) || clk_get_rate(soc->clk) != 136500000)
		return -EHOSTDOWN;
	err = devm_add_action_or_reset(dev, rg_tc_release, soc);
	if (err)
		return err;
	err = rg_tc_start(soc->base, &soc->cal, &soc->owned);
	if (err)
		return dev_err_probe(dev, err, "LVTS start stopped after %u sensor handshakes\n",
				     soc->owned.started);
	mutex_init(&soc->sample_lock);
#endif
	err = rg_sample(soc, &frame);
	if (err)
		return err;
	err = rg_lvts_temperature(&soc->cal, &frame, 0, &temp);
	if (err)
		return err;

	/* Deliberately bypass DT trips and cooling maps. No polling. */
	for (i = 0; i < ARRAY_SIZE(soc->sensors); i++) {
		struct rg_sensor *sensor = &soc->sensors[i];
		struct thermal_zone_device *zone;

		sensor->soc = soc;
		sensor->id = i;
		zone = thermal_tripless_zone_device_register(rg_zones[i], sensor, &rg_ops, NULL);
		if (IS_ERR(zone)) {
			err = PTR_ERR(zone);
			goto fail;
		}
		sensor->zone = zone;
	}
	return 0;
fail:
	rg_unregister_zones(soc);
	return err;
}
#endif

static ssize_t lvts_snapshot_show(struct device *dev, struct device_attribute *attr,
				  char *buf)
{
	struct rg_soc *soc = dev_get_drvdata(dev);
	struct rg_lvts frame;
	int i, n, err;

	err = rg_sample(soc, &frame);
	if (err)
		return err;

	n = sysfs_emit(buf, "{\"edata\":[");
	for (i = 0; i < ARRAY_SIZE(frame.edata); i++)
		n += sysfs_emit_at(buf, n, "%s%u", i ? "," : "", frame.edata[i]);
	n += sysfs_emit_at(buf, n, "],\"msr\":[");
	for (i = 0; i < ARRAY_SIZE(frame.msr); i++)
		n += sysfs_emit_at(buf, n, "%s%u", i ? "," : "", frame.msr[i]);
	return n + sysfs_emit_at(buf, n, "]}\n");
}
static DEVICE_ATTR(lvts_snapshot, 0400, lvts_snapshot_show, NULL);

static int rg_soc_probe(struct platform_device *pdev)
{
	static const resource_size_t domains[] = { 0x1100b000, 0x11278000 };
	struct device *dev = &pdev->dev;
	struct rg_soc *soc;
	bool lvts;
	unsigned i;

	lvts = of_device_is_compatible(dev->of_node, "mediatek,mt6880-lvts");
	if (!lvts && !of_device_is_compatible(dev->of_node, "mediatek,cpufreq-hw"))
		return -ENODEV;
	soc = devm_kzalloc(dev, sizeof(*soc), GFP_KERNEL);
	if (!soc)
		return -ENOMEM;
	if (lvts) {
		soc->clk = devm_clk_get(dev, "lvts_clk");
		if (IS_ERR(soc->clk))
			return PTR_ERR(soc->clk);
	}
	/* Domain 2 is shared infracfg, not a measurement bank. */
	for (i = 0; i < (lvts ? ARRAY_SIZE(domains) : 1); i++) {
		struct resource *res = platform_get_resource(pdev, IORESOURCE_MEM, i);

		if (!res || res->start != (lvts ? domains[i] : 0x11bc10) ||
		    resource_size(res) != (lvts ? 0x1000 : 0x120))
			return -EINVAL;
		soc->base[i] = devm_ioremap_resource(dev, res);
		if (IS_ERR(soc->base[i]))
			return PTR_ERR(soc->base[i]);
	}
	platform_set_drvdata(pdev, soc);
#if IS_REACHABLE(CONFIG_THERMAL)
	if (lvts) {
		int err = rg_register_zones(dev, soc);

#ifdef RG_LVTS_V5
		if (err)
			return dev_err_probe(dev, err, "LVTS frame unavailable\n");
#else
		if (err)
			dev_info(dev, "LVTS snapshot only, thermal unavailable (%d)\n", err);
#endif
	}
#endif
	return 0;
}

static void rg_soc_remove(struct platform_device *pdev)
{
#if IS_REACHABLE(CONFIG_THERMAL)
	struct rg_soc *soc = platform_get_drvdata(pdev);

	if (soc->clk)
		rg_unregister_zones(soc);
#endif
}

static struct attribute *rg_soc_attrs[] = {
	&dev_attr_controller_state.attr,
	&dev_attr_frequency_snapshot.attr,
	&dev_attr_lvts_snapshot.attr,
	NULL,
};

static umode_t rg_soc_visible(struct kobject *kobj, struct attribute *attr, int index)
{
	struct rg_soc *soc = dev_get_drvdata(kobj_to_dev(kobj));

	if ((soc->clk && attr == &dev_attr_frequency_snapshot.attr) ||
	    (!soc->clk && attr == &dev_attr_lvts_snapshot.attr))
		return 0;
	return attr->mode;
}

static const struct attribute_group rg_soc_group = {
	.attrs = rg_soc_attrs, .is_visible = rg_soc_visible,
};
__ATTRIBUTE_GROUPS(rg_soc);

static const struct of_device_id rg_soc_ids[] = {
	{ .compatible = "mediatek,mt6880-lvts" },
#ifndef RG_LVTS_V5
	{ .compatible = "mediatek,cpufreq-hw" },
#endif
	{}
};

static struct platform_driver rg_soc_driver = {
	.probe = rg_soc_probe,
	.remove = rg_soc_remove,
	.driver = { .name = "rg500l-soc-ro", .of_match_table = rg_soc_ids,
		    .dev_groups = rg_soc_groups },
};

static int __init rg_soc_init(void)
{
	int err = rg_check_board();

	if (err)
		return err;
	return platform_driver_register(&rg_soc_driver);
}

static void __exit rg_soc_exit(void)
{
	platform_driver_unregister(&rg_soc_driver);
}

module_init(rg_soc_init);
module_exit(rg_soc_exit);
MODULE_LICENSE("GPL");
#ifdef RG_LVTS_V5
MODULE_INFO(description, "RG500L-EU AA manual LVTS v5 measurement");
#else
MODULE_INFO(description, "RG500L-EU AA CPUFreq/LVTS read-only diagnostics");
#endif
