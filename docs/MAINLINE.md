# RG500L-EU 主线移植与验证

本目录使用本机 MT6890、AB256、PHY 地址 1/3 的板级支持。A 槽是可复现的 23.05.3 基线，B 槽用于验证主线用户空间。两套镜像均与本机绑定。不要将其他 500L、MT6990 或 Filogic 固件、内核或驱动直接刷入。

## 构建

在仓库根目录或本机离线包的解压目录执行以下命令。编译过程不刷写设备。

```sh
make mainline
make mainline-verify PACKAGE="$(cat work/upstream/release.path)"
```

- 完整构建会校验上游 Git 树、108 份固定输入和 A 槽基线 ZIP。A 基线不存在时自动执行原工程的构建。首次编译需要本机私有输入，详见 [A 槽构建说明](BUILD.md)。
- 需要 Linux x86_64、A 工程原有依赖以及 patchelf、zstd、OpenSSL、patch、bubblewrap 和 qemu-aarch64。可以通过 JOBS 调整并发。资源有限时可以执行 `JOBS=2 make mainline-offline`。主线源码由 `make mainline-prepare` 下载到 `mainline/openwrt/` 并按 Git 树摘要校验，板型补丁仅应用于临时构建目录。
- 修改 mainline/files 内的板级文件后可以执行 `make mainline-image`，它复用已安装的 APK。更改编译参数或软件包后重新执行 `make mainline`。release.path 只在成功验包后更新。
- 输出在 dist/RG500L-EU_r39359-16caa1fe55_AB256_B/ 下。每个目录按 SquashFS 摘要命名，内含 boot-verified.img、root_ro.sig、root.squashfs 和 SHA256SUMS。另生成同名 ZIP 和校验文件。root.squashfs 实际为 UBI 镜像，不能作为 LuCI 的 sysupgrade 包上传。重复打包时会核验已有签名与内容，签名含随机盐，不要求独立重签产生相同签名字节。重新编译 APK 时，签名包的大小也可能改变，导致 APK 安装数据库和整卷摘要变化。
- `make mainline-source` 生成 private/rg500l-mt6890-local-source-mainline.tar.gz 和校验文件。该包带有本机标识、厂商数据、已锁定的源码及编译依赖，仅限本机使用。不要公开。执行 `make mainline-offline` 在无网络、无设备、无原仓库挂载的空目录重建两套镜像。普通工程源码包排除私有材料，缺少的主线输入可由 `make mainline-prepare` 下载。官方滚动快照可能清理旧包，此时从本机离线包恢复固定输入，不能跳过哈希检查。

## 版本组成

