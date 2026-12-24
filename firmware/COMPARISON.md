# RG500L-EU 固件能力与实测边界

原厂同机 5.15.150 备份用于核对板级行为，500L 6.18.55 包用于对照同平台驱动、脚本和页面，本项目为保留原厂 LK 的 OpenWrt/6.18.67。三者的内核 ABI、分区布局和验收版本须分别核对；页面、设备树或原厂模块只能证明有相应实现。当前设备身份见[实机状态](EL2_FAILURE.md)；下文 `log/…` 指本机 `work/firmware/log/…` 验收记录，不随仓库发布。

## 比较基线

| 材料 | 可作的对照 |
| --- | --- |
| 原厂 5.15.150 | 同机备份、板级分区、原厂 CCCI、PPE/MED 和板级驱动行为。原厂整包、工程 F/O 包和本项目 AB256 的根区尺寸分别核对。[同机恢复材料](RECOVERY.md#同机恢复材料) |
| 500L 6.18.55 | 同平台驱动、拨号及管理界面实现；`cmodem-home.js` 的服务小区和聚合、`cmodem-sms.js` 的收发管理可对照。包内脚本不能证明本板短信到达、语音或外设工作。 |
| 本项目 6.18.67 | 下表标明有效的版本、网络及窗口；旧版物理试验继续按原版引用。源码、离线消费者与现场结果分别计入。 |

## 能力矩阵

| 功能 | 完成的现场或离线观测 | 尚缺的证据 |
| --- | --- | --- |
| 升级、确认、同发行选槽 | A34→B35、B35→A36 均经标准 CLI 保留配置升级、S99 同步确认及附加包恢复；此前另有 LuCI 保留配置升级、同发行双槽独立启动及状态接续。`log/pcie-controlled-L4H9bRCA/check/default.json` · `log/q5-fix-7p8UymjG/result.json` | B36 独立启动、异常回退。 |
| 首页与 LuCI | 独立首页 r9 现场桌面和手机可见 64 秒持续取样，系统/射频中位 1.05/1.06 秒；原版布局 10 组同数据几何对照，r6 有实机点击及隔离短信/UCI 检查，r7 有配额绑定验证。A34 LuCI 三主题在 1280/390 px 浏览器操作，48 项无页面横溢，90 个图轴标签最小 13 px；修正后 Bootstrap、Argon 品牌回后台，Glass 品牌保持静态。[设计与例外](../DESIGN.md) · `log/webui-live-r9/result.json` · `log/luci-navigation-TflCxdiP/result.json` | 原版 150 毫秒推帧与本机鉴权采样的节奏不同。 |
| 蜂窝、IPv6 与统计 | 蜂窝 /64 分给有线 LAN，客户端自动选源、重拨后 PIO 更新、主机 WiFi 优先和计量接续有实测；B33 验证 APN 页面及本运营商 PLMN 自动/手动往返。`log/accept-1235-8MlHJzt5/` · `log/usb-board-OWflkMxi/plmn-current-operator-field.log` | PAP/CHAP 网络认证、其他运营商、长稳及运营商账单精度。 |
| 射频、小区、面板控制 | A34 实写 LTE/NR MIMO 并恢复；飞行模式跨普通重启保留 CFUN=4，返回 CFUN=1 后 WAN 上线；定时锁按真实时钟开窗、收窗恢复原列表，手工接管后未被抢回；NR 5QI 6 和 LTE QCI 6 有现场读数，RAT 19 邻区匹配仅有离线样本。`log/full-release-PJMHVnVK/field/evidence/flight-and-rf.json` · `log/neighbor-FOUSaOS2/receipt.json` | 手工名单只记录基带接受的配置，实际驻留另看 PCC/CA；EN-DC 仅状态读回，正向 NSA、SA/LTE 邻区身份仍缺。 |
| 配额与客户端限速 | A34 真实超额暂停 WAN，当期豁免后恢复；有线客户端既有 IPv4/IPv6 TCP 连接各实传上下行 128 KiB，限速类计数增长，停用后原连接恢复卸载。配额断网和限速默认关闭。`log/full-release-PJMHVnVK/field/evidence/quota-field.json` · `log/full-release-PJMHVnVK/field/evidence/rate-field.json` | 跨月、付费告警短信、USB 限速、多客户端满载。 |
| 短信 | A34 实机读取收件箱、SIM 容量和短信中心（SMSC）；本板仅提供 SMSC 查询，无写接口。分段发送、合并、归档、筛选、转发和删除已有实现或合成消费者；备份保留归档，排除付费待发账本。`log/full-release-PJMHVnVK/field/evidence/sms-readonly.json` · `log/webui-original-r6/` | 真实发送、对端送达、转发、从 SIM 删除短信及卡满处理。 |
| USB、管理工具与 UPnP | B33 实测设备模式 ECM/NCM/RNDIS、ADB、只读 AT、USB 共享开关、LAN/WAN 工具、原生 LuCI 内的 ttyd TLS 登录及 UPnP 本机映射；A34 收尾读到 ECM＋ADB、AT 关闭。`log/usb-board-OWflkMxi/phase1-final.json` · `log/usb-board-OWflkMxi/upnp-private-map.json` | 独立首页的跨端口终端尚未接通，现场 ttyd 关闭；USB 主机供电、外设枚举、SuperSpeed 协商及传输、UPnP 公网入站均待验证。 |
| 转发与 PPE | 有线 IPv4/IPv6 TCP 和受控 UDP6 的 PPE 双向命中已有实测，TC96 仍走软件；短窗开启/关闭数据不能证明吞吐或 CPU 收益。`log/datapath-release27-AsRsRHV2/performance-summary.json` · `log/accept-1235-8MlHJzt5/` | 可比的长负载和 TC96 卸载。 |
| 温区、CPU 与 RTC | 20 个温区注册；共享 policy0 覆盖四核，schedutil、500–2000 MHz。有效最高温达到 95 °C 或读温失败时限 500 MHz，低于 93 °C 解除的路径有离线覆盖。序号 32 实测 RTC 校准及暖启动在网络前取时。`log/thermal-upgrade-89I5gSW7/` · `log/accept-136-xhSmBM60/` | NTC 实物映射与精度、CPU 实际时钟、实机热保护、离线冷启动及掉电保持。 |
| 机身与可选硬件 | 四路 GPIO 输出及恢复有历史实测；A34 面板可配置 RESET/WPS 短长按与指示灯并读回。默认按键只记录，指示灯由系统管理。`log/full-release-PJMHVnVK/field/result.json` | 灯的实物位置与颜色、实体按键去抖、PMIC 网络灯；无板载 WiFi 配网、GNSS 定位或语音通话/录放的实机正证。 |
| PCIe 驱动与板树 | 单口预设 `RG_PCIE_PORT=0..3` 启用对应 RC、PHY 和所需域根，未选口的构建保留全禁用板树。四口沿用原厂共享 P0 PHY 角色选择、各自的校准与五个门时钟，P3 还使用 MAC3 的父域 19；可选子树仅在两份 SPM 状态都证实 OFF 时注册，拒绝本树不会撤销 MD/USB。序号 36 只开放 P1，同 ABI 的 RC 和 PHY 模块位于普通模块目录之外，设备端手动装载。`log/pcie-native-followup/source-contract.md` · `log/pcie-board-proof-Km3QvT8d/report.md` | 端点供电、参考时钟及引脚电气波形尚无实测。 |
| PCIe 空口训练 | A36 同机 P1 实测一次：PHY 完成校准，RC 报 Gen3 上限并选择设备树的 Gen2，VCORE 获准；释放复位后约 101 ms 报 `detect.quiet`、链路超时，回收前 PERST# 再次置位。两模块和 override 清除，两个域回到 OFF，五个 P1 时钟软件引用为 0，四个有 A36 测前读数的硬件门 Y→N；基带和管理联网持续。`log/pcie-controlled-L4H9bRCA/check/p1-kernel.txt` · `log/pcie-controlled-L4H9bRCA/check/after.json` | P0、P2、P3 未主动测试。无下游 BDF，端点配置事务、BAR、MSI/DMA、协商速率及宽度、ASPM 驻留与休眠恢复均未验证。 |

## MED 实验边界

生产蜂窝路径使用 direct。历史 MED 物理试验在握手后出现 MCU 断言，移动 FE 初始化顺序后仍缺完整传输。HNAT 元数据归还、分片 BAT 发布和 BID 边界修改只经离线验证；MDMA、FDMA 在热重启时停收请求及排空事务仍缺硬件证明，实验停在离线。[故障签名](EL2_FAILURE.md#已排查的路径) · `log/med-port-UTXYLuWK/` · `log/med-freeze-sRbzIJ/` · [恢复前提](RECOVERY.md#med-临时启动与冷机隔离)
