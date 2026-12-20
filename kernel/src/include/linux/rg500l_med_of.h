/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_MED_OF_H
#define RG500L_MED_OF_H

#include <linux/of.h>
#include "rg500l_med.h"

/* Pin offsets are cumulative in the vendor mailbox. A second user of
 * mailbox 2 or a second definition of one of its IPIs changes the ABI. */
static inline bool rg_med_pins(struct device_node *node, bool tx)
{
	const char *name = tx ? "send_table" : "recv_table";
	int n = of_property_count_u32_elems(node, name);
	unsigned int width = tx ? 3 : 4, seen = 0, ready = 0;
	u32 id, mbox, words, option;
	int i;

	if (n <= 0 || n % width)
		return false;
	for (i = 0; i < n; i += width) {
		if (of_property_read_u32_index(node, name, i, &id) ||
		    of_property_read_u32_index(node, name, i + 1, &mbox) ||
		    of_property_read_u32_index(node, name, i + 2, &words))
			return false;
		if (id == RG_MED_FW_A || id == RG_MED_FW_B) {
			unsigned int mask = id == RG_MED_FW_A ? 1 : 2;

			if (tx || (ready & mask) || mbox != (mask == 1 ? 1 : 3) ||
			    words != 1 || of_property_read_u32_index(node, name, i + 3, &option) ||
			    option)
				return false;
			ready |= mask;
		}
		if (mbox != RG_MED_MBOX) {
			if (id >= RG_MED_READY && id <= RG_MED_STOP_REPLY)
				return false;
			continue;
		}
		if (seen >= 2 || id != (tx ? RG_MED_READY : RG_MED_RX) + 2 * seen ||
		    words != (tx ? (seen ? 1 : RG_MED_WORDS) : 2) ||
		    (!tx && (of_property_read_u32_index(node, name, i + 3, &option) || option)))
			return false;
		seen++;
	}
	return seen == 2 && (tx || ready == 3);
}

/* Dynamic reservations are assigned by memblock outside static ranges.
 * Check every tuple of every other enabled static reservation, including
 * aliases under a different name and the independent MED firmware image. */
static inline bool rg_med_disjoint(struct device_node *child, u64 start)
{
	const __be32 *p;
	int length;

	if (!of_property_present(child, "reg"))
		return true;
	p = of_get_property(child, "reg", &length);
	if (!p || length <= 0 || length % 16)
		return false;
	for (; length > 0; p += 4, length -= 16) {
		u64 base = of_read_number(p, 2), size = of_read_number(p + 2, 2);

		if (!size || size > U64_MAX - base ||
		    (base < start + RG_MED_SIZE && start < base + size))
			return false;
	}
	return true;
}

/* LK publishes a native descriptor and an ordinary big-endian FDT
 * reservation. Matching metadata never grants a mapping or ownership. */
static inline bool rg_med_read_layout(struct rg_med_layout *out)
{
	struct device_node *node = of_find_node_by_path("/medmcu@15f00000");
	struct rg_med_layout layout;
	struct device_node *reserved;
	const u8 *desc;
	int length = 0;
	unsigned int count = 0, firmware = 0;
	bool valid;
	u32 value;

	if (!node)
		return false;
	desc = of_get_property(node, RG_MED_DESC, &length);
	valid = out && of_device_is_available(node) &&
		of_device_is_compatible(node, "mediatek,medmcu") &&
		of_property_count_u32_elems(node, "scp_sramSize") == 1 &&
		!of_property_read_u32(node, "scp_sramSize", &value) && value == RG_MED_SRAM &&
		of_property_count_u32_elems(node, "mbox_count") == 1 &&
		!of_property_read_u32(node, "mbox_count", &value) && value == 5 &&
		rg_med_pins(node, true) && rg_med_pins(node, false) &&
		rg_med_layout(desc, length, &layout);
	of_node_put(node);
	if (!valid)
		return false;
	reserved = of_find_node_by_path("/reserved-memory");
	if (!reserved)
		return false;
	valid = of_device_is_available(reserved) &&
		!of_property_read_u32(reserved, "#address-cells", &value) && value == 2 &&
		!of_property_read_u32(reserved, "#size-cells", &value) && value == 2 &&
		of_find_property(reserved, "ranges", &length) && length == 0;
	for_each_available_child_of_node_scoped(reserved, child) {
		const char *label = strstr(child->name, "-lk_medmcu_reserved");
		bool queues = label && !strcmp(label, "-lk_medmcu_reserved_desc");
		u64 reg[2];

		if (!queues && !rg_med_disjoint(child, layout.block[0].base))
			valid = false;
		if (!label)
			continue;
		if (strncmp(child->name, "mblock-", 7) || label <= child->name + 7 ||
		    strspn(child->name + 7, "0123456789") != label - child->name - 7 ||
		    !of_find_property(child, "no-map", &length) || length != 0 ||
		    of_property_present(child, "reusable") ||
		    of_property_count_u32_elems(child, "reg") != 4 ||
		    of_property_read_u64_array(child, "reg", reg, 2)) {
			valid = false;
			continue;
		}
		if (queues) {
			count++;
			if (reg[0] != layout.block[0].base || reg[1] != RG_MED_SIZE)
				valid = false;
		} else {
			firmware++;
			if (strcmp(label, "-lk_medmcu_reserved") || !reg[0] || reg[1] != 0x40000)
				valid = false;
		}
	}
	of_node_put(reserved);
	if (!valid || count != 1 || firmware != 1)
		return false;
	*out = layout;
	return true;
}
#endif
