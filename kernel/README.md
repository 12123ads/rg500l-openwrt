# RG500L-EU 自编译内核试启动

本目录验证 MT6890 的 Linux 6.18.67。系统从 A 槽 boot 镜像内的 initramfs 运行，OpenWrt 的 procd、netifd、ubus 等进程使用主线用户空间。基带用户态程序和运行库来自校验过的 A 槽只读根卷。内核没有加载 5.15 的二进制模块。此试验不切换常驻槽位，不修改分区布局。

## 从源码构建

已备齐同机私有材料时，可在项目根目录运行 `make kernel-probe` 一次完成镜像构建和 QEMU 检查。下列命令展示分步流程。需要本机锁定输入、主线 SDK、A 槽构建产物和打包工具。准备阶段按主线内核版本文件核对源码包，按输入清单核对 SDK 和 APK。设置 JOBS 可限制构建并发。

```sh
make mainline-prepare
make compile
bash kernel/prepare.sh
bash kernel/configure.sh
bash kernel/packages.sh
bash kernel/image.sh
python3 -B -m kernel.pack
python3 -B -m unittest tests.test_kernel_5g
```

打包程序会校验 Image、设备树、启动头并运行 QEMU。QEMU 仅验证 ARM64 启动及基础服务。输出位于 `work/rgkernel/boot-verified.img`。仅改 `kernel/files` 时从 image.sh 起重新运行。此镜像绑定本机，勿公开或用于其他设备。

## 实机边界

- `python3 -B -m kernel.trial` 只读核对已确认的 B 槽、分区表、ECC、A 槽空闲状态和镜像。加上 `--write-boot-a-and-reboot` 会擦写整个 boot_a，回读 32 MiB 后再修改启动控制块并重启，期间会断网。需要本机 B 槽与 `work/upstream/release.path` 对应。两个根卷都保持原样。
- A 槽保留未确认状态。init 在完成检查或到达独立的 88 秒时限后重启，交给引导器回 B 槽。若内核在定时进程启动前挂住，仍可能需要手工恢复。
- 试验设备树把 50 个 MTD 分区全部标为只读。启动脚本先核对 A 槽根卷摘要与 ECC，再挂载五个 YAFFS2、两个 JFFS2 分区。每个分区的可写层只使用 tmpfs。切勿在这个环境里尝试保存配置、修改校准数据或更新基带。
- USB 为 ECM。PHY 1、USB、PHY 3 分别使用 192.168.76.1、192.168.77.1、192.168.78.1。诊断 DHCP 不下发默认路由和 DNS。电脑端 `python3 -B kernel/check_ports.py enp2s0 enp0s20f0u1u4` 在试启动之前运行，网卡名以本机为准。检查内核标记页及两条链路各 5 个满 MTU 包。换线后才能测另一个 RJ45。
- 回退后用 `mainline/device exec-out 'cat /sys/fs/pstore/console-ramoops-0'` 在本机读取上轮日志。日志可能含设备标识，请勿外发。将单次启动的日志路径传给 `python3 -B kernel/check_5g.py`。只看到 `A boot OK` 或 `md1:4` 不能判为联网成功。

## 移植要点

