/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_PMIF_SNAPSHOT_H
#define RG500L_PMIF_SNAPSHOT_H

#include <linux/errno.h>

/* The two CID bytes, RTC status and counters, NTC trims and existing ADC results.
 * Conversion requests, write triggers and regulator controls stay inaccessible. */
#define RG_RTC_BBPU  0x588
#define RG_RTC_WRTGR (RG_RTC_BBPU + 0x3a)
#define RG_RTC_FIRST 0x592
#define RG_RTC_LAST  0x59e
#define RG_RTC_PROT  0x50d
#define RG_MT6330    4
/* MT6330 AUXADC probe's final two control bits. Read only. Do not
 * include the vendor protection-key pair or any conversion strobe. */
#define RG_ADC_INIT  0x0fa8
#define RG_BATADC    0x10b0
#define RG_CHIP      0x1090
#define RG_VCORE     0x10c4
#define RG_VPROC     0x10c6
#define RG_VGPU      0x10c8
#define RG_NTC_TRIM  0x11f8
#define RG_NTC_LOW   0x11d2
#define RG_NTC_HIGH  0x11d4

/* Same integer scale and validity limits as firmware.pmif.adc.decode().
 * Ready says nothing about the age of a conversion. */
static inline int rg_adc_mv(unsigned reg, unsigned word, unsigned *mv)
{
	unsigned bits, scale, mask, code, value;

	switch (reg) {
	case RG_BATADC:
		bits = 15;
		scale = 3;
		break;
	case RG_CHIP:
	case RG_VCORE:
	case RG_VPROC:
	case RG_VGPU:
		bits = 12;
		scale = 1;
		break;
	default:
		return -EACCES;
	}
	if (word > 0xffff || !(word & 0x8000))
		return -EAGAIN;
	mask = (1U << bits) - 1;
	code = word & mask;
	if (!code || code == mask)
		return -ENODATA;
	value = (code * 1800 * scale) >> bits;
	if (reg == RG_BATADC ? value < 2500 || value > 5400 : !value || value >= 1800)
		return -ERANGE;
	*mv = value;
	return 0;
}

/* Only the linear DA selectors and enable bits used by the matched
 * mt6330_get_voltage() and mt6330_is_enabled(). No control addresses. */
struct rg_rail {
	const char *node;
	unsigned selector, enable, bit, base_uv;
};

static const struct rg_rail rg_rails[] = {
	{ "buck_vcore", 0x149e, 0x1a0, 0, 400000 },
	{ "buck_vmd11", 0x151e, 0x1a0, 1, 400000 },
	{ "buck_vmd12", 0x159e, 0x1a0, 2, 400000 },
	{ "buck_vsram_md", 0x161e, 0x1a0, 3, 400000 },
	{ "buck_vrfdig", 0x169e, 0x1a0, 4, 400000 },
	{ "ldo_vsram_proc", 0x1d8f, 0x1a3, 4, 500000 },
	{ "ldo_vsram_core", 0x1da7, 0x1a3, 5, 500000 },
	{ "ldo_vsram_rfdig", 0x1e0f, 0x1a3, 6, 500000 },
};

static inline int rg_byte_reg(unsigned reg)
{
	unsigned i;

	for (i = 0; i < sizeof(rg_rails) / sizeof(rg_rails[0]); i++)
		if (reg == rg_rails[i].selector || reg == rg_rails[i].enable)
			return 1;
	return reg == 0xa || reg == 0xb || reg == RG_RTC_PROT || reg == RG_ADC_INIT ||
	       reg == RG_NTC_TRIM || reg == RG_NTC_LOW || reg == RG_NTC_HIGH;
}

static inline int rg_read_request(unsigned sid, unsigned addr, unsigned len,
                                  unsigned *request)
{
	if (sid != RG_MT6330)
		return -ENODEV;
	if (rg_byte_reg(addr)) {
		if (len != 1)
			return -EINVAL;
	} else if (addr == RG_RTC_BBPU || addr == RG_BATADC || addr == RG_CHIP || addr == RG_VCORE ||
		   addr == RG_VPROC || addr == RG_VGPU) {
		if (len != 2)
			return -EINVAL;
	} else if (addr < RG_RTC_FIRST || addr > RG_RTC_LAST || (addr & 1) || len != 2) {
		return -EACCES;
	}
	*request = (3U << 30) | (sid << 24) | ((len - 1) << 16) | addr;
	return 0;
}

typedef int (*rg_fetch_fn)(void *context, unsigned reg, unsigned *value);

/* A ready word may have been latched since boot. Observe a new ready
 * edge within this read, without initiating or acknowledging a conversion. */
