// SPDX-License-Identifier: GPL-2.0
/*
 * Copyright (C) 2019 MediaTek Inc.
 */

#include "ccci_core.h"
#include "ccci_platform.h"

#include "md_sys1_platform.h"
#include "cldma_reg.h"
#include "modem_reg_base.h"
#include "modem_secure_base.h"
#include "ap_md_reg_dump.h"

#define TAG "mcd"

#define RAnd2W(a, b, c)  ccci_write32(a, b, (ccci_read32(a, b)&c))
static unsigned int ioremap_dump_flag=1;

/*
 * This file is generated.
 * From 20190903_Colgin_MDReg_remap.xlsx
 * With ap_md_reg_dump_code_gentool.py v0.1
 * Date 2020-07-20 13:01:05.291724
 */
static void __iomem *dump_AP_MDSRC_REQ;
static void __iomem *PC_Monitor;
static void __iomem *PLL_reg_clock_control;
static void __iomem *BUS;
static void __iomem *BUSMON_;
static void __iomem *ECT;
static void __iomem *TOPSM_reg;
static void __iomem *MD_RGU_reg;
static void __iomem *OST_status;
static void __iomem *CSC_reg;
static void __iomem *USIP;

struct dump_reg_ioremap dump_reg_tab[] = {
	{&dump_AP_MDSRC_REQ,0x10006434, 0x4},
	{&PC_Monitor,0x0D11C000, 0x21B0},
	{&PLL_reg_clock_control,0x0D103800, 0x248A0},
	{&BUS,0x0D102000, 0x37140},
	{&BUSMON_,0x0D108000, 0x30F24},
	{&ECT,0x0D101100, 0xCF48},
	{&TOPSM_reg,0x0D110000, 0x8E8},
	{&MD_RGU_reg,0x0D112100, 0x25C},
	{&OST_status,0x0D111000, 0x20C},
	{&CSC_reg,0x0D113000, 0x224},
	{&USIP,0x0D104400, 0x52478}
};

void md_io_remap_internal_dump_register(struct ccci_modem *md)
{
	unsigned int i;
	for(i = 0; i < ARRAY_SIZE(dump_reg_tab); i++) {
		*dump_reg_tab[i].dump_reg = ioremap_nocache(dump_reg_tab[i].addr, dump_reg_tab[i].size);
		if (*dump_reg_tab[i].dump_reg == NULL) {
			/* ioremap fail, skip internal dump. */
			ioremap_dump_flag = 0;
			CCCI_MEM_LOG_TAG(md->index, TAG,
				"Dump MD failed to ioremap 0x%lu bytes from 0x%llu\n",
				dump_reg_tab[i].size, dump_reg_tab[i].addr);
			CCCI_MEM_LOG_TAG(md->index, TAG,
				"MD ioremap fail, skip internal dump.ioremap_dump_flag:%u\n",
				ioremap_dump_flag);
			return;
		}
	}
}

/* All register ranges start and end on word boundaries. */
static void md_dump_mmio(unsigned int md_index, void __iomem *base,
			 unsigned int len)
{
	unsigned int offset, i;

	ccci_dump_write(md_index, CCCI_DUMP_MEM_DUMP, 0, "Base:%lx\n",
			(unsigned long)base);
	for (offset = 0; offset < len; offset += 16) {
		u32 words[4] = {};

		for (i = 0; i < ARRAY_SIZE(words) && offset + i * 4 < len; i++)
			words[i] = ccci_read32(base, offset + i * 4);

		ccci_dump_write(md_index, CCCI_DUMP_MEM_DUMP, 0,
				"%03X: %08X %08X %08X %08X\n",
				offset, words[0], words[1], words[2], words[3]);
	}
}

