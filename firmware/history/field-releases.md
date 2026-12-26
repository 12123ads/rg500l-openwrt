# A38、B37 与 A36 的日用升级验收

本文为历史现场记录。设备当前状态见[实机状态](../EL2_FAILURE.md)。文中 `log/…` 均指仓库根目录下的 `work/firmware/log/…`。

## 常驻 MED39 日用验收

**2026-12-26，序号 39 常驻 MED 日用发行已实际刷入，正常整机重启与配置持久性通过。** 当时 B39 boot `7e572f2e-308f-4bfd-8ef0-0205e577e523`、根 MTD42、批次 `053da744384527379eb2f9b9bd8f265b`，状态为 `confirmed / complete / verified`，控制 `0e0001000f000100`。安装走标准 sysupgrade，正常 S99 服务完成确认与 A 槽同步；A39 尚未独立启动，不把同步回执算作 A 启动验收。镜像、构建、独立验签及实机回执汇总于 `log/med-daily39-mmfuez_z/completion.json`。

本版采用生产常驻 MED 和持久 UBIFS，不再使用隔离 B 的 RAM upper；正常看门狗与启动确认保留。首次日用 B boot `09367c4c-fe0d-4345-a742-bf6e2a1207e7` 后，仅发一次标准整机软件重启，没有拔电。返回仍为 B39，持久目录测试文件摘要一致；27 项标准 UCI 配置中 26 项与升级前一致，唯一差异为 uhttpd 正常迁移新增首页 JSON 脚本设置。计量服务运行、累计量未回退，MED `logger-done / fault=none`、MD READY、WAN 在线、watchdog active；七个相关 MTD 的 ECC、纠正位和坏块计数为零，所采 dmesg 未见严重内核错误。`log/med-daily39-mmfuez_z/daily-reboot-arrival.json` · `log/med-daily39-mmfuez_z/post-reboot-runtime.json` · `log/med-daily39-mmfuez_z/uhttpd-config-migration.txt`

重启后设备 IPv4/IPv6 HTTPS 正文各 17,143 字节，有线电脑首页及双栈 HTTPS 均返回 200，TLS 校验通过。Orca 浏览器实际登录管理首页，蜂窝与系统数据正常显示，桌面截图无内容重叠或裁切，控制台无错误。新系统原生 `sysupgrade -T` 通过，未再次写固件；临时迁移入口已消失，持久性测试文件和暂存升级镜像已清理。`log/med-daily39-mmfuez_z/post-reboot-network.json` · `log/med-daily39-mmfuez_z/management-page.json` · `log/med-daily39-mmfuez_z/resident-upgrade-check.json` · `log/med-daily39-mmfuez_z/cleanup.json`

本轮证明日用集成、正常启动/重启、配置持久、联网和升级预检，不证明长稳、持续吞吐收益、MD/MED 硬件异常恢复或运行中最终 DMA 回收。旧隔离候选的收发、重拨与基带恢复记录仍只覆盖各自镜像和现场；以下记录保留为历史，不代表当前仍运行 A38 或隔离 B。

## 本次隔离 B 槽试验前的 A38

**2026-12-25，用户确认完整断电后，设备已返回 A38 日常 direct。** 新启动 ID `6c565df2-be49-431c-ab7b-fe2f1f282aa3`，Linux 6.18.67，A 槽根 MTD29，`confirmed / complete`，控制字仍为 `0f0001000e000100`。166 个包的清单与断电前逐项一致，modem r13、WebUI r17，9 项稳定文件摘要全部一致。计量服务已启动，磁盘账本与断电前检查点摘要相同。WAN 使用 `ccmni1`，A/AAAA 解析成功，绑定该接口的 IPv4 和 IPv6 HTTPS 请求均返回 200。设备本地首页返回 200。`log/med-cold-AueL2eVo/physical-return-check.json` · `log/med-cold-AueL2eVo/recovery-system-accounting.json` · `log/med-cold-AueL2eVo/recovery-network.json`

