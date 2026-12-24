/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef RG500L_THERMAL_H
#define RG500L_THERMAL_H

#include <linux/init.h>

/* Register the CPU domain after firmware accepts the board's DVFSRC START. */
int __init rg500l_cpufreq_register(void);

#endif
