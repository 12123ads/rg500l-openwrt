/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_LAB_SOC_H
#define RG500L_LAB_SOC_H

#include <linux/errno.h>

/* Only the LUT, enable, performance index, ready flags and latency.
 * The other words in this region overlap MCUPM and are not sampled. */
struct rg_frequency {
	unsigned lut[32], enabled, index, status, latency;
};

static inline int rg_frequency_read(void __iomem *base, struct rg_frequency *f)
{
	unsigned i;

	f->enabled = readl(base + 0x84);
	if (f->enabled != 1)
		return -EHOSTDOWN;
	f->status = readl(base + 0x8c);
	if ((f->status & 3) != 3)
		return -EAGAIN;
	f->index = readl(base + 0x88);
	if (f->index >= 32)
		return -ENODATA;
	for (i = 0; i < 32; i++)
		f->lut[i] = readl(base + 4 * i);
	f->latency = readl(base + 0x110);
	if (readl(base + 0x88) != f->index || readl(base + 0x8c) != f->status ||
	    readl(base + 0x84) != f->enabled)
		return -EAGAIN;
	return 0;
}

#define RG_LVTS_CHANNELS 11
/* Additional read-only zone used by the board's existing soc_max reader. */
#define RG_LVTS_MAX RG_LVTS_CHANNELS

struct rg_lvts {
	unsigned edata[RG_LVTS_CHANNELS], msr[RG_LVTS_CHANNELS];
};

struct rg_lvts_cal {
	unsigned golden, r[RG_LVTS_CHANNELS];
};

/* e_data1: three little-endian 12-byte groups, last R slot unused. */
static inline int rg_lvts_parse(const unsigned char *cell, unsigned long len,
				struct rg_lvts_cal *cal)
{
	unsigned i, defaults;

	if (len != 36)
		return -EINVAL;
	/* Reject the LK placeholder for an unavailable devinfo word. */
	for (i = 0; i < len; i += 4)
		if (cell[i] == 0xee && cell[i+1] == 0xee &&
		    cell[i+2] == 0xee && cell[i+3] == 0xee)
			return -ENODATA;
	cal->golden = cell[11];
	if (!cal->golden || cal->golden == 255)
		return -ENODATA;
	defaults = cal->golden == 50;
	for (i = 0; i < 3; i++) {
		const unsigned char *p = cell + 12 * i + 8;
		unsigned rc = p[0] | (p[1] << 8) | (p[2] << 16);

		if (!rc || rc == 0xffffff)
			return -ENODATA;
		defaults &= rc == 2750;
	}
	for (i = 0; i < RG_LVTS_CHANNELS; i++) {
		const unsigned char *p = cell + 12 * (i / 4) + 2 * (i % 4);

		cal->r[i] = p[0] | (p[1] << 8);
		if (!cal->r[i] || cal->r[i] == 0xffff)
			return -ENODATA;
		defaults &= cal->r[i] == 35000;
	}
	return defaults ? -ENODATA : 0;
}

/* platform_atag_devinfo_data: little-endian count followed by 200 words.
 * Do not copy or export any other cell from this device-specific property. */
static inline int rg_lvts_from_tag(const unsigned char *tag, unsigned len,
				   unsigned offset, unsigned size, struct rg_lvts_cal *cal)
{
	if (!tag || len != 804 || tag[0] != 200 || tag[1] || tag[2] || tag[3] ||
	    offset != 0x1e0 || size != 36)
		return -EINVAL;
	return rg_lvts_parse(tag + 4 + offset, size, cal);
}

static inline int rg_lvts_temperature(const struct rg_lvts_cal *cal,
				      const struct rg_lvts *frame, unsigned id, int *temp)
{
	unsigned i;
	int selected = 0;

	if (id > RG_LVTS_MAX)
		return -EINVAL;
	for (i = 0; i < RG_LVTS_CHANNELS; i++) {
		unsigned raw = frame->msr[i] & 0xffff;
		int value;

		if (frame->edata[i] != cal->r[i] || !(frame->msr[i] & 0x10000) ||
		    !raw || raw == 0xffff)
			return -ENODATA;
		/* v5 applies R in hardware. Keep the signed product wide. */
		value = 250460 + 500 * (int)cal->golden + ((-250460LL * raw) >> 14);
		if (value < -40000 || value > 150000)
			return -ERANGE;
		if (i == id || (id == RG_LVTS_MAX && (!i || value > selected)))
			selected = value;
	}
	*temp = selected;
	return 0;
}

static inline unsigned rg_lvts_validity(const struct rg_lvts *frame, unsigned *edata,
					unsigned *ready)
{
	unsigned i, valid = 0;

	*edata = *ready = 0;
	for (i = 0; i < RG_LVTS_CHANNELS; i++) {
		unsigned sample = frame->msr[i];

		if (frame->edata[i] && frame->edata[i] < 0xffff)
			*edata |= 1U << i;
		if (sample & 0x10000)
			*ready |= 1U << i;
		if ((sample & 0xffff) && (sample & 0xffff) != 0xffff)
			valid |= 1U << i;
	}
	return valid & *ready & *edata;
}

/* MT6880 controller order in e_data1 is domain 1, then domain 0 twice.
 * Refuse to mix calibration from two controller configurations. */
static inline int rg_lvts_read(void __iomem *ap, void __iomem *mcu, struct rg_lvts *frame)
{
	void __iomem *controllers[] = { mcu, ap, ap + 0x100 };
	unsigned i, slot, edata, ready;

	for (i = 0; i < RG_LVTS_CHANNELS; i++) {
		void __iomem *base = controllers[i / 4];

		slot = (i % 4) * 4;
		frame->edata[i] = readl(base + 0x54 + slot);
		frame->msr[i] = readl(base + 0x90 + slot);
	}
	for (i = 0; i < RG_LVTS_CHANNELS; i++)
		if (readl(controllers[i / 4] + 0x54 + (i % 4) * 4) != frame->edata[i])
			return -EAGAIN;
	return rg_lvts_validity(frame, &edata, &ready) == (1U << RG_LVTS_CHANNELS) - 1 ?
		0 : -ENODATA;
}
#endif
