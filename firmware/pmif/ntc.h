/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_NTC_H
#define RG500L_NTC_H
#include <linux/errno.h>

/* Same ordering and integer rounding as firmware.ntc.tia_resistance().
 * Selectors are channel measurements, not inferred from a board variant. */
static inline int rg_tia_ohms(unsigned word, const unsigned trim[3], unsigned *ohms)
{
	static const unsigned nominal[] = {100000, 30000, 400000};
	unsigned sel = (word >> 16) & 3;
	unsigned pull, aux, r, mv, ref;
	unsigned long long resistance;

	if (!(word & 0x8000))
		return -ENODATA;
	if (sel >= 3 || (trim[0] | trim[1] | trim[2]) > 255 ||
	    !(trim[0] | trim[1] | trim[2]) || (trim[0] & trim[1] & trim[2]) == 255)
		return -EINVAL;
	aux = 1840 + ((trim[0] >> 1) & 63);
	r = 1000000 + ((trim[2] << 8) | trim[1]) * 10;
	pull = nominal[sel];
	ref = ((unsigned long long)r + pull / 2) * aux / (r + pull);
	mv = ((word & 0x7fff) * 1000) >> 14;
	if (mv >= 1900 || 1900 - mv >= ref)
		return -ERANGE;
	mv = 1900 - mv;
	resistance = (unsigned long long)pull * r / (r + pull);
	*ohms = mv * resistance / (ref - mv);
	return *ohms ? 0 : -ERANGE;
}

static inline int rg_ntc_table(const unsigned *words, unsigned count)
{
	unsigned i;

	if (count < 4 || count > 1024 || count % 2)
		return -EINVAL;
	for (i = 0; i < count; i += 2) {
		if ((int)words[i] < -40000 || (int)words[i] > 150000 || !words[i+1])
			return -ERANGE;
		if (i && ((int)words[i-2] >= (int)words[i] || words[i-1] <= words[i+1]))
			return -EINVAL;
	}
	return 0;
}

/* The caller validates this immutable, descending resistance table at probe. */
static inline int rg_ntc_mc(const unsigned *words, unsigned count, unsigned ohms, int *temp)
{
	unsigned i, width;
	unsigned long long step;

	if (ohms > words[1] || ohms < words[count - 1])
		return -ERANGE;
	for (i = 2; i < count; i += 2) {
		if (ohms < words[i+1])
			continue;
		width = words[i-1] - words[i+1];
		step = (unsigned long long)(words[i-1] - ohms) * ((int)words[i] - (int)words[i-2]);
		*temp = (int)words[i-2] + (int)((step + width/2) / width);
		return 0;
	}
	return -ERANGE;
}
#endif
