# RG500L-EU · Linux 6.18.67 + OpenWrt

本项目为移远 RG500L-EU（MT6890、1 GiB NAND、原厂 LK、AB256）提供原生 OpenWrt 板型，当前实机结果见[实机状态与 EL2](firmware/EL2_FAILURE.md)。标准 sysupgrade 容器适用于已有匹配分区布局和可信升级入口的设备；空片初始化、原厂整包和 `XZH/stock` 分支的 6.18.55 迁移各用自己的材料。

| 要做的事 | 入口 |
| --- | --- |
| 核对设备最后一次实测的系统、槽位、软件和故障边界 | [实机状态与 EL2](firmware/EL2_FAILURE.md) |
| 构建、校验和安装签名包，备份配置或恢复配套软件 | [刷入与启动验收](firmware/INSTALL.md) |
| 处理失联、拒写或配置损坏，找同机备份 | [故障与恢复](firmware/RECOVERY.md) |
| 判断功能是否在对应硬件上通过 | [能力对照](firmware/COMPARISON.md) · [待验证项](ROADMAP.md) |

本分支 `main` 不启用 MED，使用 direct/PPE，默认构建序号 40；`med` 保存启用常驻 MED 的序号 39 版本。两者保留持久 UBIFS 和标准 A/B 升级。main 默认构建 direct，med 默认构建 MED；序号 40 起，两分支使用相同验包规则，从已签名设备树读取模式并核对内核和 PID1。旧 MED39 保持原身份，main 禁止新建 39；PMIF-P 供电修正继续保留。分支切换不改变设备，当前主线 40 尚未签发或实机验收。当前槽位与实测结果只在[实机状态](firmware/EL2_FAILURE.md#当前状态)维护，历史过程从该页索引按需查阅；未完成的验收集中在 [ROADMAP](ROADMAP.md)。

## 目录与修改入口

| 目录 | 内容与用途 |
| --- | --- |
| `firmware/target/`、`firmware/files/`、`firmware/packages/` | 板型配置、系统文件和应用源代码。 |
| `kernel/`、`firmware/nand/`、`firmware/pmif/` | 共享内核/设备树/补丁、A/B 管理器与板级驱动。 |
| `firmware/experiments/`、`firmware/sim/` | 独立试验工具与离线模拟；历史现场任务不可重放。 |
| `tests/` | 定向离线测试；按改动模块及调用方选择。 |
| `firmware/history/` | 按主题归档的历史记录、旧发行和参考材料；不代表当前设备状态。 |
| `private/`、`work/`、`dist/` | 同机私有输入/密钥、构建缓存/实机原始证据、交付产物；整理源码时保留。 |

## 在电脑上构建

在 Linux x86_64 的无空格仓库路径下，以普通用户运行。需要 OpenWrt 主机构建工具、OpenSSL 开发文件、用户命名空间和 unshare、Python 3.11+、cryptography、dtc、fdtget。离线构建需备齐锁定的源码、feeds 和下载缓存。独立首页在电脑端使用 Node.js 22.12+、npm、包锁文件和 `rg500l-webui-npm` 下载缓存。[固定版本](firmware/prepare.py) · [输入摘要](kernel/inputs.sha256)

第三方私有构建材料不随仓库提供：公开 checkout 不含独立首页包 `src/assets/symbols.json` 的原版图标素材，也不含厂商运行集、同机固件输入和签名私钥；源码、模板与 CSS 不变。第三方声明见 [NOTICE](firmware/packages/rg500l-webui/frontend/NOTICE)。

同机材料在本机 `private/firmware/original/`；USB ADB 用旧 A 的 `mtd28` 根签名和 `mtd29` 根区从校验过的只读根提取运行件，21 分区恢复快照另存。PMIC 测温的 `mt6330-thermal.bin` 共 28 字节，由 LK devinfo 字 12–15 的小端原始值和 MT6330 的 12 字节校准值组成，SHA-256 为 `d617763ebc232295d1afcfaf347ae20ba48a8551a47aec735fb2930cbac74023`。[ADB 打包](firmware/adb.py) · [同机恢复材料](firmware/RECOVERY.md#同机恢复材料)

```sh
make help
make test
RG_PCIE_PORT=1 RG_SERIAL=40 make firmware-build FW_JOBS=8
```

构建生成 `work/firmware/openwrt/`，不要直接修改生成树。改动后运行对应模块及调用方的定向测试；`make test` 是完整离线测试入口。

`make check-size` 检查 Git 暂存版本的源码：单文件超过 20,000 字节时报告路径和大小，需按职责拆分；锁文件、生成目录与二进制产物不计入。提交钩子为 [pre-commit](.githooks/pre-commit)，不会修改暂存内容；不把既有大驱动或历史原始证据为了过检查随意切碎。

## 管理与联网

设备首页使用现有账号和本板 rpcd 接口。通用 OpenWrt 设置由首页工具箱中的 LuCI 项进入。[界面约定](DESIGN.md) · [接口说明](firmware/packages/rg500l-webui/API.md)

A/B 两槽保留同一管理方式：USB ECM `192.168.77.1`、有线 LAN `10.0.0.1`，开发镜像通过 USB ADB 提供 root shell。登录账号与密码沿用本机初始化配置，具体值只保留在本机私有记录，不随仓库发布。两槽配置不自动同步；活动槽以当次启动回执为准。

## 源码分发与来源

`make source` 在本机生成 `dist/rg500l-linux-6.18.67-source.tar.gz` 和 `.sha256`（构建产物，不随仓库发布）。已有文件时可用 `make source SOURCE_OUT=work/firmware/source-export` 指定新目录。源码包收录公开板型材料、测试和文档；本机备份、签名私钥、厂商运行集、生成树和现场回执留在本机。[导出规则](kernel/sourcekit.py)

板级移植参考 dpusta 的 T750 工程，JFFS2 LZMA 补丁及内核版本取自 OpenWrt main 固定修订。组件保留原文件版权和许可证。[T750 工程](https://github.com/dpusta/telstra-5g-modem-2/tree/8adb9009beeb/kernel-port) · [OpenWrt 16caa1fe55](https://github.com/openwrt/openwrt/commit/16caa1fe55f188f1a65d4c72a1ceb9aecc1fb451) · [COPYING](COPYING) · [许可证](LICENSES/)
