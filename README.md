# RG500L-EU · Linux 6.18.55 迁移与 6.18.67 主线

**当前现场：A 槽运行 500L 出厂 Linux 6.18.55 单槽迁移系统，已确认；B 槽保留序号 15（6.18.67）回退系统。** A 槽已通过启动、配置持久化、LAN 管理、USB 枚举、5G 下载与一次重拨的对应范围验收；B 槽未迁移到 6.18.55，双槽 6.18.55 部署、回退 B、长期稳定性和 6.18.55 下载模式返回仍未验收。6.18.67 的 EL2 排查已按用户要求停止，未修复，见 [EL2_FAILURE.md](firmware/EL2_FAILURE.md)；本次迁移不构成重启 EL2 工作的授权。

本仓库包含两条相互独立的系统线：Linux 6.18.67 + 原生 OpenWrt 移植主线，以及运行在 A 槽的 500L 出厂 6.18.55 单槽迁移系统。支持范围限定为已验证的 MT6890、1 GiB NAND、[AB256 布局](kernel/ab256.dtsi)；不支持空白设备初始化。

## 已确认状态

下表按槽位和版本分开。只有列出的范围才算通过；未列出的能力均为“未验收，不列为可用能力”。

| 项目 | 结论 | 验证范围 |
| --- | --- | --- |
| A 槽启动与确认 | 已通过对应范围验收 | Linux 6.18.55；`ubi.mtd=29 bootslot=a`；四份控制 `0f0001000e000100` |
| A 槽根与写层 | 已通过对应范围验收 | `/rom` SquashFS 只读；`/overlay` UBIFS 可写；重启后仍一致 |
| A 槽配置持久化 | 已通过对应范围验收 | 正常重启后 `boot-complete` 标记、`.fs_state=2`、写层可写 |
| A 槽管理 | LAN 已通过对应范围验收；USB 仅枚举 | LAN SSH、LuCI 登录与 modem API；USB `2c7c:7003` 枚举，ADB/AT 未验收 |
| A 槽 5G 下载与重拨 | 已通过对应范围验收（样本） | NR-SA n78、IPv4v6、设备侧与 LAN NAT 下载、一次重拨 ≤6 秒、MDEE 0 |
| A 槽长期稳定性 | **未验收，不列为可用能力** | 日志环约 2.5 分钟；未跑长稳、断电或长期蜂窝 soak |
| A 槽 USB ADB / AT | **未验收，不列为可用能力** | ADB `offline`；RNDIS 未接入网桥；ACM 无 AT 应答 |
| B 槽序号 15（6.18.67） | 保留，未迁移 | 系统分区未改写；作为确认的回退系统保留 |
| 双槽 6.18.55 部署 | **未验收，不列为可用能力** | B 槽未迁移；A/B 同版同步、回退 B 均未执行 |
| 6.18.67 EL2 修复 | **实测失败** | 序号 13、14、15 均发生 EL2；排查已按用户要求停止 |
| 下载模式自动返回 | **历史实测失败** | 6.18.67 进入 DA 后未自动恢复管理口；6.18.55 未验收 |
| MED-MCU 直通、USB3、基带/RF 温控闭环等 | **未验收，不列为可用能力** | 具体实现及离线、QEMU 边界见专项文档 |

当前可做的是查阅源码、历史证据和已列明的验收记录。不能把 A 槽单次样本当作长期稳定性，也不能依据旧计划继续操作现机。6.18.67 的 EL2 排查保持停止；本次 6.18.55 迁移不构成重启该排查的授权。

## 文档导航

