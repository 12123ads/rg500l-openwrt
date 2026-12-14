# OpenWrt 23.05.3 基线与二次开发

[返回项目首页](../README.md) · [双网口适配](#双网口适配) · [旧版 Current 风险](FLASH.md)

## 最短路径

从 GitHub 克隆后，先按[原厂输入说明](#从原厂输入重建)准备本机资料。已有本机私有输入时，在根目录执行 `make`。如有离线包，可用 `private/rg500l-mt6890-local-source.tar.gz` 和同名的 `.sha256`。示例从原工程根目录开始，生成独立目录，不覆盖当前工程。

```sh
set -e
(cd private && sha256sum -c rg500l-mt6890-local-source.tar.gz.sha256)
dest=$(mktemp -d)
tar -xzf private/rg500l-mt6890-local-source.tar.gz -C "$dest"
cd "$dest/rg500l-mt6890-local-source"
make
```

解包后不需要联网、设备、原工程、旧固件 ZIP 或完整分区镜像。请保留 `work/` 下的 SDK 和底包压缩文件。构建默认用 6 个并发任务，可用 `make JOBS=4` 调整。若只想复测交付包，在原工程执行 `make verify-local`。它用 bubblewrap 隔离网络、USB、下载目录和原工程，解包、构建、执行 `make verify`、核对 ZIP 后清理临时目录。

### 主机环境

使用 Linux x86_64 普通用户，在区分大小写且不含空格的路径下编译。需要可用的用户命名空间和 bubblewrap。主机依赖包括 GCC/G++、GNU Make、Git、rsync、flex、bison、gawk、ncurses、pkg-config、file、patch、curl、tar、gzip、xz、Python 3.11.4+ 和 cryptography、OpenSSL、dtc、fdtget、fdtput、kmod 的 modprobe、qemu-aarch64、mksquashfs、unsquashfs 和 ubinize。

如果旧版 SDK 的 Python 环境缺少 distutils，可用 `bash scripts/host.sh make compile` 在本地虚拟环境补足依赖。

本机使用 Python 3.14、squashfs-tools 4.7.5 和 mtd-utils 2.3.1。`.tools/usr/bin/` 下三个文件系统工具优先于系统版本，仍需兼容的宿主动态库。`mksquashfs` 必须支持 `-repro-time`。压缩器差异可能引起基准不符。若指定 `SPFT=/工具目录`，还会在隔离的 `/dev` 中检查 SP Flash Tool V6 能否解析 XML。未安装该工具不影响离线编译。

## 构建过程与源码位置

1. [compile.sh](../scripts/compile.sh) 校验并解开[指定底包](https://github.com/13179415360/openwrt-mt6990-lg6851f/tree/a40df9a5afb46716dea799acea69f17480df4d82)，应用 [MT6890 补丁](../port/mt6890.patch)，加入[目标](../port/mt6890/target.mk)、[设备](../port/mt6890.mk)和[配置](../port/rg500l.config)。构建在临时目录进行。`make profile` 显示板型，`make menuconfig` 保存配置到 `work/mt6890.config`。
2. [包规则](../port/rg500l.mk) 结合 [23.05.3 的配方和源码](../openwrt/) 与 SDK 的 GCC 12.3.0，编译 6 个 IPK。[userspace.py](../rg500l/userspace.py) 安装 5 个可执行文件和[板级包](../openwrt/package/rg500l/platform/files/)。菜单中额外勾选的包不会自动进入根卷。SDK 的 Filogic 内核和底包的 MT6990 内核均不用于本机。
3. [fixed.py](../rg500l/fixed.py) 依照文件偏移组装 `private/mt6890-src/` 下的 795 个 `.S` 文件，回填 680 个目标的 50,168,056 字节。范围包括内核、175 个模块、其他 ELF 及 `libre.a`。部分指令用 `.inst` 保留原编码。符号名和偏移注释有助于定位，无法替代原厂 BSP、类型和 C 源码。SGMII 修复在 [sgmii.inc](../port/mt6890/sgmii.inc)。
4. [matched.py](../rg500l/matched.py) 使用底包的 `lg6851f_mkbootimg_v2.py`、[启动参数](../port/mt6890/boot-v2.json)和[设备树](../openwrt/target/linux/gem6xxx/dts/mt6890-rg500l-phy13.dts) 生成引导镜像。[rootfs.py](../rg500l/rootfs.py) 生成 SquashFS 和 UBI，`rootfs_data` 初始为空。运行中的可写层、用户配置和 B 槽不会被复制进包。
5. [phy13.py](../rg500l/phy13.py) 核验 A 槽三分区、设备绑定、签名、模块符号和[首启模拟](../scripts/smoke.sh)。默认构建要求所有[基准摘要](../port/mt6890/running.json)吻合。工作区和离线包只在有效载荷通过校验时使用实机原签名。

`make compile` 单独编译用户态和板级 IPK。`make package` 复用本轮 IPK 并重新汇编打包，输入变动后应重新执行 `make`。`make dtbs` 单独生成 current、backup、phy13 三份设备树。`make -C openwrt rg500l` 转到根目录的默认构建。

## 复现与实机核对

工作区和离线包中的 `private/vendor/running.pairs` 仅存放实机发布包的两组签名材料，共 7,392 字节。编译生成引导和只读根卷后，分别对新内容验签，恢复 ZIP 成员的原时间和权限，再核对完整 ZIP 的 SHA-256：

```text
c3cd470198fbe47bb43592b1fbd079cbc46455fa94509a184a7e641933173ab3
```

若同一目录已有运行包，构建仍会先生成全新 ZIP，核对摘要及现有文件后才复用相同内容。开发版对修改后的内容用底包的 SDK 测试密钥重新签名，RSA-PSS 随机盐会改变摘要。

可选的 `make verify-device` 通过 [devicecheck.py](../rg500l/devicecheck.py) 读取已连接的设备。请确保 ADB 能访问目标模组的只读 MTD 节点，且只连接一台 ADB 设备或已设置 `ANDROID_SERIAL`。该命令核对启动槽、分区名、芯片标识、签名后的 boot_a、rootfs_sig_a 和整个 `/dev/ubi0_0`，并检查比对期间设备没有重启。只在内存中比较，不保存回读，不检查可写层，也不改动设备。

## 修改与验证

构建结束后把 `Release:` 后的目录赋给 `PKG`。它包含 `SHA256SUMS`，与 ZIP 同级。以下命令针对未改动的运行版：

```sh
PKG="dist/c3cd470198fbe47b/RG500L-EU_OpenWrt_23.05.3_AB256_PHY13_A_Matched"
make verify PACKAGE="$PKG"
make unpack PACKAGE="$PKG" OUTPUT="$PWD/private/unpacked"
```

`make compare PACKAGE="$PKG"` 单独核对基准和签名。`make test` 运行当前输入支持的测试，镜像和其他输入专用测试会按条件跳过。`make verify` 会额外执行候选镜像测试，包括篡改检测和 OpenSSL 复验。`OUTPUT` 必须是新路径。解包结果不包含可写层和控制台设备节点。

| 想改什么 | 修改位置 |
|---|---|
| UCI 命令行等 C 程序 | [openwrt/sources/](../openwrt/sources/)，例如 [uci/cli.c](../openwrt/sources/uci/cli.c) |
| LAN、USB、APN、按键、LED、首启逻辑 | [板级包](../openwrt/package/rg500l/platform/files/) |
| A 槽启动确认 | [files/phy13/zmtk_boot_done](../files/phy13/zmtk_boot_done)，单独维护 |
| 网页、Lua、其他脚本和配置 | `private/rootfs/` 下的原路径，如 `etc/banner` |
| 用户态汇编 | `private/mt6890-src/` 下按目标路径和文件偏移排列的 `.S` |

```sh
# 本机和离线包已提供 private/rootfs，修改后执行
make custom
```

开发版另存为 `PHY13_A_Matched_Custom`。它在构建过程中对照修改后的目录验包，仍锁定内核、模块和启动镜像。汇编改动须保持布局和长度。文本树只接受已有的普通 UTF-8 文件，拒绝缺失、新增、链接和二进制替换。工作区和离线包的默认构建都会检查文本摘要。修改后使用 `make custom`，不能把开发版当成原版通过 `make verify`。

如需独立的文本工作目录，可从未改动的 Matched 包导出 3,616 个文本文件。旧工作区的第 3,617 份是启动确认脚本，原工程兼容其未改动版本。

```sh
make edit PACKAGE="$PKG" EDIT_DIR="$PWD/private/new-edits"
# 修改 private/new-edits 中的文本后
make custom EDIT_DIR="$PWD/private/new-edits"
```

与 ZIP 同级的 `build.json` 记录输入、编译对象、文本改动和各层摘要，`mt6890.config` 和 `compile.sha256` 记录配置和编译产物。`inventory/files.tsv` 按路径列出权限、摘要、来源及包归属，`inventory/packages.tsv` 记录版本、声明的许可证和相关配方。

## 两种源码包

| 命令 | 输出 | 用途 |
|---|---|---|
| `make local-source PACKAGE="$PKG"` | `private/rg500l-mt6890-local-source.tar.gz` | 仅限本机。使用编译工具、运行版和本机数据，包含离线构建所需私有数据 |
| `make source` | `dist/rg500l-openwrt-23.05.3-source.tar.gz` | 导出工程代码、配方、DTS、基准和测试。排除私有输入、汇编、SDK、密钥、回读与镜像 |

两种归档都附有 SHA-256。离线包从运行版提取文本及资源，在 [vendor.py](../rg500l/vendor.py) 中把已恢复的代码区清零后保留 ELF 头、常量、重定位、索引等。重编时用汇编填回这些区域。包内还包含设备标识、原厂签名、厂商资源、底包及其公开测试密钥，不能公开分发。`make local-source` 用于交付原版，不能用于保存开发版的私有改动。

## 从原厂输入重建

工作区和离线包默认使用 `private/vendor/`，可跳过本节。仅工程代码缺少该目录时，从 `RG_INPUT` 读取原厂材料，默认路径为 `private/input/`。`Backup/` 提供内核、A/B 根卷和原厂签名，`RG500L-EU_Factory/RG500L-EU_Factory/` 提供分区模板与 DA，`RG500LEU_OCPU_/` 提供引导与签名模板。详见[输入清单](../config/inputs.json)和下方的同机资料要求。首次编译按固定摘要下载 SDK 和底包，可通过 `RG_CACHE=/绝对路径` 提供缓存。首次缺少 `private/mt6890-src/` 时从已验证的原厂输入恢复汇编。该路径重新签名，和运行版比较有效载荷。首次生成精确复现包时，`make local-source` 的 `PACKAGE` 应指向原运行包 `c3cd470198fbe47b` 的展开目录，以提取原签名。

需要同机的 `Backup/raw1`、AB256 分区表 `private/phy13/before/mtd49` 和 `private/phy13/chip-id`。也可用 `DEVINFO` 指定同机的 800 字节 nvmem 文件，或用 `DEVINFO=-` 从标准输入读取。旧版 PHY13_A 还需要修复前的 mtd27、mtd28、mtd29。

## 双网口适配

5.15 基线的 eth1 对应 PHY 1，eth0 对应 PHY 3。两口桥接到 br-lan，默认地址为 192.168.1.1/24。6.18 诊断系统的映射相反，详见[内核验收](../kernel/README.md)。基线两口分别通过千兆全双工、DHCP 和 LuCI 检查。2.5G 铜缆协商仍待实测。

OCPU 旧版的 RTL8221B 和 MAC 内部速率不匹配，会出现亮灯却无法收包的情况。修复使用 2500BASE-X 内部链路，铜缆侧保留自动协商。自动协商寄存器的读写偏移统一为 0x10000，使用 0x301 掩码。只对摘要和指令匹配的版本应用修改。

默认 Matched 包包含 `boot_a`、`rootfs_sig_a` 和 `rootfs_a`，刷写会覆盖 A 槽可写层。须核对目标机引导、签名、AB256 布局和可回退的 B 槽。仅使用 Download Only，避免格式化、Firmware Upgrade 和跨设备刷写。旧版 `make phy13` 只用于对照，内核和模块不完全兼容。

## 本机目录

- `private/` 存放私有汇编、文本、同机身份、分区资料和救援密钥。工作区和离线包用 `private/vendor/` 代替完整原厂镜像及回读。
- `work/` 存放下载缓存、IPK、测试签名材料和本机救援工具。`.tools/` 存放宿主文件系统工具，`dist/` 存放产物。这些路径均由 Git 忽略。

## 其他上游组件和旧版

[related.tsv](../openwrt/target/linux/gem6xxx/profiles/related.tsv) 记录 opkg 版本和配方。`make upstream PACKAGES="netifd procd busybox"` 可按包获取源码，`make upstream` 获取清单中全部可用版本。下载经 SHA-256 校验后解到 `private/upstream/`。版本相同不能证明厂商未修改，默认构建不会自动替换这些组件。

`make current` 和 `make current-custom` 保留旧版整包流程，需完整原厂输入。它们有[已知故障](FLASH.md)，与默认的三分区运行版不同。旧版的 `make compare` 按 [current.json](../openwrt/target/linux/gem6xxx/profiles/current.json) 核对 32 个下载目标共用的 16 组内容。