1. 6.18 的电源域同步可能等待未绑定的 SGMII 设备。只对 MD1 指定 `GENPD_FLAG_NO_STAY_ON`，使 CCCI 能在握手前完成一次电源循环。
2. 适配驱动读取顺序，CCIF 数据、CCIF 异常和看门狗分别使用 SPI 194、195、78。对应 GIC 中断号为 226、227、110。B 槽的设备树保留原顺序。
3. YAFFS2 的导出操作需要提供与解码端匹配的 `generic_encode_ino32_fh`，否则 OverlayFS 首次复制底层文件时会调用空指针。运营商 MCF 文件需要 OpenWrt 的 JFFS2 LZMA 补丁。
4. 运行 ccci_fsd 前等待 NVRAM 初始化，提供标准输入和唤醒锁接口。先确认基带握手完成，再检查 SIM、网络注册、实际接入制式、双栈数据和 DNS。全程不尝试输入 SIM 解锁码。
5. MT6890 的 DPMAIF 在本机直连模式下用 BAT_STA2 的低位报告读取位置。实测发现部分下行 PIT 仅含序号，BAT 却已消耗一个缓冲区并写入了完整 IP 包。先检验读指针、缓冲区占用和长度，DMA 解映射后按 IPv4 头校验和、IPv6 负载长度及本地目标地址确认接收接口。没有匹配的活动 ccmni 接口时回收缓冲区。保留常规 PIT 消息路径，使用一致性 DMA 存放 PIT。此适配只验证了本机、单 SIM 和本地单播地址。未验证多 PDN 同地址、委派 IPv6 前缀转发及大流量下的重排或环回绕。

## 转发验收

`kernel/check_ports.py` 追加 `--forward` 后，电脑等待诊断系统的 `forward.txt`，从每个已连接的接口向各自网段的 .2 测试地址发送 5 个 1200 字节 ICMP 载荷。仅在测试窗口内，模组把这些包的目标地址改为 1.1.1.1，经蜂窝接口做源地址转换。电脑不需要更改默认路由。单看电脑 ping 成功不能排除本地应答，必须同时看模组防火墙记录的回包数。

```sh
python3 -B kernel/check_ports.py --forward enp2s0 enp0s20f0u1u4
# 回到 B 槽后，使用上一次试启动的控制台日志
python3 -B kernel/check_5g.py --forward --burst "$LOG"
```

这里仅验证电脑经蜂窝的 IPv4 ICMP 转发，未启用对所有客户端的默认路由、DNS 代理或 IPv6 前缀委派。设备本身额外绑定蜂窝接口访问公网 IPv4 和 IPv6，并用拨号返回的 DNS 服务器查询 openwrt.org。

## 2026-12-14 本机实测

最终轮次 `22-clean`。从锁定的 Linux 6.18.67 源码重新打补丁、配置和编译，重新安装 28 个 APK，QEMU 与实机检查通过。实测 boot 镜像 SHA-256 为 `abf84b06ef51f2f969d1b983bf045b17b1f57d38773c1a39fc3f404115badd9e`。独立重签时签名字节可能变化。

| 验收项 | 实测结果 |
| --- | --- |
| 5G | 握手依次进入 md1:2、3、4。SIM 就绪，MIPC 为 HOME，C5GREG 注册状态 1，COPS 接入技术 11 |
| 设备端 | ccmni2，MTU 1400，IPv4、IPv6 默认路由和运营商 DNS 查询成功 |
| 连续探测 | 经蜂窝接口向 1.1.1.1 和 2606:4700:4700::1111 发 1200 字节载荷，IPv4、IPv6 各收齐 24/24。结束时 md1:4，RX 68，TX 69 |
| 电脑端 | PHY 3（eth1）与 USB ECM（usb0）各完成 5/5 次本地满 MTU 验证和 5/5 次 IPv4 公网转发。两条链路的 nft 回包计数分别为 5 和 5 |
| 回退 | 约 68 秒时发起重启。已回到 B 槽 5.15.150，签名、根卷、PMT 和 ECC 检查通过，boot_a 全分区读回与填充后的候选镜像一致。B 槽 ccmni3 双栈各 3/3 |

本机日志保存在 `work/rgkernel/logs/22-clean.log` 和 `work/rgkernel/logs/22-clean-traffic.log`，不随工程源码分发。复核命令为 `python3 -B kernel/check_5g.py --forward --burst work/rgkernel/logs/22-clean.log`。本轮编译存在移植代码缺少函数原型的告警。PHY 1（eth0）未接线，尚未验收。当前镜像仅用于短时诊断，未测试长时间稳定性、断线重拨和正常路由器业务，也未将 A 槽设为常驻。
