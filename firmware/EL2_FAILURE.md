# RG500L-EU 实机状态与 EL2 证据

本机验收记录位于 `work/firmware/log/`，下文以 `log/…` 引用，均不随仓库发布。本文只记录已完成的观察，不构成对设备的操作授权。

## 当前状态

**2026-12-26，序号 39 常驻 MED 日用发行已实际刷入，正常整机重启与配置持久性通过。** 当前 B39 boot `7e572f2e-308f-4bfd-8ef0-0205e577e523`、根 MTD42、批次 `053da744384527379eb2f9b9bd8f265b`，状态为 `confirmed / complete / verified`，控制 `0e0001000f000100`。安装走标准 sysupgrade，正常 S99 服务完成确认与 A 槽同步；A39 尚未独立启动，不把同步回执算作 A 启动验收。镜像、构建、独立验签及实机回执汇总于 `log/med-daily39-mmfuez_z/completion.json`。

本版采用生产常驻 MED 和持久 UBIFS，不再使用隔离 B 的 RAM upper；正常看门狗与启动确认保留。首次日用 B boot `09367c4c-fe0d-4345-a742-bf6e2a1207e7` 后，仅发一次标准整机软件重启，没有拔电。返回仍为 B39，持久目录测试文件摘要一致；27 项标准 UCI 配置中 26 项与升级前一致，唯一差异为 uhttpd 正常迁移新增首页 JSON 脚本设置。计量服务运行、累计量未回退，MED `logger-done / fault=none`、MD READY、WAN 在线、watchdog active；七个相关 MTD 的 ECC、纠正位和坏块计数为零，所采 dmesg 未见严重内核错误。`log/med-daily39-mmfuez_z/daily-reboot-arrival.json` · `log/med-daily39-mmfuez_z/post-reboot-runtime.json` · `log/med-daily39-mmfuez_z/uhttpd-config-migration.txt`

重启后设备 IPv4/IPv6 HTTPS 正文各 17,143 字节，有线电脑首页及双栈 HTTPS 均返回 200，TLS 校验通过。Orca 浏览器实际登录管理首页，蜂窝与系统数据正常显示，桌面截图无内容重叠或裁切，控制台无错误。新系统原生 `sysupgrade -T` 通过，未再次写固件；临时迁移入口已消失，持久性测试文件和暂存升级镜像已清理。`log/med-daily39-mmfuez_z/post-reboot-network.json` · `log/med-daily39-mmfuez_z/management-page.json` · `log/med-daily39-mmfuez_z/resident-upgrade-check.json` · `log/med-daily39-mmfuez_z/cleanup.json`

本轮证明日用集成、正常启动/重启、配置持久、联网和升级预检，不证明长稳、持续吞吐收益、MD/MED 硬件异常恢复或运行中最终 DMA 回收。旧隔离候选的收发、重拨与基带恢复记录仍只覆盖各自镜像和现场；以下记录保留为历史，不代表当前仍运行 A38 或隔离 B。

## 历史现场记录

| 历史主题 | 原始记录 |
| --- | --- |
| 隔离 B 整机重启 | [重启失联、时间线更正与修正后返回 A38](history/field-med-reboot.md#整机软件重启) · [内建 VUSB 镜像与冷返回](history/field-med-reboot.md#内建-vusb-镜像) |
| 基带重复停启 | [PMIF-P 供电修正与 VUSB](history/field-med-modem-restart.md#pmif-p-供电与-vusb) · [原生 MED 与普通 A38 的 HS1 失败对照](history/field-med-modem-restart.md#hs1-失败对照) |
| 移植与原厂 A 对照 | [6.18.55 移植 A 的收包与基带停启](history/field-stock-comparison.md#移植-a-的基带停启) · [原厂 A 启动观察与 A38 六区恢复](history/field-stock-comparison.md#原厂-a-六区对照) |
| 隔离 B 联网 | [有线双栈转发与 PPE 计数](history/field-med-network.md#有线转发与-ppe) · [上传、重拨与会话恢复](history/field-med-network.md#上传与重拨) · [入场、限量收包与冷返回](history/field-med-network.md#隔离-b-启动与限量收包) |
| 槽位恢复与拒写 | [B38 返回、对端修复与 misc 拒写](history/field-slot-recovery.md#b38-返回与-misc-拒写) · [序号 18 网页升级与拒写](history/field-slot-recovery.md#序号-18-网页升级与拒写) |
| 日用升级与现场配置 | [试验前的 A38 与 WebUI](history/field-releases.md#本次隔离-b-槽试验前的-a38) · [B37 有线、USB 与软件包](history/field-releases.md#历史-b37) · [A36 与 P1 实测](history/field-releases.md#历史-a36-与-p1-实测) |
| 早期蜂窝故障 | [A34 与 B35 基线](history/field-el2.md#历史基线) · [共享控制队列阻塞与蜂窝恢复](history/field-el2.md#共享控制队列阻塞与蜂窝恢复) · [基带重映射和有界验收](history/field-el2.md#基带重映射和有界验收) · [已排查的路径](history/field-el2.md#已排查的路径) |
