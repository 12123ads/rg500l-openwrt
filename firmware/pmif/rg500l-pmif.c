// SPDX-License-Identifier: GPL-2.0-only
/* The measurement path can request ADC conversions, never power-rail changes. */
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/firmware.h>
#include <linux/iio/iio.h>
#include <linux/thermal.h>
#include <linux/time.h>
#include <linux/io.h>
#include <linux/iopoll.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include <linux/rtc.h>
#include <linux/spmi.h>
#include "snapshot.h"
#include "board.h"
#include "interrupts.h"
#if defined(RG_ADC_ONCE) || defined(RG_ADC_DEMAND)
#define RG_ADC_SAMPLER
#include <linux/delay.h>
#include <linux/timekeeping.h>
#include "once.h"
#endif

#if IS_ENABLED(CONFIG_RTC_HCTOSYS) || IS_ENABLED(CONFIG_RTC_SYSTOHC)
#error "Diagnostic RTC must not synchronize the system clock"
#endif

#if defined(RG_BOARD_SENSORS) && !defined(MODULE) && IS_ENABLED(CONFIG_SPMI)
#define RG_NATIVE_RTC
#define RG_RTC_DRIVER "rg500l-mt6330-rtc"
#else
#define RG_RTC_DRIVER "rg500l-rtc-ro"
#endif

#if defined(RG_NATIVE_RTC) && IS_ENABLED(CONFIG_LEDS_CLASS) && defined(RG_ADC_SAMPLER)
#define RG_NATIVE_LED
#include <linux/leds.h>
#include "leds.h"
#endif

/* MT6880 SWINF channel 2, stride 0x40, shared by PMIF-M and PMIF-P. */
#define RG_ACCESS  0x880
#define RG_RDATA   0x894
#define RG_CLEAR   0x8a4
#define RG_STATUS  0x8a8
#define RG_FSM      0x0e
#define RG_VALID    0x0c

struct rg_bus {
	void __iomem *base;
	struct clk_bulk_data clocks[4];
	struct mutex lock;
	bool failed;
#ifdef RG_NATIVE_RTC
	struct mutex rtc_lock;
	bool rtc_failed;
#endif
#ifdef RG_NATIVE_LED
	struct mutex led_lock;
	struct rg_led_ops led_ops;
#endif
#ifdef RG_ADC_SAMPLER
	struct mutex sample_lock;
	struct rg_once once;
#endif
};

static int rg_ready(struct rg_bus *bus)
{
	int i;

	if (bus->failed)
		return -EIO;
	for (i = 0; i < ARRAY_SIZE(bus->clocks); i++)
		if (!__clk_is_enabled(bus->clocks[i].clk) || !clk_get_rate(bus->clocks[i].clk))
			return -EHOSTDOWN;
	return readl(bus->base) & 1 ? 0 : -EHOSTDOWN;
}

static int rg_rail_report(struct device_node *pmic, void *ctx, rg_fetch_fn fetch,
			  char *buf)
{
	struct device_node *regulators = of_get_compatible_child(pmic, "mediatek,mt6330-regulator");
	unsigned i;
	int n = 0;

	if (!regulators)
		return -ENODEV;
	for (i = 0; i < ARRAY_SIZE(rg_rails); i++) {
		const struct rg_rail *rail = &rg_rails[i];
		struct device_node *node = of_get_child_by_name(regulators, rail->node);
		u32 low, high;
		unsigned uv;
		bool required, ok;
		int err;

		ok = node && of_device_is_available(node) &&
		     !of_property_read_u32(node, "regulator-min-microvolt", &low) &&
		     !of_property_read_u32(node, "regulator-max-microvolt", &high) &&
		     low == rail->base_uv && high > low && high <= low + 127 * 6250;
		required = ok && of_property_read_bool(node, "regulator-always-on");
		of_node_put(node);
		if (!ok) {
			n = -EINVAL;
			break;
		}
		err = rg_rail_read(ctx, fetch, rail, &uv);
		if (err) {
			n = err;
			break;
		}
		n += sysfs_emit_at(buf, n, "rail %s enabled=%u selector_uv=%u constraint=%s\n",
				   rail->node, !!uv, uv, (uv ? uv >= low && uv <= high : !required) ?
				   "ok" : "violation");
	}
	of_node_put(regulators);
	return n;
}

static time64_t rg_epoch(const struct rg_calendar *c)
{
	return mktime64(c->year, c->month, c->day, c->hour, c->minute, c->second);
}

/* A running oscillator can still contain the reset date. Keep the raw
 * calendar visible to diagnostics even when it cannot supply wall time. */
static int rg_calendar_report(char *buf, int n, const struct rg_calendar *c)
{
	return n + sysfs_emit_at(buf, n, "calendar=%04u-%02u-%02uT%02u:%02u:%02u\n"
				 "rtc_date=%s\n", c->year, c->month, c->day,
				 c->hour, c->minute, c->second,
				 rg_epoch(c) < RG_RELEASE_EPOCH ? "before_release" : "plausible");
}

/* Callers pass a request already accepted by rg_read_request() or by the
 * LED-only register check; the bus lock and completion sequence are shared. */
static int rg_bus_read_request(struct rg_bus *bus, u32 request, u8 *data,
			       size_t len)
{
	u32 status, value;
	int err;

	mutex_lock(&bus->lock);
	err = rg_ready(bus);
	if (err)
		goto out;
	/* Never clear somebody else's outstanding transaction. */
	if (readl(bus->base + RG_STATUS) & RG_FSM) {
		err = -EBUSY;
		goto out;
	}
	writel(request, bus->base + RG_ACCESS);
	err = readl_poll_timeout(bus->base + RG_STATUS, status,
				 (status & RG_FSM) == RG_VALID, 5, 10000);
	if (err)
		goto failed;
	value = readl(bus->base + RG_RDATA);
	writel(1, bus->base + RG_CLEAR);
	err = readl_poll_timeout(bus->base + RG_STATUS, status,
				 !(status & RG_FSM), 5, 10000);
	if (err)
		goto failed;
	data[0] = value;
	if (len == 2)
		data[1] = value >> 8;
	goto out;
failed:
	bus->failed = true;
out:
	mutex_unlock(&bus->lock);
	return err;
}

