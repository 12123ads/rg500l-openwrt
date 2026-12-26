# RG500L-EU 实机状态与 EL2 证据

本机验收记录位于 `work/firmware/log/`，下文以 `log/…` 引用，均不随仓库发布。本文只记录已完成的观察，不构成对设备的操作授权。

## 当前状态

**2026-12-26 21:23（北京时间），B41 已安装签名的 rg500l-webui 1.0-r26，原 Wi-Fi 页可读写外接 AP。** 1280 和 390 像素宽度下，2.4 GHz 与 5 GHz 的关联设备均在「应用设置」下方按终端分行显示，行数匹配同期上报，无横向溢出。一次上报刷新后，未提交的 SSID 草稿仍在。实机通过浏览器把 2.4 GHz 发射功率从自动设为 27 dBm，AP 端独立 UCI 回读、重新打开页面均确认；随后由同一表单恢复为自动，无线配置导出摘要与测试前一致。两频段已运行，主路由启动 ID 一致。

已核对配对文件进入主路由标准备份清单，匿名会话无读取 Wi-Fi 密钥和写入配置的权限。密钥更改、接入名单、禁用后重新启用及并发保存使用隔离 UCI 配置测试；现网实写覆盖发射功率。回执见 `log/ap-controls-VGU1T4Vt/` 的 `final-state.json`、`roundtrip.json`、`layout.json` 和 `ap-tests.txt`。

**2026-12-26 20:43（北京时间），B41 活动槽的独立首页已升级至 1.0-r23，外接 AP 的数据接入原版 Wi-Fi 页。** 启动 ID 仍为 `4c0a87bf-2049-4245-a946-f1eedabdcaac`。在 1280 和 390 像素宽度的浏览器中通过原导航打开 2.4 / 5 GHz 频段页，使用原网络配置、射频设置及接入控制组件，真实 SSID、广播、隔离、加密方式、信道与功率分别匹配 AP 上报。本次页面样本为信道 7 / 36、发射功率 27 / 23 dBm；原运行状态行按当前接口显示关联终端。刷新和频段切换通过，配置控件只读。旧推送格式仍可读取，缺失字段留空。AP 侧更新了只读采集脚本，前后无线配置文件摘要一致。原始记录见 `log/original-wifi-H490LoIv/` 的 `completion.json`、`template-parity.json`、`receiver-test.log` 和 `browser-result.json`。

**2026-12-26 18:38（北京时间），RG500L-EU 已运行 direct/PPE 41。** 当前为 B 槽、根 MTD42、启动 ID `2af5213e-564d-4816-88aa-7b4b7d938c41`、批次 `9fa97df9d51521871c9abb03fdcc596e`。S99 已完成向 A 槽同步，B41 为 `confirmed / complete / verified`，控制记录 `0e0001000f000100`。A41 的独立启动仍待验收。本轮独立验包和实机证据存于 `log/native-upgrade41-VYZPzkRk/`，完整验收摘要见其中的 `completion.json`。

| 本次标准 sysupgrade | 新启动与根分区 | 本机 S99 完成后的控制记录 |
| --- | --- | --- |
| B39 → A40，常驻 MED | `26d3be3d-d724-42f4-ba31-46c6915c9d89`，MTD29，批次 `a324d16cd2687b1e010761fbefa08f13` | `0f0001000e000100`，MED `logger-done / none`。见 `med40-arrival.json` |
| A40 → B41，direct/PPE | MTD42，设备树内核、根卷和 preinit 摘要逐项匹配签名 B41。运行内核与设备树均为 direct | `0e0001000f000100`。见 `direct41-first-observed.json`、`direct41-arrival.json` |

两次预检和提交均使用各自源系统原有的 ROM 校验器、原厂 LK 和标准保留配置流程。B41 的原生 `sysupgrade -T` 再次通过，本次上传的暂存镜像及配置归档已清理。**27 项 UCI 配置逐文件摘要一致，126 个已安装软件包名称一致**。升级前后的标准备份中，49 个稳定成员逐项一致，4 个原有 PIO 前缀均保留。见 `direct41-preflight.json`、`direct41-final-runtime.json`、`completion.json`。

**计量差异与接续。** 第一次升级的标准备份保存了 B39 当天 15:05:07 的磁盘检查点。B39 当天 18:16:16 的实测累计比该点多下行 1,788,563,967 字节、上行 134,486,235 字节。A40 完成同步后正常停止计量服务并保存最终检查点，按当天和实际账期合并上述差额与 A40 的实测增量。交付 B41 的标准配置归档共 53 项，仅 `etc/rgstats` 内容变化。B41 的 applied 回执和持久计量摘要均与该归档匹配，恢复的下行累计为 12,415,605,845 字节，上行为 8,383,426,253 字节，随后采样已增长。B39 在 18:16:16 后至 18:21 提交升级及停机前的流量缺少最终样本，保留为未核定区间。原备份和接续归档分别保留于同机私有目录。见 `med40-baseline.json`、`direct41-usage.json`、`direct41-first-observed.json`。

