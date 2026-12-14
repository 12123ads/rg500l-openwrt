// SPDX-License-Identifier: GPL-2.0
/*
 * MT6890 SGMII SerDes companion analog block ("sgmiisys_phy", the vendor
 * driver's MTK_SGMII_PHY feature).
 *
 * On MT6890 every SGMII path has a second register block (sgmiisys_phy at
 * 0x11ED0000 / 0x11EE0000) holding the SerDes PHY analog trims; it must be
 * brought up with one of two vendor sequences: "gen1" for 1G PHYs, "gen2"
 * for 2.5G PHYs (RTL8221B class). mainline's LynxI PCS only drives the
 * digital SGMSYS block, so this file carries the analog sequences verbatim
 * from the vendor tree (ext_kernel-4.19 mtk_sgmii.c mtk_sgmii_phy_gen1/2);
 * the two SGMSYS writes at the top of each (0x24 = 0x1000fa, PHYA power-up)
 * are done once in mtk_sgmii_phy_mt6890_config().
 *
 * Which sequence runs follows the link's interface mode (2500base-x: gen2,
 * otherwise gen1), the mainline equivalent of the vendor's
 * mediatek,physpeed. It runs from mtk_mac_finish(), after the PCS is set up
 * and its PHYA powered, as in the vendor's order (see below). The SGMII
 * power domains must be on before any of these registers is touched
 * (drivers/pmdomain/mediatek/mt6890-pm-domains.h).
 */

#include <linux/delay.h>
#include <linux/mfd/syscon.h>
#include <linux/phy.h>
#include <linux/device.h>
#include <linux/of.h>
#include <linux/regmap.h>

#include "mtk_eth_soc.h"

