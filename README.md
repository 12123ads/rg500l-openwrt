# RG500L-EU · Linux 6.18.67 + OpenWrt

**EL2 修复失败，排查已按用户要求停止。当前版本不能作为稳定的 5G 固件使用。** 不自动重试、测试、刷写或恢复子代理任务。完整失败过程和停止指令见 [EL2_FAILURE.md](firmware/EL2_FAILURE.md)。只有用户新的明确请求才能重新开启排查。

**本分支（`XZH/wrt`，worktree `wrt/`）只做 6.18.67 自编译内核 + 原生 OpenWrt。** 500L 出厂 6.18.55 迁移线在分支 `XZH/stock`（worktree `stock/`），两线不共享代码、不共享构建入口。

项目将 Linux 6.18.67 和原生 OpenWrt 移植到移远 RG500L-EU。支持范围限定为已验证的 MT6890、1 GiB NAND、[AB256 布局](kernel/ab256.dtsi)；不支持空白设备初始化。

## 已确认状态

以下结论来自停止前保存的记录。现机 A 槽已由 `XZH/stock` 迁移为 6.18.55 单槽系统；本分支的部署记录对应 **B 槽序号 15**。

| 项目 | 结论 | 验证范围 |
| --- | --- | --- |
| 双槽部署 | 已通过 | 序号 15，B 为活动槽，`confirmed`、`phase=complete` |
| 本地维护 | 已通过 | USB ADB 可维护设备；历史 SSH、LuCI 登录通过 |
| 配置保存与迁移 | 已通过对应版本验收 | 常驻重启及升级继承配置有实机回执 |
| 蜂窝短时连接 | 已通过单次传输 | 有 IPv4、IPv6 HTTPS 成功记录；不能用于证明持续联网稳定 |
| 5G 稳定运行 | **实测失败** | 序号 13、14、15 均发生 EL2，包含 5G-only 下的失败 |
| PPE 硬件转发 | 已验证硬件命中 | 不等于 MED-MCU 直通；关闭 PPE 后 EL2 仍复现 |
| 下载模式自动返回 | **历史实测失败** | 进入 DA 后未自动恢复管理口 |
| MED-MCU 直通、USB3、基带/RF 温控闭环等 | **未验收，不列为可用能力** | 具体实现及离线、QEMU 边界见专项文档 |

当前可做的是查阅源码、失败证据和历史验收记录。不能把现有镜像用于稳定 5G 交付，也不能依据旧计划继续操作现机。

## 文档导航