**联网与管理验收。** B41 蜂窝就绪，WAN 和双栈出口均为拨号返回的 `ccmni1`。设备经 IPv4 和 IPv6 各取得 17,143 字节 HTTPS 正文，有线电脑双栈 HTTPS 均返回 200，TLS 校验通过。有线 SSH 和 LuCI 登录成功，首页入口 JS/CSS 摘要与 ROM 一致，系统和无线实时接口返回本次启动的有效样本。看门狗 active，七个相关 MTD 的 ECC 失败、纠正位与坏块计数均为零，所采 dmesg 未见严重内核错误。见 `direct41-arrival-clients.json`、`direct41-final-runtime.json`。本轮覆盖两次升级启动、配置接续和短时联网，断电、异常回退、持续吞吐与长稳仍待独立验收。

B41 后续通过已验签 APK 升级了活动槽的管理组件：`luci-app-rg500l` 为 1.0-r16，`rg500l-webui` 为 1.0-r18，启动 ID 保持不变。登录后在真实浏览器打开“系统 → 关于本机”，设备厂商与 SN 两行均与模组只读应答一致。页面回执位于 `log/module-identity-JUBpnQU9/page.json`。

随后仅将活动槽首页升级至 1.0-r19，移除了登录页底部信息框。实机浏览器在 1280 和 390 像素宽度下均显示登录表单，无底框和横向溢出。见 `log/login-footer-wKBNwh2P/browser.txt`。

B41 首页 1.0-r20 使用当前系统主机名。实机匿名入口返回 `RG500L`，桌面和手机宽度的登录页均显示该名称，标签页标题为“RG500L · 总览”。见 `log/web-hostname-5MYRKWzQ/browser.txt`。

B41 首页 1.0-r21 去除了设备名旁的 FWA 标签。1280、390 像素宽度的登录页、登录后的页眉及手机菜单底部均仅显示设备名。见 `log/name-only-PZ0mwu67/browser.txt`。

**2026-12-26 20:11（北京时间），B41 已接收外接 AP 上报。** 活动槽的 `rg500l-webui` 由签名包 r21 升至 r22。AP 沿用原推送服务和专用密钥，已核对并更新它保存的主路由 SSH 主机公钥。桌面与手机宽度的浏览器均从主导航进入 Wi-Fi 页面，验收时两个无线接口的 5 条关联记录与同期 RPC 一致，后续上报随设备上下线更新。回执位于 `log/ap-gateway-prep/` 下的 `installed.txt`、`browser-result.txt` 和 `final-state.json`。

## 历史现场记录

| 历史主题 | 原始记录 |
| --- | --- |
| 常驻 MED39 日用验收 | [B39 正常重启、配置持久及联网](history/field-releases.md#常驻-med39-日用验收) |
| 隔离 B 整机重启 | [重启失联、时间线更正与修正后返回 A38](history/field-med-reboot.md#整机软件重启) · [内建 VUSB 镜像与冷返回](history/field-med-reboot.md#内建-vusb-镜像) |
| 基带重复停启 | [PMIF-P 供电修正与 VUSB](history/field-med-modem-restart.md#pmif-p-供电与-vusb) · [原生 MED 与普通 A38 的 HS1 失败对照](history/field-med-modem-restart.md#hs1-失败对照) |
| 移植与原厂 A 对照 | [6.18.55 移植 A 的收包与基带停启](history/field-stock-comparison.md#移植-a-的基带停启) · [原厂 A 启动观察与 A38 六区恢复](history/field-stock-comparison.md#原厂-a-六区对照) |
| 隔离 B 联网 | [有线双栈转发与 PPE 计数](history/field-med-network.md#有线转发与-ppe) · [上传、重拨与会话恢复](history/field-med-network.md#上传与重拨) · [入场、限量收包与冷返回](history/field-med-network.md#隔离-b-启动与限量收包) |
| 槽位恢复与拒写 | [B38 返回、对端修复与 misc 拒写](history/field-slot-recovery.md#b38-返回与-misc-拒写) · [序号 18 网页升级与拒写](history/field-slot-recovery.md#序号-18-网页升级与拒写) |
| 日用升级与现场配置 | [试验前的 A38 与 WebUI](history/field-releases.md#本次隔离-b-槽试验前的-a38) · [B37 有线、USB 与软件包](history/field-releases.md#历史-b37) · [A36 与 P1 实测](history/field-releases.md#历史-a36-与-p1-实测) |
| 早期蜂窝故障 | [A34 与 B35 基线](history/field-el2.md#历史基线) · [共享控制队列阻塞与蜂窝恢复](history/field-el2.md#共享控制队列阻塞与蜂窝恢复) · [基带重映射和有界验收](history/field-el2.md#基带重映射和有界验收) · [已排查的路径](history/field-el2.md#已排查的路径) |