static void mt6890_sgmii_phy_gen1(struct regmap *rphy)
{

	//0xb44[3] = 1'b0
	regmap_update_bits(rphy, 0xb44, BIT(3), (~(1<<3)) & 0xffffffff);
	//0x720[15] = 1'b1
	regmap_update_bits(rphy, 0x720, BIT(15), BIT(15));
	//0xc00[13:12] = 2'h2
	regmap_update_bits(rphy, 0xc00, GENMASK(13, 12), 0x2 << 12);
	//0xc00[17:16]=2'h2
	regmap_update_bits(rphy, 0xc00, GENMASK(17, 16), 0x2 << 16);
	//0xa00[10]=1'b1
	regmap_update_bits(rphy, 0xa00, BIT(10), BIT(10));
	//0xa00[16] = 1'b1
	regmap_update_bits(rphy, 0xa00, BIT(16), BIT(16));
	//0xc28[31:0]=32'hc04ec4ec
	//0xc2c[31:0]=32'hc04ec4ec
	//0xc30[31:0]=32'hc04ec4ec
	//0xc34[31:0]=32'hc04ec4ec
	regmap_update_bits(rphy, 0xc28, GENMASK(31, 0), 0xc04ec4ec);
	regmap_update_bits(rphy, 0xc2c, GENMASK(31, 0), 0xc04ec4ec);
	regmap_update_bits(rphy, 0xc30, GENMASK(31, 0), 0xc04ec4ec);
	regmap_update_bits(rphy, 0xc34, GENMASK(31, 0), 0xc04ec4ec);
	//0xc38[31:16]=16'h0221
	//0xc3c[15:0]=16'h0221
	//0xc3c[31:16]=16'h0221
	//0xc40[15:0]=16'h0221
	regmap_update_bits(rphy, 0xc38, GENMASK(31, 16), (0x0221) << 16);
	regmap_update_bits(rphy, 0xc3c, GENMASK(15, 0), 0x0221);
	regmap_update_bits(rphy, 0xc3c, GENMASK(31, 16), (0x0221) << 16);
	regmap_update_bits(rphy, 0xc40, GENMASK(15, 0), 0x0221);
	//0xc44[15:0]=16'h0213
	//0xc44[31:16]=16'h0213
	//0xc48[15:0]=16'h0213
	//0xc48[31:16]=16'h0213
	regmap_update_bits(rphy, 0xc44, GENMASK(15, 0), 0x0213);
	regmap_update_bits(rphy, 0xc44, GENMASK(31, 16), (0x0213) << 16);
	regmap_update_bits(rphy, 0xc48, GENMASK(15, 0), 0x0213);
	regmap_update_bits(rphy, 0xc48, GENMASK(31, 16), (0x0213) << 16);
	//0x97c[27:24]=4'h1
	//0x97c[31:28]=4'h1
	regmap_update_bits(rphy, 0x97c, GENMASK(27, 24), 0x1 << 24);
	regmap_update_bits(rphy, 0x97c, GENMASK(31, 28), 0x1 << 28);
	//0xc04[0]=1'h1
	//0xc04[1]=1'h1
	//0xc04[2]=1'h1
	regmap_update_bits(rphy, 0xc04, BIT(0), BIT(0));
	regmap_update_bits(rphy, 0xc04, BIT(1), BIT(1));
	regmap_update_bits(rphy, 0xc04, BIT(2), BIT(2));
	//0xc00[20]=1'h1
	//0xc00[21]=1'h0
	//0xc00[22]=1'h0
	regmap_update_bits(rphy, 0xc00, BIT(20), BIT(20));
	regmap_update_bits(rphy, 0xc00, BIT(21), (~(1<<21)) & 0xffffffff);
	regmap_update_bits(rphy, 0xc00, BIT(22), (~(1<<22)) & 0xffffffff);
	//0xc64[28]=1'h1
	//0xc64[29]=1'h1
	//0xc64[30]=1'h1
	//0xc64[31]=1'h1
	regmap_update_bits(rphy, 0xc64, BIT(28), BIT(28));
	regmap_update_bits(rphy, 0xc64, BIT(29), BIT(29));
	regmap_update_bits(rphy, 0xc64, BIT(30), BIT(30));
	regmap_update_bits(rphy, 0xc64, BIT(31), BIT(31));
	/*
	0xc80[0]=1'h1
	0xc80[2]=1'h1
	0xc80[4]=1'h1
	0xc80[6]=1'h1
	0xc80[12:11]=2'h2
	0xc80[15:14]=2'h2
	0xc80[18:17]=2'h2
	0xc80[21:20]=2'h2
	0xc80[27:26]=2'h0
	0xc80[30:29]=2'h0*/
	regmap_update_bits(rphy, 0xc80, BIT(0), BIT(0));
	regmap_update_bits(rphy, 0xc80, BIT(2), BIT(2));
	regmap_update_bits(rphy, 0xc80, BIT(4), BIT(4));
	regmap_update_bits(rphy, 0xc80, BIT(6), BIT(6));
	regmap_update_bits(rphy, 0xc80, GENMASK(12, 11), 0x2 << 11);
	regmap_update_bits(rphy, 0xc80, GENMASK(15, 14), 0x2 << 14);
	regmap_update_bits(rphy, 0xc80, GENMASK(18, 17), 0x2 << 17);
	regmap_update_bits(rphy, 0xc80, GENMASK(21, 20), 0x2 << 20);
	regmap_update_bits(rphy, 0xc80, GENMASK(27, 26), 0x0 << 26);
	regmap_update_bits(rphy, 0xc80, GENMASK(30, 29), 0x0 << 29);
	//0xc84[1:0]=2'h0
	//0xc84[4:3]=2'h0
	regmap_update_bits(rphy, 0xc84, GENMASK(1, 0), 0x0);
	regmap_update_bits(rphy, 0xc84, GENMASK(4, 3), 0x0 <<3);
	//0x928[31]=1'h1
	//0x928[30]=1'h1
	regmap_update_bits(rphy, 0x928, BIT(31), BIT(31));
	regmap_update_bits(rphy, 0x928, BIT(30), BIT(30));
	/*
	0xa78[4:0]=5'h04
	0xa78[10:6]=5'h01
	0xa78[16:12]=5'h04
	0xa78[22:18]=5'h04
	0xa78[28:24]=5'h01*/
	regmap_update_bits(rphy, 0xa78, GENMASK(4, 0), 0x4);
	regmap_update_bits(rphy, 0xa78, GENMASK(10, 6), 0x1 << 6);
	regmap_update_bits(rphy, 0xa78, GENMASK(16, 12), 0x4 << 12);
	regmap_update_bits(rphy, 0xa78, GENMASK(22, 18), 0x4 << 18);
	regmap_update_bits(rphy, 0xa78, GENMASK(28, 24), 0x1 << 24);
	//0xa7c[4:0] = 0x04
	regmap_update_bits(rphy, 0xa7c, GENMASK(4, 0), 0x4);
	//0xc88[7:4] = 0
	//0xc88[11:8]= 0
	//0xc88[15:12] = 0
	//0xc88[19:16] = 4'h0
	//0xc88[25:23]=3'h4
	//0xc88[28:26]=3'h4
	//0xc88[31:29]=3'h4
	regmap_update_bits(rphy, 0xc88, GENMASK(7, 4), 0x0 << 4);
	regmap_update_bits(rphy, 0xc88, GENMASK(11, 8), 0x0 << 8);
	regmap_update_bits(rphy, 0xc88, GENMASK(15, 12), 0x0 << 12);
	regmap_update_bits(rphy, 0xc88, GENMASK(19, 16), 0x0 << 16);
	regmap_update_bits(rphy, 0xc88, GENMASK(25, 23), 0x4 << 23);
	regmap_update_bits(rphy, 0xc88, GENMASK(28, 26), 0x4 << 26);
	regmap_update_bits(rphy, 0xc88, GENMASK(31, 29), 0x4 << 29);
	//0xc8c[2:0]=3'h4
	regmap_update_bits(rphy, 0xc8c, GENMASK(2, 0), 0x4);
	//0xb20[31:28]=4'h3
	regmap_update_bits(rphy, 0xb20, GENMASK(31, 28), 0x3 << 28);
	//0x9e8[19:15]=5'h14
	//0x9e8[14]=1'h1
	//0x9e8[25:21]=5'h00
	//0x9e8[20]=1'h1
	regmap_update_bits(rphy, 0x9e8, GENMASK(19, 15), 0x14 << 15);
	regmap_update_bits(rphy, 0x9e8, BIT(14), BIT(14));
	regmap_update_bits(rphy, 0x9e8, GENMASK(25, 21), 0x0 << 21);
	regmap_update_bits(rphy, 0x9e8, BIT(20), BIT(20));
	//0x948[29:24]=6'h3f
	regmap_update_bits(rphy, 0x948, GENMASK(29, 24), 0x3f << 24);
	//0x994[18:16]=3'h0
	regmap_update_bits(rphy, 0x994, GENMASK(18, 16), 0x0 << 16);
	//0x938[15]=1'h1
	regmap_update_bits(rphy, 0x938, BIT(15), BIT(15));
	//0x940[30]=1'h1
	regmap_update_bits(rphy, 0x940, BIT(30), BIT(30));
	//0x960[24:15]=10'h0
	regmap_update_bits(rphy, 0x960, GENMASK(24, 15), 0x0 << 15);
	//0x720[13]=1'h1
	regmap_update_bits(rphy, 0x720, BIT(13), BIT(13));
	//0x810[24]=1'h1
	regmap_update_bits(rphy, 0x810, BIT(24), BIT(24));
	//usleep_range(200, 100);
	//0x940[11]=1'h1
	regmap_update_bits(rphy, 0x940, BIT(11), BIT(11));
	//usleep_range(200, 100);
	//0xa00[6]=1'h1
	//0xa00[5]=1'h1
	regmap_update_bits(rphy, 0xa00, BIT(6), BIT(6));
	regmap_update_bits(rphy, 0xa00, BIT(5), BIT(5));
	//usleep_range(200, 100);
	//0x720[13]=1'h0
	regmap_update_bits(rphy, 0x720, BIT(13), (~(1<<13)) & 0xffffffff);
	//usleep_range(200, 100);
	//0x934[20]=1'h1
	regmap_update_bits(rphy, 0x934, BIT(20), 0x1 << 20);
}