static inline int rg_adc_fresh(void *context, rg_fetch_fn fetch, unsigned reg,
			       unsigned *mv)
{
	unsigned i, word;
	int err, waiting = 0;

	for (i = 0; i < 8; i++) {
		err = fetch(context, reg, &word);
		if (err)
			return err;
		if (!(word & 0x8000))
			waiting = 1;
		else if (waiting)
			return rg_adc_mv(reg, word, mv);
	}
	return -EAGAIN;
}

/* atag,devinfo holds the LE count followed by 200 logical words. Words
 * 12..15 are the same unit ID used by the resident firmware manager. */
static inline int rg_pmic_unit_cell(const unsigned char *tag, unsigned long len,
				    const unsigned char *record, unsigned long size,
				    const unsigned char **cell)
{
	if (len != 804 || size != 28 || tag[0] != 200 || tag[1] || tag[2] || tag[3])
		return -EINVAL;
	for (unsigned i = 0; i < 16; i++)
		if (record[i] != tag[52 + i])
			return -ENODEV;
	*cell = record + 16;
	return 0;
}

struct rg_pmic_cal {
	int base_mc, divisor;
};

/* Same t_e_data1 layout, signed trim and truncation as firmware.pmif.adc.
 * Each rail has a different reference code. Never substitute another rail. */
static inline int rg_pmic_parse(const unsigned char *cell, unsigned long len,
				unsigned id, struct rg_pmic_cal *cal)
{
	unsigned vts, mv, golden;
	int slope, factor;

	if (len != 12 || id >= 4)
		return -EINVAL;
	golden = cell[1] & 63;
	if (!(cell[1] & 0x40) || golden < 38 || golden > 60)
		return -ENODATA;
	vts = cell[3 + 2 * id] | ((cell[4 + 2 * id] & 31) << 8);
	mv = (vts * 1800) >> 12;
	if (!mv || vts >= 4095)
		return -ENODATA;
	slope = cell[2] & 1 ? (cell[2] >> 1) & 63 : 0;
	if (cell[2] & 0x80)
		slope = -slope;
	factor = id ? 1863 : 1681;
	cal->base_mc = golden * 500 + (int)mv * 1000000 / (factor + 10 * slope);
	cal->divisor = factor + slope;
	return 0;
}

static inline int rg_pmic_temp(const struct rg_pmic_cal *cal, unsigned mv, int *temp)
{
	int value;

	if (!mv || mv >= 1800 || cal->divisor <= 0)
		return -ENODATA;
	value = cal->base_mc - (int)mv * 1000000 / cal->divisor;
	if (value < -40000 || value > 150000)
		return -ERANGE;
	*temp = value;
	return 0;
}

static inline int rg_ntc_trim(void *context, rg_fetch_fn fetch, unsigned trim[3])
{
	const unsigned regs[] = { RG_NTC_TRIM, RG_NTC_LOW, RG_NTC_HIGH };
	unsigned i;
	int err;

	for (i = 0; i < 3; i++) {
		err = fetch(context, regs[i], &trim[i]);
		if (err)
			return err;
	}
	if (!(trim[0] | trim[1] | trim[2]) || (trim[0] & trim[1] & trim[2]) == 255)
		return -ENODATA;
	return 0;
}

static inline int rg_chip(void *context, rg_fetch_fn fetch, unsigned *revision)
{
	unsigned high, low;
	int err;

	/* The board's Preloader reads the version at 0xa first. The adjacent
	 * high byte distinguishes the family. Report both even on mismatch. */
	err = fetch(context, 0xa, &low);
	if (err)
		return err;
	err = fetch(context, 0xb, &high);
	if (err)
		return err;
	*revision = (high << 8) | low;
	if (high != 0x30)
		return -ENODEV;
	if (low == 0x10 || low == 0x20)
		return 0;
	if (low != 0x30)
		return -ENODEV;

	/* The AA board also reports ES 0x30. Confirm the equal bytes in
	 * reverse order before allowing any read beyond the ID pair. */
	err = fetch(context, 0xb, &high);
	if (err)
		return err;
	err = fetch(context, 0xa, &low);
	if (err)
		return err;
	return high == 0x30 && low == 0x30 ? 0 : -EAGAIN;
}

/* Bracket the selector with the rail's enable status. A disabled rail
 * has no live voltage to report. Return a set point, never an ADC value. */
static inline int rg_rail_read(void *context, rg_fetch_fn fetch,
			       const struct rg_rail *rail, unsigned *uv)
{
	unsigned first, last, selector;
	int err;

	err = fetch(context, rail->enable, &first);
	if (err)
		return err;
	if (!(first & (1U << rail->bit))) {
		*uv = 0;
		return 0;
	}
	err = fetch(context, rail->selector, &selector);
	if (err)
		return err;
	err = fetch(context, rail->enable, &last);
	if (err)
		return err;
	if ((first ^ last) & (1U << rail->bit))
		return -EAGAIN;
	if (selector == 0xff)
		return -ENODATA;
	*uv = rail->base_uv + (selector & 127) * 6250;
	return 0;
}

