# RG500L-EU 待验证事项

当前槽位与最后实测只在[实机状态](firmware/EL2_FAILURE.md#当前状态)维护；已有能力及其适用范围见[能力对照](firmware/COMPARISON.md)。下表只列尚待取得的证据，不重复部署过程。

| 待确认的结论 | 需要的条件或观测 |
| --- | --- |
| 已同步对端的独立启动与异常回退 | 新启动 ID、实际根 MTD、事务及恢复回执；同步完成不能代替独立启动。[选槽与接续](firmware/INSTALL.md#独立启动已镜像的同发行槽) |
| 共享 CCIF Q5 的长期表现 | 在更长的同一次运行中关联 Q5 错误、SIM 查询与 WAN 状态。[历史修复与现场证据](firmware/history/field-el2.md#共享控制队列阻塞与蜂窝恢复) |
| 蜂窝长稳、PPE 性能收益、限速容量 | 可比的持续双向负载、CPU 和吞吐测量；USB 限速、多客户端满载及 TC96 有线接收另验。 |
| 不同网络上的认证与无线能力 | PAP/CHAP APN、其他运营商 SIM、有效 NSA 网络；NR SA/LTE 邻区身份及 EN-DC 实际驻留需要现场样本。 |
| 短信投递、转发、满卡与删除 | 可承担费用及数据变更的测试卡、对端收件回执；真实短信提醒、跨月结算与账单精度需完整账期。SMSC 当前只可查询。 |
| UPnP 公网入站 | 可入站的公网地址与独立外部客户端。 |
| 温度、电源及面板 | 实物测温、可控温度边界、实际按键与指示灯，核对 NTC、保护、去抖、灯位/颜色/亮度；RTC 保持需独立断电及离网时钟基准。 |
| USB Host/自动 OTG、SuperSpeed、GNSS、语音与板载 WiFi | 本板 ID 接线、VBUS 5 V 来源、使能极性与保护资料；实板 SS 协商、Host 外设枚举、GNSS/语音/WiFi 功能回执。离线/QEMU 或内建 DRD 代码不代替实板验收。阻塞依据：`work/firmware/log/usb-role-power-n58qKePC/receipt.md`。 |
| PCIe P0、P2、P3 与端点 | 已知供电/接线的端点，以及枚举、BAR、MSI、DMA 回执；P1 空口训练范围见[能力矩阵](firmware/COMPARISON.md#能力矩阵)。 |
| MED 硬件异常恢复、异常复位与运行中 DMA 回收 | MD/MED 硬件故障实测；FDMA/MDMA 停取、在途写完成、复位/总线保护覆盖与解除顺序定义。ACK、环索引相等和 TCM 恢复不能作回收凭据，当前实现保留已发布映射。[已验边界](firmware/COMPARISON.md#med-日用集成与验收边界) · `work/firmware/log/med-firmware-stop-followup/result.json` |
