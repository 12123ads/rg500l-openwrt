# RG500L-EU · U-Boot 网页救援实验

**只做过离线和 ARM64 QEMU 验证。请勿直接刷入模组。** 当前能启动的是实机 B 槽，单独的 A 槽尚未验收。普通 OpenWrt 构建和线刷包都不会安装这套引导。没有更改设备的 preloader、LK、TEE、分区表或启动槽。

## 救援范围

原机启动链保留到 LK。实验版 `boot_a` 是 Android boot v2 镜像，gzip 载荷含 U-Boot 2025.10、原 OCPU Linux 5.15.150 和独立 initramfs。U-Boot 复用 LK 已经初始化好的内存和动态设备树，向内核传递内存盘。网页和 NAND 写入服务运行在这个内存盘中，复用 Linux 的 MT6890 驱动，不依赖主系统的 LuCI、网络配置或可写层。

仅在 LK 已选中并接受这个 A 槽镜像、内核能初始化外设的前提下，预期行为如下。

- 正常启动时，在 3 秒检测窗口内检查 gpio-keys 的 RESTORE_KEY（GPIO 6，低有效，键码 6）。连续检测到约 1.5 秒按下就进入网页。未按住时尝试挂载 A 槽根卷，检查版本和启动文件后移交给 `/etc/preinit`。挂载或文件检查失败自动进入网页。移交后才发生的崩溃没有自动回退。
- 救援界面使用发现 PHY 01 的 `eth1`，预设地址 `http://192.168.1.1/`，没有 DHCP。将来实机测试需隔离直连，电脑可设为 192.168.1.2/24。物理端口对应关系、链路和按键均未验证。没有依赖目前异常的 RNDIS。
- 仅接受此工程生成、由相同本地密钥签名的 `.rgu`。页面先上传到内存，验签后两分钟内再点确认。写入会清除 A 槽的设置、软件和文件。成功后仍需手动点击网页的重启按钮。不会更改槽位优先级。
- 只允许 `bootslot=a` 且 `ubi.mtd=29`，核对 boot_a 及两槽 rootfs 和签名分区的名称、物理偏移、容量、NAND 类型、页和擦除块尺寸。只向 `rootfs_a`（mtd29）与 `rootfs_sig_a`（mtd28）写入。没有地址、命令或任意分区上传接口，B 槽、引导、基带、校准区均不在写入范围。
- 先分离 A 槽 UBI，用 ubiformat 写入整卷，跳过坏块回读数据，核对 EC 头 CRC 和 VID、卷数据，再重新附加 UBI、挂载 SquashFS、读取 OpenWrt 23.05.3 版本并检查启动文件。最后写签名并回读。签名分区有坏块时拒绝开始。过程不具备断电原子性。
- 这套方案无法修复损坏的 preloader、LK、boot_a、内核或分区表。若 LK 因验签、重试计数或其他原因拒绝 A 槽，或自动改选 B 槽，网页不会启动。也不能解决已经发现的硬件驱动不匹配。仍应保留原机完整备份和可用的线刷恢复手段。

## 在电脑上运行

在项目根目录运行，先按[构建说明](../docs/BUILD.md)准备原始输入、OpenWrt SDK、参考工程和已校验的 AB256 构建目录。需要 Bash、GNU sed、tar、Python 3、cryptography、unsquashfs、dtc、常规 Linux 交叉编译依赖。模拟测试另需 qemu-system-aarch64（virt、TCG、slirp）、bc 和 Linux 源码。源码归档不含密钥、厂商镜像、交叉工具链、这两份源码压缩包及模拟器。

救援工程使用 `work/sdk/staging_dir/` 内的交叉编译器和 `host/bin/usign`。`make compile` 会在临时目录展开 SDK。首次搭建救援环境时，如本机还没有该工具链，可在 `make compile` 成功后执行以下命令，从其已校验的缓存提取。

