# RG500L-EU · Linux 6.18.67 + OpenWrt

移远 RG500L-EU 的原生 OpenWrt 移植，板型为 `mediatek/mt6890`。仅适用于已验证的 MT6890、1 GiB NAND 和 [AB256 布局](kernel/ab256.dtsi)（每槽根分区 256 MiB）。013424 原机备份每槽根分区为 280 MiB，不能混用。项目处于开发阶段，不支持空白设备初始化。

[架构与改动定位](firmware/README.md) · [实测基线](ROADMAP.md#当前基线和写入保护) · [安装、升级与恢复](firmware/INSTALL.md) · [诊断内核](kernel/README.md) · [三方固件对比](firmware/COMPARISON.md) · [板级适配计划](ROADMAP.md#板级适配计划)

**本机已恢复 AB256 双槽，默认启动 A。** A 使用 Linux 6.18.67、序号 6 蜂窝版签名根和独立的双槽启动镜像，B 保留已启动验证的 Linux 5.15.150 回退系统。A 经人工确认后正常重启，USB SSH、LuCI、5G NR 双栈 HTTPS 均通过。详见[现场记录](ROADMAP.md#当前基线和写入保护)。

**日常管理**　USB 直连后访问 [设备总览](https://192.168.77.1/) 或 [LuCI](https://192.168.77.1/cgi-bin/luci/)。当前 A 使用 root 和设备密码登录，未迁入旧版用户公钥。短信发送、转发及射频写入默认关闭。

**维护限制**　当前不支持双槽在线升级。[单槽型号包](firmware/MODEL.md#支持表和迁移边界)、初装包及旧 misc 恢复任务均不适用。现有 A 的启动镜像由 [dual.py](firmware/dual.py) 单独生成。先看[下一步工作](ROADMAP.md#开发顺序)及[双槽下载计划](firmware/README.md#双槽下载与正常返回计划)。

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
| `make firmware-model-base` | 编译和缓存没有用户身份、基带组件的公共 OpenWrt 系统 |
| `make firmware-model-webui` | 在型号构建树复用或重建前端 |
| `make firmware-model` | 组装型号版内核与根文件系统，需指定新的输出目录和默认密码哈希 |
| `make firmware-model-release` | 使用受控签名输入生成型号升级包，详见[发布说明](firmware/MODEL.md) |
| `make firmware-model-qemu` | 在临时模拟 NAND 上验证单机迁移、两机同包、保留和清空配置 |
| `make firmware-build` | 编译原生系统，生成本地软件源 |
| `make firmware` | 构建并签验管理版 RAM 试用镜像，输出到 `work/firmware/ram/` |
| `make vendor` | 从经核验的同机备份提取基带组件 |
| `make firmware FW_PROFILE=cellular` | 构建自带同机基带组件的 RAM 试用版 |
| `make firmware-verify` | 复验已有 RAM 镜像的签名和 QEMU 登录 |

### 固定 A 单槽升级

以下目标只用于固定 A 系统或隔离模拟。当前双槽 A 不接受这些升级包。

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

A 槽的 USB ECM 管理地址是 `192.168.77.1`。LAN 网关为 `192.168.78.1`，由 `eth0`（PHY 1）和 `eth1`（PHY 3）组成。管理服务限 USB。旧版单机和试用镜像使用的 `private/firmware/admin.pass`、`private/firmware/admin` 不适用于当前 A。原 B 使用独立配置，维护通道为 USB ADB。

蜂窝版按 SIM 选择 APN，默认关闭漫游，WAN 使用拨号返回的 `ccmni*` 接口。

蜂窝版默认支持 USB ECM 共享 5G 上网。电脑自动获取 IPv4 网关和 DNS 后可能优先使用蜂窝流量。管理版 USB 只供本地管理。详见[拨号与转发](firmware/README.md#管理拨号与转发)。

新构建访问 `/` 经 LuCI 登录进入设备总览，`/cgi-bin/luci/` 进入高级管理。固定 A 完整版仍从 **系统 → 备份/升级** 上传签名包。已验收实机的旧镜像不随源码变动。构建首页需要 Node.js ≥22.12 和 npm，缺少时使用临时 Docker 容器。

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
| `dist/` | 根目录放最新源码包和摘要，`rg500l-ab-resident-v6/` 保留双槽验收时的源码，`archive/` 收录历史版本。其余本机镜像勿分发 |

`make source` 按[源码清单](kernel/sourcekit.py)导出 `dist/rg500l-linux-6.18.67-source.tar.gz` 和配套的 `.sha256`。源码包不含本机原始日志、凭据、厂商程序或固件镜像。`docs/archive/` 中的历史方案不随包导出。

## 来源

板级移植参考 [dpusta 的 T750 工程](https://github.com/dpusta/telstra-5g-modem-2/tree/8adb9009beeb/kernel-port)。JFFS2 LZMA 补丁与内核版本取自 [OpenWrt main 16caa1fe55](https://github.com/openwrt/openwrt/commit/16caa1fe55f188f1a65d4c72a1ceb9aecc1fb451)。组件沿用原文件的版权声明和许可证，见 [OpenWrt 许可说明](COPYING)。
