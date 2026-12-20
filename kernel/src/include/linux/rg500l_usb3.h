/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_RG500L_USB3_H
#define _LINUX_RG500L_USB3_H

/* The boot tag stores 200 little endian logical devinfo words after
 * a u32 count. u3data is at byte 0x9c in the logical array. */
struct rg_u3_trim {
	unsigned int intr, rx, tx;
};

static inline int rg_u3_decode(const unsigned char *tag, unsigned int len,
			       struct rg_u3_trim *out)
{
	struct rg_u3_trim trim;
	const unsigned char *data;

	if (!tag || !out || len != 804 || tag[0] != 200 || tag[1] || tag[2] || tag[3])
		return 0;
	data = tag + 4 + 0x9c;
	trim.intr = data[1] & 31;
	trim.rx = data[0] & 15;
	trim.tx = data[0] >> 4;
	/* Never force an empty, incomplete or fully erased calibration. */
	if (!trim.intr || !trim.rx || !trim.tx ||
	    (trim.intr == 31 && trim.rx == 15 && trim.tx == 15))
		return 0;
	*out = trim;
	return 1;
}

#endif