此前从 A38 发送一次正常 ADB bootloader 请求，20 秒内原 USB 口未枚举 fastboot，窗口结束时为 `0e8d:2000` CDC ACM。随后等候原 ADB 75 秒仍未返回。用户确认断开包括 USB 在内的供电并重上电后，原 ADB 口读到上述新启动。那次 bootloader 探测未加载 MED，也未实测其握手、PIT/SSR1 或蜂窝收包。`log/med-cold-AueL2eVo/probe-receipt.md`

**2026-12-25，B37 保留配置升级至 A38。** A 槽实际根为 MTD29，Linux 6.18.67，启动 ID `f3cbb87d-ec27-495f-bb91-b9dca409387f`，批次 `8762b30ebcc98de6a06441bf19a8e275`。S99 完成 A→B 镜像，A 为 `confirmed / complete`，控制字 `0f0001000e000100`。B38 尚未独立启动验收。内核包 ABI 为 `6.18.67~659c371a2a90e852f2311ddc535b9aef-r1`。126 个 ROM 包加 40 个配套签名包，实机共 166 包，保留原 B37 的全部包。原 A38 升级验收时，LAN 为 `10.0.0.1/24`，USB 为 `192.168.77.1`，WAN 在线并使用 `ccmni1`。含网络、DHCP、端口、账号、Dropbear 和 NetBird 在内的 16 个稳定文件与备份逐字节一致。NetBird 已启用并运行，状态 `NeedsLogin`。防火墙仅新增 Nikki 官方 include。该次升级回执均在 `log/nikki-argon-DxrqCUU3/`。`a38-confirmed.json` · `a38-mirror.json` · `field-result.json` · `a38-runtime.txt`

A38 当前安装 `rg500l-modem 1.0-r13` 和 `rg500l-webui 1.0-r17`，首页入口为 `index-DYTco2g4.js`。设备用原有密钥验签，一次预演后仅更新 WebUI，84 个包文件逐个匹配，其他 165 个包版本一致。升级前后启动 ID、ready 代次、RIL 进程和 `ccmni1` 连接起点均一致。首页返回的 HTML 与签包逐字节相同。`log/webui-smooth-curve/device-install.txt` · `log/webui-smooth-curve/device-http.json`

此前 A38 安装 `rg500l-modem 1.0-r13` 和 `rg500l-webui 1.0-r16`，入口为 `index-CcI0syWF.js`。设备用原有密钥验签，一次预演后仅升级 WebUI。84 个包文件逐个匹配，其他 165 个包版本相同。标准升级钩子对运行中的 uhttpd 调用 reload，配置文件摘要和 PID 均一致。安装前、安装后及测速页关闭后的读回均为同一启动、ready 代次、RIL 进程和 `ccmni1` 连接（ifindex 3，起点为开机后 20620 秒）。`log/webui-cache-charts/cancel/device-install.txt` · `log/webui-cache-charts/cancel/device-final.txt`

r16 修正互联网测速取消后的误报。离线测试覆盖主动停止、后台返回 `stopped` 和任务被另一轮接管。实机只打开已登录的新版测速页，看到「开始测速」，浏览器控制台无错误；页面关闭后任务仍是原来的 `running=false`、`last_error=stopped`，结束时间未变。本轮没有再次启动测速。上轮实际速率与旧版取消提示见下段 r15 记录。`log/webui-cache-charts/cancel/offline-tests.txt` · `log/webui-cache-charts/cancel/device-speedtest-idle.png` · `log/webui-cache-charts/receipt.json`

