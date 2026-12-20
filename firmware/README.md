# RG500L-EU 500L 出厂 6.18.55 迁移：固件架构与源码导航

本机为 MT6890、1 GiB NAND、AB256 双槽。**当前 A 槽为 500L 出厂 Linux 6.18.55 单槽迁移系统，已确认；B 槽保留序号 15（6.18.67）回退系统。** A 槽四份控制为 `0f0001000e000100`，已通过启动、根/写层、配置持久化、LAN 管理、USB 枚举、5G 下载和一次重拨的对应范围验收；长期稳定性、USB ADB/AT、硬件 NAT、双槽 6.18.55 和回退 B 仍未验收。B 槽未迁移到 6.18.55，系统分区未改写。部署与只读查询见[安装指南](INSTALL.md#只读维护)。

**本分支只包含 6.18.55 迁移线。** 6.18.67 自编译内核、原生 OpenWrt 构建、PPE、rg500l-modem/luci-app-rg500l 软件包、`rg-ab` 双槽管理器都在分支 `XZH/wrt`（worktree `wrt/`），不在这里维护。固件名称与版本区分见[仓库首页](../README.md#固件名称)。差异和证据见[三方固件对比](COMPARISON.md)。

## 状态分界

A 槽 6.18.55 是单槽迁移系统，B 槽 6.18.67 序号 15 是未迁移的回退系统；两槽不是同一发行版。文中的命令、回执和验收记录不代表当前设备状态，也不构成重放授权。“原 B”指同机 AB256 旧 B，不是现机 B。

## 数据流

```mermaid
flowchart LR
    OTA["固定 500L OTA<br/>stock618.py 只读核验"] --> ROOT["候选根树<br/>stockroot.py"]
    ROOT --> MEDIA["AB256 单槽 UBI 镜像<br/>stockmedia.py"]
    MEDIA --> BOOT["设备绑定 boot + 签名<br/>stockboot.py"]
    BOOT --> PKG["目录包<br/>stockrelease.py"]
    PKG --> INST["B 槽已确认现场<br/>stockinstall.py 受保护写入"]
    INST --> TRIAL["A 槽 300 秒试启<br/>stock/trial.c 回退 / 确认"]
    TRIAL -.->|"B 槽保护"| RB["stockrollback.py"]
```

## 主机侧模块

| 模块 | 职责 |
| --- | --- |
| [stock618.py](stock618.py) | 固定输入：OTA SHA-256、Android 头、解压 Image、卷 0 根、177 个模块、LuCI 首页；`verify` 子命令是默认 `make` |
| [stockroot.py](stockroot.py) | 从完整根组装候选树：移除 `S99zmtk_boot_done` 自动确认/克隆入口，禁用 `S001restore` 共享导入，放入本线设备端资产；`build`/`retire`/`check` |
| [stockmedia.py](stockmedia.py) | 按真实根 LEB 生成 256 MiB 单槽 UBI 镜像，两份原子卷表，坏块预留按两端容纳的容量取值 |
| [stockboot.py](stockboot.py) | 原厂 gzip Image 逐字节不变，以原 DTB 为底只改槽位参数；Android v2 头用 `kernel_addr=0x40200000` 逐字节复现原包，候选入口 `0x40000000` 避开 pstore 窗口；签名与验签 |
| [stockrelease.py](stockrelease.py) | 产出设备绑定目录包（manifest 含 `devinfo`/`raw1`/identity 摘要），`build`/`build-boot-update [--diagnostic]`/`verify` |
| [stockinstall.py](stockinstall.py) | 唯一写设备的入口：`observe` 只读；`preflight` 核对 USB 身份、boot ID、PMT、四份 misc、B 身份、上传摘要、锁与未挂载目标；`apply` 写与 `sync` 全部成功后才变更控制；`rearm`、`replace-boot` |
| [stocktrial.py](stocktrial.py) | 编译并封装 `stock/trial.c`，提供试启回退/确认契约 |
| [stockrollback.py](stockrollback.py) | B 槽启动时的 `rg-ab` 包装器与标记，防止 B 在对端重试计数超限时重写 A |
| [stockmedia_sim.py](stockmedia_sim.py) | QEMU 隔离挂载验收：两种 BEB 设置下挂载 SquashFS/UBIFS 并保留小文件 |

## 共享工具（本线自持副本）

| 模块 | 来源 | 职责 |
| --- | --- | --- |
| [kernel/mtk.py](../kernel/mtk.py) | 6.18.67 共享 | MTK 头解析、`boot_tree`、`TestSigner`、`check_pair`/`check_013424_pair`、`check_host` |
| [kernel/pack.py](../kernel/pack.py) | 6.18.67 共享 | Android v2 头封装 `unsigned(kernel, dtb, kernel_addr=...)` |
| [kernel/ab256.dtsi](../kernel/ab256.dtsi) | 6.18.67 共享 | 50 项 AB256 分区表，全部只读；`mtdpolicy.geometry()` 按固定摘要读取 |
| [ubi.py](ubi.py) | 6.18.67 共享 | UBI 常量、EC/VID 头、`payload`、`root_volume` |
| [squash.py](squash.py) | 从 `full/inputs.py` 摘出 | `unsquashfs4` 列目录与有界读取；`check_space`/`MIN_DATA_PEBS` |
| [persistcheck.py](persistcheck.py) | 从 6.18.67 摘出 `verify_stream` | 只读校验已初始化的两卷 UBI 快照结构 |
| [upgrade.py](upgrade.py) | 从 6.18.67 摘出 | 链接安全的文件读取（`read`/`regular`/`directory`）、匿名内存 fd（`memory`/`proc`）、gzip `inflate` |
| [mtdpolicy.py](mtdpolicy.py) | 从 6.18.67 摘出 | `geometry`、`check_factory`（对照原厂 PMT）、`private_dir` |
| [hostfs.py](hostfs.py) | 从 `full/install.py` 摘出 | 原子写文件 `put`、`TARGET` |
| [qemu.py](qemu.py)、[tree.py](tree.py)、[toolchain.py](toolchain.py) | 本线新写 | `work/firmware/sim/linux`、`work/firmware/openwrt`、从 staging 取 `aarch64-openwrt-linux-gcc` |
| [usbdev.py](usbdev.py) | 从 `abaccept.py`/`downloadreturn.py` 摘出 | 专用 USB 管理口身份（`1d6b:0104`，`RG500L-EU USB management`）、ADB transport 绑定 |
| [manifest.py](manifest.py) | 从 `abrelease.py` 摘出 | 拒绝重复字段的 JSON 读取 |

共享工具是本线自持副本，与 `wrt/` 中的同名文件不再同步；改动时只考虑本线调用方。

## 设备端资产（`stock/`）

| 文件 | 职责 |
| --- | --- |
| [trial.c](stock/trial.c) | START=00 启动，核对固定 AB256 布局与同槽 UBI 根/写层（`/dev/root` 按设备号归属），300 秒后回退，显式确认后常驻 |
| [confirm-running.c](stock/confirm-running.c) | 期限后的管理员确认，独立维护二进制 |
| [install.c](stock/install.c) | 固定 misc 控制写入器，只认 `/dev/mtd3` 的四份控制副本 |
| [trial-init](stock/trial-init) | S0000 启动 helper；S99zz 发布本次 READY 标记，不启动 helper |
| [preinit-mount-root](stock/preinit-mount-root) | 槽绑定的 `80_mount_root` |
| [sysupgrade](stock/sysupgrade)、[upgraded](stock/upgraded) | fail-closed 桩，试用期间禁止网页或后台发起升级 |
| [media-sim.c](stock/media-sim.c) | QEMU 专用 AB256 镜像挂载验收 |

## 私有输入与输出

`private/`、`work/` 受 `.gitignore` 保护。本 worktree 内它们是指向 `wrt/` 的符号链接（`private/firmware`、`private/keys`、`private/vendor`、`work/firmware/sim`、`work/firmware/openwrt`），真身在 `wrt/private/`、`wrt/work/`。本线输入：

| 路径 | 用途 |
| --- | --- |
| `private/firmware/reference-500l-6.18.55/ota/` | 固定 OTA，`stock618.OTA` |
| `private/firmware/reference-500l-6.18.55/modules/SHA256SUMS` | 177 个模块清单 |
| `private/firmware/original/mtd28`、`mtd49` | 旧 A 根签名证书模板、原厂 PMT |
| `private/keys`、`private/vendor/boot.cert`、`private/vendor/partitions.json` | 测试签名密钥、证书模板、原厂分区表 |

本线输出（`work/firmware/stock618-migration/`、`work/firmware/log/` 等）落在 `stock/work/firmware/` 下，**不**链接回 `wrt/`，与 6.18.67 的构建产物隔离。

## 按改动选择离线测试

| 改动位置 | 对应测试 |
| --- | --- |
| 固定输入、OTA 指纹 | [test_stock618.py](../tests/test_stock618.py) · [test_stock_boot.py](../tests/test_stock_boot.py) |
| boot 封装与签名 | [test_stockboot.py](../tests/test_stockboot.py) |
| 候选根树 | [test_stockroot.py](../tests/test_stockroot.py) |
| UBI 镜像几何、卷表 | [test_stockmedia.py](../tests/test_stockmedia.py) |
| 目录包与绑定 | [test_stockrelease.py](../tests/test_stockrelease.py) |
| B 槽保护、对账、Preloader 回放 | [test_stockrollback.py](../tests/test_stockrollback.py) · [test_preloader.py](../tests/test_preloader.py) |
| 试启回退与确认 | [test_stocktrial.py](../tests/test_stocktrial.py) |
| 安装器预检、写入、回执 | [test_stockinstall.py](../tests/test_stockinstall.py) · [test_stockinstall_c.py](../tests/test_stockinstall_c.py) · [stockinstall_guest.c](../tests/stockinstall_guest.c) |

需要 OpenWrt staging 工具链、QEMU 内核树或实机证据目录的用例在材料缺失时跳过，报告时写明跳过数。