static void mt6890_sgmii_phy_gen2(struct regmap *rphy)
{
	unsigned int val;

	//0xb44[3] = 1'b0
	regmap_update_bits(rphy, 0xb44, BIT(3), (~(1<<3)) & 0xffffffff);
	//0x720[15] = 1'b1
	//regmap_update_bits(rphy, 0x720, BIT(15), 1);
	regmap_read(rphy, 0x720, &val);
	val &= ~BIT(15);
	val |= BIT(15);
	regmap_write(rphy, 0x720, val);
	//0xc00[13:12] = 2'h2
	//0xc00[17:16] = 2'h2
	regmap_read(rphy, 0xc00, &val);
	//regmap_update_bits(rphy, 0xc00, GENMASK(13, 12), 0x2);
	//regmap_update_bits(rphy, 0xc00, GENMASK(17, 16), 0x2);
	regmap_read(rphy, 0xc00, &val);
	val &= ~GENMASK(13, 12);
	val |= (0x2 << 12);
	regmap_write(rphy, 0xc00, val);
	regmap_read(rphy, 0xc00, &val);
	val &= ~GENMASK(17, 16);
	val |= (0x2 << 16);
	regmap_write(rphy, 0xc00, val);
	//0xa00[10]=1'b1
	//0xa00[16]=1'b1
	regmap_update_bits(rphy, 0xa00, BIT(10), BIT(10));
	regmap_update_bits(rphy, 0xa00, BIT(16), BIT(16));
	//0xc28[31:0]=32'hf0627627
	//0xc2c[31:0]=32'hf0627627
	//0xc30[31:0]=32'hf0627627
	//0xc34[31:0]=32'hf0627627
	regmap_update_bits(rphy, 0xc28, GENMASK(31, 0), 0xf0627627);
	regmap_update_bits(rphy, 0xc2c, GENMASK(31, 0), 0xf0627627);
	regmap_update_bits(rphy, 0xc30, GENMASK(31, 0), 0xf0627627);
	regmap_update_bits(rphy, 0xc34, GENMASK(31, 0), 0xf0627627);
	//0xc38[31:16]=16'h02aa
	//0xc3c[15:0]=16'h02aa
	//0xc3c[31:16]=16'h02aa
	//0xc40[15:0]=16'h02aa
	regmap_update_bits(rphy, 0xc38, GENMASK(31, 16), 0x02aa << 16);
	regmap_update_bits(rphy, 0xc3c, GENMASK(15, 0), 0x02aa);
	regmap_update_bits(rphy, 0xc3c, GENMASK(31, 16), 0x02aa << 16);
	regmap_update_bits(rphy, 0xc40, GENMASK(15, 0), 0x02aa);
	//0xc44[15:0]= 16'h0297
	//0xc44[31:16]=16'h0297
	//0xc48[15:0]= 16'h0297
	//0xc48[31:16]=16'h0297
	regmap_update_bits(rphy, 0xc44, GENMASK(15, 0), 0x0297);
	regmap_update_bits(rphy, 0xc44, GENMASK(31, 16), 0x0297<<16);
	regmap_update_bits(rphy, 0xc48, GENMASK(15, 0), 0x0297);
	regmap_update_bits(rphy, 0xc48, GENMASK(31, 16), 0x0297<<16);
	//0x97c[27:24]=4'h3
	//0x97c[31:28]=4'h3
	regmap_update_bits(rphy, 0x97c, GENMASK(27, 24), 0x3<<24);
	regmap_update_bits(rphy, 0x97c, GENMASK(31, 28), 0x3<<28);
	//0xc04[0]= 1'h1
	//0xc04[1]= 1'h1
	//0xc04[2]= 1'h1
	regmap_update_bits(rphy, 0xc04, BIT(0), BIT(0));
	regmap_update_bits(rphy, 0xc04, BIT(1), BIT(1));
	regmap_update_bits(rphy, 0xc04, BIT(2), BIT(2));
	//0xc00[20]=1'h1
	//0xc00[21]=1'h0
	//0xc00[22]=1'h1
	regmap_update_bits(rphy, 0xc00, BIT(20), BIT(20));
	regmap_update_bits(rphy, 0xc00, BIT(21),(~(1<<21)) & 0xffffffff);
	regmap_update_bits(rphy, 0xc00, BIT(22), BIT(22));
	//0xc64[28]=1'h1
	//0xc64[29]=1'h1
	//0xc64[30]=1'h1
	//0xc64[31]=1'h1
	regmap_update_bits(rphy, 0xc64, BIT(28), BIT(28));
	regmap_update_bits(rphy, 0xc64, BIT(29), BIT(29));
	regmap_update_bits(rphy, 0xc64, BIT(30), BIT(30));
	regmap_update_bits(rphy, 0xc64, BIT(31), BIT(31));
	//0xc80[0]= 1'h0
	//0xc80[2]= 1'h0
	//0xc80[4]= 1'h0
	//0xc80[6]= 1'h0
	//0xc80[12:11]=2'h1
	//0xc80[15:14]=2'h1
	//0xc80[18:17]=2'h1
	//0xc80[21:20]=2'h1
	//0xc80[27:26]=2'h1
	//0xc80[30:29]=2'h1
	regmap_update_bits(rphy, 0xc80, BIT(0), (~(1<<0)) & 0xffffffff);
	regmap_update_bits(rphy, 0xc80, BIT(2), (~(1<<2)) & 0xffffffff);
	regmap_update_bits(rphy, 0xc80, BIT(4), (~(1<<4)) & 0xffffffff);
	regmap_update_bits(rphy, 0xc80, BIT(6), (~(1<<6)) & 0xffffffff);
	regmap_update_bits(rphy, 0xc80, GENMASK(12, 11), 0x1 << 11);
	regmap_update_bits(rphy, 0xc80, GENMASK(15, 14), 0x1 << 14);
	regmap_update_bits(rphy, 0xc80, GENMASK(18, 17), 0x1<< 17);
	regmap_update_bits(rphy, 0xc80, GENMASK(21, 20), 0x1 << 20);
	regmap_update_bits(rphy, 0xc80, GENMASK(27, 26), 0x1<< 26);
	regmap_update_bits(rphy, 0xc80, GENMASK(30, 29), 0x1<< 29);
	//0xc84[1:0]=  2'h1
	//0xc84[4:3]=  2'h1
	regmap_update_bits(rphy, 0xc84, GENMASK(1, 0), 0x1);
	regmap_update_bits(rphy, 0xc84, GENMASK(4, 3), 0x1 <<3);
	//0xa78[4:0]=  5'h09
	//0xa78[10:6]= 5'h02
	//0xa78[16:12]=5'h09
	//0xa78[22:18]=5'h09
	//0xa78[28:24]=5'h02
	regmap_update_bits(rphy, 0xa78, GENMASK(4, 0), 0x9);
	regmap_update_bits(rphy, 0xa78, GENMASK(10, 6), 0x2 << 6);
	regmap_update_bits(rphy, 0xa78, GENMASK(16, 12), 0x9 <<12);
	regmap_update_bits(rphy, 0xa78, GENMASK(22, 18), 0x9<<18);
	regmap_update_bits(rphy, 0xa78, GENMASK(28, 24), 0x2<<24);
	//0xa7c[4:0]=  5'h09
	regmap_update_bits(rphy, 0xa7c, GENMASK(4, 0), 0x9);
	//0xc88[7:4]=  4'h2
	//0xc88[11:8]= 4'h2
	//0xc88[15:12]=4'h2
	//0xc88[19:16]=4'h2
	//0xc88[25:23]=3'h3
	//0xc88[28:26]=3'h3
	//0xc88[31:29]=3'h3
	regmap_update_bits(rphy, 0xc88, GENMASK(7, 4), 0x2 << 4);
	regmap_update_bits(rphy, 0xc88, GENMASK(11, 8), 0x2 << 8);
	regmap_update_bits(rphy, 0xc88, GENMASK(15, 12), 0x2 << 12);
	regmap_update_bits(rphy, 0xc88, GENMASK(19, 16), 0x2 << 16);
	regmap_update_bits(rphy, 0xc88, GENMASK(25, 23), 0x3 << 23);
	regmap_update_bits(rphy, 0xc88, GENMASK(28, 26), 0x3 << 26);
	regmap_update_bits(rphy, 0xc88, GENMASK(31, 29), 0x3 << 29);
	//0xc8c[2:0]=3'h3
	regmap_update_bits(rphy, 0xc8c, GENMASK(2, 0), 0x3);
	//0xb20[31:28]=4'h1
	regmap_update_bits(rphy, 0xb20, GENMASK(31, 28), 0x1 << 28);
	//0x9e8[19:15]=5'h15
	//0x9e8[14]=1'h1
	//0x9e8[25:21]=5'h10
	//0x9e8[20]=1'h1
	regmap_update_bits(rphy, 0x9e8, GENMASK(19, 15), 0x15 <<15);
	regmap_update_bits(rphy, 0x9e8, BIT(14), BIT(14));
	regmap_update_bits(rphy, 0x9e8, GENMASK(25, 21), 0x10 << 21);
	regmap_update_bits(rphy, 0x9e8, BIT(20), BIT(20));
	//0x9ec[23:20]=4'h6
	//0x9ec[30:26]=5'h19
	regmap_update_bits(rphy, 0x9ec, GENMASK(23, 20), 0x6 << 20);
	regmap_update_bits(rphy, 0x9ec, GENMASK(30, 26), 0x19 << 26);
	//0x948[29:24]=6'h3f
	regmap_update_bits(rphy, 0x948, GENMASK(29, 24), 0x3f << 24);
	//0x994[18:16]=3'h1
	regmap_update_bits(rphy, 0x994, GENMASK(18, 16), 0x1 <<16);
	//0x938[15]=1'h1
	regmap_update_bits(rphy, 0x938, BIT(15), BIT(15));
	//0x940[30]=1'h1
	regmap_update_bits(rphy, 0x940, BIT(30), BIT(30));
	//0x720[13]=1'h1
	regmap_update_bits(rphy, 0x720, BIT(13), BIT(13));
	//0x810[24]=1'h1
	regmap_update_bits(rphy, 0x810, BIT(24), BIT(24));
	usleep_range(1000, 1100);
	//0x940[11]=1'h1
	regmap_update_bits(rphy, 0x940, BIT(11), BIT(11));
	//0xa00[6]= 1'h1
	//0xa00[5]= 1'h1
	usleep_range(100, 110);
	regmap_update_bits(rphy, 0xa00, BIT(6), BIT(6));
	regmap_update_bits(rphy, 0xa00, BIT(5), BIT(5));
	usleep_range(1000, 1100);
	//0x720[13]=1'h0
	regmap_update_bits(rphy, 0x720, BIT(13), (~(1<<13)) & 0xffffffff);
	usleep_range(1000, 1100);
	//0x934[20= 1'h1
	regmap_update_bits(rphy, 0x934, BIT(20), BIT(20));
}