此前 A38 安装 `rg500l-modem 1.0-r13` 和 `rg500l-webui 1.0-r15`，入口为 `index-BUavz6zW.js`。当时用设备原有密钥验签，单次事务从 r14 升级 WebUI，其他 165 个包版本相同。包内 84 个文件与设备逐个校验相符。三个首页地址携带上一版的 ETag 和修改时间均返回完整 r15 HTML 及 `Cache-Control: no-store`；哈希入口和 LuCI 的 `/index.html` 使用自身校验器仍返回 304。安装前后均为上述 A38 启动，基带 ready 代次 `c6cfc7f1…`、RIL PID `29290` 及启动 ticks `1523087` 相同。该次预检时 WAN 已在 `ccmni1`，ifindex 3，连接起点为开机后 20620 秒，安装后读回一致。`log/webui-cache-charts/device-install.txt` · `log/webui-cache-charts/http-after.json` · `log/webui-cache-charts/receipt.json`

安装前留在总览的 r14 登录标签首次进入 AT 页时，旧模块返回 404，页面自动载入 r15 和新的 AT 模块（200）。桌面首页实测上行新峰值 15.79 Mbps 时曲线位于 y=8，同时下行 0.79 Mbps 位于 y=186.58；390 像素手机页面无横向溢出。唯一一次互联网测速在下载期间取消。第 6 至 11 秒读数从 9.7 升至 217.1 Mbps，速度曲线不同横坐标从 1 增至 13。取消后任务为 `running=false`，仪表和旋转提示清除，但页面误显示「没有可用测速服务器」。本次未验上传及完整测速结果。取消后一次最终读回仍为同一启动、就绪代次、RIL 和 WAN 连接起点。`log/webui-cache-charts/charts/report.json` · `log/webui-cache-charts/device-final.txt`

此前 A38 升级至 `rg500l-modem 1.0-r13` 和 `rg500l-webui 1.0-r14`，当时首页入口为 `index-19vKAk7N.js`。两份小包和索引通过设备原有信任验证，一次事务仅升级这两包。安装前后启动 ID、就绪代次 `c6cfc7f1…`、RIL PID `29290`、计量 PID `3496`、`ccmni2` 的 ifindex 4 和连接起点 15260 秒一致。设备配置、计量头和持久账本在事务前后的摘要或读数相同。运行中的基带 helper 和已签 r12 字节相同。安装后首次 107.88 秒被动观察的 54 个采样点守卫均通过。`log/webui-display-fix/device-install.txt` · `log/webui-display-fix/device-window.txt` · `log/webui-display-fix/frozen-packages.json`

升级前历史 RPC 的一行辅载波标签含损坏的引号转义，完整请求返回 `Invalid argument`，原子计量头仍有效。升级后的同一计量进程在正常采样时从本次开机的完整 RAM 环恢复增量，摘要与完整历史均返回 12 月 25,888,347,336 字节、本次开机已计 7,278,816,179 字节，现场环共 642 行。配额当时关闭且门控开放。`log/webui-display-fix/native-accounting.json` · `log/webui-display-fix/accounting-installed.txt`

1280 像素桌面首页在 60.1 秒的 13 次读数中均显示当前在网运营商「中国联通」及月度与开机流量。指标展开后 55.1 秒共 12 次读数，均显示注册、RRC、MCC、RX0、带宽和 MAC 数值，期间可见最近观测标记。PCC 报 100 MHz，独立频段源报上下行原文 `100M`。没有观察到激活的 SCC。390 像素手机页面无横向溢出；手机只验布局，单次 MAC 为空，该帧原因未确定。设备端分段守卫及最终读回中，原 PID、就绪代次和 WAN 连接起点一致；两个设备读回之间的手机截图未逐帧同步守卫。未作长期稳定性或切网验收。`log/webui-display-fix/receipt.json` · `log/webui-display-fix/browser.json`

