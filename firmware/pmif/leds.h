/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_LEDS_H
#define RG500L_LEDS_H

#ifdef __KERNEL__
#include <linux/errno.h>
#else
#include <errno.h>
#endif

/* MT6330 Isink registers, from the factory 5.15.150 driver:
 * 0x228b/0x228c enable Isink1..3, 0x221f+(id%3) mode, 0x2209+6*(id%3)
 * duty, 0x2207/0x2208+6*(id%3) PWM frequency, 0x2287+id current. */
#define RG_LED_GLOBAL_REG	0x10c
#define RG_LED_GLOBAL_BIT	5
#define RG_LED_GATE_REG		0x218e
#define RG_LED_MODE_REG		0x221f
#define RG_LED_FREQ_LO_REG	0x2207
#define RG_LED_FREQ_HI_REG	0x2208
#define RG_LED_DUTY_REG		0x2209
#define RG_LED_CURRENT_REG	0x2287
#define RG_LED_ENABLE_LO_REG	0x228b
#define RG_LED_ENABLE_HI_REG	0x228c
#define RG_LED_MODE_MASK	0xc0
#define RG_LED_MODE_INIT	0x00
#define RG_LED_CURRENT_MASK	0xe0
#define RG_LED_CURRENT_STEP	7
#define RG_LED_MAX_BRIGHTNESS	255

struct rg_led_regs {
	unsigned global, gate;
	unsigned mode, freq_lo, freq_hi, duty;
	unsigned current_reg, enable_lo, enable_hi;
	unsigned bit_lo, bit_hi;
};

static inline int rg_led_regs(unsigned id, struct rg_led_regs *r)
{
	unsigned bank;

	if (id < 1 || id > 3)
		return -EINVAL;
	bank = id % 3;
	r->global = RG_LED_GLOBAL_REG;
	r->gate = RG_LED_GATE_REG;
	r->mode = RG_LED_MODE_REG + bank;
	r->freq_lo = RG_LED_FREQ_LO_REG + 6 * bank;
	r->freq_hi = RG_LED_FREQ_HI_REG + 6 * bank;
	r->duty = RG_LED_DUTY_REG + 6 * bank;
	r->current_reg = RG_LED_CURRENT_REG + id;
	r->enable_lo = RG_LED_ENABLE_LO_REG;
	r->enable_hi = RG_LED_ENABLE_HI_REG;
	r->bit_lo = 1U << (3 - id);
	r->bit_hi = 1U << (7 - id);
	return 0;
}

static inline int rg_led_reg(unsigned reg)
{
	struct rg_led_regs r;
	unsigned id;

	for (id = 1; id <= 3; id++) {
		if (rg_led_regs(id, &r))
			continue;
		if (reg == r.global || reg == r.gate || reg == r.mode ||
		    reg == r.freq_lo || reg == r.freq_hi || reg == r.duty ||
		    reg == r.current_reg || reg == r.enable_lo || reg == r.enable_hi)
			return 1;
	}
	return 0;
}

struct rg_led_ops {
	int (*read)(void *ctx, unsigned reg, unsigned *value);
	int (*write)(void *ctx, unsigned reg, unsigned value);
	void *ctx;
};

static inline int rg_led_update(struct rg_led_ops *ops, unsigned reg,
				unsigned mask, unsigned value)
{
	unsigned old;
	int err;

	err = ops->read(ops->ctx, reg, &old);
	if (err)
		return err;
	value = (old & ~mask) | (value & mask);
	if (value == old)
		return 0;
	return ops->write(ops->ctx, reg, value);
}

static inline int rg_led_isink(struct rg_led_ops *ops,
			       const struct rg_led_regs *r, int enabled)
{
	int err;

	err = rg_led_update(ops, r->enable_lo, r->bit_lo, enabled ? r->bit_lo : 0);
	if (err)
		return err;
	return rg_led_update(ops, r->enable_hi, r->bit_hi, enabled ? r->bit_hi : 0);
}

static inline int rg_led_off(struct rg_led_ops *ops, const struct rg_led_regs *r)
{
	int err;

	err = rg_led_update(ops, r->current_reg, RG_LED_CURRENT_MASK,
			    RG_LED_CURRENT_STEP << 5);
	if (!err)
		err = ops->write(ops->ctx, r->freq_lo, 0);
	if (!err)
		err = ops->write(ops->ctx, r->freq_hi, 0);
	if (!err)
		err = ops->write(ops->ctx, r->duty, 0);
	if (err)
		return err;
	return rg_led_isink(ops, r, 0);
}

static inline int rg_led_init(struct rg_led_ops *ops, unsigned id)
{
	struct rg_led_regs r;
	int err;

	err = rg_led_regs(id, &r);
	if (err)
		return err;
	err = rg_led_update(ops, r.global, 1U << RG_LED_GLOBAL_BIT, 0);
	if (!err)
		err = rg_led_update(ops, r.gate, 1U << id, 0);
	/* Factory change_mode(2) gates the channel around the mode write,
	 * including when a warm boot inherits an active Isink. */
	if (!err)
		err = rg_led_isink(ops, &r, 0);
	if (!err)
		err = rg_led_update(ops, r.mode, RG_LED_MODE_MASK, RG_LED_MODE_INIT);
	if (!err)
		err = rg_led_isink(ops, &r, 1);
	if (!err)
		err = rg_led_update(ops, r.current_reg, RG_LED_CURRENT_MASK,
				    RG_LED_CURRENT_STEP << 5);
	if (err)
		return err;
	return rg_led_off(ops, &r);
}

static inline int rg_led_set(struct rg_led_ops *ops, unsigned id,
			     unsigned brightness)
{
	struct rg_led_regs r;
	int err;

	err = rg_led_regs(id, &r);
	if (err)
		return err;
	if (!brightness)
		return rg_led_off(ops, &r);
	if (brightness > RG_LED_MAX_BRIGHTNESS)
		brightness = RG_LED_MAX_BRIGHTNESS;

	/* The factory brightness path enables both Isink gates before duty.
	 * RMW preserves other channels and skips gates already enabled. */
	err = rg_led_isink(ops, &r, 1);
	if (err)
		return err;
	return ops->write(ops->ctx, r.duty, brightness);
}

static inline int rg_led_get(struct rg_led_ops *ops, unsigned id)
{
	struct rg_led_regs r;
	unsigned value;
	int err;

	err = rg_led_regs(id, &r);
	if (err)
		return err;
	err = ops->read(ops->ctx, r.enable_lo, &value);
	if (err || !(value & r.bit_lo))
		return err;
	err = ops->read(ops->ctx, r.enable_hi, &value);
	if (err || !(value & r.bit_hi))
		return err;
	err = ops->read(ops->ctx, r.duty, &value);
	return err ? err : (int)value;
}

#endif