static int rg_bus_read(struct rg_bus *bus, u8 opcode, u8 sid, u16 addr,
		       u8 *data, size_t len)
{
	u32 request;
	int err;

	if (!data || !len || len > 2 ||
	    opcode != (addr < 0x100 ? SPMI_CMD_EXT_READ : SPMI_CMD_EXT_READL))
		return -EINVAL;
	err = rg_read_request(sid, addr, len, &request);
	if (err)
		return err;
	return rg_bus_read_request(bus, request, data, len);
}

#if IS_ENABLED(CONFIG_SPMI)
static int rg_read(struct spmi_controller *ctrl, u8 opcode, u8 sid, u16 addr,
		   u8 *data, size_t len)
{
	return rg_bus_read(spmi_controller_get_drvdata(ctrl), opcode, sid, addr, data, len);
}

static int rg_fetch(void *context, unsigned reg, unsigned *value)
{
	struct spmi_device *sdev = context;
	u8 data[2] = {};
	int ret;

	if (reg < 0x100)
		ret = spmi_ext_register_read(sdev, reg, data, 1);
	else
		ret = spmi_ext_register_readl(sdev, reg, data, rg_byte_reg(reg) ? 1 : 2);
	if (ret)
		return ret;
	*value = data[0] | data[1] << 8;
	return 0;
}

#else
/* Same whitelisted SPMI command, on the LAN kernel without an SPMI core. */
static int rg_fetch(void *ctx, unsigned reg, unsigned *value)
{
	u8 data[2] = {};
	int err = rg_bus_read(ctx, reg < 0x100 ? SPMI_CMD_EXT_READ : SPMI_CMD_EXT_READL,
			      RG_MT6330, reg, data, rg_byte_reg(reg) ? 1 : 2);

	if (err)
		return err;
	*value = data[0] | data[1] << 8;
	return 0;
}
#endif

/* Raw snapshots are diagnostic only. Processed reads require a fresh
 * conversion from the same bus, never an arbitrary pre-existing word. */
static const struct {
	const char *name;
	unsigned reg;
} rg_adc_channels[] = {
	{ "batadc", RG_BATADC }, { "chip", RG_CHIP }, { "vcore", RG_VCORE },
	{ "vproc", RG_VPROC }, { "vgpu", RG_VGPU },
};

static ssize_t rg_adc_report(struct device *dev, char *buf, bool diagnostic)
{
	unsigned i, word, mv;
	int n = 0, ret;

	if (diagnostic) {
		/* The vendor steps leave bits 3:1 (mask 0x0a) at 0x02.
		 * Report only this comparison. No attempt to initialize ADC. */
		ret = rg_fetch(dev_get_drvdata(dev), RG_ADC_INIT, &word);
		if (ret)
			return ret;
		n = sysfs_emit(buf, "source=existing_results freshness=unknown calibration=not_applied\n"
			       "init_bits=%02x reference=%s\n", word & 0x0a,
			       (word & 0x0a) == 0x02 ? "match" : "mismatch");
	}
	for (i = 0; i < ARRAY_SIZE(rg_adc_channels); i++) {
		const char *name = rg_adc_channels[i].name;
		unsigned reg = rg_adc_channels[i].reg;

			ret = rg_fetch(dev_get_drvdata(dev), reg, &word);
		if (ret) {
			if (!diagnostic)
				return ret;
			return n + sysfs_emit_at(buf, n, "%s read_error=%d stopped\n", name, ret);
		}
		ret = rg_adc_mv(reg, word, &mv);
		if (diagnostic) {
			if (ret)
				n += sysfs_emit_at(buf, n, "%s %s\n", name,
						   ret == -EAGAIN ? "not_ready" :
						   ret == -ENODATA ? "saturated" : "out_of_range");
			else
				n += sysfs_emit_at(buf, n, "%s word=%u mv=%u\n", name, word, mv);
			continue;
		}
		/* Preserve the JSON input contract of firmware.pmif.adc. */
		if (ret == -EAGAIN)
			continue;
		if (ret)
			return ret;
		n += sysfs_emit_at(buf, n, "%c\"%s\":%u", n ? ',' : '{', name, word);
	}
	if (diagnostic)
		return n;
	if (!n)
		return -ENODATA;
	return n + sysfs_emit_at(buf, n, "}\n");
}

#ifdef RG_ADC_SAMPLER
static struct rg_bus *rg_sample_bus(void *ctx)
{
#if IS_ENABLED(CONFIG_SPMI)
	struct spmi_device *sdev = ctx;

	return spmi_controller_get_drvdata(sdev->ctrl);
#else
	return ctx;
#endif
}

/* Private to the bounded ADC, RTC and LED operations; the SPMI controller
 * does not expose a write callback to other clients. */
static int rg_bus_store(struct rg_bus *bus, unsigned reg, unsigned len, unsigned value)
{
	u32 status;
	int err;

	mutex_lock(&bus->lock);
	err = rg_ready(bus);
	if (err)
		goto out;
	if (readl(bus->base + RG_STATUS) & RG_FSM) {
		err = -EBUSY;
		goto out;
	}
	writel(value, bus->base + RG_ACCESS + 4);
	writel((3U << 30) | BIT(29) | (RG_MT6330 << 24) | ((len - 1) << 16) | reg,
	       bus->base + RG_ACCESS);
	err = readl_poll_timeout(bus->base + RG_STATUS, status,
				 !(status & RG_FSM), 5, 10000);
	if (err)
		bus->failed = true;
out:
	mutex_unlock(&bus->lock);
	return err;
}