```bash
sdk=work/openwrt-sdk-23.05.3-mediatek-filogic_gcc-12.3.0_musl.Linux-x86_64.tar.xz
if [ ! -d work/sdk/staging_dir ]; then
    mkdir -p work/sdk
    tar -xJf "$sdk" -C work/sdk --strip-components=1 --wildcards '*/staging_dir'
fi
```

本机默认从 `~/orca/projects/500L/build/openwrt-port/openwrt/dl/` 读取已有的两份上游源码。其他环境可通过 `UBOOT_TARBALL` 指定 `u-boot-2025.10.tar.bz2`，通过 `LINUX_TARBALL` 指定 `linux-6.12.112.tar.xz`，均用绝对路径。脚本会校验 SHA-256。后者仅用于 QEMU。

```bash
# 使用本次构建输出的目录，替换下面的摘要前缀
PKG="$PWD/dist/本次摘要前16位/RG500L-EU_OpenWrt_23.05.3_AB256_Current"
make recovery-test PACKAGE="$PKG"
make recovery-demo
```

启动演示后在本机访问 [http://127.0.0.1:18080/](http://127.0.0.1:18080/)，选择 `dist/recovery/RG500L-AB256-A.rgu`。模拟器只转发本机端口，使用内存模拟 NAND，退出会丢弃写入。网页重启会结束这个模拟器进程。再次运行演示可从空白 NAND 开始。自动化测试使用 18081。

| 入口 | 产物与作用 |
| --- | --- |
| `make recovery-uboot` | `work/uboot/rg/u-boot.bin`，裸引导部分，尚不含随附内核和内存盘，不能直接写分区 |
| `make recovery` | `dist/recovery/boot_a-LAB-UNTESTED.img`，用工程测试证书重新签名，未验证真机是否接受 |
| `make recovery-update PACKAGE="$PKG"` | 由已解包的当前版或自定义 AB256 目录生成 `dist/recovery/RG500L-AB256-A.rgu` |
| `make recovery-test PACKAGE="$PKG"` | 构建上述产物、检查真机候选镜像交接、运行 HTTP 到模拟 NAND 的端到端测试 |
| `make source` | 主工程源码归档包含本目录代码和测试，排除私钥及生成物 |

首次生成升级包或内存盘时，usign 密钥对保存在 `private/rg500l-recovery/`。请单独保管并备份，切勿公开 secret。已生成的内存盘只认配套公钥。包内依次存放 256 字节补零的 usign 签名、16 字节机型标识、4 字节小端 UBI 长度、3680 字节 MTK 签名和最多 32 MiB 的 UBI。打包端验证原有 MTK 签名、几何、目标和版本。救援端验证覆盖整个正文的 usign 签名。HTTP 没有加密、登录和版本防回滚，持有合法包的同网段客户端可以发起写入，只能在受控的直连环境使用。

## 验证边界

1. [handoff.py](handoff.py) 验证签名后解包候选镜像，在 QEMU 中模拟 LK 已完成的交接。将原机 DTB 放在 0x42f00000，入口设为 0x40080000。指令跟踪检查同一地址先执行 U-Boot、再执行 OCPU 内核第一条指令。该测试不执行 LK 和 ATF，不验证 MT6890 实际保留内存、看门狗或物理驱动。
2. [test.py](test.py) 用同一 U-Boot 和 initramfs，换用支持 virt 的 Linux 6.12.112、virtio 网卡和 nandsim。模拟 1 GiB NAND、4 KiB 页、256 KiB 擦除块及 AB256 数据分区，未仿真厂商 PMT、硬件 ECC 或故障断电。测试槽位锁定、请求限制、中断、错误包、签名篡改、确认、写入、回读、挂载、重复提交与重启。重启测试只验证复位请求，不验证掉电持久性和后续开机。
3. 上板前还需核对 LK 解压上限、实际动态设备树与内存占用、A 槽重试和回退策略，具备 UART 观察及独立恢复条件后再安排实验。保持 B 槽现状，先拿到 A 槽正常启动与网页链路证据，再考虑任何实际写入。当前不要在运行原版 OpenWrt 时长按恢复键。
