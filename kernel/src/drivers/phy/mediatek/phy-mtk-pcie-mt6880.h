/* SPDX-License-Identifier: GPL-2.0-only */
/* MT6880 PCIe PHY in the MT6890. SIF trim fields are shared with MT8195. */
#define MT6880_CKM_CONTROL	0x4
#define MT6880_CKM_POWER_MODE	GENMASK(11, 10)
#define MT6880_CKM_PCIE_ON	2
#define MT6880_CKM_TRIM		GENMASK(3, 0)

struct mt6880_pcie_phy {
	void __iomem *ckm;
	struct clk *pipe;
	u32 port;
	u32 trim[5];
};

/*
 * The firmware NVMEM provider reads little-endian logical words following
 * the count in LK's atag,devinfo. Its offsets are NOT eFuse MMIO addresses.
 * Read only PCIe words. Port 0 has a scattered layout, ports 1-3 one
 * packed word each. A zero trim is a valid value in the factory driver.
 */
static int mt6880_pcie_read_trim(struct device *dev, struct mt6880_pcie_phy *phy)
{
	static const u16 scatter[] = { 0x100, 0x104, 0x1b4, 0x1bc, 0x1c0 };
	const u8 *tag;
	u32 count;
	int len, i;

	tag = of_get_property(of_chosen, "atag,devinfo", &len);
	if (!tag || len < sizeof(u32))
		return dev_err_probe(dev, -ENODATA, "missing LK devinfo\n");

	count = get_unaligned_le32(tag);
	if (count > (len - sizeof(u32)) / sizeof(u32))
		return dev_err_probe(dev, -EINVAL, "truncated LK devinfo\n");

	for (i = 0; i < (phy->port ? 1 : ARRAY_SIZE(scatter)); i++) {
		unsigned int offset = phy->port ? 0x104 + 4 * phy->port : scatter[i];

		if (offset / sizeof(u32) >= count)
			return dev_err_probe(dev, -ENODATA, "missing PCIe trim word\n");
		phy->trim[i] = get_unaligned_le32(tag + sizeof(u32) + offset);
	}
	return 0;
}

static int mt6880_pcie_phy_setup(struct platform_device *pdev,
				 struct mtk_pcie_phy *pcie_phy)
{
	struct device *dev = &pdev->dev;
	struct mt6880_pcie_phy *phy;
	int ret;

	phy = devm_kzalloc(dev, sizeof(*phy), GFP_KERNEL);
	if (!phy)
		return -ENOMEM;

	ret = device_property_read_u32(dev, "mediatek,port-id", &phy->port);
	if (ret || phy->port > 3)
		return dev_err_probe(dev, -EINVAL, "invalid physical PCIe port\n");

	ret = mt6880_pcie_read_trim(dev, phy);
	if (ret)
		return ret;

	phy->ckm = devm_platform_ioremap_resource_byname(pdev, "phy-ckm");
	if (IS_ERR(phy->ckm))
		return PTR_ERR(phy->ckm);

	phy->pipe = devm_clk_get_optional(dev, "pipe_clk");
	if (IS_ERR(phy->pipe))
		return dev_err_probe(dev, PTR_ERR(phy->pipe), "failed to get PIPE clock\n");

	pcie_phy->mt6880 = phy;
	/* Enable before phy_create(), so the PHY core resumes our parent
	 * domain before invoking power_on and releases it on every failure.
	 */
	return devm_pm_runtime_enable(dev);
}

