# RG500L-EU 三方固件对比

**状态（2026-12-20）：A 槽为 500L 出厂 Linux 6.18.55 单槽迁移系统，已确认；B 槽保留序号 15（6.18.67）回退系统。** A 槽已通过启动、根/写层、配置持久化、LAN 管理、USB 枚举、5G 下载和一次重拨的对应范围验收；长期稳定性、USB ADB/AT、硬件 NAT、双槽 6.18.55 和回退 B 仍未验收。本文是原厂包与 500L 包的对照依据，历史对照不构成重试、测试或刷写授权。

本页的 500L 包是 Linux 6.18.55，是本分支（`XZH/stock`）的唯一输入；原厂包只作对照材料。B 槽序号 15 的 6.18.67 系统属于分支 `XZH/wrt`，其与本页的差异分析不在这里维护。

## 一、对比基线

本文按[固件名称](../README.md#固件名称)区分原厂包和 500L 包。500L 包是原厂包的 Linux 6.18 版本。工程包（F 包、O 包）只在核对具体组件来源时引用。

| 系统 | 内核 | 平台 / 板型 | 引导和存储 | 证据及用途 |
|---|---|---|---|---|
| 原厂包 · OpenWrt 23.05.3 | 5.15.150 | MT6890，RG500L-EU | 原机备份 013424 的 A 槽，根分区 280 MiB | 核对 SHA256SUMS.txt 中 `03_Slot_A/` 的 boot_a、rootfs_a、rootfs_sig_a、boot 配置与设备树、UBI 卷 0 及下列启动脚本。不同于后续 AB256 重分区测试包 |
| 500L 包 · Cyber500L SNAPSHOT | 6.18.55 | MT6890，`gem6xxx/evb6890v1_64_cpe` | OTA 含双槽脚本，`root.squashfs` 实为 UBI，卷表 432/5，未提供卷 1 数据 | `tools/firmware-inventory.md` 与 OTA 对照同系列实现。不能当整机备份或套用地址和选槽逻辑 |
| 当前 A 槽迁移系统 | 6.18.55 | MT6890，同机单槽迁移 | 原厂压缩内核与设备绑定 DTB，完整 500L 根卷，A 槽 432 LEB 根 + 同槽 UBIFS 写层；B 槽未迁移 | [迁移验收](INSTALL.md#stock-kernel-618) |
| B 槽回退系统 | 6.18.67 | MT6890，`mediatek/mt6890` | 序号 15，属分支 `XZH/wrt`；本线只把它当已确认的回退槽，不在本分支构建 | — |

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
| 当前槽已成功，另一槽 retry 大于 3 | `ql_ab_status_check` 触发对另一槽的修复并尝试清其计数。这个阈值属于启动脚本，不是 Preloader 的选槽判断；本线由 `stockrollback.py` 在 B 槽压住这条修复路径 |
| 当前槽已成功，另一槽 retry 为 0–3 | 当前槽计数非零时尝试清零。此路径不复制镜像，也不比较两槽版本或文件摘要 |

`clone_image_adapter` 在 NAND 上按清单复制 16 对分区，包括基带、LK、TEE、boot、根签名、rootfs 和 loader_ext。Preloader 跳过普通复制，升级标记包含它时另行处理。该流程没有持续同步密码和配置的机制。脚本调用复制后未逐项核验写入结果，不能用成功位证明每个分区都已同步。以上为备份分析，没有在实机触发同步。

**AB256 历史启动脚本**　[旧签名根核验](ubi.py)的两槽材料均来自同机 `private/firmware/original/`，旧 A 用 `mtd28`、`mtd29`，旧 B 用 `mtd41`、`mtd42`。旧 A 在限定条件下只确认自己，旧 B 只记录启动完成；这正是 `stockrollback.py` 要在 B 槽上压住的自动修复路径。

**500L 包的原厂双槽升级路径**　500L 包的只读根有 `S99zmtk_boot_done` 启动链接，启动脚本和 `bootctrl.sh` 与原厂包逐字节一致。升级脚本按当前槽选择写入对端，启动脚本按上表条件同步或修复。以上依据 OTA 内容，未在本机执行 500L 包的升级。
