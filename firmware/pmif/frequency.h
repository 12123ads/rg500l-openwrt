/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_FREQUENCY_H
#define RG500L_FREQUENCY_H
#include <linux/errno.h>

/* Shared domain captured on this board under the original B driver. */
static const unsigned rg_mhz[] = {
	2000, 1916, 1833, 1750, 1666, 1500, 1387, 1275,
	1134, 1060, 937, 820, 768, 684, 600, 500
};
#define RG_LEVELS (sizeof(rg_mhz) / sizeof(rg_mhz[0]))

static inline int rg_table_ok(void __iomem *base)
{
	unsigned i;

	for (i = 0; i < RG_LEVELS; i++)
		if ((readl(base + i * 4) & 0xfff) != rg_mhz[i])
			return 0;
	return (readl(base + i * 4) & 0xfff) == rg_mhz[i - 1];
}

static inline int rg_hw_ready(void __iomem *base)
{
	return readl(base + 0x84) == 1 && (readl(base + 0x8c) & 3) == 3;
}

/* Board soc_max/cpu_trip-point@0. A missing or invalid sample requests
 * the minimum approved frequency, even if it was previously cool. */
static inline int rg_limit(int limited, int error, int mc)
{
	if (error || mc < -40000 || mc > 150000)
		return 1;
	return limited ? mc >= 93000 : mc >= 95000;
}

static inline int rg_select(void __iomem *base, unsigned index)
{
	if (index >= RG_LEVELS)
		return -EINVAL;
	if (!rg_hw_ready(base) || (readl(base + 4 * index) & 0xfff) != rg_mhz[index])
		return -EHOSTDOWN;
	writel(index, base + 0x88);
	return readl(base + 0x88) == index ? 0 : -EIO;
}
#endif