- [OpenWrt main 16caa1fe55](https://github.com/openwrt/openwrt/commit/16caa1fe55f188f1a65d4c72a1ceb9aecc1fb451)，Git 树 9e4bc2c2eba5a150ec88f6286e7618a678c71657。主线板型 mediatek/mt6890，配置文件 mainline/mt6890.config。
- 使用官方 r39348-b9ebc82043 的 AArch64 Cortex-A53 APK 快照和 GCC 15.3.0 SDK。106 个软件包中包含本地内核模块包、重新编译的 OpenSSL 3.5.10 及 libusb 1.0.30。libmd 1.3.0 编译为静态库。同步了后续 base-files 的网桥迁移脚本。按 mainline/feeds.buildinfo、mainline/inputs.sha256 定位依赖。
- 运行内核仍为 Linux 5.15.150，沿用本机 A 槽已验证的启动镜像、175 个厂商模块和必要的 Quectel 程序。不会安装 Filogic 内核软件源。APK 数据库只登记经 APK 安装的软件包，保留的厂商组件不由这些软件包完整管理。避免直接进行全系统升级。
- BSP 保留原厂设备树、引导、MTD、双网口、SIM、USB 及必要的 Web 配置。厂商 ADB 与拨号组件单独加载配套运行库。首启时只对默认的 ccmni2 DHCP 接口重试 SIM 配置，最多尝试 30 次，间隔 4 秒。设置已改变或已配置 APN 时停止。系统的 procd、netifd、ubus、BusyBox、LuCI、firewall4 和 APK 等来自新版系统。

## 试启动与状态

仅适用于这台已核对芯片标识、分区表和引导的设备。USB 连接正常后，可先只读执行以下命令。

```sh
python3 -m mainline.trial check "$(cat work/upstream/release.path)"
```

显式执行 `python3 -m mainline.trial trial-b "$PACKAGE"` 会擦除 B 槽的可写层。PACKAGE 必须指向上述已验包的 B 槽目录。程序在 A 槽运行时检查当前设备、A 槽只读内容、B 槽挂载状态、ECC 和分区尺寸，依次写入并完整回读 mtd42、41、40。确认全部一致后才切换启动优先级。禁止使用整盘格式化。A 槽保留回退能力。

B 槽首次启动后通过 `make mainline-device PACKAGE="$PACKAGE"` 只读比对当前版本、启动分区、根卷签名、只读卷和 overlay。试启动不会自动确认成功。引导器会向上累计尝试次数。试启动脚本在约七分钟后检查未确认标记及四个控制块，再尝试切回已确认的 A 槽。实机手动调用同一回退函数已成功回到 A 槽，未单独验证等待七分钟后的自动回退。


## 验收

使用 `python3 -m mainline.accept "$PACKAGE" --lan enp2s0 --usb enp0s20f0u1u4` 测试当前接线，接口名以电脑实际枚举为准。该命令通过 ADB 核对正在运行的 B 槽及其只读内容，分别绑定有线和 USB 接口检查满 MTU、LuCI 登录页、IPv4 与 IPv6 转发，并核对蜂窝路由、DNS、防火墙表及加载模块数量。需要正常 SIM 和可达的外网。两条链路都连向同一 LAN 时，不能用普通未绑定的 ping 代替分接口测试。

仅在 B 槽试启动的前六分钟内，显式追加 `--confirm` 且上述检测全通过，才将 B 槽写为启动成功并复核四个控制块。命令默认只读。在另一物理网口换线后仍需再次验证，不能凭两个接口均存在就认定另一口已经通过流量测试。实际冷启动、运营商切换及硬件灯效也需要单独验证。

离线测试包含两种网络检查。第一种模拟 SIM 首次查询无数据，第二次返回 APN，核对 LAN 不重启，再检查厂商脚本提交的双栈地址、路由与 DNS。第二种在隔离命名空间启动固件内的 AArch64 ubusd 和 netifd，确认 WAN 能注册 ql_datacall 协议。该环境没有物理网卡和基带，无法代替实际拨号或数据转发测试。

## 实机记录

2026-12-14，RG500L-EU 在 B 槽运行 `r39359-16caa1fe55`，实测镜像目录为 `6e81e25c8051bf44`。mtd42、41、40 写入后均完整回读一致。首启验收通过后写入并复核四份成功标记，重启后仍为 B 槽。这是当时的验收结果。后续 6.18 试验替换了 boot_a，当前回退使用 B 槽。

| 项目 | 结果 |
|---|---|
| 引导和只读内容 | 启动分区、签名和根卷与本机实测包一致，overlay 可写 |
| USB | 设备模式，高速 USB 2.0，ADB 和 RNDIS 正常，枚举两个 ACM 串口 |
| 有线 | eth0 千兆全双工，eth1 本轮没有接线，A 槽曾实测 eth1 |
| 联网 | 分别绑定电脑有线和 USB 接口，MTU 1400 不分片测试、LuCI、IPv4 和 IPv6 转发通过，DNS 和 fw4 检查通过 |
| 蜂窝 | SIM 就绪，联通 5G 注册，ql_datacall 自动建立双栈默认路由 |
| 服务及驱动 | SSH 和 APK 可用，171 个模块自动加载，另 4 个按需模块 compat、hwmon、cfg80211、mac80211 已手动加载验证 |

本轮使用软件重启。尚未实测断电冷启、B 槽 eth1 收发、2.5G、USB 3、主机模式、切换运营商及灯效。ttyACM0 上 `AT+CPIN?`、`AT+C5GREG?`、`AT+COPS?` 有效，`AT+QNWINFO` 返回 `+CME ERROR: 100`，ttyACM1 对普通 AT 无应答。

### USB 整机消失

10:51:02 设备日志先出现 `sw_otg_src_irq: gpio(308) = 0`，约 2 毫秒后 MTU3 从 device 切到 host。电脑同一秒报 USB 断开，网线仍通。此时 adbd 和 FunctionFS 端点仍在，UDC 已绑定。通过有线 SSH 停止自动切换并把 MTU3 设回设备模式后，原线原口重新枚举，ADB 进程号未变。该记录无法确定 GPIO 电平变化的物理原因。

[OTG 服务](../mainline/files/etc/init.d/switch_otg_daemon) 只在 `usb.config.start_role=auto` 时运行。固定 device 或 host 时由 usb.init 选定角色。A 槽的同一修正位于可写层，原始 23.05.3 镜像保持原样，重刷 A 槽或清空其可写层会丢失该修正。B 槽已内置修正。

### ADB 离线与拨号失败

能在 lsusb 看到设备时，先核对 `/sys/devices/platform/11201000.usb/role_mode`、`/sys/class/udc/11201000.usb/state` 和 `uci get usb.adb.service_adb_enable`。本机正常值依次为 device、configured 和 1。旧试验包遗漏了 A 槽可写层启用的 ADB 开关。B 槽固件默认开启 USB 调试，仅连接可信主机。

旧试验包还用上游空 fstab 覆盖了板级挂载表。基带程序无法读取原机标识，netifd 报 `NO_IMEI`。恢复原表重启后七个挂载点、原机标识读取及拨号均恢复。[构建流程](../mainline/image.py) 现在保留板级 fstab，[离线校验](../mainline/verify.py) 和[实机验收](../mainline/accept.py) 分别检查表项和实际挂载。无需修改设备标识或重建校准分区。