#ifdef RG_NATIVE_LED
struct rg_led {
	struct led_classdev cdev;
	struct rg_bus *bus;
	unsigned id;
	unsigned confirmed;
};

static int rg_led_bus_read(void *ctx, unsigned reg, unsigned *value)
{
	struct rg_bus *bus = ctx;
	u32 request;
	u8 data;
	int err;

	if (!rg_led_reg(reg))
		return -EACCES;
	request = (3U << 30) | (RG_MT6330 << 24) | reg;
	err = rg_bus_read_request(bus, request, &data, 1);
	if (!err)
		*value = data;
	return err;
}

static int rg_led_bus_write(void *ctx, unsigned reg, unsigned value)
{
	if (!rg_led_reg(reg) || value > 0xff)
		return -EACCES;
	return rg_bus_store(ctx, reg, 1, value);
}

static int rg_led_brightness(struct led_classdev *cdev, enum led_brightness value)
{
	struct rg_led *led = container_of(cdev, struct rg_led, cdev);
	int err;

	mutex_lock(&led->bus->led_lock);
	err = rg_led_set(&led->bus->led_ops, led->id, value);
	if (!err)
		led->confirmed = value;
	mutex_unlock(&led->bus->led_lock);
	return err;
}

static enum led_brightness rg_led_brightness_get(struct led_classdev *cdev)
{
	struct rg_led *led = container_of(cdev, struct rg_led, cdev);
	int level;

	mutex_lock(&led->bus->led_lock);
	level = rg_led_get(&led->bus->led_ops, led->id);
	if (level >= 0)
		led->confirmed = level;
	else
		/* brightness_show() ignores a read error and prints the cache,
		 * which led_set_brightness_nosleep() set before the I/O ran. */
		cdev->brightness = led->confirmed;
	mutex_unlock(&led->bus->led_lock);
	return level;
}

static int rg_led_register(struct device *dev, struct rg_bus *bus,
			   struct device_node *node)
{
	struct led_init_data init = {};
	struct rg_led *led;
	u32 id;
	int err;

	if (of_property_read_u32(node, "reg", &id) || id < 1 || id > 3)
		return -EINVAL;
	led = devm_kzalloc(dev, sizeof(*led), GFP_KERNEL);
	if (!led)
		return -ENOMEM;
	led->bus = bus;
	led->id = id;
	led->cdev.max_brightness = RG_LED_MAX_BRIGHTNESS;
	led->cdev.brightness_set_blocking = rg_led_brightness;
	led->cdev.brightness_get = rg_led_brightness_get;
	mutex_lock(&bus->led_lock);
	err = rg_led_init(&bus->led_ops, id);
	mutex_unlock(&bus->led_lock);
	if (err)
		return err;
	/* With no devicename the DT label is the class device name, as for
	 * the GPIO lamps. Default state and trigger stay owned by the core. */
	init.fwnode = of_fwnode_handle(node);
	return devm_led_classdev_register_ext(dev, &led->cdev, &init);
}

static int rg_leds_register(struct device *dev, struct rg_bus *bus)
{
	struct device_node *node, *child;

	node = of_get_compatible_child(dev->of_node, "mediatek,mt6330_leds");
	if (!node)
		return 0;
	if (!of_device_is_available(node)) {
		of_node_put(node);
		return 0;
	}
	for_each_available_child_of_node(node, child) {
		int err = rg_led_register(dev, bus, child);

		if (err)
			dev_warn(dev, "LED %pOF unavailable: %d\n", child, err);
	}
	of_node_put(node);
	return 0;
}
#endif

static int rg_start_conversion(void *ctx, unsigned index)
{
	const struct rg_conversion *c;
	int err;

	if (index >= RG_CONVERSIONS)
		return -EINVAL;
	c = &rg_conversions[index];
	err = rg_bus_store(rg_sample_bus(ctx), c->request, 1, BIT(c->bit));
#ifndef RG_ADC_DEMAND
	if (!err)
		usleep_range(c->delay_us + 1000, c->delay_us + 1500);
#endif
	return err;
}

#ifdef RG_ADC_ONCE
static ssize_t adc_once_store(struct device *dev, struct device_attribute *attr,
			      const char *buf, size_t count)
{
	void *ctx = dev_get_drvdata(dev);
	struct rg_bus *bus = rg_sample_bus(ctx);
	int err;

	if (count != 7 || memcmp(buf, "sample\n", 7))
		return -EINVAL;
	if (!mutex_trylock(&bus->sample_lock))
		return -EBUSY;
	if (!bus->once.started)
		bus->once.start_ns = ktime_get_boottime_ns();
	err = rg_convert_once(&bus->once, ctx, rg_fetch, rg_start_conversion);
	mutex_unlock(&bus->sample_lock);
	if (err)
		return err;
	return count;
}

static ssize_t adc_once_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct rg_bus *bus = rg_sample_bus(dev_get_drvdata(dev));
	struct rg_once *once = &bus->once;
	int n = 0;
	unsigned i;

	BUILD_BUG_ON(ARRAY_SIZE(rg_adc_channels) != RG_CONVERSIONS);
	mutex_lock(&bus->sample_lock);
	if (!once->started || once->error) {
		n = once->started ? once->error : -ENODATA;
	} else {
		for (i = 0; i < RG_CONVERSIONS; i++)
			n += sysfs_emit_at(buf, n, "%c\"%s\":%u", i ? ',' : '{',
					   rg_adc_channels[i].name, once->words[i]);
		n += sysfs_emit_at(buf, n, "}\n");
	}
	mutex_unlock(&bus->sample_lock);
	return n;
}
static DEVICE_ATTR(adc_once, 0600, adc_once_show, adc_once_store);
#endif
#endif