| 内容 | 入口 |
| --- | --- |
| 失败方案、误判、停止要求 | [EL2 失败记录](firmware/EL2_FAILURE.md) |
| 最后确认的槽位、部署与实测证据 | [项目状态记录](ROADMAP.md#当前基线和写入保护) |
| 维护边界与历史安装步骤 | [安装说明](firmware/INSTALL.md) |
| 迁移到 500L 6.18.55（A 槽已确认） | [迁移实施与验收](firmware/INSTALL.md#stock-kernel-618) |
| 源码布局、构建与模块职责 | [固件架构](firmware/README.md) · [诊断内核](kernel/README.md) |
| 原厂与 500L 的实现差异 | [三方对照](firmware/COMPARISON.md) |
| 板级历史验收 | [板级诊断](firmware/MODEL.md) · [RAM 实验](firmware/RAM_LAB.md) |
| 升级与存储的离线/QEMU 证据 | [升级演练](firmware/UPGRADE_SIM.md) · [持久化](firmware/PERSISTENCE.md) · [配置迁移](firmware/MIGRATE.md) |

## 固件名称

| 名称 | 材料 | 已核对的区别 |
| --- | --- | --- |
| 原厂包 | `RG500L_Backup_20261213_013424` | OpenWrt 23.05.3、Linux 5.15.150，每槽根分区 280 MiB |
| 500L 包 | `Cyber500L_cpe_op618_1019-ota.bin` | Linux 6.18.55，目标 `gem6xxx/evb6890v1_64_cpe` |
| 工程包 · F 包 | `RG500L-EU_Factory` | 每槽根分区 64 MiB |
| 工程包 · O 包 | `RG500LEU_OCPU_` | 每槽根分区 64 MiB；引导、基带和根镜像与 F 包不同 |
| 本项目源码主线 | `500L_WRT` | Linux 6.18.67，目标 `mediatek/mt6890`，AB256 每槽根分区 256 MiB |
| 当前 A 槽迁移系统 | 同一 500L 包，单槽部署 | Linux 6.18.55，A 槽 432 LEB 根 + 同槽 UBIFS 写层；B 槽仍为序号 15（6.18.67） |

这些镜像不能混刷。A 槽 6.18.55 与 B 槽 6.18.67 不是同一发行版，不能互相套用升级或同步流程；6.18.55 的驱动模块不能装入 6.18.67，反之亦然。OTA 的 `vendor_info` 不证明设备实际基带版本：停止前 AT+GMR 回读为 **V53.5.P84（2023/09/19 13:08）**。

## 如何区分版本

| 序号或名称 | 定位 |
| --- | --- |
| 6.18.55 A 迁移系统 | 当前确认的 A 槽；单槽迁移，B 槽保留序号 15 |
| 序号 15 | B 槽保留的 6.18.67 双槽候选；Q2 映射生效，EL2 修复失败 |
| 序号 14 | TX 重试与 DMA 失败回滚修正候选；5G-only 下仍发生 EL2 |
| 序号 13 | 历史常驻、同步和 PPE 验收版本；后续测速发生 EL2 |
| 序号 8、9 | 历史首次同步、确认、回退记录；不作为现机操作入口 |
| 序号 7 | 历史离线双槽候选，B 为限时试验版 |
| 序号 6、原 B | 迁移前基线；“原 B”指同机 AB256 旧 B，不是现机 B |
| RAM 试用版 | 管理版、蜂窝版及专项实验，不能当常驻升级包 |
| `22-clean` | `make kernel-probe` 的历史诊断内核，不是默认入口，也不是现机发行版 |

同一序号可有不同构建。核对产物必须使用对应清单、批次和 SHA-256，不能只看序号。

## 原生 OpenWrt

下表用于定位已有主机构建入口，不是继续 EL2 工作的执行计划。构建需要同机私有材料，产物不得直接刷入现机。[全部目标](Makefile) · [构建依赖](kernel/README.md#从源码构建)

| 入口 | 用途 |
| --- | --- |
| `make help` | 查看构建目标 |
| `make` / `make firmware-stock618-verify` | 只读核验固定 500L 6.18.55 OTA、来源签名、模块和 LuCI；不编译或刷写 |
| `make kernel-probe` | 历史 22-clean 诊断镜像入口，非默认 |
| `make firmware-prepare` | 准备固定源码与板型，默认保留已有 `.config` |
| `make firmware-build` | 构建原生系统与本地软件源 |
| `make firmware-qemu FW_JOBS=8` | 构建管理版并在 QEMU 验证管理服务 |
| `make firmware` | 构建管理版 RAM 镜像 |
| `make firmware FW_PROFILE=cellular` | 构建蜂窝 RAM 镜像 |
| `make source` | 导出源码及摘要，不含设备镜像和私有运行集 |

迁移到 500L 出厂 Linux 6.18.55 的 A 槽已通过对应范围验收；构建入口、写入范围和开放项见[安装指南](firmware/INSTALL.md#stock-kernel-618)。默认 `make` 只读核验 6.18.55 原包，不编译内核，也不写入设备。下列原生入口仍面向 6.18.67 源码主线，不自动适用于 A 槽 6.18.55。

管理版、蜂窝版和序号 7 候选的 ADB 打包需要 `private/firmware/original/mtd28`、`mtd29`；21 分区恢复快照不含这两项。缺材料时打包会停止。详见[ADB 来源](firmware/RAM_LAB.md#开发版-usb-adb)。

### 序号 6 双槽基线的离线构建

[dual.py](firmware/dual.py) 使用固定的序号 6 签名包构建旧 resident 基线。该入口是历史构建依赖，不是序号 15 的安装入口。

### 旧双槽 A 槽镜像

`firmware-install-image`、`firmware-persist-image`、`firmware-resident-image` 的历史范围见[安装说明](firmware/INSTALL.md)和[持久化记录](firmware/PERSISTENCE.md)。这些流程对应 6.18.67 旧双槽时代；当前 A 槽是 6.18.55 单槽迁移系统，不能用旧初装包覆盖。

## 双槽维护

当前 A 槽是 6.18.55 单槽迁移系统，B 槽是 6.18.67 序号 15 回退系统，两槽不是同一发行版。6.18.67 的 v2 CLI 升级与同步记录只适用于 B 槽历史批次；不得用它写入 A 槽。A 槽在未确认试启阶段由 `rg-stock-trial` 提供 300 秒回退，确认后不再自动回退；LuCI 双槽页只读，网页端没有刷写入口。没有新授权时不执行确认、切槽、恢复或重放历史命令。

## 管理与验证

A 槽 6.18.55 的 LAN 管理地址为 `192.168.1.1`，SSH 与 LuCI 使用本次迁移的 root 凭据；USB 枚举为 `2c7c:7003`，但 ADB 为 `offline`，RNDIS 未接入网桥，ACM 无 AT 应答。B 槽 6.18.67 保留历史管理方式：USB ECM `192.168.77.1`、有线 LAN `192.168.78.1`，开发镜像通过 USB ADB 提供 root shell。两槽不持续同步密码或配置；恢复出厂使用对应签名镜像的账户，不能用当前源码默认值推断旧镜像密码。

蜂窝会话使用拨号返回的 `ccmni*` 接口，不固定接口名。A 槽已完成的 5G 下载与一次重拨只证明对应样本；长期稳定性、硬件转发和 USB ADB/AT 仍按未验收处理。

## 目录与分发

| 目录 | 保留内容 | 分发规则 |
| --- | --- | --- |
| [firmware/](firmware/) | 板型、设备脚本、软件包、引导与模拟工具 | 源码清单选择分发 |
| [kernel/](kernel/) | 共享驱动、DTS、补丁、构建工具 | 源码清单选择分发 |
| [tests/](tests/) | 定向离线测试 | 与源码一起保留 |
| `work/` | 生成树、构建缓存、候选、实测日志 | 不分发；日志与失败候选不作自动清理 |
| `private/` | 同机备份、签名材料、厂商运行集、500L 参考副本 | 不进入版本库或源码包 |
| `.tools/` | 本地工具 | 不分发 |
| `dist/` | 已生成的源码包及本机镜像 | 旧产物不自动代表当前工作区；本机镜像不分发 |

修改仓库源码，不直接编辑 `work/firmware/openwrt/` 生成树。不要整体删除 `work/`、`private/`、`dist/`；保留可追溯的失败证据。参考副本位置和校验方法见[三方对照](firmware/COMPARISON.md)。

源码导出由 [sourcekit.py](kernel/sourcekit.py) 的显式清单控制，输出 `dist/rg500l-linux-6.18.67-source.tar.gz` 和 `.sha256`；该名称仍是源码包名称，不表示当前 A 槽运行 6.18.67。导出内容包含失败记录，不包含原始日志、私有凭据、厂商二进制或固件镜像。

## 来源

板级移植参考 [dpusta 的 T750 工程](https://github.com/dpusta/telstra-5g-modem-2/tree/8adb9009beeb/kernel-port)。JFFS2 LZMA 补丁与内核版本取自 [OpenWrt main 16caa1fe55](https://github.com/openwrt/openwrt/commit/16caa1fe55f188f1a65d4c72a1ceb9aecc1fb451)。组件沿用原文件版权和许可证，见 [COPYING](COPYING)。
