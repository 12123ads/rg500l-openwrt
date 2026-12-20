/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_RADIO_H
#define RG500L_RADIO_H
#include <linux/errno.h>

enum rg_cooler { RG_MD5, RG_MD4, RG_LTE_PA, RG_NR_PA, RG_COOLERS };
struct rg_requests {
	unsigned level[RG_COOLERS];
};

static inline int rg_rf_mc(unsigned word, int *mc)
{
	int degree = (signed char)(word & 255);

	if (degree < -40 || degree == 127)
		return -ENODATA;
	*mc = degree * 1000;
	return 0;
}

/* The two MUTT requests share a single modem setting. A request for
 * zero must not cancel the other PA's throttle. Break ties by PA ID. */
static inline unsigned rg_mutt(const struct rg_requests *s)
{
	unsigned pa = s->level[RG_MD4] > s->level[RG_MD5];
	unsigned n = s->level[pa];

	return n ? ((pa << 24) | ((n - 1) << 16) | 3) : 0x103;
}

static inline int rg_request(struct rg_requests *state, unsigned id, unsigned long level,
			     int (*send)(unsigned word))
{
	static const unsigned delta[] = { 0, 4, 6, 8 };
	struct rg_requests next = *state;
	unsigned word;
	int err;

	if (id >= RG_COOLERS || level > (id < RG_LTE_PA ? 6 : 3))
		return -EINVAL;
	if (state->level[id] == level)
		return 0;
	next.level[id] = level;
	if (id < RG_LTE_PA) {
		word = rg_mutt(&next);
		if (word == rg_mutt(state)) {
			*state = next;
			return 0;
		}
	} else {
		word = (delta[level] << 24) | (id == RG_NR_PA ? 0x4000a : 0x3000a);
	}
	err = send(word);
	if (!err)
		*state = next;
	return err > 0 ? -EIO : err;
}
#endif
