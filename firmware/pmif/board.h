/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_LAB_BOARD_H
#define RG500L_LAB_BOARD_H

#include <linux/of.h>
#ifdef MODULE
#include "identity.h"
#endif

static inline int rg_check_board(void)
{
	struct device_node *chosen;
#ifdef MODULE
	const char *digest, *action;
#else
	const char *action;
#endif
	int err;

	if (!of_device_is_compatible(of_root, "cyber,rg500l-eu-aa"))
		return -ENODEV;
	chosen = of_find_node_by_path("/chosen");
	if (!chosen)
		return -ENODEV;
#ifdef MODULE
	/* External modules must identify the exact Image they were built against. */
	err = of_property_read_string(chosen, "rg500l,kernel-sha256", &digest);
	if (!err)
		err = of_property_read_string(chosen, "rg500l,action", &action);
	if (!err && (strcmp(digest, RG_KERNEL_SHA256) || strcmp(action, RG_KERNEL_ACTION)))
		err = -ENODEV;
#else
	err = of_property_read_string(chosen, "rg500l,action", &action);
	if (!err && strcmp(action, RG_KERNEL_ACTION))
		err = -ENODEV;
#endif
	of_node_put(chosen);
	return err;
}
#endif
