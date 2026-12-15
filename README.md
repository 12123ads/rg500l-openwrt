# RG500L-EU · Linux 6.18.67 + OpenWrt

移远 RG500L-EU 的原生 OpenWrt 移植，板型为 `mediatek/mt6890`。仅适用于已验证的 MT6890、1 GiB NAND 和原厂 AB256 分区布局。项目处于开发阶段，不支持空白设备初始化。

[架构与改动定位](firmware/README.md) · [实测基线](ROADMAP.md#当前基线和写入保护) · [安装、升级与恢复](firmware/INSTALL.md) · [诊断内核](kernel/README.md)

**本机已通过[固定 A 单槽升级](firmware/README.md#固定-a-单槽升级)验收。** LuCI 保留配置升级后，新内核从 NAND 挂载新根，六份配置与机外备份一致，USB SSH 和 LuCI 登录通过。5G NR 网页访问由首版 A 单独验证。

**本机 LK 已固定选 A，B 已清空，无法回退。** 仅配套的单槽系统支持签名 `sysupgrade.bin`。升级前须备份配置并准备独立 MTK 恢复手段。不要重做初装、切槽或使用旧双槽维护工具。

## 原生 OpenWrt

在 Linux x86_64 上用普通用户进入不含空格的仓库根目录。所有 Make 目标都在主机上运行，不访问设备。[构建依赖](kernel/README.md#从源码构建) · [固定源码版本](firmware/prepare.py) · [全部构建目标](Makefile)

```sh
make help
make firmware-qemu FW_JOBS=8
```

`firmware-qemu` 会自动准备源码、编译管理版并在 QEMU 中检查 LuCI、SSH、firewall4 和 UCI。默认并发为 12。**直接运行 `make` 构建 [22-clean 诊断镜像](kernel/README.md)**，需要本机签名材料。

| 目标 | 用途 |
| --- | --- |
| `make firmware-prepare` | 校验 OpenWrt、packages 和 LuCI 源码，装入板型，已有 `.config` 默认保留 |
| `make firmware-config` | 打开 menuconfig。仅在要用 [firmware/config](firmware/config) 重置配置时加 `RESET_CONFIG=1` |
| `make firmware-build` | 编译原生系统，生成本地软件源 |
| `make firmware` | 构建并签验管理版 RAM 试用镜像，输出到 `work/firmware/ram/` |
| `make vendor` | 从经核验的同机备份提取基带组件 |
| `make firmware FW_PROFILE=cellular` | 构建自带同机基带组件的 RAM 试用版 |
| `make firmware-verify` | 复验已有 RAM 镜像的签名和 QEMU 登录 |

### 固定 A 单槽升级

| 目标 | 用途 |
| --- | --- |
| `make firmware-sysupgrade-qemu FW_JOBS=8` | 在隔离的 OpenWrt 和模拟 NAND 上验证 LuCI 保留配置、命令行重置及再次启动，需要 Orca 浏览器 |
| `make firmware-spflash` | 用同机材料构建过渡启动包和正式升级包，参数见[构建说明](firmware/README.md#固定-a-单槽升级) |
| `make firmware-sysupgrade` | 从已签名的正式 boot、根签名和 SquashFS 生成并复验升级包 |

### 旧双槽 A 槽镜像

以下目标依赖同机材料。普通试用版使用内存写层，限时持久化试用版使用 UBIFS，两者都在约 300 秒后重启。专用常驻版在人工确认后才取消回退。

| 目标 | 用途 |
| --- | --- |
| `make firmware-install-image` | 生成[首次安装](firmware/INSTALL.md#首次安装前的准备和只读检查)用的独立根卷、根签名和 boot，输出到 `work/firmware/install/` |
| `make firmware-persist-image` | 用隔离实验快照副本演练并签验[限时持久化试用版](firmware/PERSISTENCE.md#限时持久化试用) |
| `make firmware-resident-image` | 按已采集的原厂分区权限构建并签验 [A 槽常驻启动包](firmware/INSTALL.md#a-槽常驻) |

## 管理与验证

原生系统的 USB ECM 管理地址为 [192.168.77.1](https://192.168.77.1)，LAN 为 [192.168.78.1](https://192.168.78.1)，由 `eth0`（PHY 1）和 `eth1`（PHY 3）组成。LuCI 用户为 `root`，口令保存在 `private/firmware/admin.pass`，SSH 密钥为 `private/firmware/admin`。蜂窝版按 SIM 选择 APN，默认关闭漫游，WAN 使用拨号返回的 `ccmni*` 接口。

- 实机观测　[健康预检](firmware/HEALTH.md) · [可选长稳观测](firmware/SOAK.md)
- 主机验证　[模拟 NAND 与配置持久化](firmware/PERSISTENCE.md) · [配置迁移](firmware/MIGRATE.md) · [限时试用包离线验签](firmware/UPGRADE.md) · [升级中断纯内存演练](firmware/UPGRADE_SIM.md)
- 进度与记录　[开发顺序与验收范围](ROADMAP.md#开发顺序) · [历史网口与试用记录](ROADMAP.md#独立根卷两次短时试用) · [22-clean 诊断记录](kernel/README.md#2026-12-14-本机实测)

## 目录与分发

| 目录 | 内容 |
| --- | --- |
| [firmware/](firmware/) | 原生板型、设备文件、基带和 LuCI 软件包、NAND 引导、模拟器与主机工具 |
| [kernel/](kernel/) | 共享驱动、设备树、补丁和诊断镜像构建工具 |
| [tests/](tests/) | 离线测试。按改动选用对应模块，如 `python3 -B -m unittest tests.test_install`，全套测试用 `make test` |
| `work/` | 构建缓存和生成树，也保存本机验收与恢复证据，勿整体清空。修改仓库源码，勿直接编辑 `work/firmware/openwrt/` |
| `.tools/` | 本地工具 |
| `private/` | 本机凭据、签名材料和同机备份，禁止分发 |
| `dist/` | 源码包和本机镜像等导出物，勿整体分发 |

`make source` 按[源码清单](kernel/sourcekit.py)导出 `dist/rg500l-linux-6.18.67-source.tar.gz` 和配套的 `.sha256`。源码包不含本机原始日志、凭据、厂商程序或固件镜像。`docs/archive/` 中的历史方案不随包导出。

## 来源

板级移植参考 [dpusta 的 T750 工程](https://github.com/dpusta/telstra-5g-modem-2/tree/8adb9009beeb/kernel-port)。JFFS2 LZMA 补丁与内核版本取自 [OpenWrt main 16caa1fe55](https://github.com/openwrt/openwrt/commit/16caa1fe55f188f1a65d4c72a1ceb9aecc1fb451)。组件沿用原文件的版权声明和许可证，见 [OpenWrt 许可说明](COPYING)。
