/* SPDX-License-Identifier: GPL-2.0-only */
/* MT6890 power domains. SGMII definitions from dpusta/telstra-5g-modem-2
 * 8adb9009beeb via 500L/port. USB domain layout checked against RG500L. */
#define MT6890_PWR_STATUS 0x16c
#define MT6890_PWR_STATUS_2ND 0x170

#define MTK_SCPD_MT6890_MD BIT(14)

static const struct scpsys_domain_data mt6890_domains[] = {
	[7] = {
		.name = "md1",
		.sta_mask = BIT(0),
		.ctl_offs = 0x300,
		.pwr_sta_offs = MT6890_PWR_STATUS,
		.pwr_sta2nd_offs = MT6890_PWR_STATUS_2ND,
		.caps = MTK_SCPD_MT6890_MD | MTK_SCPD_ACTIVE_WAKEUP,
	},
	[13] = {
		.name = "sgmii_0_phy",
		.sta_mask = BIT(8),
		.ctl_offs = 0x358,
		.pwr_sta_offs = MT6890_PWR_STATUS,
		.pwr_sta2nd_offs = MT6890_PWR_STATUS_2ND,
		.caps = MTK_SCPD_ALWAYS_ON,
	},
	[14] = {
		.name = "sgmii_0_top",
		.sta_mask = BIT(17),
		.ctl_offs = 0x360,
		.pwr_sta_offs = MT6890_PWR_STATUS,
		.pwr_sta2nd_offs = MT6890_PWR_STATUS_2ND,
		.caps = MTK_SCPD_ALWAYS_ON,
	},
	[15] = {
		.name = "sgmii_1_phy",
		.sta_mask = BIT(10),
		.ctl_offs = 0x35c,
		.pwr_sta_offs = MT6890_PWR_STATUS,
		.pwr_sta2nd_offs = MT6890_PWR_STATUS_2ND,
		.caps = MTK_SCPD_ALWAYS_ON,
	},
	[16] = {
		.name = "sgmii_1_top",
		.sta_mask = BIT(18),
		.ctl_offs = 0x364,
		.pwr_sta_offs = MT6890_PWR_STATUS,
		.pwr_sta2nd_offs = MT6890_PWR_STATUS_2ND,
		.caps = MTK_SCPD_ALWAYS_ON,
	},
	[11] = {
		.name = "ssusb",
		.sta_mask = BIT(16),
		.ctl_offs = 0x340,
		.sram_pdn_bits = BIT(8),
		.sram_pdn_ack_bits = BIT(12),
		.pwr_sta_offs = 0x16c,
		.pwr_sta2nd_offs = 0x170,
		.caps = MTK_SCPD_ALWAYS_ON,
		.bp_cfg = {
			BUS_PROT_WR(INFRA, BIT(1) | BIT(2), 0xba4, 0xba8, 0xbb0),
			BUS_PROT_WR(INFRA, BIT(11), 0xba4, 0xba8, 0xbb0),
		},
	},
	[12] = {
		.name = "ssusb_phy",
		.sta_mask = BIT(7),
		.ctl_offs = 0x31c,
		.pwr_sta_offs = 0x16c,
		.pwr_sta2nd_offs = 0x170,
		.caps = MTK_SCPD_ALWAYS_ON,
	},
};

static enum scpsys_bus_prot_block mt6890_bus_prot[] = { BUS_PROT_BLOCK_INFRA };
static const struct scpsys_soc_data mt6890_scpsys_data = {
	.domains_data = mt6890_domains,
	.num_domains = ARRAY_SIZE(mt6890_domains),
	.bus_prot_blocks = mt6890_bus_prot,
	.num_bus_prot_blocks = ARRAY_SIZE(mt6890_bus_prot),
};
