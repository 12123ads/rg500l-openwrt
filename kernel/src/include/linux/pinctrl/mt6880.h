/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef __LINUX_PINCTRL_MT6880_H
#define __LINUX_PINCTRL_MT6880_H

#include <linux/errno.h>
#include <linux/kconfig.h>

struct device;
struct device_link;

#if IS_REACHABLE(CONFIG_PINCTRL_MT6880)
int mt6880_pinctrl_select_pcie_rc(struct device *consumer, struct device_link **pins);
#else
static inline int mt6880_pinctrl_select_pcie_rc(struct device *consumer, struct device_link **pins)
{
	return -ENODEV;
}
#endif

#endif
