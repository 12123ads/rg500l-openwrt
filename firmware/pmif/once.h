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
	unsigned long long start_ns;
};

/* Even a failed conversion is rate limited. Never loop after a transfer
 * error. A busy or unchanged reading may clear on a later request. */
static inline int rg_refresh_due(const struct rg_once *frame, unsigned long long now)
{
	if (!frame->started)
		return 1;
	if (frame->error && frame->error != -EBUSY && frame->error != -ESTALE)
		return 0;
	return now >= frame->start_ns && now - frame->start_ns >= 1000000000ULL;
}

/* Only a complete, explicitly triggered frame is visible over IIO. Start
 * the age at the first request, not when the last channel finished.
 */
static inline int rg_once_mv(const struct rg_once *once, unsigned reg,
			     unsigned long long now_ns, unsigned *mv)
{
	unsigned i;

	if (!once->started)
		return -ENODATA;
	if (once->error)
		return once->error;
	if (now_ns < once->start_ns || now_ns - once->start_ns >= 1000000000ULL)
		return -EAGAIN;
	for (i = 0; i < RG_CONVERSIONS; i++)
		if (rg_conversions[i].result == reg)
			return rg_adc_mv(reg, once->words[i], mv);
	return -EINVAL;
}

/* The owner serializes requests and reads. Never return a partial frame.
 * The manual strobe requires an initially clear ready bit. For repeated
 * demand sampling MT6330 leaves the previous result latched, so require
 * a ready transition or a changed result after this exact strobe. */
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
#ifdef RG_ADC_DEMAND
		unsigned previous = value;
#else
		if (value & 0x8000) {
			err = -EBUSY;
			goto out;
		}
#endif
		err = start(ctx, i);
		if (err)
			goto out;
#ifdef RG_ADC_DEMAND
		err = fetch(ctx, c->result, &value);
		if (err)
			goto out;
		int transition = !(previous & 0x8000) || !(value & 0x8000);
		usleep_range(c->delay_us + 1000, c->delay_us + 1500);
#endif
		err = fetch(ctx, c->result, &value);
		if (err)
			goto out;
#ifdef RG_ADC_DEMAND
		if (!transition && value == previous) {
			err = -ESTALE;
			goto out;
		}
#endif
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