static ssize_t adc_snapshot_show(struct device *dev, struct device_attribute *attr,
				 char *buf)
{
	return rg_adc_report(dev, buf, false);
}
static DEVICE_ATTR_RO(adc_snapshot);

static ssize_t adc_diagnostics_show(struct device *dev, struct device_attribute *attr,
				    char *buf)
{
	return rg_adc_report(dev, buf, true);
}
static DEVICE_ATTR_RO(adc_diagnostics);

static ssize_t ntc_trim_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	unsigned trim[3];
	int err = rg_ntc_trim(dev_get_drvdata(dev), rg_fetch, trim);

	if (err)
		return err;
	return sysfs_emit(buf, "%u %u %u\n", trim[0], trim[1], trim[2]);
}
static DEVICE_ATTR(ntc_trim, 0400, ntc_trim_show, NULL);

static ssize_t rail_status_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	return rg_rail_report(dev->of_node, dev_get_drvdata(dev), rg_fetch, buf);
}
static DEVICE_ATTR(rail_status, 0400, rail_status_show, NULL);

static int rg_read_calendar(void *ctx, struct rg_calendar *calendar)
{
#ifdef RG_NATIVE_RTC
	struct rg_bus *bus = rg_sample_bus(ctx);
	int err;

	mutex_lock(&bus->rtc_lock);
	err = bus->rtc_failed ? -EIO : rg_calendar_read(ctx, rg_fetch, calendar);
	mutex_unlock(&bus->rtc_lock);
	return err;
#else
	return rg_calendar_read(ctx, rg_fetch, calendar);
#endif
}

static ssize_t rtc_status_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct rg_calendar c;
	int err = rg_read_calendar(dev_get_drvdata(dev), &c);

	if (err)
		return err;
	return rg_calendar_report(buf, 0, &c);
}
static DEVICE_ATTR(rtc_status, 0400, rtc_status_show, NULL);

static ssize_t revision_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	unsigned revision;
	int err = rg_chip(dev_get_drvdata(dev), rg_fetch, &revision);

	if (err)
		return err;
	return sysfs_emit(buf, "%04x\n", revision);
}
static DEVICE_ATTR_RO(revision);

static struct attribute *rg_attrs[] = {
#ifdef RG_ADC_ONCE
	&dev_attr_adc_once.attr,
#endif
	&dev_attr_revision.attr,
	&dev_attr_rail_status.attr,
	&dev_attr_ntc_trim.attr,
#if IS_ENABLED(CONFIG_SPMI)
	&dev_attr_adc_snapshot.attr,
	&dev_attr_adc_diagnostics.attr,
	&dev_attr_rtc_status.attr,
#endif
	NULL,
};
static const struct attribute_group rg_group = { .attrs = rg_attrs };

#if IS_ENABLED(CONFIG_SPMI)
static int rg_time(struct device *dev, struct rtc_time *tm)
{
	struct rg_calendar c;
	time64_t epoch;
	int err = rg_read_calendar(to_spmi_device(dev->parent), &c);

	if (err)
		return err;
	epoch = rg_epoch(&c);
	if (epoch < RG_RELEASE_EPOCH)
		return -ENODATA;
	rtc_time64_to_tm(epoch, tm);
	return 0;
}

#ifdef RG_NATIVE_RTC
static int rg_rtc_store(void *ctx, unsigned reg, unsigned value)
{
	int err;

	if (reg != RG_RTC_PROT && (reg != RG_RTC_WRTGR || value != 1) &&
	    (reg < RG_RTC_FIRST || reg > RG_RTC_LAST || (reg & 1)))
		return -EINVAL;
	err = rg_bus_store(rg_sample_bus(ctx), reg, reg == RG_RTC_PROT ? 1 : 2, value);
	if (!err && reg == RG_RTC_WRTGR)
		usleep_range(1000, 1500);
	return err;
}

static int rg_set_time(struct device *dev, struct rtc_time *tm)
{
	struct spmi_device *sdev = to_spmi_device(dev->parent);
	struct rg_bus *bus = rg_sample_bus(sdev);
	struct rg_calendar target = { .year = tm->tm_year + 1900, .month = tm->tm_mon + 1,
		.day = tm->tm_mday, .hour = tm->tm_hour, .minute = tm->tm_min, .second = tm->tm_sec };
	struct rg_calendar actual;
	unsigned busy;
	time64_t expected, readback;
	int started = 0, err, status;

	if (rtc_valid_tm(tm) || target.year > 2095)
		return -EINVAL;
	expected = rtc_tm_to_time64(tm);
	if (expected < RG_RELEASE_EPOCH)
		return -ERANGE;
	mutex_lock(&bus->rtc_lock);
	err = bus->rtc_failed ? -EIO : rg_calendar_stage(sdev, rg_fetch, rg_rtc_store, &target, &started);
	if (!err) {
		/* The factory timeout is 100 ticks at HZ=100. */
		err = read_poll_timeout(rg_fetch, status, status || !(busy & BIT(6)),
					50, 1000000, false, sdev, RG_RTC_BBPU, &busy);
		if (status)
			err = status;
	}
	if (!err)
		err = rg_calendar_read(sdev, rg_fetch, &actual);
	if (!err) {
		readback = rg_epoch(&actual);
		if (readback < expected || readback > expected + 2)
			err = -EIO;
	}
	if (err && started) {
		bus->rtc_failed = true;
		dev_err(dev, "RTC calibration incomplete (%d); stopped\n", err);
	}
	mutex_unlock(&bus->rtc_lock);
	return err;
}
#endif

