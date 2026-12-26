# 历史发行包与配套软件

本文记录序号 39 至 34 的发行包、配套仓及当时的设备端安装结果。`log/…` 指仓库 `work/firmware/log/…` 下的本机归档和回执。安装前先核对批次、摘要和内核 ABI，再按[设备端安装](../INSTALL.md#设备端安装)核验签名并预演。

## 序号 39

历史发行 **39**，已部署批次 `053da744384527379eb2f9b9bd8f265b`，启用常驻 MED。交付容器为 [`dist/rg500l-eu-med39-sysupgrade.bin`](../../dist/rg500l-eu-med39-sysupgrade.bin)，大小 29,724,413 字节，SHA-256 为 `ab564b325b5ce328759c2a35d5decc4d71dbe48cf7b8b010eb2cfb6bfd49037a`；内层清单 SHA-256 为 `facc42c74509b69417d7ca32abbea6709e1994d52fe982bd7a167f21ae51ff11`。两槽各占 32/32 个根卷 LEB，数据卷各 908 LEB，沿用 ROM 维护公钥 `669e40fae849403c`。板型参数为 `RG_PCIE_PORT=1 RG_SERIAL=39`。发行构建和复验使用 `--clone-from "$SOURCE_OTA" f211df9cced88ef25fb913623329be3c8183024fcf7f8899bbe63467769ffbd5`，其中 `SOURCE_OTA` 是已部署的序号 38 内层包。内层包和验收回执位于 `log/med-daily39-mmfuez_z/`，旧 38 归档和配套软件说明保留在[序号 38](#序号-38)。

**首次从 38 迁移到 39：** 旧 ROM 校验器不识别新版 MED 板型标记，不能直接用旧入口强制升级。当时本机使用与签名 39 两槽只读根内逐字节一致的新版校验器，经固定摘要的临时平台入口完成一次标准 sysupgrade；设备身份、签名、16 分区清单、几何与控制检查全部保留。该迁移入口只适用于当次核对的源系统，不重放旧安装任务。新 39 已恢复原生 ROM 升级入口，实机 `sysupgrade -T` 通过，后续按下文正常预检、提交与验收。迁移校验记录为 `log/med-daily39-mmfuez_z/updater-in-release.json`，原生预检为 `log/med-daily39-mmfuez_z/resident-upgrade-check.json`。

## 序号 38

使用 `sysupgrade38.bin.packages.tar.gz`，SHA-256 为 `a9510eb86d0415bd42a7a695c28a01e5b268de9afaa93838eaeb67250544d7a3`。在设备进入解包后的 `sysupgrade38.bin.packages/`，按[设备端安装](../INSTALL.md#设备端安装)核验签名、依赖与预演。内核包版本为 `6.18.67~659c371a2a90e852f2311ddc535b9aef-r1`。本批 ROM 有 126 包，配套仓 40 包合计解包 159,486,539 字节，安装前用 `df -k /overlay` 核对可用空间。A38 安装后共 166 包，保留 NetBird、Bootstrap 和原有工具，新增官方 Nikki、稳定版 Mihomo 和中文管理页。未配置订阅或本地代理配置时，Nikki 开关保持关闭。

原签名 38 的存储组件为 0600。从这份归档启动后，在**设备**执行下列命令修正该文件的读权限，并在需要切换主题时应用 Argon。当前源码已按 0644 生成这个文件。

```sh
chmod 0644 /www/luci-static/resources/view/status/include/25_storage.js
uci set luci.main.mediaurlbase='/luci-static/argon'
uci commit luci
```

LuCI 概览的存储栏应只显示「磁盘空间」「临时空间」。服务菜单中的 Nikki 页面显示插件和核心版本。A38 现场回执见[该批次的实机记录](field-releases.md#本次隔离-b-槽试验前的-a38)。

## 序号 37

该批次为 `4f7d794f54ff65e027dfb9ea1f1f1f7a`，根卷为 31/32 LEB。容器 `sysupgrade37-fixed.bin` 的 SHA-256 为 `d7492206d3b4159dd32ef68b4562e348b308b2ba963c2d62acea531d3113d39c`。构建和复验使用 `RG_PCIE_PORT=1 RG_SERIAL=37`、序号 36 内层包及其清单摘要 `c2a71fe818f5f54bedc59d1f1de84414d83edae63651872c596acbb57c681947`。首次 37 候选与 fixed37 属于不同批次，拒绝记录见[B37 实机记录](field-releases.md#历史-b37)。

使用已部署批次的 `sysupgrade37-fixed.bin.packages.tar.gz`，SHA-256 为 `5fce7eceb69c3a2eec09741c9e7162c222792fc36b6eb867a66ef97ef086d7c5`。在设备进入解包后的 `sysupgrade37-fixed.bin.packages/`，按[设备端安装](../INSTALL.md#设备端安装)校验和预演。本批 ROM 120 包，附加仓 31 包，内核包为 `6.18.67~40fb69f9977e5081a8a9a84a8cd79b27-r1`；NetBird 与 WireGuard 内核包须使用本批归档。B37 安装后为 151 包，保留 Bootstrap 与 Argon。首次使用可在设备运行 `netbird status` 查看服务状态；`NeedsLogin` 表示需要使用自己的账号授权。`log/lan-netbird-usb-M0bwPbnM/release-fixed37/`

## 序号 36

ROM 120 包，内核包 `6.18.67~cef5937bccda40b65a2aeb730649f96f-r1`。本批附加仓收录序号 35 的同一套已签 23 个用户态 APK，归档 SHA-256 为 `234529fc02942ecc9ccbc3171c2f7f934b98fb31add669ed6453e26a99fbb6c0`。在设备进入解包的 `sysupgrade36.bin.packages/`，按[设备端安装](../INSTALL.md#设备端安装)复验、预演并装齐 143 包。`log/pcie-controlled-L4H9bRCA/release/`

## 序号 35 与 34

序号 35 的 ROM 为 120 包，含 `rg500l-modem` 1.0-r9、`luci-app-rg500l` 1.0-r14、`rg500l-ratelimit` 1.0-r4、独立首页 1.0-r9 和 Bootstrap 0-r1，内核包 ABI 为 `6.18.67~df5f0dc51b5865a7cf82a47213910b9b-r1`；附加仓 SHA-256 为 `e8a89e896e62cc3550218eb61721b1dd55be96c8bd8b7d187438325e8e03f93a`，B35 实机恢复 23 个附加包、合计 143 包并保留原主题。

序号 34 的 ROM 为基带 r7、限速 r3、fw4 r3、libuci r2、LuCI 板型页 r13，批次 `722a6e8aaccd64e522019ce173afc13f`。按顺序恢复同版附加仓（补 11 个直接项和 12 个依赖）、现场修正仓（`rg500l-modem` 1.0-r8、`rg500l-ratelimit` 1.0-r4）、后台导航仓（Bootstrap 0-r1、Argon 3.2.3-r20261224，SHA-256 `5cb4cecbbb860e9b1bba0fb395eef93d90c546d9c377d2f4c2d1b1a033ed4872`）和独立首页 1.0-r9 仓（SHA-256 `b0f94418605af6fb91a9256491523ef88cc5009899dfb0d84ce8f663e59b9899`）。

两份旧发行都按同一签名与设备端流程安装；各自归档自带 `files.sha256`、`packages.adb` 和 `install.world`，以归档内清单为准。容器与归档只在本机 `log/q5-fix-7p8UymjG/release/`、`log/full-release-PJMHVnVK/`、`log/luci-navigation-TflCxdiP/`、`log/webui-live-r9/`（不随仓库发布）。
