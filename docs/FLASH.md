# RG500L-EU · 当前固件复建说明

**本文的整包和已知故障描述 Current 基线。** 双网口 PHY13_A 和 PHY13_A_Matched 单独构建，详见工程源码中的 `docs/BUILD.md`。Current 整包保留实机已知故障，不建议直接刷入。 未对本次生成的整包做实机刷写。历史包 `2a2f70a3e976cd1c` 未能独立开机，不能作为回退包。

## 已知可启动组合

本机已有 OCPU preloader。2026-12-13 的修复把 A、B 两槽的 `lk`、`tee`、`boot` 和 `loader_ext` 换回同一 OCPU 版本，8 个分区回读一致。保留原机 Backup 的基带、DSP 与由其只读层构建的根文件系统。实机通过 ADB 确认 OpenWrt 23.05.3、Linux 5.15.150、`bootslot=b`、`ubi.mtd=42`、两个 rootfs 各 256 MiB，overlay 读写挂载。后续采样超过 27 分钟，启动 ID 未变。没有验证 A 槽独立启动、冷启动或本次整包重刷。

## 已知故障

- 原备份设备树声明两个 RTL8221B，PHY 地址 1、3。当前 OCPU 的内核配置为 1、31，设备树只接一颗外部 PHY，实机只枚举 01。固定 2500base-x 链路不代表 RJ45 能收发。
- 当前系统的 `99_sysinfo` 取 compatible 最后一项作为 device_name，得到 `mediatek,mt6890`。板级脚本的 RG500L 分支匹配 `cyber,rg500l-eu-aa`。当前实机没有生成 LAN 和 br-lan，不应假定 192.168.1.1 可访问。
- 虽然内核版本均为 5.15.150，Backup 根卷的 usb_net.ko 与 OCPU 配套模块有 33 个导入符号校验值不同。实机 usb_net、nfnetlink、hw_nat 等加载失败，缺少 RNDIS 网卡。请保持网络隔离，防火墙和转发未验收。
- ADB 与 AT 已验证。USB 实测 480 Mb/s，USB 3 和主机模式未验证。实测未检测到 SIM，蜂窝联网、天线、语音和切卡待验证。灯控读写通过，未目视验收，恢复键未触发。
- 上述记录只描述基线。Custom 的私有文本改动按 build.json 记录，需另行验证。

## 介质与风险

MT6890 NAND 页大小 4 KiB，擦除块 256 KiB。A 槽 rootfs 从 `0x13600000` 开始，B 从 `0x2BC00000` 开始，各 `0x10000000`。`user_data` 从 `0x3C500000` 开始，实际 57.5 MiB。原 100 MiB customer 卷无法原样容纳。当前没有单独的 data 和 customer 卷，内容不能假定跨槽共享。

ZIP 保持 SP Flash Tool V6 格式，入口为 `download_agent/flash.xml`。`root.squashfs` 实为 UBI，包含 SquashFS 和可自动扩容的 rootfs_data，不能作为 sysupgrade 上传。32 个目标共用 16 份镜像，不含 preloader、NV、PMT 或用户分区。保留 Factory DA，未修改校验流程，最大下载镜像小于 32 MiB。部分载荷使用参考项目公开的 SDK 测试密钥签名，不提供生产安全保证。

在包目录执行 `sha256sum -c SHA256SUMS`。用 `python3 check_layout.py /本次只读回读的/pmt` 比较 50 项，不能用历史 PMT 代替。64、280 MiB 旧布局均不兼容。布局不一致禁止 Download Only，不可手工写 PMT、混用散列表或格式化。Firmware Upgrade 可能擦除未勾选的公共区、校准数据与用户配置，写两槽会丢失原来的回退系统。本机旧 Backup 的 expdb 缺少 2 MiB，修复前的完整回读来自扩容之后。没有同机的可靠恢复条件请勿写入。遇到 ECC 错误、双表分歧、签名失败或工具要求跳过检查时停止。离线测试不证明设备端会接受镜像。