static void mt6880_pcie_apply_trim(struct mtk_pcie_phy *pcie_phy)
{
	struct mt6880_pcie_phy *phy = pcie_phy->mt6880;
	const u32 *trim = phy->trim;
	void __iomem *glb = pcie_phy->sif_base + PEXTP_ANA_GLB_00_REG;
	void __iomem *ln0 = pcie_phy->sif_base + PEXTP_ANA_LN0_TRX_REG;
	void __iomem *ln1 = ln0 + PEXTP_ANA_LANE_OFFSET;

	if (!phy->port) {
		mtk_phy_update_field(glb, EFUSE_GLB_INTR_SEL, trim[0] >> 23);
		mtk_phy_update_field(phy->ckm + MT6880_CKM_CONTROL, MT6880_CKM_TRIM, trim[1] >> 5);
		mtk_phy_update_field(ln0 + PEXTP_ANA_TX_REG, EFUSE_LN_TX_PMOS_SEL, trim[2] >> 1);
		mtk_phy_update_field(ln1 + PEXTP_ANA_TX_REG, EFUSE_LN_TX_PMOS_SEL, trim[2] >> 5);
		mtk_phy_update_field(ln0 + PEXTP_ANA_TX_REG, EFUSE_LN_TX_NMOS_SEL, trim[2] >> 17);
		mtk_phy_update_field(ln1 + PEXTP_ANA_TX_REG, EFUSE_LN_TX_NMOS_SEL, trim[2] >> 21);
		mtk_phy_update_field(ln0 + PEXTP_ANA_RX_REG, EFUSE_LN_RX_SEL, trim[3] >> 28);
		mtk_phy_update_field(ln1 + PEXTP_ANA_RX_REG, EFUSE_LN_RX_SEL, trim[4]);
		return;
	}

	mtk_phy_update_field(ln0 + PEXTP_ANA_RX_REG, EFUSE_LN_RX_SEL, trim[0]);
	mtk_phy_update_field(ln0 + PEXTP_ANA_TX_REG, EFUSE_LN_TX_PMOS_SEL, trim[0] >> 4);
	mtk_phy_update_field(ln0 + PEXTP_ANA_TX_REG, EFUSE_LN_TX_NMOS_SEL, trim[0] >> 8);
	mtk_phy_update_field(glb, EFUSE_GLB_INTR_SEL, trim[0] >> 12);
	if (phy->port == 1) {
		mtk_phy_update_field(ln1 + PEXTP_ANA_RX_REG, EFUSE_LN_RX_SEL, trim[0] >> 17);
		mtk_phy_update_field(ln1 + PEXTP_ANA_TX_REG, EFUSE_LN_TX_PMOS_SEL, trim[0] >> 21);
		mtk_phy_update_field(ln1 + PEXTP_ANA_TX_REG, EFUSE_LN_TX_NMOS_SEL, trim[0] >> 25);
	}
}

static int mt6880_pcie_phy_power_on(struct phy *generic_phy)
{
	struct mtk_pcie_phy *pcie_phy = phy_get_drvdata(generic_phy);
	struct mt6880_pcie_phy *phy = pcie_phy->mt6880;
	void __iomem *ctrl = phy->ckm + MT6880_CKM_CONTROL;
	u32 original = readl(ctrl);
	int ret;

	writel((original & ~MT6880_CKM_POWER_MODE) |
	       FIELD_PREP(MT6880_CKM_POWER_MODE, MT6880_CKM_PCIE_ON), ctrl);
	ret = clk_prepare_enable(phy->pipe);
	if (ret) {
		mtk_phy_update_bits(ctrl, MT6880_CKM_POWER_MODE, original);
		return ret;
	}
	mt6880_pcie_apply_trim(pcie_phy);
	dev_info(&generic_phy->dev, "P%u PHY calibration applied\n", phy->port);
	return 0;
}

static int mt6880_pcie_phy_power_off(struct phy *generic_phy)
{
	struct mtk_pcie_phy *pcie_phy = phy_get_drvdata(generic_phy);

	clk_disable_unprepare(pcie_phy->mt6880->pipe);
	return 0;
}

static const struct phy_ops mt6880_pcie_phy_ops = {
	.power_on = mt6880_pcie_phy_power_on,
	.power_off = mt6880_pcie_phy_power_off,
	.owner = THIS_MODULE,
};