此前 r11 两次 RIL 服务退出后重新上线，均紧邻 SDK 样例的计数器查询。日志未见新的内核 MDEE/EL2，缺少退出栈，闭源服务的退出原因未定。r12 撤回了该查询的自动与手工入口及原生解码。撤回后的 71 秒被动观察中，基带就绪代次 `c6cfc7f1…`、RIL PID `29290` 与 `ccmni2` 的连接起点连续。上轮随后仅将 WebUI 升至 r13，安装回执记录同一代次、PID 和接口，WAN uptime 为 1200 秒。r13 移动实页的 PCC 详情中，BWP 上下行均显示 `11 原始`。`log/webui-metrics-r11/recovery-review.md` · `log/webui-metrics-r11/approved-window.txt` · `log/webui-metrics-r11/receipt.json`

已安装 Nikki `2026.12.12-r1`、LuCI `1.27.0-r1`、简体中文包和稳定版 Mihomo `1.19.35`。启用开关为 0，无配置文件、订阅或代理进程。LuCI 已持久使用 Argon，真实概览的存储栏只有「磁盘空间」「临时空间」，Nikki 页显示核心「未在运行」。原签名 38 根卷内的 `25_storage.js` 为 0600，曾返回 HTTP 403。当前 A38 可写层将该文件改为 0644，内容 SHA-256 仍为 `6e69b957f6a68fde19b4fc63b16ccc540b9be401fe5603e436a35eff797b95d4`。板型源码今后生成 0644，已签的 38 归档保持原样。 `storage-mode-fix.txt` · `storage-generation.log` · `browser-proof.json` · `luci-storage.png` · `luci-nikki.png`

## 历史 B37

**2026-12-24 从 A36 保留配置升级至 B37，12 月 25 日完成现场验收。** Linux 6.18.67、根 MTD42，启动 ID `c1239eec-b730-4a36-bc78-67cd64a44340`，批次 `4f7d794f54ff65e027dfb9ea1f1f1f7a`。S99 已完成 B→A 镜像，控制字 `0e0001000f000100`，B 为 `confirmed / complete`。A37 尚未独立启动，也未在那里验收附加包。升级后、调整 USB 前，网络、DHCP、防火墙、端口、LuCI、Dropbear、蜂窝配置、测速监听和账户文件均与提交备份逐字节一致。`log/lan-netbird-usb-M0bwPbnM/b37-confirmed.json` · `log/lan-netbird-usb-M0bwPbnM/b37-mirror-transaction.json` · `log/lan-netbird-usb-M0bwPbnM/b37-retained-config.json`

B37 有线 LAN 为 `10.0.0.1/24`，DHCP 池为 `.100–.249`。独立有线客户端获租 `10.0.0.113/24` 并访问首页。现场电脑用原有配置续租为 `10.0.0.161/24` 后，普通管理 HTTP 和有线外网 HTTPS 均返回 200。USB 保持 ECM、ADB 及只读 AT；同一物理 USB 上的 `ttyACM0` 对 `AT` 回 `OK`。USB 共享已关闭，客户端取得 `192.168.77.105/24`，租约未提供默认网关或 DNS，USB 管理 HTTP 200。运行中的 odhcpd 已停用 USB RA/DHCPv6，有线 RA 仍为 server；USB→WAN 的 nft 跳转为 0。验收时蜂窝 WAN 为 `ccmni1`，本次 B 启动未见以太网队列 watchdog。`log/lan-netbird-usb-M0bwPbnM/b37-wired-dhcp.txt` · `log/lan-netbird-usb-M0bwPbnM/usb-confirmed-services.txt` · `log/lan-netbird-usb-M0bwPbnM/usb-host-dhcp.txt` · `log/lan-netbird-usb-M0bwPbnM/usb-physical-at.txt`

