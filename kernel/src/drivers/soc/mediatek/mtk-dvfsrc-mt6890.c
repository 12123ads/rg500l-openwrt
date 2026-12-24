// SPDX-License-Identifier: GPL-2.0
/*
 * MT6890 DVFSRC (Vcore DVFS resource collector): start Vcore DVFS the way the vendor kernel does
 * (vendor drivers/soc/mediatek/mtk-dvfsrc.c probe + mtk-dvfsrc-start.c), nothing more.
 *
 * Why it is needed: until the SPM firmware runs in DVFS mode, it does not take over the NETSYS clock muxes
 * (netsys, medsys, netsys_med_mcu, netsys_wed_mcu, netsys_2x). They then stay on the 26 MHz crystal and the
 * Ethernet frame engine cannot work (RX truncated, TX aborted). Sequence:
 *   1. ATF VCOREFS_CONTROL cmd INIT: SPM firmware from boot mode (Vcore DVS/DFS disabled) to DVFS mode
 *   2. the vendor MT6890 DVFSRC programme (dvfsrc_init_mt6880 with the mt6890 branch; stock registers match it)
 *   3. ATF VCOREFS_CONTROL cmd START at late_initcall_sync (vendor mtk-dvfsrc-start)
 *   4. a software Vcore level request (DVFSRC_SW_REQ bits 6:4), "mediatek,vcore-level" (stock runs with 2)
 */
#include <linux/arm-smccc.h>
#include <linux/array_size.h>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/mod_devicetable.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#ifdef CONFIG_RG500L_THERMAL
#include "rg500l-thermal.h"
#endif

#define MTK_SIP_VCOREFS_CONTROL		0xC2000506
#define VCOREFS_CMD_INIT		0
#define VCOREFS_CMD_START		1

#define DVFSRC_BASIC_CONTROL		0x000
#define DVFSRC_SW_REQ			0x00c
#define DVFSRC_LEVEL			0xd44

