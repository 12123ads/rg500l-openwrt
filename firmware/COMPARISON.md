# RG500L-EU 固件能力与实测边界

原厂同机 5.15.150 备份用于核对板级行为，500L V1.21 包（内核仍 6.18.55，ABI 与旧 6.18.55 参考不同）作为同平台驱动、脚本和页面实现的主参考，本项目为保留原厂 LK 的 OpenWrt/6.18.67。三者的内核 ABI、分区布局和验收版本须分别核对；页面、设备树或原厂模块只能证明有相应实现。旧 6.18.55 OTA 与 `log/med500l-*` 的结果保留为历史证据。当前设备状态以[实机记录文首](EL2_FAILURE.md#当前状态)为准。下文 `log/…` 指本机 `work/firmware/log/…` 验收记录，不随仓库发布。

main 默认构建 direct/PPE，med 分支保留常驻 MED 配置。下表按发行批次标明验收范围。最新一轮跨模式升级的两个启动及联网回执见[实机记录](EL2_FAILURE.md#当前状态)。

## 比较基线

| 材料 | 可作的对照 |
| --- | --- |
| 原厂 5.15.150 | 同机备份、板级分区、原厂 CCCI、PPE/MED 和板级驱动行为。原厂整包、工程 F/O 包和本项目 AB256 的根区尺寸分别核对。[同机恢复材料](RECOVERY.md#同机恢复材料) |
| 500L V1.21 | 主参考：同平台驱动、拨号及管理界面实现；与旧 6.18.55 OTA 同 OpenWrt 基线但内核 ABI 不同，旧 `.ko` 保留并新增 WiFi/USB host 等模块。包内脚本不能证明本板短信到达、语音或外设工作。[逐项差异与核验回执](history/vendor-reference.md#v121-与旧参考包的差异) |
| 本项目 6.18.67 | 下表标明有效的版本、网络及窗口；旧版物理试验继续按原版引用。源码、离线消费者与现场结果分别计入。 |

## 能力矩阵

| 功能 | 完成的现场或离线观测 | 尚缺的证据 |
| --- | --- | --- |
| 升级、确认、同发行选槽 | A34→B35、B35→A36、A36→B37 均经标准 CLI 保留配置升级、S99 同步确认及附加包恢复。B37 修正了 ADB 默认 umask 下配置归档的创建权限；此前另有 LuCI 升级、同发行双槽独立启动与配置接续记录。`log/lan-netbird-usb-M0bwPbnM/b37-mirror-transaction.json` · `log/pcie-controlled-L4H9bRCA/check/default.json` | 镜像后的 A37 独立启动、异常回退。 |
| 有线 LAN 与 NetBird | B37 的 `10.0.0.1/24` 可向独立客户端分配租约，现场电脑获 `10.0.0.161/24` 并实际访问管理页和外网 HTTPS。NetBird 0.84.0 服务已运行且开机启用，内核 WireGuard 接口可创建；CLI 报 `NeedsLogin`。保留 Bootstrap 和 Argon，仅移除 Glass 及其中文包。`log/lan-netbird-usb-M0bwPbnM/host-wired-egress.txt` · `log/lan-netbird-usb-M0bwPbnM/netbird-status.txt` | NetBird 账号授权、对端握手和组网流量。 |
| 首页与 LuCI | 独立首页 r9 现场桌面和手机可见 64 秒持续取样，系统/射频中位 1.05/1.06 秒；原版布局 10 组同数据几何对照，r6 有实机点击及隔离短信/UCI 检查，r7 有配额绑定验证。A34 LuCI 三主题在 1280/390 px 浏览器操作，48 项无页面横溢，90 个图轴标签最小 13 px；修正后 Bootstrap、Argon 品牌回后台，Glass 品牌保持静态。[设计与例外](../DESIGN.md) · `log/webui-live-r9/result.json` · `log/luci-navigation-TflCxdiP/result.json` | 原版 150 毫秒推帧与本机鉴权采样的节奏不同。 |
| 蜂窝、IPv6 与统计 | 蜂窝 /64 分给有线 LAN，客户端自动选源、重拨后 PIO 更新、主机 WiFi 优先和计量接续有实测；B33 验证 APN 页面及本运营商 PLMN 自动/手动往返。`log/accept-1235-8MlHJzt5/` · `log/usb-board-OWflkMxi/plmn-current-operator-field.log` | PAP/CHAP 网络认证、其他运营商、长稳及运营商账单精度。 |
| 射频、小区、面板控制 | A34 实写 LTE/NR MIMO 并恢复；飞行模式跨普通重启保留 CFUN=4，返回 CFUN=1 后 WAN 上线；定时锁按真实时钟开窗、收窗恢复原列表，手工接管后未被抢回；NR 5QI 6 和 LTE QCI 6 有现场读数，RAT 19 邻区匹配仅有离线样本。`log/full-release-PJMHVnVK/field/evidence/flight-and-rf.json` · `log/neighbor-FOUSaOS2/receipt.json` | 手工名单只记录基带接受的配置，实际驻留另看 PCC/CA；EN-DC 仅状态读回，正向 NSA、SA/LTE 邻区身份仍缺。 |
| 配额与客户端限速 | A34 真实超额暂停 WAN，当期豁免后恢复；有线客户端既有 IPv4/IPv6 TCP 连接各实传上下行 128 KiB，限速类计数增长，停用后原连接恢复卸载。配额断网和限速默认关闭。`log/full-release-PJMHVnVK/field/evidence/quota-field.json` · `log/full-release-PJMHVnVK/field/evidence/rate-field.json` | 跨月、付费告警短信、USB 限速、多客户端满载。 |
| 短信 | A34 实机读取收件箱、SIM 容量和短信中心（SMSC）；本板仅提供 SMSC 查询，无写接口。分段发送、合并、归档、筛选、转发和删除已有实现或合成消费者；备份保留归档，排除付费待发账本。`log/full-release-PJMHVnVK/field/evidence/sms-readonly.json` · `log/webui-original-r6/` | 真实发送、对端送达、转发、从 SIM 删除短信及卡满处理。 |
| USB、管理工具与 UPnP | B33 实测设备模式 ECM/NCM/RNDIS、ADB、只读 AT、USB 共享开关、LAN/WAN 工具、原生 LuCI 内的 ttyd TLS 登录及 UPnP 本机映射；A34 收尾读到 ECM＋ADB、AT 关闭。当前源码普通构建保持 peripheral/high-speed，xHCI 寄存器/IRQ 描述保留但 disabled、无 role-switch；`RG_USB_MAXIMUM_SPEED=super-speed` 使用 `mt6890-usb3.dtsi` 的两条 PHY，把 LK 本机 trim 接到 Linux T-PHY，缺 trim 时回落 HS；旧 `ports-usb3.dtsi` 仅是 RAM 包装，NAND 仍拒绝。`rgusb.status` 只读暴露 maximum_speed、可观察时的 role 和 role_switch_registered；域 12 作为域 11 的父域并常开。8 项测试、14 个 USB 架构对象编译、dummy_hcd QEMU 480/5000 双向 ECM 与 AT/白名单拒绝通过；ADB 仅见接口和端点。以上均为离线/QEMU，无实机。`log/usb-board-OWflkMxi/phase1-final.json` · `log/usb-board-OWflkMxi/upnp-private-map.json` · `log/usb-parity-ftolqFjy/receipt.txt` | Host/自动 OTG 仍缺实际 VBUS/ID 接线、角色检测线及极性、电源控制与保护；xHCI/MTU3 DRD 代码内建不等于板子可切。SuperSpeed 实线缆/端口协商及外设枚举未实测，ADB 数据面未验；独立首页的跨端口终端尚未接通，现场 ttyd 关闭；UPnP 公网入站待验证。 |
| 转发与 PPE | 有线 IPv4/IPv6 TCP 和受控 UDP6 的 PPE 双向命中已有实测，TC96 仍走软件；短窗开启/关闭数据不能证明吞吐或 CPU 收益。`log/datapath-release27-AsRsRHV2/performance-summary.json` · `log/accept-1235-8MlHJzt5/` | 可比的长负载和 TC96 卸载。 |
| 温区、CPU 与 RTC | 20 个温区注册；共享 policy0 覆盖四核，schedutil、500–2000 MHz。有效最高温达到 95 °C 或读温失败时限 500 MHz，低于 93 °C 解除的路径有离线覆盖。序号 32 实测 RTC 校准及暖启动在网络前取时。`log/thermal-upgrade-89I5gSW7/` · `log/accept-136-xhSmBM60/` | NTC 实物映射与精度、CPU 实际时钟、实机热保护、离线冷启动及掉电保持。 |
| 机身与可选硬件 | 四路 GPIO 输出及恢复有历史实测；A34 面板可配置 RESET/WPS 短长按与指示灯并读回。默认按键只记录，指示灯由系统管理。当前源码增加 MT6330 Isink 三灯（air_plane/net_status/system）的标准 LED class 与 7 灯面板策略：air_plane 随飞行模式、net_status 随 WAN 并在手动接管时让权、system 默认亮，PMIC 与 GPIO 灯共用 `leds.lock`；当前源码的定向离线测试及暖启动双门已开初始化顺序复核通过（`log/led-parity-review-LptzXid5/review.md`）。A38 时尚未部署这些 LED 改动；本轮未补做实际灯位、颜色和亮度验收。`log/full-release-PJMHVnVK/field/result.json` | 灯的实物位置与颜色、实体按键去抖、PMIC 灯实际灯位/亮度；无板载 WiFi 配网、GNSS 定位或语音通话/录放的实机正证。 |
| PCIe 驱动与板树 | 单口预设 `RG_PCIE_PORT=0..3` 启用对应 RC、PHY 和所需域根，未选口的构建保留全禁用板树。四口沿用原厂共享 P0 PHY 角色选择、各自的校准与五个门时钟，P3 还使用 MAC3 的父域 19；可选子树仅在两份 SPM 状态都证实 OFF 时注册，拒绝本树不会撤销 MD/USB。序号 36 只开放 P1，同 ABI 的 RC 和 PHY 模块位于普通模块目录之外，设备端手动装载。`log/pcie-native-followup/source-contract.md` · `log/pcie-board-proof-Km3QvT8d/report.md` | 端点供电、参考时钟及引脚电气波形尚无实测。 |
| PCIe 空口训练 | A36 同机 P1 实测一次：PHY 完成校准，RC 报 Gen3 上限并选择设备树的 Gen2，VCORE 获准；释放复位后约 101 ms 报 `detect.quiet`、链路超时，回收前 PERST# 再次置位。两模块和 override 清除，两个域回到 OFF，五个 P1 时钟软件引用为 0，四个有 A36 测前读数的硬件门 Y→N；基带和管理联网持续。`log/pcie-controlled-L4H9bRCA/check/p1-kernel.txt` · `log/pcie-controlled-L4H9bRCA/check/after.json` | P0、P2、P3 未主动测试。无下游 BDF，端点配置事务、BAR、MSI/DMA、协商速率及宽度、ASPM 驻留与休眠恢复均未验证。 |

新构建默认 ECM、ADB 开、只读 AT 开、USB 共享关。保留配置升级沿用旧选项；B37 启动后实际应用该组合，宿主取得 USB 管理租约且未收到 DHCP 路由器或 DNS 选项，USB 默认路由为 0。运行中的 odhcpd 对 USB 禁用 RA/DHCPv6，nftables 对 USB→WAN 无转发跳转。同一 USB 物理口的 ACM 设备对 `AT` 返回 `OK`，ADB 和 USB 管理网页可用。上表 A34 与 B33 的结果为各自当时的配置。`log/lan-netbird-usb-M0bwPbnM/usb-physical-at.txt` · `log/lan-netbird-usb-M0bwPbnM/usb-host-dhcp.txt` · `log/lan-netbird-usb-M0bwPbnM/usb-confirmed-services.txt`

## MED 日用集成与验收边界

序号 38 及更早的日常蜂窝使用 direct/PPE。序号 39 使用常驻 MED 并保留 PPE，采用持久 UBIFS、正常看门狗、标准 sysupgrade 和 A/B 确认同步。B39 的验收覆盖首启、一次正常整机软件重启、配置持久性、设备及有线电脑双栈 HTTPS、管理首页登录和原生升级预检。A 槽的同步回执只覆盖镜像同步。[实机记录与配置差异](EL2_FAILURE.md#当前状态) · `log/med-daily39-mmfuez_z/completion.json`

已发布映射与 FE 时钟保持到本次启动结束，停止 ACK 不能证明 DMA 排空，运行中不释放映射。长稳、持续性能收益和硬件故障恢复仍待验收。[旧隔离候选的收发、重拨与停启实测](history/med-bringup.md#med-实验边界)