B37 ROM 120 包，安装 31 个已签附加包后共 151 包。与原 A36 相比仅移除 Glass 主题和中文包，保留 Argon、当前 Bootstrap 主题及共享库。新增固定 feed 的 NetBird `0.84.0-r1` 和 9 个内核依赖，内核包 ABI 为 `6.18.67~40fb69f9977e5081a8a9a84a8cd79b27-r1`。实机可创建和删除临时 WireGuard 接口；NetBird procd 服务运行且开机启用，CLI 报 `NeedsLogin`，尚未获账号授权或验证节点间通信。网页已实际渲染独立首页及 LuCI 的登录表单，本轮未验证登录后的操作。`log/lan-netbird-usb-M0bwPbnM/package-delta.json` · `log/lan-netbird-usb-M0bwPbnM/netbird-status.txt` · `log/lan-netbird-usb-M0bwPbnM/netbird-runtime.txt` · `log/lan-netbird-usb-M0bwPbnM/browser-home-state.json` · `log/lan-netbird-usb-M0bwPbnM/browser-luci.json`

本轮首次 37 候选批次 `d48992bb51a354d5ed88b31306d73c8e` 提交后回到 A36。真实 ADB 默认 umask 0000 会将新配置归档建成 0666，管理器在进入媒体写入前即拒绝；提交前后控制字和原镜像事务均未变。修正批次从创建归档时即使用私有权限，B37 在 umask 0000 下实生成 0600 文件。此前 A36 在线改 LAN 后出现 eth1 发送队列超时；再次启动 A36 后同一新网段的 DHCP 和网页恢复。该时间顺序不足以确定队列超时的根因。`log/lan-netbird-usb-M0bwPbnM/backup-mode-replay.txt` · `log/lan-netbird-usb-M0bwPbnM/b37-backup-mode.txt` · `log/lan-netbird-usb-M0bwPbnM/wired-driver.txt` · `log/lan-netbird-usb-M0bwPbnM/wired-after-boot.txt`

## 历史 A36 与 P1 实测

**2026-12-24，从 B35 保留配置升级到 A36：Linux 6.18.67，根 MTD29，`confirmed / complete`。** 批次 `4cde73a2a4a8e82c48d5855fa79e9aa0`，启动 ID `3caeff66-1279-4a2d-a751-eae67f891168`。S99 已向 B36 写入镜像，B36 尚无独立启动记录。默认启动时 P1 的 PHY18、MAC2 均为 OFF，两个 PCIe 驱动均未加载。恢复 23 个已签附加包后合计 143 包，相对 B35 仅内核包 ABI 改变；Q5 滚动 32 包对象、基带 r9、LuCI 板型页 r14 和独立首页 r9 保留。`log/pcie-controlled-L4H9bRCA/check/arrival.json` · `log/pcie-controlled-L4H9bRCA/check/default.json`

无外接端点时在 P1 手动尝试一次：PHY 校准完成，RC 报 Gen3 上限并选用设备树的 Gen2，VCORE 请求获准，复位低四位读回 0。释放复位约 101 毫秒后链路仍未建立，LTSSM 为 `detect.quiet`，RC 返回 `-110`；回收前 PERST# 再次置位。退出时复位低四位读回 8，两个试验模块卸载，override 清除，两个域回到 OFF，PCI 自动绑定恢复 1。五个 P1 门时钟的 Linux enable/prepare 引用均为 0、硬件报告栏均为 N；其中四个有 A36 测前样本的门由 Y 转 N，第五个只有 B35 测前对照。共享 TL 门因此不能声称寄存器全原样；读回也只反映控制器和时钟框架状态，未测引脚波形。其余三个口未主动探测。`log/pcie-controlled-L4H9bRCA/check/p1-kernel.txt` · `log/pcie-controlled-L4H9bRCA/check/p1-clock-release.json`

试口前后启动 ID 与 WAN `ccmni1` 连续，MD1/USB 继续工作，PPE 保持启用。51 个稳定配置文件及持久计量与升级前检查点逐字节相同，原有效 PIO 保留。有线客户端 DNS 与双栈 HTTPS、USB 的 DNS 与 IPv4 HTTPS 均通过；USB 当时没有 IPv6 默认路由。当前保留日志中未见 Q5 满队列、原 MDEE 签名或内核异常。`log/pcie-controlled-L4H9bRCA/check/after.json` · `log/pcie-controlled-L4H9bRCA/check/after-clients.json`