/* vendor dvfsrc_init_mt6880(), mt6890 branch, resolved through mt6873_regs */
static const u32 mt6890_dvfsrc_init[][2] = {
	{ 0x100, 0x50436053 },	/* DVFSRC_LEVEL_LABEL_0_1 */
	{ 0x104, 0x40335042 },	/* DVFSRC_LEVEL_LABEL_2_3 */
	{ 0x108, 0x40314032 },	/* DVFSRC_LEVEL_LABEL_4_5 */
	{ 0x10c, 0x30223023 },	/* DVFSRC_LEVEL_LABEL_6_7 */
	{ 0x110, 0x20133021 },	/* DVFSRC_LEVEL_LABEL_8_9 */
	{ 0x114, 0x20112012 },	/* DVFSRC_LEVEL_LABEL_10_11 */
	{ 0x118, 0x10032010 },	/* DVFSRC_LEVEL_LABEL_12_13 */
	{ 0x11c, 0x10011002 },	/* DVFSRC_LEVEL_LABEL_14_15 */
	{ 0xd4c, 0x00131000 },	/* DVFSRC_LEVEL_LABEL_16_17 */
	{ 0xd50, 0x00110012 },	/* DVFSRC_LEVEL_LABEL_18_19 */
	{ 0xd54, 0x00000010 },	/* DVFSRC_LEVEL_LABEL_20_21 */
	{ 0xa00, 0x00004321 },	/* DVFSRC_DDR_REQUEST */
	{ 0xa08, 0x00000065 },	/* DVFSRC_DDR_REQUEST3 */
	{ 0x294, 0x00000004 },	/* DVFSRC_HRT_BW_BASE */
	{ 0xa60, 0x0000001E },	/* DVFSRC_HRT_REQ_UNIT */
	{ 0xd38, 0x18A618A6 },	/* DVFSRC_HRT_HIGH_3 */
	{ 0xac8, 0x18A61183 },	/* DVFSRC_HRT_HIGH_2 */
	{ 0xacc, 0x0D690B80 },	/* DVFSRC_HRT_HIGH_1 */
	{ 0xad0, 0x070804B0 },	/* DVFSRC_HRT_HIGH */
	{ 0xd3c, 0x18A518A5 },	/* DVFSRC_HRT_LOW_3 */
	{ 0xad4, 0x18A51182 },	/* DVFSRC_HRT_LOW_2 */
	{ 0xad8, 0x0D680B7F },	/* DVFSRC_HRT_LOW_1 */
	{ 0xadc, 0x070704AF },	/* DVFSRC_HRT_LOW */
	{ 0xac4, 0x66654321 },	/* DVFSRC_HRT_REQUEST */
	{ 0x280, 0x0011007C },	/* DVFSRC_QOS_EN */
	{ 0xa34, 0x00000019 },	/* DVFSRC_DDR_QOS0 */
	{ 0xa38, 0x00000026 },	/* DVFSRC_DDR_QOS1 */
	{ 0xa3c, 0x00000033 },	/* DVFSRC_DDR_QOS2 */
	{ 0xa40, 0x0000003B },	/* DVFSRC_DDR_QOS3 */
	{ 0xa44, 0x0000004C },	/* DVFSRC_DDR_QOS4 */
	{ 0xd18, 0x00000066 },	/* DVFSRC_DDR_QOS5 */
	{ 0xd1c, 0x00000066 },	/* DVFSRC_DDR_QOS6 */
	{ 0xa10, 0x54321000 },	/* DVFSRC_DDR_REQUEST5 */
	{ 0xa18, 0x66000000 },	/* DVFSRC_DDR_REQUEST7 */
	{ 0x310, 0x00000006 },	/* DVFSRC_BASIC_CONTROL_3 */
	{ 0x314, 0x00001965 },	/* DVFSRC_DEBOUNCE_TIME */
	{ 0x30c, 0x00000040 },	/* DVFSRC_MD_LATENCY_IMPROVE */
	{ 0xae0, 0x66543210 },	/* DVFSRC_DDR_ADD_REQUEST */
	{ 0x308, 0x4C2D0000 },	/* DVFSRC_EMI_MON_DEBOUNCE_TIME */
	{ 0x318, 0x000EE000 },	/* DVFSRC_LEVEL_MASK */
	{ 0xa64, 0x000D20D2 },	/* DVSFRC_HRT_REQ_MD_URG */
	{ 0xa68, 0x00200802 },	/* DVFSRC_HRT_REQ_MD_BW_0 */
	{ 0xa6c, 0x00200802 },	/* DVFSRC_HRT_REQ_MD_BW_1 */
	{ 0xa70, 0x00200800 },	/* DVFSRC_HRT_REQ_MD_BW_2 */
	{ 0xa74, 0x00400802 },	/* DVFSRC_HRT_REQ_MD_BW_3 */
	{ 0xa78, 0x00601404 },	/* DVFSRC_HRT_REQ_MD_BW_4 */
	{ 0xa7c, 0x00D02C09 },	/* DVFSRC_HRT_REQ_MD_BW_5 */
	{ 0xa80, 0x00000012 },	/* DVFSRC_HRT_REQ_MD_BW_6 */
	{ 0xa84, 0x00000024 },	/* DVFSRC_HRT_REQ_MD_BW_7 */
	{ 0xaa8, 0x00000000 },	/* DVFSRC_HRT_REQ_MD_BW_8 */
	{ 0xaac, 0x00000000 },	/* DVFSRC_HRT_REQ_MD_BW_9 */
	{ 0xab0, 0x00034800 },	/* DVFSRC_HRT_REQ_MD_BW_10 */
	{ 0xa88, 0x04B12C4B },	/* DVFSRC_HRT1_REQ_MD_BW_0 */
	{ 0xa8c, 0x04B12C4B },	/* DVFSRC_HRT1_REQ_MD_BW_1 */
	{ 0xa90, 0x04B12C00 },	/* DVFSRC_HRT1_REQ_MD_BW_2 */
	{ 0xa94, 0x04B12C4B },	/* DVFSRC_HRT1_REQ_MD_BW_3 */
	{ 0xa98, 0x04B12C4B },	/* DVFSRC_HRT1_REQ_MD_BW_4 */
	{ 0xa9c, 0x04B12C4B },	/* DVFSRC_HRT1_REQ_MD_BW_5 */
	{ 0xaa0, 0x0000004B },	/* DVFSRC_HRT1_REQ_MD_BW_6 */
	{ 0xaa4, 0x0000005C },	/* DVFSRC_HRT1_REQ_MD_BW_7 */
	{ 0xab4, 0x00000000 },	/* DVFSRC_HRT1_REQ_MD_BW_8 */
	{ 0xab8, 0x00000000 },	/* DVFSRC_HRT1_REQ_MD_BW_9 */
	{ 0xabc, 0x00034800 },	/* DVFSRC_HRT1_REQ_MD_BW_10 */
	{ 0x534, 0x44444440 },	/* DVFSRC_95MD_SCEN_BW0_T */
	{ 0x538, 0x22244444 },	/* DVFSRC_95MD_SCEN_BW1_T */
	{ 0x53c, 0x00400444 },	/* DVFSRC_95MD_SCEN_BW2_T */
	{ 0x540, 0x60000000 },	/* DVFSRC_95MD_SCEN_BW3_T */
	{ 0x524, 0x22222220 },	/* DVFSRC_95MD_SCEN_BW0 */
	{ 0x528, 0x00022222 },	/* DVFSRC_95MD_SCEN_BW1 */
	{ 0x52c, 0x00200222 },	/* DVFSRC_95MD_SCEN_BW2 */
	{ 0x530, 0x60000000 },	/* DVFSRC_95MD_SCEN_BW3 */
	{ 0x544, 0x00000006 },	/* DVFSRC_95MD_SCEN_BW4 */
	{ 0x0e4, 0x00010A29 },	/* DVFSRC_VCORE_USER_REQ */
	{ 0x0e8, 0x00010A29 },	/* DVFSRC_BW_USER_REQ */
	{ 0x0f8, 0x00000015 },	/* DVFSRC_TIMEOUT_NEXTREQ */
	{ 0x614, 0x00000001 },	/* DVFSRC_RSRV_5 */
	{ 0x0c8, 0x00000002 },	/* DVFSRC_INT_EN */
	{ 0xd6c, 0x00000001 },	/* DVFSRC_CURRENT_FORCE */
	{ 0x000, 0x4290444B },	/* DVFSRC_BASIC_CONTROL */
	{ 0x000, 0x4290054B },	/* DVFSRC_BASIC_CONTROL */
	{ 0xd6c, 0x00000000 },	/* DVFSRC_CURRENT_FORCE */
};

