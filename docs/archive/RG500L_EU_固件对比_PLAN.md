# RG500L-EU 三方固件对比与适配计划

> 历史计划，正文中的链接示例以当时拟编辑的文件为起点。实际成果见[三方固件对比](../../firmware/COMPARISON.md)、[板级适配计划](../../ROADMAP.md#板级适配计划)和[当前基线和写入保护](../../ROADMAP.md#当前基线和写入保护)。现场操作以最新记录为准。

## 背景

把原机 5.15.150、Cyber500L 解包 6.18.55、当前自研 6.18.67 的对比全部写进仓库文档。将第二部分 14 项必补能力和第三部分 15 项性能及日常功能逐项列入开发计划，第四部分 11 项 cmodem 应用只记录差异。交付物为中文对比文档、路线图和相关入口，本次执行到文档可查、可随源码分发为止，不开发驱动、不访问设备、不构建或刷写固件。

## 实施步骤

### 1. 建立三方对比基线

在仓库根目录的 `firmware/COMPARISON.md` 新建「RG500L-EU 三方固件对比」。现有 `firmware/README.md` 侧重架构，`ROADMAP.md` 侧重进度，都没有这套三方矩阵。沿用中文 Markdown 表格和相对链接。若文件已存在，合并到同名小节并保留无关内容，不重复建表。

- 开篇用一张表列系统、内核、平台、板型、引导布局、材料用途。原机 013424 备份（OpenWrt 23.05.3，Linux 5.15.150）用于原机行为和服务参考；Cyber500L SNAPSHOT（Linux 6.18.55，MT6890 SDK，`gem6xxx/evb6890v1_64_cpe`）用于同内核系列的实现对照；当前 SNAPSHOT（Linux 6.18.67，`mediatek/mt6890`）是开发基线。三者均为 MT6890。区分原机旧布局、参考 OTA 的双槽脚本和本机 AB256 表上的 A-only，禁止套用参考地址或把 OTA 当作整机备份。
- 写明证据来源。原机 `boot_a` 的 IKCONFIG、设备树及 `rootfs_a` 的 UBI 卷 0；参考 `Cyber500L_cpe_op618_1019-ota.bin`（SHA-256 `d85c3078950e67a3023383bebd211183c3c622a312ca52c8416d6dc0ba406bf1`）内 `boot-verified.img` 的 IKCONFIG 与解包 `kernel/config` 逐字节一致；当前依据 2026-12-15 已采集的 `/proc/config.gz`、运行设备树、驱动绑定、启动日志与本仓库板级源码。外部证据只给材料名和包内相对路径，不生成失效的跨仓库链接，不分发私有材料、原始日志、绝对主机路径或设备标识。
- 从现有记录注明 680 的统计口径：两份参考各取值为 y 或 m 的同名 CONFIG 项的交集，减去当前配置里有赋值的名称。该数含框架依赖、改名和替代实现，不等于驱动数量。明确区分「配置启用」「包内有实现」「实机已观测」「待验证」「功能由其他路径提供」。无证据写「未核实」，不能从单个配置缺失推断硬件不存在、保护失效或测速结果。
- 复用 `kernel/sourcekit.py` 的显式 `TOP` 清单，在 `firmware/HEALTH.md` 前加一行 `firmware/COMPARISON.md`，使新文档和入口随源码包一起分发。已有 `selected()` 和 `manifest()` 不改，不引入通配打包。清单若已有该项不重复加。此为唯一非 Markdown 编辑。

### 2. 写全差异、功能影响与复用边界

在同一文档按下列顺序写 `## 一、对比基线`（上一步的内容）、`## 二、必须补齐`、`## 三、性能及日常使用`、`## 四、应用层对照`、`## 五、已有能力与复用边界`。二、三各一张表，列为「编号、功能、原机 5.15.150、解包 6.18.55、实机 6.18.67、缺口与影响、计划阶段」。每项一行，编号及阶段按步骤 3，当前列同时区分替代方案、未启用、未绑定和未实测。把下列依据写在相关行或紧随表格的短说明里。

- **启动**。两套参考均有 `zmtk_boot_done` 的计数清理与双槽同步分支；当前 `firmware/nand/01_rg500l_resident` 接受已确认 A 的计数 0–6，现场控制头 `0f0101000e000100` 为已确认、计数 1，接受计数不等于已清零。正常 LK 已固定 A，原 Preloader 仍在 LK 前处理槽状态。写成条件性风险，不宣称每次重启累加或达到某值一定切槽。两套参考启用 `SYSCON_REBOOT_MODE`，当前有 `syscon-reboot-mode` 子节点（offset 0x24、mask 0x0f、mode-download 9）但未绑定；看门狗工作与重启原因传递分开。不能保证某条 AT 指令或启用一个开关就能进 BROM。
- 原机实证与解包证据分栏引用。原机已见 `cpufreq`、`thermal_core`、`ql_powerd`、`ql_key_controller`、`usb.init`、`adbd_usb`、`mdlogger`、`mtk_agpsd`、`speech_daemon`、`audio-ctrl-service`、`gps_drv.ko`、`hw_nat.ko` 和 `usb_net.ko`。两套参考都启用了 `KEYBOARD_GPIO`、`RTC_DRV_MT6330`、`LEDS_MT6330`、`MEDIATEK_MT635X_AUXADC`、`PCIE_MEDIATEK_COLGIN`、`MTK_ECCCI_DRIVER` 和 `PSTORE`。当前 PCI 未启用，四个 PCIe 控制器未绑定；RTC_CLASS 未启用；已保留 CCCI 和 pstore。温度观测可复用 `firmware/soak.py` 已有的 thermal zone 采集。
- **热与功耗**。两套参考均启用 LVTS、板级、基带、RF、CPUFreq、PSCI Idle、DVFSRC、PWRAP、PMIF、MT6330 相关配置。6.18.55 另列 `MTK_PMIC_THERMAL`、`MTK_MD_THERMAL_MUTT`、`MTK_MD_THERMAL_TX_POWER`、`MTK_MD_THERMAL_SCG_OFF`、`MTK_THERMAL_IPI`、`MTK_THERMAL_TRM` 与 `thermal_core`、`thermal_intf` 的角色。当前 THERMAL、HWMON、CPU_FREQ、CPU_IDLE 关闭，LVTS 和 NTC 未绑定；只据此判断 Linux 监测与协同调节的缺口。两棵 6.18 树有 `mediatek,cpufreq-hw`（0x11bc10、长度 0x120）和 CPU 性能域、空闲状态。主线匹配字符串不证明频表和固件协作可用。现有通用 LVTS、RTC 匹配表未见 MT6880 LVTS、MT6330 RTC，需芯片适配。
- **电源与外设依赖**。以 `kernel/mt6890.dtsi` 和参考 `devicetree/mt6890.dts` 为准。SPMI 主控制器 `spmi@10026000`（PMIF-M）下为 MT6330，子功能包括 AUXADC、调压器、RTC、PMIC 按键、三路灯。四个板级 NTC 节点引用 PMIC AUXADC 和温度查表，PMIC 测温和 SoC LVTS 分开。PWRAP 独立核对，不画成所有子设备必经父总线。四路已注册 GPIO 灯与未注册的 `5g_evb_air_plane`、`5g_evb_net_status`、`5g_evb_system` 分列，定义不保证板上装灯。RESTORE/WPS 的 GPIO 偏移分别 6/7，Linux 键码也恰为 6/7；OpenWrt 热插拔驱动因不支持键码 6 使整组探测报 -22，不能推断引脚损坏。
- **网络、USB 与可选硬件**。对照参考 `HW_NAT`、`hw_nat.ko` 和当前 `NET_MEDIATEK_SOC`、nft 流表、`firmware/target/ppe-api.diff`，区分可编译、软件卸载和实际蜂窝硬件命中。两套参考均有双角色、ACM、FunctionFS，6.18.55 树声明 super-speed，`usb.init` 有多种组合，不能据此断言原机实测 USB 3.0、标准 ECM 或 RNDIS。当前 `kernel/rg500l.dts` 覆盖为 peripheral、high-speed，禁用 USB 3 PHY，`firmware/files/etc/init.d/rg-usb` 提供 ECM。保留 AT 后台不等于开放 USB AT。两套参考的 PCIe、GNSS、音频、供电服务及基带日志分别注明配置或包内证据，当前未绑或未纳入运行集只陈述到相应层。
- **第四部分**单列「功能、解包入口、依赖、当前覆盖、用户影响」，开头明确“仅对照，未排期”。表中依次写 5G 信息面板、信号历史曲线、短信管理、短信后台服务、短信转发、锁频与锁小区、AT 调试页面、流量统计、流量持久化、供电电压显示、LuCI 蜂窝状态卡片。按参考 `rootfs-src/` 下 `www/luci-static/resources/view/modem/cmodem-{home,lock,at,sms,traffic}.js`、`dashboard/include/15_cmodem-cellular.js` 与 `status/include/15_cmodem-cellular.js`（均相对 view）、`usr/bin/cmodem-signal-historyd`、`usr/bin/cmodem-smsd`、`usr/bin/ccmni-traffic-monitor.sh`、`etc/init.d/cmodem-sms-api`、`usr/lib/lua/luci/controller/modem/cmodem_api.lua` 定位。标清回环 API 10240/10241、MIPC、IIO 依赖。当前已有脱敏状态、拨号与内部 AT 能力，不等同于上述全套服务。该表不用任务号、阶段、验收或排期。
- **第五部分**记录四核在线、CCCI/CCMNI、双 RTL8221B（PHY 1/3）、USB SSH、NAND/ECC、UBI/UBIFS、看门狗 30 秒、pstore/ramoops、AT 后台与一次 A-only 冷启动，区分当前观测与早期实测。补记此前两方比较提到的 SPI/I²C、RNDIS、大容量存储、SIM 扩展、单槽升级现状，仅作对照。保留原始 PMT、NAND 保护、签验和现有 LuCI/SSH。说明不照搬原双槽同步及自动回退、整套启动脚本、Telnet、旧 Web 后台、工厂及 Wi-Fi 测试、全量日志。给出复用表：DTS/配置供比对，脚本和 Lua/JS 需适配接口；解包的汇编和局部重建 C 可定位行为，缺完整 SDK C 源，`port/config-6.12` 属另一条移植线；177 个模块不得直接复制到 6.18.67，需针对目标源码和 ABI 适配重建。

### 3. 在现有路线图安排 29 项

保留 `ROADMAP.md` 的 `## 开发顺序`、原 M1–M6 编号、实测记录及“网口测试继续暂停”等约束。在开发顺序末尾、`## 当前基线和写入保护` 之前插入 `## 板级适配计划`，互链 `[三方固件对比](firmware/COMPARISON.md)` 和 `[板级适配计划](../ROADMAP.md#板级适配计划)`。用下列分组次序，每组一个三级标题及「编号、功能、优先级、状态、前置条件、工作内容、验收条件」表。每个编号只出现为一行的首格，不加反引号；对比表也用相同编号和功能名，按数字排序。优先级 P0 为全部必补，P1 为性能和日用，P2 为按需。初始状态用“待适配”，日06 为“已具备，保留”，日01 为“待适配，网口实测暂停”，P2 均为“按需待启用”。以下仅写为未来工作的完成标准，不在此任务执行。

#### 阶段一　启动可靠性与维护入口

- 必02 A 槽启动计数处理（P0）。先对照 Preloader、正常 LK、`firmware/aonly.py` 和常驻钩子厘清复位原因及计数更新点，再限定为已确认且健康的 A 清理非零计数。离线用四份一致的 01 验证目标为 00 且其余字段不变；已为 00 不写，pending、副本不一致、ECC 异常或健康检查失败都拒绝写入。单独覆盖 Linux 前异常分支，不能选空 B 或同步 B，不能把计数清零当成已消除早期回退风险。
- 必01 下载模式重启（P0）。可并行核对通用重启模式驱动、设备树和请求传递，实机验证排在必02 后。验收要求能从运行中的 A 发出下载请求，无短接取得 BROM 握手证据，普通重启不误入下载；单独记录 SSH 和 AT 的可达性，不能仅凭串口出现判定。

#### 阶段二　电源总线和测温

- 必11 PMIC Wrapper（P0）。独立核对 `pwrap@1000d000` 的资源、用途与驱动绑定，验明依赖方能读到有效状态，无总线错误；不可借 PMIF 成功代替。
- 必12 SPMI / PMIF（P0）。与必11 并行，分别核对 PMIF-M、PMIF-P 时钟、中断和设备枚举。只读确认目标设备身份及读失败上报，未知寄存器不写。
- 必13 MT6330 核心驱动（P0）。依赖必12，先验证识别和子设备注册，再核对调压器状态与约束；身份不符不启用子设备，不凭注册成功更改电压。
- 必03 SoC LVTS 温度（P0）。可独立开展，对照 MT6880 布局、时钟和校准数据接入 thermal。温区能报告可解释且会随负载变化的温度，失效校准不发布假读数。
- 日08 AUXADC 采样（P1，必04 的前置项，提前排入本阶段）。依赖必13，核对通道、倍率与单位，用已知参考电压校验 IIO 读数，未接或异常通道明确无效。只计划采样接口。
- 必04 主板 NTC 温度（P0）。依赖日08，按各自通道和查表换算四个定义，逐路标明实际接入情况，正常值与参考吻合，开路或短路样本报错。
- 必05 PMIC 温度（P0）。依赖必13 及日08，核对 MT6330 测温通道、IIO 与 NVMEM 校准，温区可区分、可读，异常不返回正常温度。

#### 阶段三　调频、节能与热保护

- 必10 DVFSRC（P0）。核对固件与供电依赖，按实际依赖对照必11–13 的结果，确认可用档位及状态反馈，请求异常保留原安全状态。
- 必08 CPU 动态调频（P0）。可先独立对照主线 `mediatek-cpufreq-hw.c` 的资源、共享性能域及频率表。调节前通过必03，完成必10 的供电依赖核对，只要求已证实必需的供电链就绪。负载变化时实际档位在有效范围内，模拟温控限制时上限生效，解除后恢复。不能预设完整 PMIC 移植是读频表的前提。
- 必09 CPU Idle（P0）。可独立核对 PSCI 与 idle-states；有有效空闲驻留计数，唤醒后时钟、看门狗、USB 管理和基带工作正常。不能仅凭开关宣称已省电。
- 必06 基带温控（P0）。依赖有效温区和 CCCI。核对热事件、厂商冷却请求及反馈，模拟升温、恢复和通信失败，验证节流及解除、错误可观测。
- 必07 RF 射频温控（P0）。在必06 的事件通路上区分 RF 数据源和厂商保护反馈；模拟阈值与回滞验证进入、退出和无效读数处理。保留原射频校准与限制，不以真实过热作验收。

#### 阶段四　按键、状态与时钟

- 必14 RESET 按键（P0）。与前面总线工作独立，适配 OpenWrt 接受的事件码。整组驱动绑定，无 -22；短按、长按、释放各产生预期事件，用模拟动作验证恢复分支，不能靠清空实机配置验收。
- 日11 WPS 按键（P1）。与必14 共用键码修复，验证去抖、独立按下和释放，无 RESET 误触，不假定存在无线硬件。
- 日10 状态灯（P1）。依赖必13，保留四路现有灯，核对三路 MT6330 灯的注册、触发和实物对应，未装的标明无硬件证据。
- 日07 RTC 实时时钟（P1）。依赖必13，验证 rtc 设备读时走时及离线启动取时，独立记录是否有断电保持能力。
- 日09 电源管理服务（P1）。依赖必11–13，核对 `ql_powerd` 和板级电源事件的实际职责，只接入未被现有机制接管的事件。验证一次事件只处理一次，接口缺失不触发关机或重启。

#### 阶段五　USB、诊断和转发

- 日06 USB ECM（P1）。以 `rg-usb` 为保留基线，各 USB 改动须保持设备模式下 ECM、USB SSH、LuCI 和管理网隔离可用。
- 日03 USB AT 串口（P1）。依赖日06，接入 ACM 和后台 AT 服务，验证主机能收发只读查询且 ECM 并存，忙时不争抢基带通道。
- 日02 USB 3.0（P1）。依赖日06，核对布线、线缆、PHY 和供电，先验证设备模式。以实际 SuperSpeed 协商与传输作证，USB 2.0 仍能回落；缺配套硬件标待验证。
- 日12 基带日志（P1）。基于已有 CCCI 日志通道，核对 `mdlogger`/ `emdlogger1` 依赖，按需采集有限且脱敏的诊断片段，停止后不持续写 NAND，不影响现有拨号。
- 日01 硬件 NAT（P1）。`kernel/patches/982-rg500l-net.patch` 的 `mt6890_data` 明确暂未启用 PPE 卸载。先核对 PPE 到实际 CCMNI 路径的能力和防火墙、重拨时流表失效，再排实测。网口测试恢复后对同一流量比较软件基线和硬件命中计数、吞吐与 CPU 占用；无命中不得宣称硬件加速，保留软件路径。

#### 阶段六　按需能力

- 日04 USB ADB（P2）。有专用调试需求才启用，依赖日06。核对 FunctionFS 与守护进程，默认关闭，授权主机可连接，未授权拒绝，关闭后 ECM 可用。
- 日05 USB OTG（P2）。确认角色切换、供电及替代管理通道后再启用；主机模式可枚举外设，切回设备模式恢复 ECM。
- 日13 PCIe（P2）。有板级引出和测试外设才启用，核对控制器、PHY、时钟、复位。目标端点可枚举、传输，无端点时系统仍能启动。
- 日14 GPS / GNSS（P2）。具备天线及定位需求才启用，核对 `gps_drv.ko`、`mtk_agpsd` 和已有 CCCI 通道；区分有效定位与无信号，不能只验进程存在。
- 日15 语音及音频（P2）。具备对应音频硬件和业务需求才启用，分开验 AFE、音频路由、双向录放与有业务条件下的通话，不以 RIL 在运行替代。

不同阶段只受逐项写明的依赖约束。所有未来实机项继续遵守原“只验本次改动”的范围。第三部分按需项必须保留计划行；第四部分不进路线图，连候选清单也不列。

### 4. 让首页、实机基线和维护入口指向同一状态

- 在 `ROADMAP.md` 顶部摘要和原 `## 当前基线和写入保护` 开头写清 2026-12-15 这台设备的状态。原厂 AB256 的 50 项地址布局保留，16 个 B 分区（MTD 12–13、30–42、44，共 407 MiB）已逐区擦除，空间未重新分配；正常 `lk_a` 修改并签验后经 BROM/DA 写入，Preloader、misc 没有作为本次修改目标。首次连接未写入时设备曾自行启动；最终写入后只证实一次断电冷启，`bootslot=a`、UBI 0 来自 MTD 29、只读 SquashFS、procd 及 ubus 正常。不得声称逐区全量回读、免短接、异常回退、长稳或单槽升级已通过。早期 M3/M5/M6、首版计数、返回 B 及同根升级保留日期和事实，在原记录前加“历史双槽环境”说明，原槽位保护限制明确仅适用于该环境；当前保留签验、NAND 保护、独立救援前提和禁用通用在线刷写。 
- `README.md` 顶部替换“保留原厂 LK”“保留已确认的 B 槽”的当前态描述，说明正常 LK 固定 A、B 已空及双槽流程不适用，旧升级结果标历史。在原导航增加 `[三方固件对比](firmware/COMPARISON.md)` 和 `[板级适配计划](ROADMAP.md#板级适配计划)`。
- `firmware/README.md` 导语增加 `[三方固件对比](COMPARISON.md)`，定义“原 B”为历史环境；“主机验包与常驻升级”段在依赖 B 的流程前就地标明仅限原双槽。对 `firmware/INSTALL.md` 开头、`### 常驻 A 同根卷升级` 标题下、`firmware/UPGRADE.md` 首段的当前维护指引，注明这些操作依赖原 B，当前 A-only 不适用，转链 `[当前基线和写入保护](../ROADMAP.md#当前基线和写入保护)`。保留历史命令、条件、标题和锚点，不另写刷机教程。其余文档保持原样。

## 关键证据与定位

- 原机备份 `RG500L_Backup_20261213_013424/SHA256SUMS.txt` 的 `03_Slot_A/boot_a`、`03_Slot_A/rootfs_a` 是原机材料核对依据。不能把历史维护用原 B、原机 013424 和本机改造前 21 区采集混成一份。
- 邻仓 `500L/tools/firmware-inventory.md` 对应 OTA 与模块清单。邻仓只读，核对实际解包用其 `kernel/config`、`devicetree/mt6890.dts`、`modules/SHA256SUMS`、`system-elf/files.txt`、`rootfs-src/`，不从构建临时目录倒推原始内容。
- `work/firmware/a-only/c59d425a109ea1ffcd26735cbba17370e729c5b8d192e2418497583586380b33/` 中 `erase-rest.log`、`mtk.7PHGqU99/console.log`、`cold-boot.log` 分别记录擦除范围、写入成功和启动证据。只引用结论，不把日志打包。
- `kernel/src/drivers/misc/mediatek/eccci/mt6890/ccci_pmic_glue.c` 的 `vmd1_pmic_setting_on/off` 是弱空实现，当前依赖启动阶段保留的供电状态。把此例放入必13 的差异说明，蜂窝可用不能证明 Linux 已接管供电。日09 与必09 区分，目标片段 `firmware/target/config-6.18` 有 PM_SLEEP、SUSPEND，CPU Idle 关闭不等于系统挂起框架不存在。
- `firmware/vendor.py` 的 SERVICES 和 CLIENTS 限定当前基带用户态。日12、日14 分清内核有 MD_LOG、GPS 通道和用户态有完整服务的区别。第四部分对照现有 rpcd 的 status/up/down/redial 与内部 radio 查询，不能将内部 AT 当成对外调试页。

## 验证

在仓库根目录用 UTF-8、Python 3.11+ 和已有 cryptography。执行时每步对照输入证据与上面的内容清单，全部编辑结束后进行以下检查，不修改测试代码、不生成归档。

1. `python3 -B -m unittest tests.test_boot.Inputs.test_sources` 须通过。另在内存核对清单、栏目与范围，运行：

```sh
python3 -B - <<'PY'
from pathlib import Path
import re
from kernel import sourcekit
name = 'firmware/COMPARISON.md'
assert sourcekit.TOP.count(name) == 1 and name in sourcekit.manifest()
doc, plan = [Path(p).read_text(encoding='utf-8') for p in (name, 'ROADMAP.md')]
def section(s, title):
    heading = '## ' + title + '\n'
    assert s.count(heading) == 1
    return s.split(heading, 1)[1].split('\n## ', 1)[0]
def indexed(s):
    rows = re.findall(r'^\|\s*((?:必|日)\d{2})\s*\|\s*([^|\n]+)\|', s, re.M)
    assert len(rows) == len(dict(rows))
    return {k: v.strip() for k, v in rows}
required = indexed(section(doc, '二、必须补齐'))
daily = indexed(section(doc, '三、性能及日常使用'))
assert set(required) == {f'必{i:02}' for i in range(1, 15)}
assert set(daily) == {f'日{i:02}' for i in range(1, 16)}
scope = section(plan, '板级适配计划')
assert indexed(scope) == (required | daily)
apps = section(doc, '四、应用层对照')
assert len([l for l in apps.splitlines() if l.startswith('|')]) == 13
assert not indexed(apps)
assert not re.search(r'cmodem|短信|锁频|锁小区|信号历史|流量统计|流量持久化|调试页|电压显示|蜂窝状态卡片|5G 信息面板', scope, re.I)
print('14 + 15 planned, 11 comparison only')
PY
```

2. 从首页和固件导航顺着新增相对链接检查目标文件、章节及反向链接，确认源码清单含所有新增链接的仓库目标。逐行核实 29 项各有可观察的结果和前置条件，11 项应用表仅含表头、分隔行和 11 行数据。特别检查“USB AT 串口”在计划内、“AT 调试页面”只在对比内；“AUXADC 采样”可排期、“供电电压显示”不排期。核对双槽历史警示在操作说明之前，旧锚点仍可定位，新文档不泄露本地路径或私有材料。任一不符先修正对应文档，再复验。

## 假设与缺项处理

范围以本文件的“必须补齐”“性能及日常使用”“应用层对照”三组为准。按需项列入计划但不默认启用，已有 ECM 作为保留约束。引用已完成的只读采样和历史验收；若执行环境没有本地材料，保留本计划列明的已采集结果并注明“历史采样，本次未复核”，有冲突的明示差异并标“待核实”，不重新连接设备采集。
