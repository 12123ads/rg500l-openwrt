# RG500L-EU 三方固件对比

## 一、对比基线

| 系统 | 内核 | 平台 / 板型 | 引导和存储 | 证据及用途 |
|---|---|---|---|---|
| 原机 OpenWrt 23.05.3 | 5.15.150 | MT6890，RG500L-EU | 013424 原 A，根分区 280 MiB | 核对 SHA256SUMS.txt 中 `03_Slot_A/` 的 boot_a、rootfs_a、rootfs_sig_a、boot 配置与设备树、UBI 卷 0 及下列启动脚本。不同于后续 AB256 重分区测试包 |
| Cyber500L SNAPSHOT | 6.18.55 | MT6890，`gem6xxx/evb6890v1_64_cpe` | OTA 含双槽脚本，`root.squashfs` 实为 UBI，卷表 432/5，未提供卷 1 数据 | `tools/firmware-inventory.md` 与 OTA 对照同系列实现。不能当整机备份或套用地址和选槽逻辑 |
| 本工程 SNAPSHOT | 6.18.67 | MT6890，`mediatek/mt6890` | AB256 的 50 项 PMT，签验 LK 固定 A，原 B 已擦除，未重分配 | 正式 aonly 的 boot 清单、同次 verified.log 内核身份及[验收记录](../ROADMAP.md#当前基线和写入保护)。开发顺序见[板级适配计划](../ROADMAP.md#板级适配计划) |

参考 OTA `Cyber500L_cpe_op618_1019-ota.bin` 的 SHA-256 为 `d85c3078950e67a3023383bebd211183c3c622a312ca52c8416d6dc0ba406bf1`。启动头、长度、版本与摘要核对通过，包内 7491200 字节的 `boot-verified.img` 中 IKCONFIG 与解包 `kernel/config` 逐字节相同。

**原机材料复核**　原 A 的 rootfs_a 为 293601280 字节，共 1120 个擦除块。核对 UBI 头、两份卷表和只读根的 396 个逻辑块，未使用可写层。boot 和根卷的载荷摘要、证书内签名及公钥关联一致，公钥指纹与本工程测试密钥不同。这里只能证明材料内部一致。该备份两份 Preloader 的对应程序窗口也与旧机最近一次只读实测不同，不能用来预测旧机复位。

**配置差集**　原机 5.15.150 与 Cyber 6.18.55 两份 IKCONFIG 取赋值恰为 y 或 m 的 CONFIG 名称交集，扣除正式 6.18.67 内核配置中有任意显式赋值的名称，得到 **677 项**。忽略注释及 `# CONFIG_… is not set`。旧采样为 680，未用片段或开关数量推算。含框架依赖、改名和替代实现，不能当作缺失驱动数。

下表“启用”指配置，“含”指包内实现，“树”指设备树声明，均不证明运行。原机服务、模块与脚本凡标“历史”均为历史采样，本次未复核。Cyber 的树、模块和程序分别查 `devicetree/mt6890.dts`、`modules/SHA256SUMS`、`system-elf/files.txt` 和 `rootfs-src/`。本机历史状态指早期 6.18.67 采样，未重新接机。缺少同名配置不能否定硬件存在。

## 二、必须补齐

| 编号 | 功能 | 原机 5.15.150 | 解包 6.18.55 | 本机 6.18.67 | 缺口与影响 | 计划阶段 |
|---|---|---|---|---|---|---|
| 必01 | 下载模式重启 | SYSCON_REBOOT_MODE 启用 | SYSCON_REBOOT_MODE 启用 | REBOOT_MODE 与 SYSCON_REBOOT_MODE 启用，procd 入口和驱动绑定已见 | 无短接握手、随后普通重启回 A 及 AT 可达性各待实测 | 阶段一 启动可靠性与维护入口 |
| 必02 | A 槽启动计数处理 | S99zmtk_boot_done 已链接，按优先级清当前槽计数 | 两份相关脚本与原机逐字节一致 | LK 固定 A，health 只读核对四副本，已确认可识别 0–6 | Preloader 先选 loader_ext，特定复位再递增。空 B 无法回退 | 阶段一 启动可靠性与维护入口 |
| 必03 | SoC LVTS 温度 | MTK_SOC_THERMAL_LVTS 启用，历史 thermal_core | LVTS 启用，含 thermal_core 与 thermal_intf | 树声明 MT6880 LVTS，历史未绑定 | 缺校准和有效 SoC 温区，无法核实限频依据 | 阶段二 电源总线和测温 |
| 必04 | 主板 NTC 温度 | MTK_BOARD_THERMAL 启用 | 板温启用，树有四路 NTC | 四个节点引用 AUXADC 与查表，历史未绑定 | 接线和故障读数未核，板温不可依赖 | 阶段二 电源总线和测温 |
| 必05 | PMIC 温度 | MTK_PMIC_THERMAL 启用 | MTK_PMIC_THERMAL 启用，树有 PMIC 温区 | 树有 MT6330 测温定义 | 缺通道、校准验证，不能以 SoC 温度代替 | 阶段二 电源总线和测温 |
| 必06 | 基带温控 | MTK_MD_THERMAL、MUTT 启用 | MD、MUTT、TX_POWER、SCG_OFF 启用 | CCCI 已有，树有冷却映射 | 缺策略事件、节流及恢复反馈 | 阶段三 调频、节能与热保护 |
| 必07 | RF 射频温控 | MTK_MD_RF_THERMAL 启用 | RF、IPI、TRM 启用 | RF 数据源及反馈待核实 | 无法分辨射频与 MD 侧限制 | 阶段三 调频、节能与热保护 |
| 必08 | CPU 动态调频 | CPU_FREQ 启用，历史 cpufreq | CPU_FREQ 启用，共享性能域 | 树有 cpufreq-hw，历史 CPU_FREQ 关闭 | 频表及调节未证实，性能和热控联动未知 | 阶段三 调频、节能与热保护 |
| 必09 | CPU Idle | CPU_IDLE、ARM_PSCI_CPUIDLE 启用 | PSCI Idle 启用，三级状态 | 树有三级状态，历史 CPU_IDLE 关闭，正式 PM_SLEEP、SUSPEND 启用 | 驻留、唤醒和功耗收益未知 | 阶段三 调频、节能与热保护 |
| 必10 | DVFSRC | MTK_DVFSRC 启用 | MTK_DVFSRC 及 HELPER 启用 | COMMON_CLK_MT6890 编入专用实现，Vcore 请求 2 | 固件反馈待核实，不能推算实际电压 | 阶段三 调频、节能与热保护 |
| 必11 | PMIC Wrapper | MTK_PMIC_WRAP 启用 | PWRAP 启用，树有 pwrap@1000d000 | 同址声明，序号 5 两版 MTK_PMIC_WRAP 均关闭 | 三棵树的时钟缓冲器 pwrap 属性均指向 PMIF-M，独立 Wrapper 缺消费者证据 | 阶段二 电源总线和测温 |
| 必12 | SPMI / PMIF | SPMI_MTK_PMIF 启用 | PMIF 启用，树有 MT6330 | 树声明 PMIF-M、PMIF-P | 总线枚举和只读身份待核，影响子设备 | 阶段二 电源总线和测温 |
| 必13 | MT6330 核心驱动 | MFD_MT6330、REGULATOR_MT6330 启用 | 核心和调压器启用 | 树有子节点，CCCI 供电钩子为弱空实现 | 沿用启动供电，Linux 接管未证实 | 阶段二 电源总线和测温 |
| 必14 | RESET 按键 | KEYBOARD_GPIO 启用，历史 ql_key_controller | GPIO 键启用，含 ql_key_controller | 历史整组探测 -22，RESTORE 键码 6 不受支持 | 恢复事件不可用，不能推断引脚损坏 | 阶段四 按键、状态与时钟 |

- 原机与 Cyber 的 `etc/init.d/zmtk_boot_done` 和 `lib/upgrade/bootctrl.sh` 均已核对。识别 AB0 后，脚本用两槽优先级确定当前槽。即使 A 成功位已置，`ql_ab_status_check` 仍会在 A 的 retry 非零时尝试清零。另一槽 retry 大于 3 时还可能触发同步。这个 3 属于 Linux 脚本的修复策略，独立于 Preloader 的大于 5 切槽判断。存在启动链接不能证明现场执行成功。型号版不导入这组写操作，见[固定 A](aonly.py) 和[只读检查](full/rgfull.c)。
- [下载请求](target/procd-download.patch)使用 system.reboot_download 和 RESTART2。旧计划记未绑定，后续实机只读核验已见接口及绑定。看门狗复位与传递下载原因分开；手动 BROM/DA 写过渡 boot、USB 枚举及请求返回均不能证明免短接。
- 两参考均启用 MTK_MD_THERMAL_MUTT、MTK_MD_THERMAL_TX_POWER、MTK_MD_THERMAL_SCG_OFF、MTK_THERMAL_IPI 与 MTK_THERMAL_TRM。Cyber 的 thermal_core、thermal_intf 属用户态，内核策略与服务是否协同待核。本机历史 THERMAL、HWMON 关闭，仅说明 Linux 监测与协同缺口。温区可用 [soak](soak.py) 观测，不能由此判断硬件保护失效。
- 两棵 6.18 树的 `mediatek,cpufreq-hw` 均从 0x11bc10 起、长 0x120，性能域与空闲状态均有声明。匹配名不能证明频表有效。[本机树](../kernel/mt6890.dtsi)中 MT6330 在 spmi@10026000 下，含调压器、AUXADC、RTC、按键和灯。PWRAP 独立核对。`ccci_pmic_glue.c` 的 vmd1_pmic_setting_on/off 未承担调压。LVTS 与 RTC 仍需核对芯片匹配。

## 三、性能及日常使用

| 编号 | 功能 | 原机 5.15.150 | 解包 6.18.55 | 本机 6.18.67 | 缺口与影响 | 计划阶段 |
|---|---|---|---|---|---|---|
| 日01 | 硬件 NAT | HW_NAT 启用，卷 0 含 hw_nat.ko | HW_NAT 启用，含 hw_nat.ko | NET_MEDIATEK_SOC 与 nft 流表路径已有，mt6890_data 未启用 PPE 卸载 | 蜂窝硬件命中和收益未验，网口测试暂停 | 阶段五 USB、诊断和转发 |
| 日02 | USB 3.0 | 双角色启用，历史 usb.init | 树声明 super-speed，含 usb.init | 板级覆盖 high-speed，USB3 PHY 禁用 | 线缆、供电及实际协商待核 | 阶段五 USB、诊断和转发 |
| 日03 | USB AT 串口 | ACM 启用，历史组合脚本 | ACM 启用，脚本含 acm.gs0 等 | 有内部 AT，未开放主机串口 | 缺 ACM 与后台通道仲裁 | 阶段五 USB、诊断和转发 |
| 日04 | USB ADB | S30usb.init 有 FunctionFS 和 adbd_usb 分支 | FunctionFS 启用，含 adbd_usb | 序号 5 两版 USB_CONFIGFS_F_FS 均关闭，无 adbd，维护走 SSH | 未证实授权调试 | 阶段六 按需能力 |
| 日05 | USB OTG | USB_MTU3_DUAL_ROLE 启用，树声明 otg、super-speed | 双角色启用 | 序号 5 两版固定 peripheral，USB_ROLE_SWITCH 关闭 | 主机供电与切换未核，可能中断管理 | 阶段六 按需能力 |
| 日06 | USB ECM | 历史 usb_net.ko，网络组合待核 | 含 usb_net.ko、ecm.gs8 分支 | USB_CONFIGFS_ECM 启用，rg-usb 配置，USB SSH 实机通过 | 改组合须保留隔离管理网 | 阶段五 USB、诊断和转发 |
| 日07 | RTC 实时时钟 | RTC_DRV_MT6330 启用 | 同驱动启用，树有 RTC | 树声明，历史 RTC_CLASS 关闭 | 离线取时与掉电保持未知 | 阶段四 按键、状态与时钟 |
| 日08 | AUXADC 采样 | MEDIATEK_MT635X_AUXADC 启用 | 同配置启用，有 IIO 读取代码 | MT6330 子节点声明 | 倍率及单位未核，影响板温与 PMIC 测温 | 阶段二 电源总线和测温 |
| 日09 | 电源管理服务 | 历史 ql_powerd | 含 ql_powerd | 运行集未纳入 | 电源事件职责待核，避免重复动作 | 阶段四 按键、状态与时钟 |
| 日10 | 状态灯 | LEDS_MT6330 启用 | PMIC 灯启用，树有三路 | 历史四路 GPIO 已注册，三路 PMIC 未注册 | 装配及触发对应关系未知 | 阶段四 按键、状态与时钟 |
| 日11 | WPS 按键 | KEYBOARD_GPIO 启用 | GPIO 键启用，含按键服务 | WPS 键码 7 与 RESTORE 同组失败 | 缺独立事件，不推断无线硬件 | 阶段四 按键、状态与时钟 |
| 日12 | 基带日志 | 历史 mdlogger | 含 emdlogger1 | CCCI 有 MD_LOG 通道，运行集无对应采集器 | 缺有界脱敏诊断 | 阶段五 USB、诊断和转发 |
| 日13 | PCIe | PCIE_MEDIATEK_COLGIN 启用，树中四控制器为 okay | 同驱动启用 | 序号 5 两版 PCI 关闭，四控制器均为 disabled | 引出及外设未核，扩展不可假定 | 阶段六 按需能力 |
| 日14 | GPS / GNSS | 卷 0 含 gps_drv.ko、S54mtk_agpsd | 含 gps_drv.ko、mtk_agpsd | CCCI 有 GPS 通道，运行集无定位服务 | 缺天线与有效定位证据 | 阶段六 按需能力 |
| 日15 | 语音及音频 | 卷 0 含 S55speech_daemon、S57audio-ctrl-service | 含两服务及 AFE 控制程序 | 有 RIL，未纳入音频服务 | 录放与通话链路待核 | 阶段六 按需能力 |

- 两参考均启用双角色、ACM 和 FunctionFS。Cyber 的 `etc/init.d/usb.init` 有多种组合，未证明原机协商速率、ECM 或 RNDIS。对照[板级覆盖](../kernel/rg500l.dts)、[管理网](files/etc/init.d/rg-usb)、[网络补丁](../kernel/patches/982-rg500l-net.patch)和 [PPE 接口](target/ppe-api.diff)，可编译、软件卸载、硬件命中分开判断。
- [运行集](vendor.py)的 SERVICES 包含 CCCI 初始化与文件服务、网络、RIL、atci_service、atcid 和 mipc_submonitor 等，CLIENTS 仅 mipc_wan_cli、ql_datacall。按键服务不等于驱动绑定。RESTORE/WPS 的 GPIO 偏移和键码分别恰为 6/7。三路 PMIC 灯为 5g_evb_air_plane、5g_evb_net_status、5g_evb_system。

## 四、应用层对照

仅对照，未排期。

以上排期说明和下表“当前覆盖”为三方对比时的快照。后续实现见[序号 3 的应用和验收边界](MODEL.md#luci-蜂窝工具)。原厂 5.15.150 根内的 gps_drv.ko 和 hw_nat.ko 与参考机 6.18.55 对应模块都不能直接装进本工程 6.18.67。两边的定位、音频和调试程序存在，但型号版不因设备节点存在就启用这些服务。

| 功能 | 解包入口 | 依赖 | 当前覆盖 | 用户影响 |
|---|---|---|---|---|
| 5G 信息面板 | modem/cmodem-home.js | cmodem_api.lua、MIPC | 新构建首页提供脱敏状态及连接控制，保留 LuCI | 可查基本制式和信号，无完整射频详情 |
| 信号历史曲线 | usr/bin/cmodem-signal-historyd | 回环 10240 | 仅当前 CSQ，首页曲线为接口速率 | 无历史信号回放 |
| 短信管理 | modem/cmodem-sms.js | 短信 API | 无页面 | 不能收发管理 |
| 短信后台服务 | usr/bin/cmodem-smsd、etc/init.d/cmodem-sms-api | 回环 10241、基带 | 未引入 | 无后台消息处理 |
| 短信转发 | usr/bin/cmodem-smsd | 转发规则、通知渠道 | 未引入 | 无自动转发 |
| 锁频与锁小区 | modem/cmodem-lock.js | MIPC、AT | 仅连接控制 | 不能指定频点或小区 |
| AT 调试页面 | modem/cmodem-at.js | 控制器、AT 通道 | 仅内部查询 | 无外部命令入口 |
| 流量统计 | modem/cmodem-traffic.js、usr/bin/ccmni-traffic-monitor.sh | 动态 WAN 计数 | 接口累计字节与内存速率曲线 | 无分日统计 |
| 流量持久化 | usr/bin/ccmni-traffic-monitor.sh | UCI、etc/ccmni-traffic | 无落盘历史 | 重启不保留曲线 |
| 供电电压显示 | cmodem_api.lua | IIO VSYSNS/BATADC 或 power_supply | 无可靠读数 | 不显示电压 |
| LuCI 蜂窝状态卡片 | dashboard/include/15_cmodem-cellular.js、status/include/15_cmodem-cellular.js | 蜂窝状态 API | 独立首页与 LuCI 状态页 | 无原仪表盘嵌入卡 |

路径相对 `rootfs-src/`，JS 相对 `www/luci-static/resources/view/`，控制器在 `usr/lib/lua/luci/controller/modem/cmodem_api.lua`。本工程对照 `rg500l-modem/files/usr/libexec/` 下的 `rpcd/rg500l`（status/up/down/redial）、`rg500l/radio` 与 LuCI `rg500l/status.js`。新首页指源码集成，未刷入本机。USB AT 和 ADC 只涉及板级接口。

## 五、已有能力与复用边界

- 早期实测和采样记录四核在线、CCCI/CCMNI、双 RTL8221B（PHY 1/3）、NAND/ECC、UBI/UBIFS、30 秒看门狗、pstore/ramoops 和后台 AT。两参考和正式内核均启用 MTK_ECCCI_DRIVER、PSTORE。首版 A 经 5G NR 访问公网，固定 A 初期另有一次冷启动记录。SPI/I²C、RNDIS、大容量存储、SIM 扩展仅对照，未作新验收。
- 原版在线升级停基带时出现对齐异常，修复后手动写过渡 boot（内置根），再经 LuCI 保留配置升级。正式内核及根摘要匹配，`/rom` 来自 `/dev/ubiblock0_0`，UBIFS 就绪。24/916 LEB 仅为该次根卷和配置卷验收值。六份配置原文及 UCI 导出一致，USB SSH、HTTPS LuCI、firewall4 实机通过。重置仅 QEMU 通过。保留签验、PMT、NAND 写保护、LuCI 和 SSH，只验当次改动，网口测试暂停。
- 配置、DTS 供对照，脚本和 Lua/JS 需适配接口。汇编与局部重建 C 只能定位行为，邻仓无完整 SDK，`port/config-6.12` 属另一条线。177 个 6.18.55 模块须按目标源码及 ABI 重建。不要照搬双槽同步或回退、全套启动脚本、Telnet、旧 Web 后台、工厂或无线测试、全量日志。