/* vendor SGMSYS registers used by the sequence below (not in pcs-mtk-lynxi) */
#define MT6890_SGMSYS_RESERVED		0x24
#define MT6890_SGMSYS_QPHY_PWR_CTRL	0xe8
#define MT6890_SGMII_PHYA_PWD		BIT(4)

/*
 * Called from mtk_mac_finish(), i.e. after pcs-mtk-lynxi has configured the
 * PCS (speed in ANA_RGC3, mode, PHYA powered up) and before the GMAC is
 * connected to the SerDes in ETHSYS_SYSCFG0 -- the order of the vendor's
 * mtk_gmac_sgmii_path_setup() -> mtk_sgmii_setup_mode_force() ->
 * mtk_sgmii_phy_gen1/2(). "gen2" is the vendor's 3.125 Gbaud (2500base-x)
 * set, "gen1" its 1.25 Gbaud (SGMII/1000base-x) set.
 */
void mtk_sgmii_phy_mt6890_config(struct mtk_eth *eth, int id,
				 phy_interface_t interface)
{
	struct device_node *np;
	struct regmap *rsys;
	struct regmap *rphy;
	unsigned int val;

	static phy_interface_t done[MTK_MAX_DEVS];	/* PHY_INTERFACE_MODE_NA (0): not yet */

	if (id < 0 || id >= MTK_MAX_DEVS)
		return;
	rphy = eth->sgmii_phy_regmap[id];
	if (!rphy)
		return;
	/*
	 * Once per path and mode, as the vendor kernel: a second run on a link that is already up (phylink restarts it
	 * whenever the interface goes down and up, e.g. OpenWrt's netifd or a MAC change) left the transmit direction to
	 * the switch dead: QDMA queue 5 never completed again (6.12 bring-up, 2026-12-04).
	 */
	if (done[id] == interface) {
		dev_info(eth->dev, "sgmii path %d: analog init for %s already done\n", id, phy_modes(interface));
		return;
	}
	done[id] = interface;

	np = of_parse_phandle(eth->dev->of_node, "mediatek,sgmiisys", id);
	if (!np)
		return;
	rsys = syscon_node_to_regmap(np);
	of_node_put(np);
	if (IS_ERR(rsys))
		return;

	/* first two steps of the vendor's gen1/gen2 */
	regmap_write(rsys, MT6890_SGMSYS_RESERVED, 0x1000fa);
	regmap_read(rsys, MT6890_SGMSYS_QPHY_PWR_CTRL, &val);
	regmap_write(rsys, MT6890_SGMSYS_QPHY_PWR_CTRL,
		     val & ~MT6890_SGMII_PHYA_PWD);

	if (interface == PHY_INTERFACE_MODE_2500BASEX)
		mt6890_sgmii_phy_gen2(rphy);
	else
		mt6890_sgmii_phy_gen1(rphy);

	dev_info(eth->dev, "sgmii path %d: analog init (%s) for %s\n", id,
		 interface == PHY_INTERFACE_MODE_2500BASEX ? "gen2" : "gen1",
		 phy_modes(interface));
}

