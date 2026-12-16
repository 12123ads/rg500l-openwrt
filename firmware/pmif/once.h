/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_ADC_ONCE_H
#define RG500L_ADC_ONCE_H
#include "snapshot.h"

/* Only compiled into the opt-in sampler. The signed LK channel table and
 * mt6330-auxadc on the reference kernel agree on these five one-hot
 * requests. There is no caller-supplied command, register or value. */
struct rg_conversion {
	unsigned result, request, bit, delay_us;
};

static const struct rg_conversion rg_conversions[] = {
	{ RG_BATADC, 0x1108, 0, 1280 },
	{ RG_CHIP,   0x1108, 4, 80 },
	{ RG_VCORE,  0x110b, 0, 80 },
	{ RG_VPROC,  0x110b, 1, 80 },
	{ RG_VGPU,   0x110b, 2, 80 },
};

#define RG_CONVERSIONS (sizeof(rg_conversions) / sizeof(rg_conversions[0]))

struct rg_once {
	int started, error;
	unsigned words[RG_CONVERSIONS];
};

/* The owner serializes requests and reads. Never return a partial frame.
 * A latched ready bit before the request cannot prove a new conversion. */
static inline int rg_convert_once(struct rg_once *once, void *ctx, rg_fetch_fn fetch,
				  int (*start)(void *, unsigned))
{
	unsigned revision, value, i, mv;
	int err;

	if (once->started)
		return -EALREADY;
	once->started = 1;
	err = rg_chip(ctx, fetch, &revision);
	if (err)
		goto out;
	if (revision != 0x3030) {
		err = -ENODEV;
		goto out;
	}
	err = fetch(ctx, RG_ADC_INIT, &value);
	if (err)
		goto out;
	if ((value & 0x0a) != 0x02) {
		err = -EHOSTDOWN;
		goto out;
	}
	for (i = 0; i < RG_CONVERSIONS; i++) {
		const struct rg_conversion *c = &rg_conversions[i];

		err = fetch(ctx, c->result, &value);
		if (err)
			goto out;
		if (value & 0x8000) {
			err = -EBUSY;
			goto out;
		}
		err = start(ctx, i);
		if (err)
			goto out;
		err = fetch(ctx, c->result, &value);
		if (err)
			goto out;
		err = rg_adc_mv(c->result, value, &mv);
		if (err)
			goto out;
		once->words[i] = value;
	}
out:
	once->error = err;
	return err;
}
#endif