static const struct rtc_class_ops rg_rtc_ops = {
	.read_time = rg_time,
#ifdef RG_NATIVE_RTC
	.set_time = rg_set_time,
#endif
};
#endif

static void rg_remove_child(void *data)
{
	of_platform_device_destroy(data, NULL);
}

static int rg_add_child(struct device *dev, const char *compatible)
{
	struct device_node *node = of_get_compatible_child(dev->of_node, compatible);
	struct platform_device *child;

	if (!node)
		return 0;
	if (!of_device_is_available(node)) {
		of_node_put(node);
		return 0;
	}
	child = of_platform_device_create(node, NULL, dev);
	of_node_put(node);
	if (!child)
		return dev_err_probe(dev, -ENODEV, "cannot create %s child\n", compatible);
	return devm_add_action_or_reset(dev, rg_remove_child, &child->dev);
}

static int rg_attach_pmic(struct device *dev, void *ctx)
{
	unsigned revision;
	int err;

	err = rg_chip(ctx, rg_fetch, &revision);
	if (err)
		return dev_err_probe(dev, err, "MT6330 identity unavailable\n");
	dev_set_drvdata(dev, ctx);
	dev_info(dev, "verified MT6330 revision %04x (read only)\n", revision);
	err = devm_device_add_group(dev, &rg_group);
	if (err)
		return err;
	err = rg_add_child(dev, "mediatek,mt6330-auxadc");
	if (err)
		return err;
#if defined(RG_NATIVE_RTC) || !defined(RG_BOARD_SENSORS)
	err = rg_add_child(dev, "mediatek,mt6330-rtc");
	if (err)
		dev_warn(dev, "RTC child unavailable: %d\n", err);
#endif
#ifdef RG_NATIVE_LED
	rg_leds_register(dev, rg_sample_bus(ctx));
#endif
	return 0;
}

static const struct of_device_id rg_chip_ids[] = {
	{ .compatible = "mediatek,mt6330" }, {}
};

#if IS_ENABLED(CONFIG_SPMI)
#if defined(RG_NATIVE_RTC) && IS_ENABLED(CONFIG_REGULATOR)
#include "usb-rail.h"
#endif

static int rg_pmic_probe(struct spmi_device *sdev)
{
	int err;

	if (sdev->usid != RG_MT6330 || sdev->ctrl->read_cmd != rg_read)
		return -ENODEV;
	err = rg_attach_pmic(&sdev->dev, sdev);
	if (err)
		return err;
#if defined(RG_NATIVE_RTC) && IS_ENABLED(CONFIG_REGULATOR)
	err = rg_vusb_register(sdev);
	if (err)
		return dev_err_probe(&sdev->dev, err, "cannot register MT6330 VUSB\n");
#endif
	return 0;
}

static struct spmi_driver rg_pmic = {
	.driver = { .name = "rg500l-mt6330-ro", .of_match_table = rg_chip_ids },
	.probe = rg_pmic_probe,
};

static int rg_rtc_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct rtc_device *rtc;

	if (!dev->parent || dev->parent->driver != &rg_pmic.driver)
		return -ENODEV;
	/* A reset or uncalibrated clock is still a fitted RTC. Its read_time
	 * reports the invalid date until a trusted calendar becomes available. */
	rtc = devm_rtc_allocate_device(dev);
	if (IS_ERR(rtc))
		return PTR_ERR(rtc);
	rtc->ops = &rg_rtc_ops;
	rtc->range_min = 0;
	rtc->range_max = mktime64(2095, 12, 31, 23, 59, 59);
	clear_bit(RTC_FEATURE_ALARM, rtc->features);
	clear_bit(RTC_FEATURE_UPDATE_INTERRUPT, rtc->features);
	return devm_rtc_register_device(rtc);
}

static const struct of_device_id rg_rtc_ids[] = {
	{ .compatible = "mediatek,mt6330-rtc" }, {}
};

static struct platform_driver rg_rtc_driver = {
	.probe = rg_rtc_probe,
	.driver = { .name = RG_RTC_DRIVER, .of_match_table = rg_rtc_ids },
};

struct rg_pmic_sensor {
	struct spmi_device *sdev;
	struct rg_pmic_cal cal;
	unsigned reg;
};

#ifdef RG_BOARD_SENSORS
static const bool sample = true;
#elif defined(RG_ADC_DEMAND)
static bool sample;
module_param(sample, bool, 0400);
MODULE_PARM_DESC(sample, "Enable on-demand MT6330 measurements, at most one frame per second");
#endif

/* IIO and the four PMIC zones share the frame. A failed frame never
 * returns data from the previous one. Only the demand driver may refresh. */
static int rg_processed_mv(struct spmi_device *sdev, unsigned reg, unsigned *mv)
{
#ifdef RG_ADC_SAMPLER
	struct rg_bus *bus = rg_sample_bus(sdev);
	int err;

	mutex_lock(&bus->sample_lock);
#ifdef RG_ADC_DEMAND
	if (sample && rg_refresh_due(&bus->once, ktime_get_boottime_ns())) {
		bus->once = (struct rg_once){ .start_ns = ktime_get_boottime_ns() };
		rg_convert_once(&bus->once, sdev, rg_fetch, rg_start_conversion);
	}
#endif
	err = rg_once_mv(&bus->once, reg, ktime_get_boottime_ns(), mv);
	mutex_unlock(&bus->sample_lock);
	return err;
#else
	return rg_adc_fresh(sdev, rg_fetch, reg, mv);
#endif
}

static int rg_pmic_get_temp(struct thermal_zone_device *zone, int *temp)
{
	struct rg_pmic_sensor *sensor = thermal_zone_device_priv(zone);
	unsigned mv;
	int err = rg_processed_mv(sensor->sdev, sensor->reg, &mv);

	if (err)
		return err;
	return rg_pmic_temp(&sensor->cal, mv, temp);
}