struct rg_calendar {
	unsigned year, month, day, hour, minute, second;
};

static inline int rg_day_valid(unsigned year, unsigned month, unsigned day)
{
	static const unsigned char days[] = { 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31 };

	if (year < 1970 || year > 2095 || !month || month > 12 || !day)
		return 0;
	/* The only century boundary in the hardware range is 2000. */
	return day <= days[month - 1] + (unsigned)(month == 2 && !(year % 4));
}

/* The read path requires the original read mode. One bounded retry handles
 * rollover; a failed read cannot provide a calendar. */
static inline int rg_calendar_read(void *context, rg_fetch_fn fetch,
                                   struct rg_calendar *result)
{
	unsigned v[7], last, lock, attempt, i;
	int err;

	/* Check protection before the first pass and after each pass. */
	err = fetch(context, RG_RTC_PROT, &lock);
	if (err)
		return err;
	if (lock == 0xff || !(lock & 1))
		return -EACCES;

	for (attempt = 0; attempt < 2; attempt++) {
		for (i = 0; i < 7; i++) {
			err = fetch(context, RG_RTC_FIRST + 2 * i, &v[i]);
			if (err)
				return err;
			/* Masking an all-ones read could produce year 2095. */
			if (v[i] == 0xffff)
				return -ENODATA;
		}
		err = fetch(context, RG_RTC_FIRST, &last);
		if (err)
			return err;
		if (last == 0xffff)
			return -ENODATA;
		err = fetch(context, RG_RTC_PROT, &lock);
		if (err)
			return err;
		if (lock == 0xff || !(lock & 1))
			return -EACCES;
		if ((v[0] & 63) != (last & 63))
			continue;
		if ((v[0] & 63) > 59 || (v[1] & 63) > 59 || (v[2] & 31) > 23 ||
		    !rg_day_valid(1968 + (v[6] & 127), v[5] & 15, v[3] & 31))
			return -ENODATA;
		*result = (struct rg_calendar) {
			.year = 1968 + (v[6] & 127), .month = v[5] & 15,
			.day = v[3] & 31, .hour = v[2] & 31,
			.minute = v[1] & 63, .second = v[0] & 63,
		};
		return 0;
	}
	return -EAGAIN;
}
/* The 013424 MFD resource is 0x588..0x5c4; this compatible's match_data
 * selects WRTGR +0x3a. An uninterrupted normal write leaves 0x50d bit 0
 * back in read mode. The store callback delays after WRTGR like the vendor. */
typedef int (*rg_rtc_store_fn)(void *, unsigned, unsigned);

static inline int rg_calendar_stage(void *ctx, rg_fetch_fn fetch, rg_rtc_store_fn store,
				    const struct rg_calendar *c, int *started)
{
	unsigned mode, observed, busy, weekday, values[7], i;
	int err;

	*started = 0;
	if (!rg_day_valid(c->year, c->month, c->day) ||
	    c->hour > 23 || c->minute > 59 || c->second > 59)
		return -EINVAL;
	err = fetch(ctx, RG_RTC_PROT, &mode);
	if (err)
		return err;
	if (mode >= 0xff || !(mode & 1))
		return -EACCES;
	err = fetch(ctx, RG_RTC_BBPU, &busy);
	if (err)
		return err;
	if (busy == 0xffff || (busy & 64))
		return -EBUSY;
	/* The factory does not supply a weekday. Preserve its entire RTC word. */
	err = fetch(ctx, RG_RTC_FIRST + 8, &weekday);
	if (err)
		return err;
	if (weekday == 0xffff)
		return -ENODATA;
	values[0] = c->second;
	values[1] = c->minute;
	values[2] = c->hour;
	values[3] = c->day;
	values[4] = weekday;
	values[5] = c->month;
	values[6] = c->year - 1968;
	*started = 1;
	err = store(ctx, RG_RTC_PROT, mode & ~1U);
	if (!err)
		err = fetch(ctx, RG_RTC_PROT, &observed);
	if (err || observed != (mode & ~1U))
		return err ? err : -EIO;
	for (i = 0; i < 7; i++) {
		err = store(ctx, RG_RTC_FIRST + 2 * i, values[i]);
		if (err)
			return err;
	}
	err = fetch(ctx, RG_RTC_PROT, &observed);
	if (err || observed != (mode & ~1U))
		return err ? err : -EIO;
	err = store(ctx, RG_RTC_WRTGR, 1);
	if (!err)
		err = fetch(ctx, RG_RTC_PROT, &observed);
	if (err || observed != (mode & ~1U))
		return err ? err : -EIO;
	err = store(ctx, RG_RTC_PROT, observed | 1);
	if (!err)
		err = fetch(ctx, RG_RTC_PROT, &observed);
	return err ? err : observed == mode ? 0 : -EIO;
}
#endif
