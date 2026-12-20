# RG500L-EU 三方固件对比

**状态（2026-12-20）：A 槽为 500L 出厂 Linux 6.18.55 单槽迁移系统，已确认；B 槽保留序号 15（6.18.67）回退系统。** A 槽已通过启动、根/写层、配置持久化、LAN 管理、USB 枚举、5G 下载和一次重拨的对应范围验收；长期稳定性、USB ADB/AT、硬件 NAT、双槽 6.18.55 和回退 B 仍未验收。6.18.67 的 EL2 排查保持停止，未修复；本次迁移不构成重启该排查的授权。本文的历史对照不构成重试、测试或刷写授权，完整失败记录与停止要求见[EL2 排查失败记录](EL2_FAILURE.md)。

本页的 500L 包是 Linux 6.18.55；本仓库 6.18.67 是源码主线，当前 A 槽运行同一 500L 包的单槽迁移系统，B 槽保留序号 15（6.18.67）。6.18.55 与 6.18.67 同属 6.18 系列，但内核版本、模块 ABI 和板级实现不同；500L 参考结果只作实现对照，不能当作 6.18.67 的实现或运行结果。

## 一、对比基线

本文按[固件名称](../README.md#固件名称)区分原厂包、500L 包和本项目。500L 包是原厂包的 Linux 6.18 版本。工程包（F 包、O 包）只在核对具体组件来源时引用。

| 系统 | 内核 | 平台 / 板型 | 引导和存储 | 证据及用途 |
|---|---|---|---|---|
| 原厂包 · OpenWrt 23.05.3 | 5.15.150 | MT6890，RG500L-EU | 原机备份 013424 的 A 槽，根分区 280 MiB | 核对 SHA256SUMS.txt 中 `03_Slot_A/` 的 boot_a、rootfs_a、rootfs_sig_a、boot 配置与设备树、UBI 卷 0 及下列启动脚本。不同于后续 AB256 重分区测试包 |
| 500L 包 · Cyber500L SNAPSHOT | 6.18.55 | MT6890，`gem6xxx/evb6890v1_64_cpe` | OTA 含双槽脚本，`root.squashfs` 实为 UBI，卷表 432/5，未提供卷 1 数据 | `tools/firmware-inventory.md` 与 OTA 对照同系列实现。不能当整机备份或套用地址和选槽逻辑 |
| 本项目源码主线 · `500L_WRT` SNAPSHOT | 6.18.67 | MT6890，`mediatek/mt6890` | AB256 的 50 项 PMT，序号 13 两槽同批，各有专用 boot、根签名和根卷（历史）。B 槽序号 15 保留，但 EL2 未解决，不能算稳定可用 | [双槽发行](abrelease.py) · [现场基线](../ROADMAP.md#当前基线和写入保护) |
| 当前 A 槽迁移系统 | 6.18.55 | MT6890，同机单槽迁移 | 原厂压缩内核与设备绑定 DTB，完整 500L 根卷，A 槽 432 LEB 根 + 同槽 UBIFS 写层；B 槽未迁移 | [迁移验收](INSTALL.md#stock-kernel-618) · [现场基线](../ROADMAP.md#当前基线和写入保护) |

500L 包 `Cyber500L_cpe_op618_1019-ota.bin` 的 SHA-256 为 `d85c3078950e67a3023383bebd211183c3c622a312ca52c8416d6dc0ba406bf1`。启动头、长度、版本与摘要核对通过，包内 7491200 字节的 `boot-verified.img` 中 IKCONFIG 与解包 `kernel/config` 逐字节相同。

**本地参考副本**　[500L 6.18.55 参考材料](../private/firmware/reference-500l-6.18.55/README.md)已从 `/home/xzh/orca/projects/500L` 迁入 `private/firmware/reference-500l-6.18.55/`，源目录保留且仍是权威来源。副本含原 OTA（SHA-256 同上）、`kernel/config`、`devicetree/mt6890.dts`、`userspace/` 重建源码、`rootfs-src/` 文本与模块清单。`rootfs-src/` 不含多数 ELF，关键 CCCI、MIPC、RIL、拨号和语音运行集另从 OTA 提取完整 ELF 及依赖，并与 `userspace/SHA256SUMS` 或 `system-elf/src/.../image.json` 逐项核对。逐文件来源、大小和 SHA-256 见 `MANIFEST.tsv`，`sha256sum -c SHA256SUMS` 复核。该目录受 `.gitignore` 的 `/private/` 忽略，`kernel/sourcekit.py` 清单不含它；厂商二进制不进入版本库或源码包。

设备样本 `modem-dump-20261210-pXDL3h` 的 4 个 A/B 槽 MD、DSP 分区文件和 4 个来源、分区表及摘要文件另存于 `device-samples/`。来源记录为 Cyber500E、Linux 5.15.150；它们与 6.18.55 OTA 材料分开，不提供当前设备身份保证，不得直接刷写。6.18.55 与本项目 6.18.67 同属 6.18 系列，但模块 ABI 和板级实现不能视为相同。

**原厂包复核**　A 槽的 rootfs_a 为 293601280 字节，共 1120 个擦除块。核对 UBI 头、两份卷表和只读根的 396 个逻辑块，未使用可写层。boot 和根卷的载荷摘要、证书内签名及公钥关联一致，公钥指纹与本项目测试密钥不同。这里只能证明材料内部一致。该备份两份 Preloader 的对应程序窗口也与旧机最近一次只读实测不同，不能用来预测旧机复位。

**配置差集**　原厂包 5.15.150 与 500L 包 6.18.55 两份 IKCONFIG 取赋值恰为 y 或 m 的 CONFIG 名称交集，扣除本项目 6.18.67 内核配置中有任意显式赋值的名称，得到 **677 项**。忽略注释及 `# CONFIG_… is not set`。旧采样为 680，未用片段或开关数量推算。含框架依赖、改名和替代实现，不能当作缺失驱动数。

下表“启用”指配置，“含”指包内实现，“树”指设备树声明，均不证明运行。原机服务、模块与脚本凡标“历史”均为历史采样，未在序号 15 复核。500L 包的树、模块和程序分别查 `devicetree/mt6890.dts`、`modules/SHA256SUMS`、`system-elf/files.txt` 和 `rootfs-src/`。本机历史状态指早期 6.18.67 采样；后续实机结果按对应序号记录。缺少同名配置不能否定硬件存在。

### 序号 8 B 与原厂 B 的基带和转发固件

按原厂备份 `013424/04_Slot_B` 的 SHA-256 清单核验五个文件，再通过 USB ADB 只读比较序号 8 B 对应的 MTD。两份 MCF 整区一致。另三个分区整区摘要不同，分别按各自 MTK 头记录的组件长度、名称和 16 字节对齐解析后得到以下结果。

| 分区 | 与原厂 B 一致的载荷 | 其他观测 |
| --- | --- | --- |
| `md1img_b` | `md1rom`、`md1drdi` | 证书段不同，两边尾部均为擦除态 |
| `md1dsp_b` | `md1dsp` | 证书段不同，两边尾部均为擦除态 |
| `medmcu_b` | RV33 固件及 GC0、GC1、GC2 各自的 PM 和 DM，共七段 | 证书段不同，两边尾部均为擦除态 |

此次读取时 CCCI 报告 `md1:4`。设备树中的 MED-MCU 和 AP 到 WO 的 CCIF 邮箱分别枚举为 `15d00000.medmcu`、`151a9000.ap2woccif`，两个平台设备均无绑定驱动。载荷相同仅说明 NAND 中存放的数据一致；原厂直通路径的运行验收仍须确认队列交接和实际硬件命中。
### 原厂根签名

013424 备份的 `rootfs_sig_a`、`rootfs_sig_b` 各 1 MiB，摘要相同。前 3680 字节是两级证书。用备份内的公钥离线核验，两槽的 RSA-PSS 签名、证书间的公钥绑定和 SquashFS 载荷摘要均匹配。原厂公钥与项目测试公钥不同。此结果只证明包内一致性。

原厂 LK 中可见 `app_load_rootfs_sig`、`rootfs_sig_vfy.c` 和 `ROOTFS_SIG_VFY` 成败消息。S99 脚本未再次核验根镜像。仅凭这些材料不能断定本机启动时是否强制拒绝签名失败的镜像。
### 原机双槽何时同步

原厂包（013424）中，`03_Slot_A/rootfs_a`、`04_Slot_B/rootfs_b` 均通过各自的 SHA-256 清单校验。两份 280 MiB 分区的整区摘要不同，UBI 卷 0 的 396 个逻辑块拼出的只读根摘要相同（前 16 位 `69fcf8bf704f0c31`）。两槽都有 `S99zmtk_boot_done` 启动链接，以下四份脚本逐字节一致。

| 时机 | 原机脚本行为 |
| --- | --- |
| 发起升级 | `sbin/sysupgrade` 在当前槽成功位为 0 时拒绝再次升级。`lib/upgrade/platform.sh` 调用 `lib/upgrade/bootctrl.sh` 的 `do_upgrade_ab`，将更新写到另一槽，从当前槽补齐包中没更新的分区，再设置新槽优先、待确认 |
| 新槽启动到 S99，成功位尚未置 1 | `etc/init.d/zmtk_boot_done` 的 `check_bootctrl` 调用 `ab_image_sync`，从当前槽向另一槽复制，再设置当前槽成功位。A、B 方向对称 |
| 当前槽已成功，另一槽 retry 大于 3 | `ql_ab_status_check` 触发对另一槽的修复并尝试清其计数。这个阈值属于启动脚本，不能替代[选槽判断](../ROADMAP.md#选槽和恢复依据) |
| 当前槽已成功，另一槽 retry 为 0–3 | 当前槽计数非零时尝试清零。此路径不复制镜像，也不比较两槽版本或文件摘要 |

`clone_image_adapter` 在 NAND 上按清单复制 16 对分区，包括基带、LK、TEE、boot、根签名、rootfs 和 loader_ext。Preloader 跳过普通复制，升级标记包含它时另行处理。该流程没有持续同步密码和配置的机制。脚本调用复制后未逐项核验写入结果，不能用成功位证明每个分区都已同步。以上为备份分析，没有在实机触发同步。

**AB256 历史启动脚本**　[旧签名根核验](ubi.py)的两槽材料均来自同机 `private/firmware/original/`，旧 A 用 `mtd28`、`mtd29`，旧 B 用 `mtd41`、`mtd42`。另存的[21 分区恢复快照](UPGRADE_SIM.md#同机恢复材料)包含旧 B，但不含旧 A 的这两个分区。旧 A 在限定条件下只确认自己，旧 B 只记录启动完成。序号 6 A 使用当时的[计数保护服务](INSTALL.md#历史操作序号-6-a-的启动计数保护)。

**500L 包与本项目的升级差距**　500L 包的只读根有 `S99zmtk_boot_done` 启动链接，启动脚本和 `bootctrl.sh` 与原厂包逐字节一致。升级脚本按当前槽选择写入对端，启动脚本按上表条件同步或修复。以上依据 OTA 内容，未在本机执行 500L 包的升级。

本项目 v2 的 root shell 支持 `sysupgrade -T` 验包和 `sysupgrade` 提交，LuCI 双槽页只读。序号 13（历史）实机从 A 发起同版升级，B 首启后由 S99 回写 A，再确认 B。回执记录 `source=b`、`target=a`、`phase=complete`，四份控制字均为 `0e0001000f000100`。此后已实机执行 B13→A14、A14→B15 的升级及新槽同步。序号 15 的故障自动修复未实机验收，不能列为已通过能力。共享 Preloader 的主备窗口在正式版保持只读。[升级入口](native/ab-sysupgrade) · [同步与修复](nand/abmanager.c) · [双向演练](sim/abfactory.py) · [现场基线](../ROADMAP.md#当前基线和写入保护)

**拨号恢复对照（2026-12-18，序号 13 历史记录）**　原厂与 500L 6.18.55 的 `ql_mipc.sh` 在建立连接前按 APN 清理旧连接；500L 的另一入口 `ql_datacall.sh` 则按 call ID 清理。本项目在 netagent 带连接重启后实测 call ID 清理仍返回激活错误 `-1013`，按 APN 清理可以恢复。该步骤已加入[拨号会话](packages/rg500l-modem/files/usr/libexec/rg500l/session)，序号 13 B 实测自动恢复和双栈 HTTPS 通过。序号 15 仍发生 EL2 和拨号失败；按 APN 清理没有解决该问题，当前蜂窝稳定性实测失败。[验收范围](../ROADMAP.md#当前基线和写入保护)

### 500L 6.18 基带异常对照

本节只记录 6.18.55 参考实现与本项目 6.18.67 实现的差异和已确认结果。参考材料来自实际 OTA，不是与本项目相同的内核；各差异与 EL2 的因果关系均未确认，本节不据此提出诱因假设或测试建议。

| 对照项 | 500L 6.18.55 参考实现 | 本项目 6.18.67 实现与已确认结果 |
| --- | --- | --- |
| 首次附着配置 | `ql_datacall.sh` 激活前调用 `--check_ia`，默认 IA bearer 为 `0xfffdffff` | `session` 激活前按 APN 清理旧连接，不设置 IA；现场回读 IA bearer 为 `0xffffffff`。`ql_datacall` 与 `mipc_wan_cli` 的同名入口参数不同，不能互换 |
| 文件服务 | `ccci_fsd 0 2 100`，respawn 为 `20 5 100` | 另一构建的 `ccci_fsd 0 1 100`，独立托管并等待 NVRAM 初始化。参考二进制的参数语义未核实，未按参考值替换 |
| 异常后的用户态恢复 | `etc/auto_recovery.sh` 重启多项服务、关闭 CCMNI、切换 CFUN 并发送 `modem_ee` | 未集成该脚本；使用基带自复位、独立 procd 实例及 netifd 重拨。两边恢复路径不同 |
| 程序版本 | `ql_datacall` 是包装脚本，实际程序为 `.bin`，另有兼容预加载库 | 二进制本体与参考相同，`ql_netd`、RIL 也一致；netagent 等程序构建不同。摘要相同或不同本身不能定位故障 |
| 驱动能力 | 参考 DTS 未设置 `mediatek,modem_capability` | 本项目设置为 2，网口打印 `md_ab=0x2`；IRQ 顺序与本项目驱动一致 |

已确认的异常：基带 READY 后收到 CCIF 异常中断，`EXCEPTION_EE` 报告 `EL2 / 0x305 / 0x888802C2`，不是启动握手超时；错误码由基带报告，内部含义未查明。序号 14 的 DPMAIF 发送修复和序号 15 的 Q2 映射、接收诊断均未消除该异常。RAT 21 下的短窗口未复现记录保留在失败记录中，不能判为修复。排查已停止，完整失败记录和禁止重试要求见[EL2 排查失败记录](EL2_FAILURE.md)。本机只读采集在 `work/firmware/log/500l-el2/`，参考对照在 `work/firmware/log/500l-el2-comparison.txt`。后续候选驱动修改和 RAM 运行集替换的失败结果以失败记录为准。

## 二、必须补齐

**证据范围。** 下表“本项目 6.18.67”列的实机结果按发生时的序号记录；未在 6.18.55 A 槽复核的项目不是当前可用能力。6.18.55 A 槽的已验收范围见[迁移验收](INSTALL.md#stock-kernel-618)，6.18.67 序号 15 的 EL2 未解决，该列不构成当前蜂窝稳定性证据。

| 编号 | 功能 | 原厂包 5.15.150 | 500L 包 6.18.55 | 本项目 6.18.67 | 缺口与影响 | 计划阶段 |
|---|---|---|---|---|---|---|
| 必01 | 下载模式重启 | SYSCON_REBOOT_MODE 启用 | SYSCON_REBOOT_MODE 启用 | 历史 A 由 Preloader v3 进入 DA，读取 PMT 和 misc 成功 | 当次 DA 重启后未自动回到管理口，断电重连才启动。直达 BROM 和 AT 入口仍待验 | 阶段一 启动可靠性与维护入口 |
| 必02 | 启动计数与回退 | S99zmtk_boot_done 已链接，按优先级清当前槽计数 | 两份相关脚本与原机逐字节一致 | 序号 6 历史 A 实测 05→00；序号 8 试启 A 实际回退到 B；序号 13 的 B 首启已确认（历史） | 序号 13、15 未重复故障回退和异常槽修复验收；序号 15 的 EL2 排查已停止 | 阶段一 启动可靠性与维护入口 |
| 必03 | SoC LVTS 温度 | MTK_SOC_THERMAL_LVTS 启用，历史 thermal_core | LVTS 启用，含 thermal_core 与 thermal_intf | 序号 6 A 实机已读通 11 路和最高温 | 尚未校对外部仪表 | 阶段二 电源总线和测温 |
| 必04 | 主板 NTC 温度 | MTK_BOARD_THERMAL 启用 | 板温启用，树有四路 NTC | 序号 6 A 四路 TIA 校准、查表和实机上报通过 | 未拆机验证实际安装位置 | 阶段二 电源总线和测温 |
| 必05 | PMIC 温度 | MTK_PMIC_THERMAL 启用 | MTK_PMIC_THERMAL 启用，树有 PMIC 温区 | 序号 6 A 同机校准和 PMIC 四温区上报通过 | 未验证实际热保护 | 阶段二 电源总线和测温 |
| 必06 | 基带温控 | MTK_MD_THERMAL、MUTT 启用 | MD、MUTT、TX_POWER、SCG_OFF 启用 | CCCI 和 MUTT 请求仅进入 RAM 试验 | 缺实机节流及恢复反馈 | 阶段三 调频、节能与热保护 |
| 必07 | RF 射频温控 | MTK_MD_RF_THERMAL 启用 | RF、IPI、TRM 启用 | 已区分 RF 温区与 MD 和功放限制，仿真通过 | 基带回调和限功率实效待验 | 阶段三 调频、节能与热保护 |
| 必08 | CPU 动态调频 | CPU_FREQ 启用，历史 cpufreq | CPU_FREQ 启用，共享性能域 | 序号 6 A 已实测 16 档 schedutil 和限频释放 | 未测能耗收益 | 阶段三 调频、节能与热保护 |
| 必09 | CPU Idle | CPU_IDLE、ARM_PSCI_CPUIDLE 启用 | PSCI Idle 启用，三级状态 | 序号 6 A 四核 WFI 启用，已验证注销 | B 另有三级深度空闲，未在 A 启用 | 阶段三 调频、节能与热保护 |
| 必10 | DVFSRC | MTK_DVFSRC 启用 | MTK_DVFSRC 及 HELPER 启用 | 序号 6 A INIT/START 返回 0，SW_REQ=2，LEVEL_RAW=1，Vcore 选择码 650 mV | 选择码不等于实测电压 | 阶段三 调频、节能与热保护 |
| 必11 | PMIC Wrapper | MTK_PMIC_WRAP 启用 | PWRAP 启用，树有 pwrap@1000d000 | 序号 6 A 上 PWRAP 与 DBGTOP 共址，均未绑定驱动；序号 15（6.18.67）未复核 | 三棵树的时钟缓冲器 pwrap 属性均指向 PMIF-M，独立 Wrapper 缺消费者证据 | 阶段二 电源总线和测温 |
| 必12 | SPMI / PMIF | SPMI_MTK_PMIF 启用 | PMIF 启用，树有 MT6330 | 序号 6 A 两条 SPMI 总线和 USID 4 枚举通过，[三路中断](MODEL.md#pmif-中断路由)已模拟 | 该历史 A 仍有告警，RAM 版已分离 SIM 参数，真实中断和插拔待验 | 阶段二 电源总线和测温 |
| 必13 | MT6330 核心驱动 | MFD_MT6330、REGULATOR_MT6330 启用 | 核心和调压器启用 | 序号 6 常驻 A 实测 0x3030，RTC、ADC 绑定，八路约束通过 | 未接管调压 | 阶段二 电源总线和测温 |
| 必14 | RESET 按键 | KEYBOARD_GPIO 启用，历史 ql_key_controller | GPIO 键启用，含 ql_key_controller | GPIO 6 绑定 KEY_RESTART，IRQ 21，QEMU 短按和长按通过 | 仅模拟恢复动作 | 阶段四 按键、状态与时钟 |

- 原厂包和 500L 包的 Linux 启动脚本识别 `AB0` 后，用两槽优先级判断当前槽。开机选槽发生在 [Preloader 阶段](../ROADMAP.md#选槽和恢复依据)，早于 LK 和 Linux。
- 下载返回的独立判据包括预期槽重新启动并恢复管理连接。[现场下载记录](../ROADMAP.md#当前基线和写入保护)
- 两参考均启用 MTK_MD_THERMAL_MUTT、MTK_MD_THERMAL_TX_POWER、MTK_MD_THERMAL_SCG_OFF、MTK_THERMAL_IPI 与 MTK_THERMAL_TRM。500L 包的 thermal_core、thermal_intf 属用户态，内核策略与服务是否协同待核。本机历史 THERMAL、HWMON 关闭，仅说明 Linux 监测与协同缺口。温区可用 [soak](soak.py) 观测，不能由此判断硬件保护失效。
- 两棵 6.18 树的 `mediatek,cpufreq-hw` 均从 0x11bc10 起、长 0x120，性能域与空闲状态均有声明。匹配名不能证明频表有效。[本机树](../kernel/mt6890.dtsi)中 MT6330 在 spmi@10026000 下，含调压器、AUXADC、RTC、按键和灯。PWRAP 独立核对。`ccci_pmic_glue.c` 的 vmd1_pmic_setting_on/off 未承担调压。LVTS 与 RTC 仍需核对芯片匹配。

## 三、性能及日常使用

**证据范围。** 下表的实机结果属于序号 6–13 的历史记录；未在 6.18.55 A 槽或序号 15 复核的项目不是当前可用能力。6.18.55 A 槽只通过了启动、管理、5G 下载与一次重拨的样本范围；6.18.67 的 EL2 未解决，依赖基带长期运行的功能均未完成稳定性验收。

| 编号 | 功能 | 原厂包 5.15.150 | 500L 包 6.18.55 | 本项目 6.18.67 | 缺口与影响 | 计划阶段 |
|---|---|---|---|---|---|---|
| 日01 | 硬件 NAT | HW_NAT 和 MEDMCU 启用，卷 0 含 hw_nat.ko | HW_NAT 和 MEDMCU 启用，`etc/modules.d/70-hw_nat` 列出 `hw_nat` | 序号 13 A 重启后，有线 IPv4 UDP 收到 5 个 DNS 应答，PPE0 两向各计 4 包，上行改写 4 包，双向回退为零。[现场基线](../ROADMAP.md#当前基线和写入保护) | 上行经 CPU 交给 CCMNI。原厂 MED-MCU 直通所需物理邮箱和 DMA 交接尚未接入，吞吐和长稳待测。[队列交接](RAM_LAB.md#med-mcu-队列交接) | 阶段五 USB、诊断和转发 |
| 日02 | USB 3.0 | 双角色启用，历史 usb.init | 树声明 super-speed，含 usb.init | 序号 6 A 常驻 high-speed；RAM 试验已接入 U3 校准和 U2 回退 | 虚拟双速率 ECM 已验证，硬件连线与 SuperSpeed 待验 | 阶段五 USB、诊断和转发 |
| 日03 | USB AT 串口 | ACM 启用，历史组合脚本 | ACM 启用，脚本含 acm.gs0 等 | 序号 6 A 只读 ACM、ECM 和拨号共存通过，默认关闭 | CSQ 未知时拒绝，未提供任意 AT 透传 | 阶段五 USB、诊断和转发 |
| 日04 | USB ADB | S30usb.init 有 FunctionFS 和 adbd_usb 分支 | FunctionFS 启用，含 adbd_usb | 序号 13（历史）已在实机通过原机 `adbd_usb` 执行维护和升级 | 虚拟双速证据见[虚拟 USB 测试](RAM_LAB.md#开发版-usb-adb)；序号 15 未单独复核 | 阶段一 启动可靠性与维护入口 |
| 日05 | USB OTG | USB_MTU3_DUAL_ROLE 启用，树声明 otg、super-speed | 双角色启用 | 序号 6 A 固定 peripheral，USB_ROLE_SWITCH 关闭 | RT9467 供电路径未绑定，主机模式会中断管理 | 阶段六 按需能力 |
| 日06 | USB ECM | 历史 usb_net.ko，网络组合待核 | 含 usb_net.ko，普通启动默认组合选 RNDIS，ECM 链接已注释 | 序号 6 A 实测 ECM 以 480 Mbit/s 枚举，客户端 IPv4 收发通过；序号 13 及更早的双槽验收覆盖 USB 和 LAN 管理 | 已有管理与传输实测限于对应的速率和版本。[双槽记录](../ROADMAP.md#当前基线和写入保护) | 阶段五 USB、诊断和转发 |
| 日07 | RTC 实时时钟 | RTC_DRV_MT6330 启用 | 同驱动启用，树有 RTC | 序号 6 A RTC 注册和走时通过，S11 已装，QEMU 断网取时通过 | 实机断网启动和掉电保持待验 | 阶段四 按键、状态与时钟 |
| 日08 | AUXADC 采样 | MEDIATEK_MT635X_AUXADC 启用 | 同配置启用，有 IIO 读取代码 | 序号 6 A 五路一次转换和 IIO 换算通过，缺外部参考 | 不能用电压冒充温度 | 阶段二 电源总线和测温 |
| 日09 | 电源管理服务 | 历史 ql_powerd | 含 ql_powerd | 序号 6 A 供电事件去重，未装原厂守护进程 | [原厂 ATCID 休眠](MODEL.md#电源事件与外设边界)会切断 USB 管理，未启用 | 阶段四 按键、状态与时钟 |
| 日10 | 状态灯 | LEDS_MT6330 启用 | PMIC 灯启用，树有三路 | A 四路 GPIO，B 另有三路 PMIC 灯 | 实物未确认 | 阶段四 按键、状态与时钟 |
| 日11 | WPS 按键 | KEYBOARD_GPIO 启用 | GPIO 键启用，含按键服务 | 序号 6 A GPIO 7 绑定 KEY_WPS_BUTTON，IRQ 22，QEMU 按下释放通过 | 实际去抖和行为待验 | 阶段四 按键、状态与时钟 |
| 日12 | 基带日志 | 历史 mdlogger | 有 AEE、mdlogger 启动链接和 emdlogger1 | 序号 8/9 B（历史）完成两阶段转储，基带恢复后通过 5G 双栈 HTTPS | EL2 诱因未定位；序号 14、15 的修改未消除异常，排查已停止，见[EL2 失败记录](EL2_FAILURE.md)。[基带异常记录](../ROADMAP.md#当前基线和写入保护) | 阶段五 USB、诊断和转发 |
| 日13 | PCIe | PCIE_MEDIATEK_COLGIN 启用，树中四控制器为 okay | 同驱动启用 | 序号 6 A 上四组控制器与 PHY 禁用，未枚举端点 | 引出及外设未核，扩展不可假定 | 阶段六 按需能力 |
| 日14 | GPS / GNSS | 卷 0 含 gps_drv.ko、S54mtk_agpsd | 有 gps_drv 模块加载配置和 S54mtk_agpsd | 旧 B 有 gps_drv 和 gpsdl0/1，序号 6 A 仅有离线 NMEA 判读 | 序号 6 A 未接入定位服务，未验证定位 | 阶段六 按需能力 |
| 日15 | 语音及音频 | 卷 0 含 S55speech_daemon、S57audio-ctrl-service | 含两服务及 AFE 控制程序 | 旧 B 有声卡，序号 6 A 的 AFE 未绑定，仅能离线检查 PCM16 | 序号 6 A 未接入录放和语音业务，未发起通话 | 阶段六 按需能力 |

- 两参考均启用双角色、ACM 和 FunctionFS。500L 包的 `etc/config/usb` 设 `mipcboot=0`，`etc/init.d/usb.init` 在普通启动时组合 RNDIS、ADB 和两路 ACM，另有 ADB 加三路 ACM 的分支。本项目[开发版](files/etc/init.d/rg-usb)使用 ECM、ADB 和可选的一路只读 AT 串口。USB 功能组合、协商速率与实际传输分别验收。
- [板级覆盖](../kernel/rg500l.dts)、[网络补丁](../kernel/patches/982-rg500l-net.patch)和 [PPE 接口](target/ppe-api.diff)用于核对转发路径。500L 包含模块及加载配置，本次没有测它的吞吐或硬件命中率。
- [运行集](vendor.py)的 SERVICES 包含 CCCI 初始化与文件服务、网络、RIL、atci_service、atcid 和 mipc_submonitor 等，CLIENTS 仅 mipc_wan_cli、ql_datacall。[基础设备树](../kernel/mt6890.dtsi)中 RESTORE、WPS 的 GPIO 偏移分别为 6、7，原键码也是 6、7。[板级覆盖](../kernel/controls.dtsi)保留引脚，将事件码改为 KEY_RESTART（0x198）和 KEY_WPS_BUTTON（0x211）。[模拟检查](sim/controls.py)分别核对引脚、事件码与去抖时间。三路 PMIC 灯为 5g_evb_air_plane、5g_evb_net_status、5g_evb_system。

## 四、应用层对照

500L 包以 OTA 的只读根、LuCI 菜单和脚本为准。本项目对照源码、序号 6 蜂窝签名根及序号 13 起的发行。序号 6 已包含蜂窝诊断、SIM 短信、状态卡片、`rg500l.mobile`、`rgstats` 和 `S90rg-history`。下表把打包情况与[序号 6 A 的历史实测](MODEL.md#双槽常驻-a-实测)分开；当前 A 槽 6.18.55 的蜂窝只通过了下载与一次重拨的样本范围，B 槽序号 15 的 EL2 未解决，表内数据不表示长期可用。

| 功能 | 500L 包 | 本项目已有实现 | 实机证据和剩余差距 |
| --- | --- | --- | --- |
| 5G 信息面板 | `cmodem-home.js` 显示服务小区、邻区、载波聚合，控制器可查 SIM QCI | [LuCI 状态总览](packages/luci-app-rg500l/files/www/luci-static/resources/view/status/include/15_rg500l.js)与[蜂窝状态页](packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/status.js)可查看状态、控制连接及重拨。[WAN 表单](packages/luci-app-rg500l/files/www/luci-static/resources/protocol/rg500l.js)可设置 APN、IP 类型、漫游。[诊断页](packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/mobile.js)按需查小区和信号 | 序号 13 及更早曾实测 5G 双栈公网访问；序号 15（6.18.67）不作为稳定性证据。部分运行环境仅返回制式和 RSRP，邻区完整性待验，缺载波聚合详情与 SIM QCI |
| 信号历史曲线 | `usr/bin/cmodem-signal-historyd` 每 60 秒采样，保留 12 小时 RSRP、SINR | [采样服务](packages/rg500l-modem/files/usr/libexec/rg500l/history)每 30 秒记录制式和 CSQ，内存保留 120 个样本，约 1 小时 | 曾读到 CSQ 99，按无效值处理。诊断页的单次 RSRP、RSRQ、SINR 查询未形成历史曲线 |
| 短信管理 | `cmodem-sms.js` 支持收发、已读、删除和本地记录 | [SIM 卡短信](packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/sms.js)支持单段 GSM 7-bit、UCS-2 收件和单条最多 70 个 UCS-2 字符的发送 | 真实收发待验。缺分段合并、已读管理、删除和本地归档 |
| 短信后台服务 | `cmodem-smsd` 和 `cmodem-sms-api` 提供事件和清理规则 | 页面按需读取。[基带启动脚本](packages/rg500l-modem/files/usr/libexec/rg500l/modem)启动转发轮询，启用规则后才检查收件箱 | 无对应的事件通知、存储位置切换或自动清理。卡满场景待验 |
| 短信转发 | 可在页面设置转发规则 | [转发逻辑](packages/rg500l-modem/files/usr/libexec/rpcd/rg500l.mobile)只处理指定来源的新短信，发送和转发默认关闭 | 未实测转发到达，缺页面规则管理 |
| 锁频与锁小区 | `cmodem-lock.js` 支持多小区列表，控制器可切换制式 | [RIL 接口](packages/rg500l-modem/ril.c)支持 LTE、NR 单频段或单小区锁定及解除，射频写入默认关闭 | 实际锁定、解除与重拨待验。缺多小区列表及完整制式切换 |
| AT 调试 | `cmodem-at.js` 提供自定义命令入口 | LuCI 只提供信号、制式和 SIM 状态三项查询 | 序号 6 A 临时 USB ACM 已验证 AT、CPIN，网页不提供任意 AT |
| 流量统计 | `cmodem-traffic.js` 支持分日统计和每月指定日清零，包内 `ccmni_traffic` 默认关闭 | [统计后端](packages/rg500l-modem/files/usr/libexec/rpcd/rgstats)报告动态 WAN 的上下行累计量和近期样本，重拨后重新取基准 | 序号 13 及更早曾实测客户端收发。计量精度待验，缺日用量、按月清零和设置页 |
| 流量持久化 | `usr/bin/ccmni-traffic-monitor.sh` 保存日基准和日用量 | 累计值变化时每六小时及有序停止时写入 `/etc/rgstats`，历史曲线留在内存 | 持久写层的跨重启累计量待验，异常断电可能损失最近增量，RAM 版重启不保留 |
| 供电电压显示 | `cmodem_api.lua` 可读取 IIO 或 power_supply | [温度与供电](packages/luci-app-rg500l/files/www/luci-static/resources/rg500l/metrics.js)按有效读数显示电压 | 序号 6 A 加载监测组件后实测 3958 mV，独立仪表校准待做 |
| LuCI 蜂窝状态卡片 | `15_cmodem-cellular.js` | [状态概览卡片](packages/luci-app-rg500l/files/www/luci-static/resources/view/status/include/15_rg500l.js)已随序号 6 打包 | 已核对文件，卡片字段与实机读数的逐项比对待做 |

500L 包的页面位于 `www/luci-static/resources/view/modem/`，控制器为 `usr/lib/lua/luci/controller/modem/cmodem_api.lua`。本项目[蜂窝工具](MODEL.md#luci-蜂窝工具)说明写入权限、计费风险和统计边界。短信提交成功不能证明对方收到，读到小区参数也不能证明锁定生效。

### 可选软件和外接硬件

500L 包有 OpenClash、PassWall、SSR Plus 的 LuCI 包清单，另有 PBR、vnStat 启动脚本和 MT7915 驱动。本项目序号 6 未预装这些组件；当前 A/B 槽未逐项复核。它们按部署需求单独评估，启动链接不能证明服务已运行，驱动文件不能证明本机接有无线网卡。

## 五、已有能力与复用边界

- 以下“已实测”均为历史记录，按发生时的序号和版本有效，不是当前 A/B 槽的复测，也不构成稳定可用结论。早期实测和采样记录四核在线、CCCI/CCMNI、双 RTL8221B（PHY 1/3）、NAND/ECC、UBI/UBIFS、30 秒看门狗、pstore/ramoops 和后台 AT。两份参考内核和本项目内核均启用 MTK_ECCCI_DRIVER、PSTORE。序号 13 及更早的 A/B 曾经 5G NR 访问公网。SPI/I²C、RNDIS、大容量存储、SIM 扩展仅对照，未作新验收。
- 序号 13 及更早曾实测模组经 5G 访问 IPv4 和 IPv6 公网，以及 LAN、USB 客户端的 IPv4 转发；有线 LAN 和 USB ECM 提供 SSH、LuCI 管理。A 槽 6.18.55 已通过设备侧与 LAN NAT 的 5G 下载和一次重拨的样本验收，B 槽序号 15 仍有 EL2 失败记录；长期蜂窝稳定性未验收。[管理与拨号](README.md#管理拨号与转发)
- 原厂包 5.15.150 和 500L 包 6.18.55 的 `gps_drv.ko`、`hw_nat.ko` 不能直接装入本项目 6.18.67。配置、DTS 供对照，脚本和 Lua/JS 需适配接口。汇编与局部重建 C 只能定位行为，邻仓无完整 SDK，`port/config-6.12` 属另一条线。177 个 6.18.55 模块须按目标源码及 ABI 重建。不要照搬双槽同步或回退、全套启动脚本、Telnet、旧 Web 后台、工厂或无线测试、全量日志。