static const struct thermal_zone_device_ops rg_pmic_ops = {
	.get_temp = rg_pmic_get_temp,
};

static void rg_drop_zone(void *zone)
{
	thermal_zone_device_unregister(zone);
}

static int rg_pmic_zones(struct device *dev)
{
	static const char *const names[] = { "pmic", "pmic_vcore", "pmic_vproc", "pmic_vgpu" };
	struct rg_pmic_sensor *sensors;
	const struct firmware *fw;
	const u8 *cell;
	size_t size;
	unsigned i;
	int err;
#ifdef RG_BOARD_SENSORS
	struct device_node *chosen;
	const u8 *tag;
	int len;

	err = request_firmware_direct(&fw, "rg500l/mt6330-thermal.bin", dev);
	if (err)
		return err;
	chosen = of_find_node_by_path("/chosen");
	tag = of_get_property(chosen, "atag,devinfo", &len);
	err = rg_pmic_unit_cell(tag, tag ? len : 0, fw->data, fw->size, &cell);
	of_node_put(chosen);
	if (err) {
		release_firmware(fw);
		return err;
	}
	size = 12;
#else
	err = request_firmware_direct(&fw, "rg500l/mt6330-t_e_data1.bin", dev);
	if (err == -ENOENT)
		return 0;
	if (err)
		return err;
	cell = fw->data;
	size = fw->size;
#endif
	sensors = devm_kcalloc(dev, ARRAY_SIZE(names), sizeof(*sensors), GFP_KERNEL);
	if (!sensors) {
		release_firmware(fw);
		return -ENOMEM;
	}
	for (i = 0; i < ARRAY_SIZE(names); i++) {
		err = rg_pmic_parse(cell, size, i, &sensors[i].cal);
		if (err)
			break;
		sensors[i].sdev = to_spmi_device(dev->parent);
		sensors[i].reg = rg_adc_channels[i + 1].reg;
	}
	release_firmware(fw);
	if (err)
		return err;
	for (i = 0; i < ARRAY_SIZE(names); i++) {
		struct thermal_zone_device *zone;

		zone = thermal_tripless_zone_device_register(names[i], &sensors[i],
							    &rg_pmic_ops, NULL);
		if (IS_ERR(zone))
			return PTR_ERR(zone);
		err = devm_add_action_or_reset(dev, rg_drop_zone, zone);
		if (err)
			return err;
		/* sysfs temp reads work in disabled mode. Enabling policy
		 * updates would retry -EAGAIN indefinitely on idle ADCs. */
	}
	return 0;
}

static int rg_iio_read(struct iio_dev *iio, const struct iio_chan_spec *chan,
		       int *val, int *val2, long mask)
{
	struct spmi_device *sdev = to_spmi_device(iio->dev.parent->parent);
	unsigned mv;
	int err;

	if (mask != IIO_CHAN_INFO_PROCESSED)
		return -EINVAL;
	err = rg_processed_mv(sdev, chan->address, &mv);
	if (err)
		return err;
	*val = mv;
	return IIO_VAL_INT;
}

static const struct iio_info rg_iio_info = { .read_raw = rg_iio_read };

#define RG_VOLTAGE(id, reg, label) { .type = IIO_VOLTAGE, .indexed = 1, \
	.channel = id, .address = reg, .extend_name = label, \
	.info_mask_separate = BIT(IIO_CHAN_INFO_PROCESSED) }

static const struct iio_chan_spec rg_voltage[] = {
	RG_VOLTAGE(0, RG_BATADC, "BATADC"),
	RG_VOLTAGE(5, RG_CHIP, "CHIP_TEMP"),
	RG_VOLTAGE(6, RG_VCORE, "VCORE_TEMP"),
	RG_VOLTAGE(7, RG_VPROC, "VPROC_TEMP"),
	RG_VOLTAGE(8, RG_VGPU, "VGPU_TEMP"),
};

static int rg_auxadc_probe(struct platform_device *pdev)
{
	static const char *const nodes[] = {
		"batadc", "chip_temp", "vcore_temp", "vproc_temp", "vgpu_temp",
	};
	struct device *dev = &pdev->dev;
	struct iio_dev *iio;
	unsigned i;
	int err;

	if (!dev->parent || dev->parent->driver != &rg_pmic.driver)
		return -ENODEV;
	for (i = 0; i < ARRAY_SIZE(nodes); i++) {
		struct device_node *node = of_get_child_by_name(dev->of_node, nodes[i]);
		u32 channel, ratio[2];
		bool ok = node && of_device_is_available(node) &&
			!of_property_read_u32(node, "channel", &channel) &&
			channel == rg_voltage[i].channel;

		if (ok && !i)
			ok = !of_property_read_u32_array(node, "resistance-ratio", ratio, 2) &&
			     ratio[0] == 3 && ratio[1] == 1;
		of_node_put(node);
		if (!ok)
			return -EINVAL;
	}
	iio = devm_iio_device_alloc(dev, 0);
	if (!iio)
		return -ENOMEM;
	iio->name = "rg500l-mt6330";
	iio->info = &rg_iio_info;
	iio->modes = INDIO_DIRECT_MODE;
	iio->channels = rg_voltage;
	iio->num_channels = ARRAY_SIZE(rg_voltage);
	err = devm_iio_device_register(dev, iio);
	if (err)
		return err;
	err = rg_pmic_zones(dev);
	return err ? dev_err_probe(dev, err, "PMIC temperature setup failed\n") : 0;
}

static const struct of_device_id rg_adc_ids[] = {
	{ .compatible = "mediatek,mt6330-auxadc" }, {}
};