static void __iomem *dvfsrc_base;
static bool dvfsrc_inited;

static int mt6890_dvfsrc_probe(struct platform_device *pdev)
{
	struct arm_smccc_res r;
	unsigned int i;
	u32 level;

	if (dvfsrc_inited)
		return -EBUSY;
	if (of_property_count_u32_elems(pdev->dev.of_node, "mediatek,vcore-level") != 1 ||
	    of_property_read_u32(pdev->dev.of_node, "mediatek,vcore-level", &level) ||
	    level != 2)
		return dev_err_probe(&pdev->dev, -EINVAL, "unsupported board Vcore request\n");

	dvfsrc_base = devm_platform_ioremap_resource(pdev, 0);
	if (IS_ERR(dvfsrc_base))
		return PTR_ERR(dvfsrc_base);

	arm_smccc_smc(MTK_SIP_VCOREFS_CONTROL, VCOREFS_CMD_INIT, 0, 0, 0, 0, 0, 0, &r);
	if (r.a0) {
		dev_err(&pdev->dev, "ATF Vcore DVFS init failed (%lx): NETSYS clocks stay at 26 MHz\n", r.a0);
		return -ENODEV;
	}
	for (i = 0; i < ARRAY_SIZE(mt6890_dvfsrc_init); i++)
		writel(mt6890_dvfsrc_init[i][1], dvfsrc_base + mt6890_dvfsrc_init[i][0]);
	dvfsrc_inited = true;
	dev_info(&pdev->dev, "Vcore DVFS initialised (DVFSRC control %08x)\n", readl(dvfsrc_base + DVFSRC_BASIC_CONTROL));
	return 0;
}

static int __init mt6890_dvfsrc_start(void)
{
	struct arm_smccc_res r;

	if (!dvfsrc_inited)
		return 0;
	arm_smccc_smc(MTK_SIP_VCOREFS_CONTROL, VCOREFS_CMD_START, 0, 0, 0, 0, 0, 0, &r);
	if (r.a0) {
		pr_err("mt6890-dvfsrc: ATF START failed (%lx), SW_REQ unchanged\n", r.a0);
		return -EIO;
	}
	writel((readl(dvfsrc_base + DVFSRC_SW_REQ) & ~(0x7 << 4)) | (2U << 4),
	       dvfsrc_base + DVFSRC_SW_REQ);
	if (((readl(dvfsrc_base + DVFSRC_SW_REQ) >> 4) & 7) != 2) {
		pr_err("mt6890-dvfsrc: SW_REQ readback mismatch\n");
		return -EIO;
	}
	pr_info("mt6890-dvfsrc: INIT=0 START=0 SW_REQ=2 LEVEL_RAW=%08x\n",
		readl(dvfsrc_base + DVFSRC_LEVEL));
#ifdef CONFIG_RG500L_THERMAL
	return rg500l_cpufreq_register();
#else
	return 0;
#endif
}
late_initcall_sync(mt6890_dvfsrc_start);

static const struct of_device_id mt6890_dvfsrc_of_match[] = {
	{ .compatible = "mediatek,mt6890-dvfsrc" },
	{ }
};

static struct platform_driver mt6890_dvfsrc_driver = {
	.probe = mt6890_dvfsrc_probe,
	.driver = {
		.name = "mt6890-dvfsrc",
		.of_match_table = mt6890_dvfsrc_of_match,
		.suppress_bind_attrs = true,
	},
};
builtin_platform_driver(mt6890_dvfsrc_driver);
