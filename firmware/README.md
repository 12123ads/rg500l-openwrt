# RG500L-EU 固件架构与源码导航

本工程面向 MT6890、1 GiB NAND、AB256 布局。本机 LK 已固定选 A，原 B 已清空。
[固定 A 单槽升级](#固定-a-单槽升级)使用同机签名包更新根卷、根签名和启动镜像。
“原 B”仅指[旧双槽流程](INSTALL.md)中曾验收的回退环境，不能与出厂镜像互换。
构建入口见[仓库首页](../README.md)，实机验收范围见[当前基线和写入保护](../ROADMAP.md#当前基线和写入保护)。

## 下载模式重启

原生固件内置 `syscon-reboot-mode`。在 USB SSH 上用 `ubus -v list system` 检查
`reboot_download` 是否可用。只有已加载配套 procd、重启模式驱动绑定到本板看门狗子节点，
且偏移、掩码和下载值与设备树一致时，`ubus call system reboot_download` 才会请求关机并重启。
该命令会中断联网和管理连接。普通 `reboot` 继续使用标准重启路径。没有新增 LuCI 授权。

实机下载重启须等启动计数验证完成后再测。先准备独立恢复手段并在 USB 主机上记录握手，
以无需短接的 BROM 握手及之后的普通重启为验收依据。驱动绑定、命令返回或串口枚举均不足以判定通过。
AT 入口单独核实。

## 一套板级源码，两条构建路径

[设备树](../kernel/rg500l.dts)描述 NAND、USB、双网口和基带，[AB256 分区表](../kernel/ab256.dtsi)默认全只读。
[驱动](../kernel/src/)、[时钟](../kernel/clock/)和[内核补丁](../kernel/patches/)供两条路径共用。
[Makefile](../Makefile) 的默认目标走诊断路径，原生系统从 `firmware-build` 进入 OpenWrt 构建流程。

```mermaid
flowchart LR
    BSP["MT6890 板级源码"] --> OW["OpenWrt mediatek/mt6890"]
    BSP --> DIAG["独立 Linux 6.18.67 + SDK"]
    OW --> RAM["完整 initramfs"]
    OW --> DISK["小型 initramfs + 独立 UBI 根"]
    DIAG --> PROBE["22-clean 诊断 initramfs"]
```

**原生路径。** [prepare.py](prepare.py) 固定 OpenWrt、packages 和 LuCI 版本，[board.sh](board.sh) 把板级文件、
[子目标](target/)、[系统默认文件](files/)和[软件包](packages/)装入生成树。开发时修改这些源文件，避免直接改生成树。
[网络准备脚本](target/prepare-network.sh)单独处理以太网驱动与 OpenWrt 接口的差异。
[镜像规则](target/mt6890.mk)导出原始 Image。主机用 [image.py](image.py) 和 [pack.py](../kernel/pack.py) 将内核与设备树封装为 LK 支持的 Android boot v2，再签名、验签。

**诊断路径。** [prepare.sh](../kernel/prepare.sh) 独立准备内核与工具链，
[image.sh](../kernel/image.sh) 将[诊断 init](../kernel/init.c) 和 [APK 用户空间](../kernel/packages.sh)编入内核。
[22-clean](../kernel/README.md) 的基带测试依赖原始 A 根卷，不能覆盖已安装原生系统的 A 来复用这条路径。

## 软件组合与启动方式

`FW_PROFILE` 选择是否带厂商运行环境。[默认配置](config)包含 LuCI 和基带控制软件包。
[stage.py](stage.py) 在默认 `management` 下移除厂商运行环境，首次配置关闭 WAN 自动启动。
`cellular` 由 [vendor.py](vendor.py) 从同机已验签的原始 A 根卷提取程序及依赖，校验后随系统打包。
两种组合都能构建 RAM 版，初装独立根卷使用 `cellular`。配置能否跨重启保留取决于下表中的写层。

| 原生 A 启动方式 | 系统来源与写层 | 启动策略 |
| --- | --- | --- |
| RAM 试用 | 内核内置完整 OpenWrt，改动留在内存 | 限时，RAM 指系统运行位置，部署仍会替换 `boot_a` |
| [独立根试用](early.c) | 只读附加 UBI，SquashFS 上叠加 tmpfs | 限时，配置不保留 |
| [持久化试用](persistimage.py) | 同一只读根，已初始化的 UBIFS 写层 | 限时，配置保留 |
| [常驻候选](resident.py) | 复用只读根和 UBIFS，使用专用启动包 | 待确认时限时，人工确认后常驻 |

前三种使用[试用钩子](files/lib/preinit/01_rg500l_trial)，实机约 300 秒后主动重启，管理登录不会取消计时。
[初装打包](disk.py)分别生成 `boot_a`（MTD 27）、`rootfs_sig_a`（28）和 `rootfs_a`（29）所需的三份文件。
[root.py](root.py) 把 SquashFS 放入 UBI 卷 0 `rootfs`，卷 1 `rootfs_data` 留给配置。**已扩容的 A 不能用初装包覆盖。**

持久化试用与常驻共用 [persistboot.c](nand/persistboot.c)。早期 init 核对板型、分区权限和卷布局，附加 UBI 前后按签名内核中的摘要校验根卷，再经 ubiblock 只读挂载 SquashFS。
常驻分支按逻辑块识别搬移后的根数据，并将签名启动包内的[常驻钩子](nand/01_rg500l_resident)只读绑定到原试用钩子的位置。
`switch_root` 后由 procd 接管看门狗，fstools 在 preinit 阶段把 `rootfs_data` 以 UBIFS 挂到 `/overlay`。
OverlayFS 将 `/rom` 的只读 SquashFS 和 `/overlay` 中的写层合成根目录 `/`。本机 `rootfs_data` 已扩至 916 个逻辑擦除块。
[常驻分区权限](mtdpolicy.py)沿用同机原厂策略。已验证设备的 50 个 MTD 均可写，只读挂载根卷并不能保护 B 和校准区免受裸写。

## 管理、拨号与转发

[rg-usb](files/etc/init.d/rg-usb) 创建 USB ECM 网卡 `usb0`。[板级网络](target/base-files/etc/board.d/02_network)
把 USB 管理网（192.168.77.1）和双口 LAN（`eth0`、`eth1`，192.168.78.1）分开。
[UCI 默认值](files/etc/uci-defaults/98-rg500l)为 USB 独立设区，拒绝转发，DHCP 不下发网关和 DNS。
USB 上的 SSH 和 LuCI 可在 WAN 离线时使用，原 B 的维护通道则是 USB ADB。

**基带环境。** procd 通过 [rg-modem](packages/rg500l-modem/files/etc/init.d/rg-modem) 监管
[启动脚本](packages/rg500l-modem/files/usr/libexec/rg500l/modem)，按 NVRAM、CCCI 握手、拨号服务的顺序启动。
[挂载脚本](packages/rg500l-modem/files/usr/libexec/rg500l/mount)为厂商程序建立 `/modemroot` chroot，
引入所需设备节点，校准文件系统只读挂载，厂商写入落在独立内存层，无需挂载原厂根卷。

**控制路径。** [LuCI](packages/luci-app-rg500l/) 的 WAN 表单配置 UCI，状态页通过 ubus 调用
[rpcd 后端](packages/rg500l-modem/files/usr/libexec/rpcd/rg500l)。后端返回脱敏状态，将连接、断开和重拨转给
`network.interface.wan`，不开放任意 AT 命令。[netifd 协议](packages/rg500l-modem/files/lib/netifd/proto/rg500l.sh)
只管理一个 WAN，[会话脚本](packages/rg500l-modem/files/usr/libexec/rg500l/session)检查 SIM、注册和漫游策略，再调用 `ql_datacall`。

**数据路径。** 会话向 netifd 上报拨号返回的 `ccmni*`、地址、DNS 和路由。按设计，LAN 出网流量经系统路由和 firewall4 转到蜂窝接口。
重拨可能换接口，排查时看 WAN 当前的 `l3_device`，分别核对 IPv4 和 IPv6 路由。基带就绪、获得地址和公网可达需分别验证。

## 固定 A 单槽升级

**仅限已安装并核实固定 A LK、保留原厂 50 区 PMT 且旧根与构建基线一致的同一台设备。**
B 已清空，不能回退。操作前须备份配置到机外，确认供电稳定、维护会话唯一，且有独立于运行系统的 MTK 救援手段和同机恢复材料。不要走下节的返回 B、试启确认或旧版 boot 上传流程。

在仓库根用普通用户构建。先准备现有 OpenWrt 构建工具和签名工具、同机旧根与已验收的恢复 boot、PMT 备份、厂商运行文件及 MTK 签名材料。
`FACTORY` 指向与固定摘要匹配的原厂 AB256 模板目录（含 scatter 和 download_agent）。使用配对的 usign 发布密钥，私钥仅限本人读取。
下例中 `$OUT` 是已有私有目录（0700）下尚不存在的发布目录，`work/firmware` 须已存在且不经过链接。

```sh
umask 077
export TMPDIR="$PWD/work/firmware" PYTHONDONTWRITEBYTECODE=1
make firmware-spflash FACTORY="$FACTORY" OUTPUT="$OUT" \
  RELEASE_SECRET="$RELEASE_SECRET" RELEASE_PUBLIC="$RELEASE_PUBLIC" FW_JOBS=8
```

[主机构建](full/production.py)在独立临时源码树中构建蜂窝系统和两份内核，验包后发布，不连接设备。输出包含同一版系统的两种启动方式。

- `spflash/` 仅供首次过渡。SP Flash Tool V6.2124 只读挂载包到 `/package`，日志写入 `/work/logs`，使用 `/package/write.xml` 仅写 `boot_a`。不改 LK、PMT、启动控制、原根或已扩容的配置卷。过渡内核校验旧根后从内置 SquashFS 启动，沿用原写层。
- `aonly/` 包含正式 boot、根签名和 SquashFS，已配套封装为同级 `sysupgrade.bin`。正式升级重建写层，保留模式只迁移支持的配置与管理身份。正式启动从 NAND 的新根挂载 `/rom`。

只复验已有包时用以下第一条命令和可信发布公钥。需要从 `aonly/` 独立离线重新打包并复验时用第二条，`$NEW_BIN` 须是输入目录外尚不存在的文件。

```sh
python3 -B -m firmware.fullimage verify --public-key "$RELEASE_PUBLIC" "$OUT/sysupgrade.bin"
make firmware-sysupgrade AONLY_DIR="$OUT/aonly" OUTPUT="$NEW_BIN" \
  RELEASE_SECRET="$RELEASE_SECRET" RELEASE_PUBLIC="$RELEASE_PUBLIC"
```

确认过渡系统或正式单槽系统已正常启动后，在 LuCI **系统 → 备份/升级** 上传 `sysupgrade.bin`，核对大小和 SHA256 后只提交一次。命令行可对已上传的同一文件运行 `sysupgrade -T /tmp/firmware.bin` 只做预检。

两种模式都会重建写层，已安装的额外软件包和自定义文件会丢失。默认保留 DHCP、Dropbear、防火墙、LuCI、网络、系统和无线配置中实际存在的项目，以及 root 口令、SSH 主机密钥和授权公钥。取消保留等同于 `sysupgrade -n`，使用新镜像预置的本机凭据，须重新核实 SSH 主机指纹。

校验失败即停止。提交后断线、报错或状态未知时禁止重试或强制重启。根、签名和 boot 分步写入，中断后可能需要独立救援，换根后不能只刷旧 boot 恢复。重连后须核实新启动、根、配置卷和管理登录。

## 主机验包与常驻升级

以下为旧双槽流程，不适用于固定 A 的设备。

[upgrade.py](upgrade.py) 校验[离线试用包](UPGRADE.md)的 usign 发布签名、启动与根签名、板型及根摘要绑定。
它只接受内存写层的独立根试用包。[通用 sysupgrade](files/lib/upgrade/platform.sh) 的镜像检查和写入入口仍拒绝执行。

[residentupgrade.py](residentupgrade.py) 仅支持从已验收的首版 A 到同根候选。缺少独立于 B 和 USB ADB 的恢复手段时禁止写入。

1. 主机复验新旧常驻包，要求安装基线、根卷和 MTD 权限相同，boot 不同。通过固定身份的 USB SSH 备份白名单配置和 UCI 导出摘要。
   [LuCI 上传页](packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/upgrade.js)只在主机开启的窗口内暂存镜像到内存，供主机比对后清理。
   **首版根不含该页，同根升级也不会把新页面装进去。**
2. [返回 B](returnb.py)时只交换启动优先级并保留两槽成功位。升级默认仅预检，主机核实原 B 已运行、A 未挂载及已扩容卷状态。
   单独授权写入后，固件只替换并同步 `boot_a`，不自动回读固件，保留根签名、根卷、配置卷和 B 镜像。随后另行更新 `misc` 的四份启动控制记录，安排新 A 试启。
3. [USB 检查](residentusb.py)通过并报告本次待确认后，须在同次 A 开机不足 240 秒时另获人工授权，才可[确认一次](nand/confirm.c)。
   未确认约 300 秒后重启回 B，回退不会恢复旧 A。仅当首次试启已就绪且从未开始确认，才可在核实回退、重新预检并获得新授权后复用已装候选续试一次。
4. [验收逻辑](residentaccept.py)在正常重启后核实新 A 与主机名持久化。本轮沿用原配置卷，六项配置的备份和导出摘要用于核对，未从备份重灌。

[resident.py](resident.py) 在主机为每次尝试单独保存[状态日志](residentstate.py)，`state.json` 的 `phase` 依次为 `prepared` → `pending` → `confirmed` → `verified`。
设备上的 `/tmp/rg500l-resident-state` 只标记本次开机的 `pending` 或 `confirmed`。
主机先记录 `verified`，再恢复原名并比对配置。只有 `residentupgrade` 的 `verify` 命令成功、白名单 UCI 摘要一致，升级才算通过。

**验收边界。** [当前记录](../ROADMAP.md#当前基线和写入保护)覆盖首次回退、续试确认、新 A 重启后 USB SSH 和 LuCI 登录及六项白名单配置一致。
5G NR 网页访问由首版 A 单独验证。本轮未复测公网、网口或长期稳定性。共享启动控制更新不具备掉电原子性，回到 B 也不能证明独立救援可用。

## 按改动选择离线测试

| 改动位置 | 对应测试 |
| --- | --- |
| 板型、启动封装、原生配置与 LuCI 权限 | [设备树和 boot](../tests/test_boot.py) · [原生固件](../tests/test_firmware_native.py) |
| 固定 A 单槽升级 | [签名封包](../tests/test_fullimage.py) · [配置迁移](../tests/test_fullupgrade.py) · [写入故障](../tests/test_fullwrite.py) · [深刷包](../tests/test_fullspflash.py)（设置环境变量 `FACTORY` 才会验证原厂模板） |
| WAN 拨号、重连和路由撤销 | [模拟 netifd 会话](../tests/test_modem.py) |
| 初装、根卷校验、常驻计时与确认 | [初装](../tests/test_install.py) · [早期 init](../tests/test_persistboot_init.py) · [常驻](../tests/test_resident.py) |
| 试用验包、返回 B、同根升级和上传权限 | [试用包](../tests/test_upgrade.py) · [维护](../tests/test_returnb_host.py) · [常驻升级](../tests/test_residentupgrade.py) |

[模拟 NAND](sim/)用于回放和配置迁移，[单块探针](nand/probe.c)和 [UBIFS 探针](nand/ubiprobe.c)用专用 init 做隔离实验。
它们不参与常驻启动。对应测试见[单块擦写](../tests/test_nandprobe.py)、[UBIFS 探针](../tests/test_ubiprobe_init.py)和[模拟迁移](../tests/test_sim_migration.py)。
[upgrade_sim.py](upgrade_sim.py) 仅在内存中模拟通用 A/B 升级中断，不调用实机升级命令，也不写 NAND。见[模型测试](../tests/test_upgrade_sim.py)。