static struct platform_driver rg_adc_driver = {
	.probe = rg_auxadc_probe,
	.driver = { .name = "rg500l-auxadc-ro", .of_match_table = rg_adc_ids },
};

static struct platform_driver * const rg_children[] = { &rg_rtc_driver, &rg_adc_driver };
#else
/* The original board kernel can bind the DT children on the platform
 * bus but cannot provide RTC, thermal or IIO class devices. */
static struct platform_driver rg_pmif;

static int rg_legacy_pmic_probe(struct platform_device *pdev)
{
	struct device *parent = pdev->dev.parent;

	if (!parent || parent->driver != &rg_pmif.driver ||
	    !of_device_is_compatible(parent->of_node, "mediatek,mt6880-pmif-m"))
		return -ENODEV;
	return rg_attach_pmic(&pdev->dev, dev_get_drvdata(parent));
}

static struct platform_driver rg_pmic = {
	.driver = { .name = "rg500l-mt6330-ro", .of_match_table = rg_chip_ids },
	.probe = rg_legacy_pmic_probe,
};

static ssize_t batadc_mv_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	unsigned mv;
	int err = rg_adc_fresh(dev_get_drvdata(dev), rg_fetch, RG_BATADC, &mv);

	if (err)
		return err;
	return sysfs_emit(buf, "%u\n", mv);
}
static DEVICE_ATTR(batadc_mv, 0400, batadc_mv_show, NULL);

static struct attribute *rg_legacy_adc_attrs[] = {
#ifdef RG_ADC_ONCE
	&dev_attr_adc_once.attr,
#endif
	&dev_attr_adc_snapshot.attr, &dev_attr_adc_diagnostics.attr, &dev_attr_batadc_mv.attr, NULL,
};
static const struct attribute_group rg_legacy_adc = { .attrs = rg_legacy_adc_attrs };
static struct attribute *rg_legacy_time_attrs[] = { &dev_attr_rtc_status.attr, NULL };
static const struct attribute_group rg_legacy_time = { .attrs = rg_legacy_time_attrs };

static const struct of_device_id rg_diag_ids[] = {
	{ .compatible = "mediatek,mt6330-rtc", .data = &rg_legacy_time },
	{ .compatible = "mediatek,mt6330-auxadc", .data = &rg_legacy_adc }, {}
};

static int rg_diag_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	const struct of_device_id *id = of_match_node(rg_diag_ids, dev->of_node);

	if (!id || !dev->parent || dev->parent->driver != &rg_pmic.driver)
		return -ENODEV;
	platform_set_drvdata(pdev, dev_get_drvdata(dev->parent));
	return devm_device_add_group(dev, id->data);
}

static struct platform_driver rg_diag_driver = {
	.probe = rg_diag_probe,
	.driver = { .name = "rg500l-mt6330-diag", .of_match_table = rg_diag_ids },
};
static struct platform_driver * const rg_children[] = { &rg_diag_driver, &rg_pmic };
#endif

static ssize_t channel_state_show(struct device *dev, struct device_attribute *attr,
				  char *buf)
{
	struct rg_bus *bus = dev_get_drvdata(dev);
	u32 state = 0;
	int ret;

	mutex_lock(&bus->lock);
	ret = rg_ready(bus);
	if (!ret)
		state = readl(bus->base + RG_STATUS);
	mutex_unlock(&bus->lock);
	if (ret)
		return ret;
	return sysfs_emit(buf, "%u\n", (state & RG_FSM) >> 1);
}
static DEVICE_ATTR_RO(channel_state);

/* The action flag describes a registered handler, never event delivery. */
static ssize_t irq_layout_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct rg_line lines[2];
	bool main = of_device_is_compatible(dev->of_node, "mediatek,mt6880-pmif-m");
	int ret, i, n = 0;

	ret = rg_irq_layout(dev->of_node, main, "mediatek,mt68xx-pinctrl", lines);
	if (ret)
		return ret;
	for (i = 0; i < (main ? 2 : 1); i++)
		n += sysfs_emit_at(buf, n, "%s %s=%u domain=%u irq=%u action=%u\n",
				   i ? "rcs_irq" : "pmif_irq", i ? "eint" : "spi",
				   lines[i].wire, lines[i].domain, lines[i].linux_irq,
				   lines[i].action);
	return n;
}
static DEVICE_ATTR_RO(irq_layout);

static struct attribute *rg_bus_attrs[] = {
	&dev_attr_channel_state.attr, &dev_attr_irq_layout.attr, NULL
};
ATTRIBUTE_GROUPS(rg_bus);

#if IS_ENABLED(CONFIG_SPMI)
/* 6.18 registers the first (USID, type) pair only. Controller registration
 * can succeed even when the core skipped or failed to add a child. */
static int rg_register_bus(struct device *dev, struct spmi_controller *ctrl, bool main)
{
	struct device_node *child;
	struct spmi_device *sdev;
	u32 reg[2];
	int ret;

	child = of_get_compatible_child(dev->of_node, main ? "mediatek,mt6330" :
					"mediatek,mt6330_p-regulator");
	if (!child)
		return -ENODEV;
	ret = -EINVAL;
	if (!of_device_is_available(child) ||
	    of_property_read_u32_array(child, "reg", reg, 2) ||
	    reg[0] != RG_MT6330 || reg[1] != 0)
		goto out;

	/* Only M exports diagnostic reads. P's regulator client owns its
	 * private VSEL transactions. Neither controller exports writes. */
	if (main)
		ctrl->read_cmd = rg_read;
	ret = devm_spmi_controller_add(dev, ctrl);
	if (ret)
		goto out;
	sdev = spmi_find_device_by_of_node(child);
	if (!sdev) {
		ret = -ENODEV;
		goto out;
	}
	if (sdev->ctrl != ctrl || sdev->usid != RG_MT6330)
		ret = -ENODEV;
	spmi_device_put(sdev);
out:
	of_node_put(child);
	return ret;
}

