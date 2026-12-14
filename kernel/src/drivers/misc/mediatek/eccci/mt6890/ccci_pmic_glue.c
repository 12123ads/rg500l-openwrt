// SPDX-License-Identifier: GPL-2.0
/*
 * PMIC glue for MT6890 CCCI bring-up on mainline 6.12.
 *
 * On stock firmware these VModem1 buck helpers come from MediaTek's MT6330
 * PMIC driver stack (MFD + pmic_wrap, not part of this port). The upstream
 * vendor tree ships exactly these __weak no-op stubs as a fallback (see the
 * commented block in md_sys1_platform.c); the rail is left in the state the
 * bootloader (LK/SCP) configured it, which is powered for the modem.
 * Replace this file if/when the MT6330 PMIC stack is ported.
 */

#include <linux/printk.h>

void __weak vmd1_pmic_setting_on(void)
{
	pr_notice("ccci: vmd1_pmic_setting_on: PMIC stack not ported, no-op\n");
}

void __weak vmd1_pmic_setting_off(void)
{
	pr_notice("ccci: vmd1_pmic_setting_off: PMIC stack not ported, no-op\n");
}