/*
 * Packet switch (PSE) and GDM/CDM thresholds the vendor kernel writes in
 * mtk_hw_init() on this SoC. Mainline writes the same values, at the same
 * offsets, only for NETSYS v2+ SoCs; MT6890 is a v1 register layout with these
 * v2-style PSE registers.
 */
void mtk_hw_init_mt6890(struct mtk_eth *eth)
{
	/*
	 * Interrupt grouping, as the vendor kernel (mtk_hw_init without
	 * hwrss): PDMA RX ring 0 stays in the default group, which is SPI 402
	 * (the DT's third interrupt, irq[2], the RX handler); PDMA groups 1-3
	 * (0xa50, 0xa54, 0xa2c) are SPI 403-405, which the vendor uses only
	 * for its RSS rings. Mainline writes the RX-done bit into group 2
	 * (0xa54), right for MT7622 but on this SoC it would raise SPI 404,
	 * which nothing listens to: no RX interrupt at all. QDMA TX done stays
	 * in QDMA group 1 (0x1a20, SPI 394 = irq[1]), the same in both.
	 */
	/*
	 * CDM special-tag parsing and RX tag untagging stay as mainline's
	 * mtk_hw_init sets them for v1 (MTK_CDMQ_STAG_EN, MTK_CDMP_STAG_EN,
	 * CDMP_EG_CTRL = 1): mainline's MT7531 DSA driver tags every frame,
	 * and an unaware frame engine reads the tag as an 802.3 length field
	 * (trial 22: all RX errors were length errors, every TX frame a GDM
	 * TX skip). The vendor clears them because its switch driver never
	 * tags.
	 */

	/* QDMA queue page 0 (queues 0-15, the ones mainline configures); the
	 * vendor kernel pages through 64 queues and leaves it at 0 */
	mtk_w32(eth, 0, 0x19f0);		/* QDMA_SEL */

	mtk_w32(eth, 0, 0x0a50);		/* PDMA_INT_GRP1 */
	mtk_w32(eth, 0, 0x0a54);		/* PDMA_INT_GRP2 */
	mtk_w32(eth, 0, 0x0a2c);		/* PDMA_INT_GRP3 */
	mtk_w32(eth, MTK_TX_DONE_INT, 0x1a20);	/* QDMA_INT_GRP1 */
	mtk_w32(eth, 0x01000000, MTK_FE_INT_GRP);
	/* global flow-control threshold */
	mtk_w32(eth, 0x01fa01f4, PSE_FQFC_CFG2);

	/* per-CDM input queue thresholds */
	mtk_w32(eth, 0x001a000e, PSE_IQ_REV(1));
	mtk_w32(eth, 0x01ff001a, PSE_IQ_REV(2));
	mtk_w32(eth, 0x000e01ff, PSE_IQ_REV(3));
	mtk_w32(eth, 0x000e000e, PSE_IQ_REV(4));
	mtk_w32(eth, 0x000e000e, PSE_IQ_REV(5));
	mtk_w32(eth, 0x000e000e, PSE_IQ_REV(6));
	mtk_w32(eth, 0x000e000e, PSE_IQ_REV(7));
	mtk_w32(eth, 0x000e000e, PSE_IQ_REV(8));

	/* per-port output queue thresholds */
	mtk_w32(eth, 0x000f000a, PSE_OQ_TH(1));
	mtk_w32(eth, 0x001a000f, PSE_OQ_TH(2));
	mtk_w32(eth, 0x000f001a, PSE_OQ_TH(3));
	mtk_w32(eth, 0x01ff000f, PSE_OQ_TH(4));
	mtk_w32(eth, 0x000f000f, PSE_OQ_TH(5));
	mtk_w32(eth, 0x0006000f, PSE_OQ_TH(6));
	mtk_w32(eth, 0x00060006, PSE_OQ_TH(7));
	mtk_w32(eth, 0x00060006, PSE_OQ_TH(8));

	/* GDM and CDM thresholds */
	mtk_w32(eth, 0x00000004, MTK_GDM2_THRES);
	mtk_w32(eth, 0x00000004, MTK_CDMW0_THRES);
	mtk_w32(eth, 0x00000004, MTK_CDMW1_THRES);
	mtk_w32(eth, 0x00000004, MTK_CDME0_THRES);
	mtk_w32(eth, 0x00000004, MTK_CDME1_THRES);
	mtk_w32(eth, 0x00000004, MTK_CDMM_THRES);
}