| 内容 | 入口 |
| --- | --- |
| 失败方案、误判、停止要求 | [EL2 失败记录](firmware/EL2_FAILURE.md) |
| 最后确认的槽位、部署与实测证据 | [项目状态记录](ROADMAP.md#当前基线和写入保护) |
| 维护边界与历史安装步骤 | [安装说明](firmware/INSTALL.md) |
| 源码布局、构建与模块职责 | [固件架构](firmware/README.md) · [诊断内核](kernel/README.md) |
| 原厂、500L 与本项目的实现差异 | [三方对照](firmware/COMPARISON.md) |
| 板级历史验收 | [板级诊断](firmware/MODEL.md) · [RAM 实验](firmware/RAM_LAB.md) |
| 升级与存储的离线/QEMU 证据 | [升级演练](firmware/UPGRADE_SIM.md) · [持久化](firmware/PERSISTENCE.md) · [配置迁移](firmware/MIGRATE.md) |
| 500L 出厂 6.18.55 迁移线 | 分支 `XZH/stock`（worktree `stock/`），不在本分支 |

## 固件名称

| 名称 | 材料 | 已核对的区别 |
| --- | --- | --- |
| 原厂包 | `RG500L_Backup_20261213_013424` | OpenWrt 23.05.3、Linux 5.15.150，每槽根分区 280 MiB |
| 500L 包 | `Cyber500L_cpe_op618_1019-ota.bin` | Linux 6.18.55，目标 `gem6xxx/evb6890v1_64_cpe`；只作对照材料 |
| 工程包 · F 包 | `RG500L-EU_Factory` | 每槽根分区 64 MiB |
| 工程包 · O 包 | `RG500LEU_OCPU_` | 每槽根分区 64 MiB；引导、基带和根镜像与 F 包不同 |
| 本项目源码主线 | `500L_WRT` | Linux 6.18.67，目标 `mediatek/mt6890`，AB256 每槽根分区 256 MiB |

这些镜像不能混刷。现机 A 槽 6.18.55（`XZH/stock` 部署）与 B 槽 6.18.67 不是同一发行版，不能互相套用升级或同步流程；6.18.55 的驱动模块不能装入 6.18.67，反之亦然。OTA 的 `vendor_info` 不证明设备实际基带版本：停止前 AT+GMR 回读为 **V53.5.P84（2023/09/19 13:08）**。

## 如何区分版本

| 序号或名称 | 定位 |
| --- | --- |
| 序号 15 | B 槽保留的 6.18.67 双槽候选；Q2 映射生效，EL2 修复失败 |
| 序号 14 | TX 重试与 DMA 失败回滚修正候选；5G-only 下仍发生 EL2 |
| 序号 13 | 历史常驻、同步和 PPE 验收版本；后续测速发生 EL2 |
| 序号 8、9 | 历史首次同步、确认、回退记录；不作为现机操作入口 |
| 序号 7 | 历史离线双槽候选，B 为限时试验版 |
| 序号 6、原 B | 迁移前基线；“原 B”指同机 AB256 旧 B，不是现机 B |
| RAM 试用版 | 管理版、蜂窝版及专项实验，不能当常驻升级包 |
| `22-clean` | `make kernel-probe` 的诊断内核，不是现机发行版 |

同一序号可有不同构建。核对产物必须使用对应清单、批次和 SHA-256，不能只看序号。

## 原生 OpenWrt

下表用于定位已有主机构建入口，不是继续 EL2 工作的执行计划。构建需要同机私有材料，产物不得直接刷入现机。[全部目标](Makefile) · [构建依赖](kernel/README.md#从源码构建)

| 入口 | 用途 |
| --- | --- |
| `make help` | 查看构建目标 |
| `make` / `make kernel-probe` | 构建 22-clean 诊断镜像（默认） |
| `make firmware-prepare` | 准备固定源码与板型，默认保留已有 `.config` |
| `make firmware-build` | 构建原生系统与本地软件源 |
| `make firmware-qemu FW_JOBS=8` | 构建管理版并在 QEMU 验证管理服务 |
| `make firmware` | 构建管理版 RAM 镜像 |
| `make firmware FW_PROFILE=cellular` | 构建蜂窝 RAM 镜像 |
| `make source` | 导出源码及摘要，不含设备镜像和私有运行集 |

管理版、蜂窝版和序号 7 候选的 ADB 打包需要 `private/firmware/original/mtd28`、`mtd29`；21 分区恢复快照不含这两项。缺材料时打包会停止。详见[ADB 来源](firmware/RAM_LAB.md#开发版-usb-adb)。

### 序号 6 双槽基线的离线构建

[dual.py](firmware/dual.py) 使用固定的序号 6 签名包构建旧 resident 基线。该入口是历史构建依赖，不是序号 15 的安装入口。

### 旧双槽 A 槽镜像

`firmware-install-image`、`firmware-persist-image`、`firmware-resident-image` 的历史范围见[安装说明](firmware/INSTALL.md)和[持久化记录](firmware/PERSISTENCE.md)。这些流程对应 6.18.67 旧双槽时代；现机 A 槽已是 6.18.55，不能用旧初装包覆盖。

## 双槽维护

现机 A 槽是 6.18.55 单槽迁移系统（属 `XZH/stock`），B 槽是本分支的序号 15 回退系统，两槽不是同一发行版。本分支的 v2 CLI 升级与同步记录只适用于 B 槽历史批次；不得用它写入 A 槽。LuCI 双槽页只读，网页端没有刷写入口。没有新授权时不执行确认、切槽、恢复或重放历史命令。

## 管理与验证

B 槽 6.18.67 保留历史管理方式：USB ECM `192.168.77.1`、有线 LAN `192.168.78.1`，开发镜像通过 USB ADB 提供 root shell。两槽不持续同步密码或配置；恢复出厂使用对应签名镜像的账户，不能用当前源码默认值推断旧镜像密码。

蜂窝会话使用拨号返回的 `ccmni*` 接口，不固定接口名。历史 5G 下载与重拨记录只证明对应样本；长期稳定性、硬件转发和 USB ADB/AT 仍按未验收处理。

## 目录与分发

| 目录 | 保留内容 | 分发规则 |
| --- | --- | --- |
| [firmware/](firmware/) | 板型、设备脚本、软件包、引导与模拟工具 | 源码清单选择分发 |
| [kernel/](kernel/) | 共享驱动、DTS、补丁、构建工具 | 源码清单选择分发 |
| [tests/](tests/) | 定向离线测试 | 与源码一起保留 |
| `work/` | 生成树、构建缓存、候选、实测日志 | 不分发；日志与失败候选不作自动清理 |
| `private/` | 同机备份、签名材料、厂商运行集、500L 参考副本 | 不进入版本库或源码包；`stock/` 通过符号链接读取 |
| `.tools/` | 本地工具 | 不分发 |
| `dist/` | 已生成的源码包及本机镜像 | 旧产物不自动代表当前工作区；本机镜像不分发 |

修改仓库源码，不直接编辑 `work/firmware/openwrt/` 生成树。不要整体删除 `work/`、`private/`、`dist/`；保留可追溯的失败证据。参考副本位置和校验方法见[三方对照](firmware/COMPARISON.md)。

源码导出由 [sourcekit.py](kernel/sourcekit.py) 的显式清单控制，输出 `dist/rg500l-linux-6.18.67-source.tar.gz` 和 `.sha256`。导出内容包含失败记录，不包含原始日志、私有凭据、厂商二进制或固件镜像。

## 来源

板级移植参考 [dpusta 的 T750 工程](https://github.com/dpusta/telstra-5g-modem-2/tree/8adb9009beeb/kernel-port)。JFFS2 LZMA 补丁与内核版本取自 [OpenWrt main 16caa1fe55](https://github.com/openwrt/openwrt/commit/16caa1fe55f188f1a65d4c72a1ceb9aecc1fb451)。组件沿用原文件版权和许可证，见 [COPYING](COPYING)。
