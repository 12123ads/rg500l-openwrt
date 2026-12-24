/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_LVTS_V5_H
#define RG500L_LVTS_V5_H

/* MT6880 v5 auto-RCK. Only the local measurement banks are mapped.
 * No infracfg reset, temperature trip, interrupt or power-controller writes.
 * The 5.15.150 and 6.18.55 images agree on the TC order and timing words.
 */
static inline void __iomem *rg_tc(void __iomem **banks, unsigned index)
{
	return index ? banks[0] + (index - 1) * 0x100 : banks[1];
}

static inline unsigned rg_tc_count(unsigned index)
{
	return index == 2 ? 3 : 4;
}

/* Controllers finish at different offsets in the polling period. Never
 * carry a ready bit across requests, mix calibration, or accept an
 * out-of-range word just because a later sample is incomplete. */
static inline int rg_tc_accumulate(const struct rg_lvts_cal *cal, struct rg_lvts *frame,
				   const struct rg_lvts *next, unsigned *seen)
{
	unsigned i;

	for (i = 0; i < RG_LVTS_CHANNELS; i++) {
		unsigned raw = next->msr[i] & 0xffff;

		if (next->edata[i] != cal->r[i])
			return -EAGAIN;
		if (!(next->msr[i] & 0x10000))
			continue;
		if (!raw || raw == 0xffff)
			return -ERANGE;
		frame->edata[i] = next->edata[i];
		frame->msr[i] = next->msr[i];
		*seen |= 1U << i;
	}
	return *seen == (1U << RG_LVTS_CHANNELS) - 1 ? 0 : -ENODATA;
}

static inline int rg_tc_idle(void __iomem *tc, unsigned index)
{
	unsigned monitor = readl(tc), busy = readl(tc + 0x3c);
	unsigned config = readl(tc + 0x50);
	unsigned i;

	if (readl(tc + 0xe4) || readl(tc + 0x04) || readl(tc + 0x08) ||
	    readl(tc + 0x0c) || readl(tc + 0x38) ||
	    readl(tc + 0x40) != 0x03020100 || readl(tc + 0x48) ||
	    readl(tc + 0xc0) || readl(tc + 0xcc))
		return -EBUSY;
	/* With the local clock off, status and even the final reset command
	 * can remain latched. Only accept the observed disabled states, then
	 * require completion after re-enabling the clock, before any command. */
	if (config || monitor || busy) {
		if ((readl(tc + 0x4c) & 0xff) != 0x81 + index ||
		    (monitor != 0 && monitor != 0x200))
			return -EBUSY;
		if (!(config == 0xc003ffff && (busy == 0 || busy == 0x480)) &&
		    !(config == 0xc103ffff && monitor == 0x200 && busy == 0x481))
			return -EBUSY;
	}
	for (i = 0; i < rg_tc_count(index); i++)
		if (readl(tc + 0x54 + 4 * i) ||
		    (!config && (readl(tc + 0x90 + 4 * i) & 0x10000)))
			return -EBUSY;
	return 0;
}

static inline void rg_tc_command(void __iomem *tc, unsigned command)
{
	writel(command, tc + 0x50);
	udelay(5);
}

struct rg_tc_owned {
	unsigned clocked;
	unsigned started;
};

static inline int rg_tc_stop(void __iomem **banks, const struct rg_tc_owned *owned)
{
	unsigned count = owned->clocked;
	int ret = 0;

	while (count) {
		unsigned index = --count;
		void __iomem *tc = rg_tc(banks, index);
		unsigned i;

		/* No sensor command was issued if the clock handshake failed. */
		if (index >= owned->started)
			goto disable_clock;

		writel(0x200, tc);
		usleep_range(20000, 24000);
		for (i = 0; i < 200; i++) {
			if (!(readl(tc + 0x3c) & 0x481))
				break;
			usleep_range(100, 200);
		}
		if (i == 200) {
			ret = -ETIMEDOUT;
			continue;
		}
		rg_tc_command(tc, 0xc103ffff);
		for (i = 0; i < 200 && (readl(tc + 0x50) & 0x01000000); i++)
			udelay(5);
		if (i == 200) {
			ret = -ETIMEDOUT;
			continue;
		}
		for (i = 0; i < rg_tc_count(index); i++) {
			(void)readl(tc + 0x90 + 4 * i);
			writel(0, tc + 0x54 + 4 * i);
		}
		writel(0, tc + 0x38);
		writel(0, tc + 0x04);
		writel(0, tc + 0x08);
		writel(0x03020100, tc + 0x40);
		writel(0, tc + 0x48);
disable_clock:
		writel(0, tc + 0xe4);
		if (readl(tc + 0xe4))
			ret = -EIO;
	}
	return ret;
}

static inline int rg_tc_start(void __iomem **banks, const struct rg_lvts_cal *cal,
			      struct rg_tc_owned *owned)
{
	static const unsigned commands[] = {
		0xc1030300, 0xc10307a6, 0xc1030500, 0xc1030420,
		0xc1030a8c, 0xc1030cfc, 0xc103098d, 0xc10308f1,
		0xc1030e01, /* auto-RCK */
	};
	unsigned i, j;

	if (owned->clocked || cal->golden < 38 || cal->golden > 60)
		return -EINVAL;
	for (i = 0; i < RG_LVTS_CHANNELS; i++)
		if (!cal->r[i] || cal->r[i] >= 0xffff)
			return -EINVAL;
	for (i = 0; i < 3; i++)
		if (rg_tc_idle(rg_tc(banks, i), i))
			return -EBUSY;
	for (i = 0; i < 3; i++) {
		void __iomem *tc = rg_tc(banks, i);

		if (rg_tc_idle(tc, i))
			return -EBUSY;
		owned->clocked = i + 1;
		writel(1, tc + 0xe4);
		if (readl(tc + 0xe4) != 1)
			return -EIO;
		for (j = 0; j < 200; j++) {
			if (!(readl(tc + 0x3c) & 0x481) &&
			    !(readl(tc + 0x50) & 0x01000000))
				break;
			usleep_range(100, 200);
		}
		if (j == 200)
			return -ETIMEDOUT;
		owned->started = i + 1;
		writel(0x200, tc);
		for (j = 0; j < rg_tc_count(i); j++)
			(void)readl(tc + 0x90 + 4*j);
		rg_tc_command(tc, 0xc103ffff);
		rg_tc_command(tc, 0xc502fc00);
		if ((readl(tc + 0x4c) & 0xff) != 0x81 + i)
			return -ENODEV;
	}
	for (i = 0; i < 3; i++) {
		void __iomem *tc = rg_tc(banks, i);

		for (j = 0; j < ARRAY_SIZE(commands); j++)
			rg_tc_command(tc, commands[j]);
		for (j = 0; j < rg_tc_count(i); j++) {
			writel(cal->r[4*i+j], tc + 0x54 + 4*j);
			if (readl(tc + 0x54 + 4*j) != cal->r[4*i+j])
				return -EIO;
		}
		writel(0x200, tc);
		if (readl(tc + 0x3c) & 0x481)
			return -EBUSY;
		rg_tc_command(tc, 0xc10306b8);
		writel(0x13121110, tc + 0x40);
		writel(0x300, tc + 0x48);
		writel((79u << 20) | 12, tc + 4);
		writel((1u << 16) | 1, tc + 8);
		udelay(1);
		writel(0x492, tc + 0x38);
	}
	for (i = 0; i < 3; i++)
		writel(0x200 | ((1u << rg_tc_count(i)) - 1), rg_tc(banks, i));
	return 0;
}
#endif