#endif

static int rg_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *node = dev->of_node;
#if IS_ENABLED(CONFIG_SPMI)
	struct spmi_controller *ctrl;
#endif
	struct rg_bus *bus;
	struct resource *res;
	bool main;
	u32 channel, start;
	int ret;

	main = of_device_is_compatible(node, "mediatek,mt6880-pmif-m");
	if (!main && !of_device_is_compatible(node, "mediatek,mt6880-pmif-p"))
		return -ENODEV;
	res = platform_get_resource_byname(pdev, IORESOURCE_MEM, "pmif");
	if (!res || res->start != (main ? 0x10026000 : 0x10027000) ||
	    resource_size(res) != 0x8f0 ||
	    of_property_read_u32(node, "ap_swinf_no", &channel) || channel != 2 ||
	    of_property_read_u32(node, "swinf_ch_start", &start) || start != 6)
		return -EINVAL;
#if IS_ENABLED(CONFIG_SPMI)
	ctrl = devm_spmi_controller_alloc(dev, sizeof(*bus));
	if (IS_ERR(ctrl))
		return PTR_ERR(ctrl);
	bus = spmi_controller_get_drvdata(ctrl);
#else
	bus = devm_kzalloc(dev, sizeof(*bus), GFP_KERNEL);
	if (!bus)
		return -ENOMEM;
#endif
	mutex_init(&bus->lock);
#ifdef RG_NATIVE_RTC
	mutex_init(&bus->rtc_lock);
#endif
#ifdef RG_NATIVE_LED
	mutex_init(&bus->led_lock);
	bus->led_ops.read = rg_led_bus_read;
	bus->led_ops.write = rg_led_bus_write;
	bus->led_ops.ctx = bus;
#endif
#ifdef RG_ADC_SAMPLER
	mutex_init(&bus->sample_lock);
#endif
	bus->clocks[0].id = "pmif_sys_ck";
	bus->clocks[1].id = "pmif_tmr_ck";
	bus->clocks[2].id = "pmif_clk_mux";
	bus->clocks[3].id = "spmimst_clk_mux";
	ret = devm_clk_bulk_get(dev, ARRAY_SIZE(bus->clocks), bus->clocks);
	if (ret)
		return dev_err_probe(dev, ret, "PMIF clock lookup failed\n");
	bus->base = devm_ioremap_resource(dev, res);
	if (IS_ERR(bus->base))
		return PTR_ERR(bus->base);
	ret = rg_ready(bus);
	if (ret)
		return dev_err_probe(dev, ret, "PMIF not initialized by firmware\n");
	platform_set_drvdata(pdev, bus);
#if IS_ENABLED(CONFIG_SPMI)
	ret = rg_register_bus(dev, ctrl, main);
	if (ret)
		return dev_err_probe(dev, ret, "SPMI USID 4 enumeration failed\n");
#else
	if (main) {
		struct device_node *child = of_get_compatible_child(node, "mediatek,mt6330");
		u32 reg[2];
		bool valid = child && of_device_is_available(child) &&
			     !of_property_read_u32_array(child, "reg", reg, 2) &&
			     reg[0] == RG_MT6330 && !reg[1];

		of_node_put(child);
		if (!valid)
			return -ENODEV;
		ret = rg_add_child(dev, "mediatek,mt6330");
		if (ret)
			return ret;
	}
#endif
	return sysfs_create_groups(&dev->kobj, rg_bus_groups);
}

static void rg_remove(struct platform_device *pdev)
{
	sysfs_remove_groups(&pdev->dev.kobj, rg_bus_groups);
}

static const struct of_device_id rg_ids[] = {
	{ .compatible = "mediatek,mt6880-pmif-m" },
	{ .compatible = "mediatek,mt6880-pmif-p" }, {}
};

static struct platform_driver rg_pmif = {
	.probe = rg_probe,
	.remove = rg_remove,
	.driver = { .name = "rg500l-pmif-ro", .of_match_table = rg_ids },
};

#if defined(RG_NATIVE_RTC) && IS_ENABLED(CONFIG_REGULATOR)
#include "md-rails.h"
#endif

static int __init rg_init(void)
{
	int err = rg_check_board();

	if (err)
		return err;
	err = platform_register_drivers(rg_children, ARRAY_SIZE(rg_children));
	if (err)
		return err;
#if IS_ENABLED(CONFIG_SPMI)
	err = spmi_driver_register(&rg_pmic);
	if (err)
		goto remove_children;
#endif
	err = platform_driver_register(&rg_pmif);
	if (!err)
		return 0;
#if IS_ENABLED(CONFIG_SPMI)
	spmi_driver_unregister(&rg_pmic);
remove_children:
#endif
	platform_unregister_drivers(rg_children, ARRAY_SIZE(rg_children));
	return err;
}

static void __exit rg_exit(void)
{
	platform_driver_unregister(&rg_pmif);
#if IS_ENABLED(CONFIG_SPMI)
	spmi_driver_unregister(&rg_pmic);
#endif
	platform_unregister_drivers(rg_children, ARRAY_SIZE(rg_children));
}

module_init(rg_init);
module_exit(rg_exit);
MODULE_LICENSE("GPL");
/* Retain the lab-only label even under OpenWrt CONFIG_MODULE_STRIPPED. */
#ifdef RG_ADC_DEMAND
MODULE_INFO(description, "RG500L-EU AA on-demand MT6330 ADC telemetry");
#elif defined(RG_ADC_ONCE)
MODULE_INFO(description, "RG500L-EU AA one-shot MT6330 ADC sampler");
#else
MODULE_INFO(description, "RG500L-EU AA PMIF/MT6330 read-only diagnostics");
#endif