void internal_md_dump_debug_register(unsigned int md_index)
{
	/* ioremap reg from dump_reg_tab,check ioremap result */
	if (ioremap_dump_flag == 0) {
		CCCI_MEM_LOG_TAG(md_index, TAG,
			"ioremap_dump_flag=%u, skip %s\n",
			ioremap_dump_flag, __func__);
		return;
	}

	/* module_in_order */

	/* dump_AP_MDSRC_REQ */
	/* Dump 0x1000_6434 - 0x1000_6437 */
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"md_dbg_sys: 0x%X\n", ccci_read32(dump_AP_MDSRC_REQ, 0x0));

	/* PC_Monitor */
	/* Stop PCMon */
	mdreg_write32(MD_REG_PC_MONITOR_ADDR, 0x2222); /* addr 0xD11DC00 */
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump MD PC monitor\n");
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"common: 0x0D11DC00\n");
	md_dump_mmio(md_index,
		(PC_Monitor + 0x00001C00), 0x100);
	md_dump_mmio(md_index,
		(PC_Monitor + 0x00001D00), 0x100);
	md_dump_mmio(md_index,
		(PC_Monitor + 0x00001E00), 0xB0);
	md_dump_mmio(md_index,
		(PC_Monitor + 0x00001F00), 0xB0);
	md_dump_mmio(md_index,
		(PC_Monitor + 0x00002000), 0xB0);
	md_dump_mmio(md_index,
		(PC_Monitor + 0x00002100), 0xB0);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"core0/1/2/3: [0]0x0D11C000, [1]0x0D11C700, [2]0x0D11CE00, [3]0x0D11D500\n");
	md_dump_mmio(md_index,
		(PC_Monitor + 0x00000000), 0x700);
	md_dump_mmio(md_index,
		(PC_Monitor + 0x00000700), 0x700);
	md_dump_mmio(md_index,
		(PC_Monitor + 0x00000E00), 0x700);
	md_dump_mmio(md_index,
		(PC_Monitor + 0x00001500), 0x700);
	/* Re-Start PCMon */
	mdreg_write32(MD_REG_PC_MONITOR_ADDR, 0x1111); /* addr 0xD11DC00 */

	/* PLL_reg_clock_control */
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump MD PLL\n");
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"CLKSW: [0]0x0D116000, [1]0x0D116400, [2]0x0D116F00\n");
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00012800), 0x150);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00012A00), 0x30);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00012B00), 0x10);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00012C00), 0x20);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00013700), 0x8);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"PLLMIXED:[0]0x0D114000,[1]0x0D114100,[2]0x0D114200,[3]0x0D114300,[4]0x0D114400,[5]0x0D114500,[6]0x0D114C00,[7]0x0D114D00,[8]0x0D114F00\n");
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00010800), 0xA4);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00010900), 0x44);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00010A00), 0x4);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00010B00), 0x20);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00010C00), 0xC0);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00010D00), 0x30);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00011000), 0x34);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00011400), 0x44);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00011500), 0x8);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00011700), 0x14);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"CLKCTL: [0]0x0D103800, [1]0x0D103910\n");
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00000000), 0x1C);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00000110), 0x20);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"GLOBAL CON: [0]0x0D115000, [1]0x0D115090, [2]0x0D115200, [3]0x0D115600, [4]0x0D115700, [5]0x0D115800, [6]0x0D115900, [7]0x0D115D00, [8]0x0D115F00\n");
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00011800), 0x4);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00011890), 0x80);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00011A00), 0x344);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00011E00), 0xD8);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00011F00), 0xC0);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00012000), 0x70);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00012100), 0x8);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00012500), 0x4);
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00012700), 0x8);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"AO CONFIG: [0]0x0D128098\n");
	md_dump_mmio(md_index,
		(PLL_reg_clock_control + 0x00024898), 0x8);

	/* BUS */
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump MD Bus status: [0]0x0D102000, [1]0x0D102100, [2]0x0D102600, [3]0x0D11F000, [4]0x0D139000, [5]0x0D109000, [6]0x0D128000\n");
	md_dump_mmio(md_index,
		(BUS + 0x00000000), 0x90);
	md_dump_mmio(md_index,
		(BUS + 0x00000100), 0x320);
	md_dump_mmio(md_index,
		(BUS + 0x00000600), 0x110);
	md_dump_mmio(md_index,
		(BUS + 0x0001D000), 0x70);
	md_dump_mmio(md_index,
		(BUS + 0x00037000), 0x140);
	md_dump_mmio(md_index,
		(BUS + 0x00007000), 0x330);
	md_dump_mmio(md_index,
		(BUS + 0x00026000), 0x1A0);

	/* BUSMON_ */
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump MD Bus REC: [0]0x0D138000, [1]0x0D108000\n");
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030000), 0x108);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030200), 0x1C);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030220), 0x34);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030280), 0x1C);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x000302A0), 0x34);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030400), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030500), 0x8);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030700), 0x8);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030820), 0x4C);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030900), 0x1C);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030A00), 0x1C);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030B00), 0x424);
	/* [Pre-Action] Disable bus his rec & select entry 0 */
	mdreg_write32(MD_REG_BUSMON_ADDR_0, 0x0); /* addr 0xD138408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030860), 0xC);
	/* [Pre-Action] Select entry 1 */
	mdreg_write32(MD_REG_BUSMON_ADDR_0, 0x100010); /* addr 0xD138408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030860), 0xC);
	/* [Pre-Action] Select entry 2 */
	mdreg_write32(MD_REG_BUSMON_ADDR_0, 0x200020); /* addr 0xD138408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030860), 0xC);
	/* [Pre-Action] Select entry 3 */
	mdreg_write32(MD_REG_BUSMON_ADDR_0, 0x300030); /* addr 0xD138408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030860), 0xC);
	/* [Pre-Action] Select entry 4 */
	mdreg_write32(MD_REG_BUSMON_ADDR_0, 0x400040); /* addr 0xD138408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030860), 0xC);
	/* [Pre-Action] Select entry 5 */
	mdreg_write32(MD_REG_BUSMON_ADDR_0, 0x500050); /* addr 0xD138408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030860), 0xC);
	/* [Pre-Action] Select entry 6 */
	mdreg_write32(MD_REG_BUSMON_ADDR_0, 0x600060); /* addr 0xD138408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030860), 0xC);
	/* [Pre-Action] Select entry 7 */
	mdreg_write32(MD_REG_BUSMON_ADDR_0, 0x700070); /* addr 0xD138408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00030860), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000000), 0x108);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000200), 0x1C);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000220), 0x34);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000280), 0x1C);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x000002A0), 0x34);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000400), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000500), 0x8);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000700), 0x8);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000820), 0x4C);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000900), 0x1C);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000A00), 0x1C);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000B00), 0x424);
	/* [Pre-Action] Disable bus his rec & select entry 0 */
	mdreg_write32(MD_REG_BUSMON_ADDR_1, 0x0); /* addr 0xD108408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000860), 0xC);
	/* [Pre-Action] Select entry 1 */
	mdreg_write32(MD_REG_BUSMON_ADDR_1, 0x100010); /* addr 0xD108408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000860), 0xC);
	/* [Pre-Action] Select entry 2 */
	mdreg_write32(MD_REG_BUSMON_ADDR_1, 0x200020); /* addr 0xD108408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000860), 0xC);
	/* [Pre-Action] Select entry 3 */
	mdreg_write32(MD_REG_BUSMON_ADDR_1, 0x300030); /* addr 0xD108408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000860), 0xC);
	/* [Pre-Action] Select entry 4 */
	mdreg_write32(MD_REG_BUSMON_ADDR_1, 0x400040); /* addr 0xD108408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000860), 0xC);
	/* [Pre-Action] Select entry 5 */
	mdreg_write32(MD_REG_BUSMON_ADDR_1, 0x500050); /* addr 0xD108408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000860), 0xC);
	/* [Pre-Action] Select entry 6 */
	mdreg_write32(MD_REG_BUSMON_ADDR_1, 0x600060); /* addr 0xD108408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000860), 0xC);
	/* [Pre-Action] Select entry 7 */
	mdreg_write32(MD_REG_BUSMON_ADDR_1, 0x700070); /* addr 0xD108408 */
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000830), 0xC);
	md_dump_mmio(md_index,
		(BUSMON_ + 0x00000860), 0xC);

	/* ECT */
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump MD ECT: [0]0x0D10C130, [1]0x0D10C134, [2]0x0D10D130, [3]0x0D10D134, [4]0x0D10E000, [5]0x0D10E030, [6]0x0D10E040, [7]0x0D101100\n");
	md_dump_mmio(md_index,
		(ECT + 0x0000B030), 0x4);
	md_dump_mmio(md_index,
		(ECT + 0x0000B034), 0x4);
	md_dump_mmio(md_index,
		(ECT + 0x0000C030), 0x4);
	md_dump_mmio(md_index,
		(ECT + 0x0000C034), 0x4);
	md_dump_mmio(md_index,
		(ECT + 0x0000CF00), 0x18);
	md_dump_mmio(md_index,
		(ECT + 0x0000CF30), 0x8);
	md_dump_mmio(md_index,
		(ECT + 0x0000CF40), 0x8);
	md_dump_mmio(md_index,
		(ECT + 0x00000000), 0x10);

	/* TOPSM_reg */
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump MD TOPSM status: 0x0D110000\n");
	md_dump_mmio(md_index,
		(TOPSM_reg + 0x00000000), 0x8E8);

	/* MD_RGU_reg */
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump MD RGU: [0]0x0D112100, [1]0x0D112300\n");
	md_dump_mmio(md_index,
		(MD_RGU_reg + 0x00000000), 0xE0);
	md_dump_mmio(md_index,
		(MD_RGU_reg + 0x00000200), 0x5C);

	/* OST_status */
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump MD OST status: [0]0x0D111000, [1]0x0D111200\n");
	md_dump_mmio(md_index,
		(OST_status + 0x00000000), 0xF4);
	md_dump_mmio(md_index,
		(OST_status + 0x00000200), 0xC);

	/* CSC_reg */
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump MD CSC: 0x0D113000\n");
	md_dump_mmio(md_index,
		(CSC_reg + 0x00000000), 0x224);

	/* USIP */
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump MD USIP: [0]0x0D104400, [1]0x0D104610, [2]0x0D105400, [3]0x0D105610, [4]0x0D13A000, [5]0x0D13A058\n");
	md_dump_mmio(md_index,
		(USIP + 0x00000000), 0x100);
	md_dump_mmio(md_index,
		(USIP + 0x00000210), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00001000), 0x100);
	md_dump_mmio(md_index,
		(USIP + 0x00001210), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00035C00), 0x100);
	/* [Pre-Action] config usip bus dbg sel 1 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0x10000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 2 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0x20000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 3 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0x30000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 4 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0x40000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 5 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0x50000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 6 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0x60000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 7 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0x70000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 8 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0x80000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 9 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0x90000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 10 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0xA0000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 11 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0xB0000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 12 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0xC0000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 13 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0xD0000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 14 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0xE0000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] config usip bus dbg sel 15 */
	mdreg_write32(MD_REG_USIP_ADDR_0, 0xF0000000); /* addr 0xD13A00C */
	md_dump_mmio(md_index,
		(USIP + 0x00035C58), 0x4);
	/* [Pre-Action] force-on vcore hram bus clock */
	mdreg_write32(MD_REG_USIP_ADDR_1, 0x1); /* addr 0xD153068 */
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcore th0 reg: [0]0x0D148000\n");
	md_dump_mmio(md_index,
		(USIP + 0x00043C00), 0x120);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcore th1 reg: [0]0x0D148400\n");
	md_dump_mmio(md_index,
		(USIP + 0x00044000), 0x120);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcore th2 reg: [0]0x0D148800\n");
	md_dump_mmio(md_index,
		(USIP + 0x00044400), 0x120);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcore th3 reg: [0]0x0D148C00\n");
	md_dump_mmio(md_index,
		(USIP + 0x00044800), 0x120);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump vcore hram reg: [0]0x0D153000\n");
	md_dump_mmio(md_index,
		(USIP + 0x0004EC00), 0x7C);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump vcore th0 reg: [0]0x0D150000\n");
	md_dump_mmio(md_index,
		(USIP + 0x0004BC00), 0x120);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump vcore th1 reg: [0]0x0D150400\n");
	md_dump_mmio(md_index,
		(USIP + 0x0004C000), 0x120);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump vcore th2 reg: [0]0x0D150800\n");
	md_dump_mmio(md_index,
		(USIP + 0x0004C400), 0x120);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcore and vcore PC trace: [0]0x0D14A000, [1]0x0D152000\n");
	md_dump_mmio(md_index,
		(USIP + 0x00045C00), 0x800);
	md_dump_mmio(md_index,
		(USIP + 0x0004DC00), 0x600);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump vcore0 dbus recorder: [0]0x0D152800, [1]0x0D152890, [2]0x0D152900\n");
	md_dump_mmio(md_index,
		(USIP + 0x0004E400), 0x24);
	md_dump_mmio(md_index,
		(USIP + 0x0004E490), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x0004E500), 0x200);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump vcore peri dbus recorder: [0]0x0D155000, [1]0x0D155090, [2]0x0D155100\n");
	md_dump_mmio(md_index,
		(USIP + 0x00050C00), 0x24);
	md_dump_mmio(md_index,
		(USIP + 0x00050C90), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00050D00), 0x200);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump vcore pmuck abus: [0]0x0D154C30\n");
	md_dump_mmio(md_index,
		(USIP + 0x00050830), 0x4);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump vcore vcoreck abus: [0]0x0D154430\n");
	md_dump_mmio(md_index,
		(USIP + 0x00050030), 0x10);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump hram hrambusck abus: [0]0x0D156830\n");
	md_dump_mmio(md_index,
		(USIP + 0x00052430), 0x48);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump hram hramck abus: [0]0x0D156430\n");
	md_dump_mmio(md_index,
		(USIP + 0x00052030), 0x4);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump vcore peri dbus: [0]0x0D155800\n");
	md_dump_mmio(md_index,
		(USIP + 0x00051400), 0x1B0);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump vcore0 internal dbus: [0]0x0D151000\n");
	md_dump_mmio(md_index,
		(USIP + 0x0004CC00), 0x678);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcore0 dbus recorder: [0]0x0D14A800, [1]0x0D14A890, [2]0x0D14A900\n");
	md_dump_mmio(md_index,
		(USIP + 0x00046400), 0x24);
	md_dump_mmio(md_index,
		(USIP + 0x00046490), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00046500), 0x200);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcore0 internal dbus: [0]0x0D149000\n");
	md_dump_mmio(md_index,
		(USIP + 0x00044C00), 0x5FC);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcoresys dbus recorder 0: [0]0x0D145000, [1]0x0D145090, [2]0x0D145100\n");
	md_dump_mmio(md_index,
		(USIP + 0x00040C00), 0x24);
	md_dump_mmio(md_index,
		(USIP + 0x00040C90), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00040D00), 0x200);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcore peri dbus1: [0]0x0D146000\n");
	md_dump_mmio(md_index,
		(USIP + 0x00041C00), 0x2E0);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcore peri mcoreck abus: [0]0x0D143030, [1]0x0D143080, [2]0x0D1430A4\n");
	md_dump_mmio(md_index,
		(USIP + 0x0003EC30), 0x30);
	md_dump_mmio(md_index,
		(USIP + 0x0003EC80), 0x4);
	md_dump_mmio(md_index,
		(USIP + 0x0003ECA4), 0xC0);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcore peri busck abus: [0]0x0D142830, [1]0x0D1428A4\n");
	md_dump_mmio(md_index,
		(USIP + 0x0003E430), 0x38);
	md_dump_mmio(md_index,
		(USIP + 0x0003E4A4), 0x94);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump Mcoresys Bus REC: [0]0x0D147000, [1]0x0D147B00\n");
	md_dump_mmio(md_index,
		(USIP + 0x00042C00), 0x108);
	md_dump_mmio(md_index,
		(USIP + 0x00042E00), 0x1C);
	md_dump_mmio(md_index,
		(USIP + 0x00042E20), 0x34);
	md_dump_mmio(md_index,
		(USIP + 0x00042E80), 0x1C);
	md_dump_mmio(md_index,
		(USIP + 0x00042EA0), 0x34);
	md_dump_mmio(md_index,
		(USIP + 0x00043000), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00043100), 0x8);
	md_dump_mmio(md_index,
		(USIP + 0x00043300), 0x8);
	md_dump_mmio(md_index,
		(USIP + 0x00043420), 0x4C);
	md_dump_mmio(md_index,
		(USIP + 0x00043500), 0x1C);
	md_dump_mmio(md_index,
		(USIP + 0x00043600), 0x8);
	md_dump_mmio(md_index,
		(USIP + 0x00043700), 0x424);
	/* [Pre-Action] Disable bus his rec & select entry 0 */
	mdreg_write32(MD_REG_USIP_ADDR_2, 0x0); /* addr 0xD147408 */
	md_dump_mmio(md_index,
		(USIP + 0x00043430), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00043460), 0xC);
	/* [Pre-Action] Select entry 1 */
	mdreg_write32(MD_REG_USIP_ADDR_2, 0x100010); /* addr 0xD147408 */
	md_dump_mmio(md_index,
		(USIP + 0x00043430), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00043460), 0xC);
	/* [Pre-Action] Select entry 2 */
	mdreg_write32(MD_REG_USIP_ADDR_2, 0x200020); /* addr 0xD147408 */
	md_dump_mmio(md_index,
		(USIP + 0x00043430), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00043460), 0xC);
	/* [Pre-Action] Select entry 3 */
	mdreg_write32(MD_REG_USIP_ADDR_2, 0x300030); /* addr 0xD147408 */
	md_dump_mmio(md_index,
		(USIP + 0x00043430), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00043460), 0xC);
	/* [Pre-Action] Select entry 4 */
	mdreg_write32(MD_REG_USIP_ADDR_2, 0x400040); /* addr 0xD147408 */
	md_dump_mmio(md_index,
		(USIP + 0x00043430), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00043460), 0xC);
	/* [Pre-Action] Select entry 5 */
	mdreg_write32(MD_REG_USIP_ADDR_2, 0x500050); /* addr 0xD147408 */
	md_dump_mmio(md_index,
		(USIP + 0x00043430), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00043460), 0xC);
	/* [Pre-Action] Select entry 6 */
	mdreg_write32(MD_REG_USIP_ADDR_2, 0x600060); /* addr 0xD147408 */
	md_dump_mmio(md_index,
		(USIP + 0x00043430), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00043460), 0xC);
	/* [Pre-Action] Select entry 7 */
	mdreg_write32(MD_REG_USIP_ADDR_2, 0x700070); /* addr 0xD147408 */
	md_dump_mmio(md_index,
		(USIP + 0x00043430), 0xC);
	md_dump_mmio(md_index,
		(USIP + 0x00043460), 0xC);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcore peri perick abus: [0]0x0D143830, [1]0x0D143870\n");
	md_dump_mmio(md_index,
		(USIP + 0x0003F430), 0x4);
	md_dump_mmio(md_index,
		(USIP + 0x0003F470), 0x4);
	CCCI_MEM_LOG_TAG(md_index, TAG,
		"Dump mcore peri dbus2: [0]0x0D144800\n");
	md_dump_mmio(md_index,
		(USIP + 0x00040400), 0xB0);

}
