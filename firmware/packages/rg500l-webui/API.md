# RG500L WebUI 调用约定

`frontend/src/rpc.ts` 导出 `getSession()`、`login(username, password)`、`logout()`、`call<T>(object, method, args?)`、`canCall(object, method)` 和 `canUci(config, 'read'|'write')`。会话接口返回 `{username}`，未登录时 `getSession()` 返回 `null`。登录沿用 LuCI 的口令与附加认证检查。原生附加认证若需要交互，可从后台入口完成，其已有会话也适用于首页。浏览器内存保存当前会话的调用凭据，刷新后凭 HttpOnly Cookie 重新取回。退出通过原生防 CSRF 检查。RPC 传输问题抛出 `RpcError`，`code=401` 表示需要重新登录。业务回包中的 `ok:false`、`unconfirmed`、过期修订号、不可用状态由页面区分。写操作只由用户明确触发，读回结果决定显示状态。

权限查询由已认证的 LuCI 会话按当前账号向 rpcd 查询，只返回指定操作是否获准。受限账号无需额外获授查询整个会话权限表的能力。实际读写仍由原生 rpcd 按同一会话执行授权。

### 首页文档和导航恢复

从 r15 起，uhttpd 对实际解析到 `/rg500l-webui/index.html` 的请求返回完整 HTML 和 `Cache-Control: no-store`，包括默认首页 `/`、`/rg500l-webui/` 和显式文件地址。哈希静态资源继续使用各自的 HTTP 校验器。

路由模块加载失败时才检查当前入口。总览、蜂窝指标、关于本机和信令说明页在没有表单或 Wi-Fi 草稿时，确认新版入口可用后自动重开目标路由一次。其他来源页可在新标签打开目标，原页面继续保留。网络故障或同版缺件会保留加载失败提示。确认新版时跳过旧版预加载资源。已打开的旧版本文档在重新加载前执行该版本自己的恢复逻辑。

### r16 测速取消

互联网测速期间点击停止，或 `librespeed.status` 返回 `running=false`、`last_error=stopped` 时，页面显示「测速已停止」，清除忙碌状态和进度，结束本轮测速。取消后不会进入局域网测速阶段。清理时仅向 `pid` 和 `started` 均与本轮一致的在跑任务请求停止。

### r9 总览与蜂窝指标的实时读取

总览和蜂窝指标页在可见、在线、已登录期间每秒尝试读取。设备按需采样，所有会话共享同一台设备上的易失快照。两个固定 GET 路由位于 `/cgi-bin/luci/admin/rg500l-webui/live/`。控制器按当前 LuCI 会话调用原生 `session.access`，检查通过才返回对应数据。前端沿用原卡片、曲线和导航。

| 路由 | 采样与失效 |
| --- | --- |
| `host` | 总览读取。系统 CPU 使用连续两次 `/proc/stat` 差值，温度使用 `soc_max` 热区，内存和运行时间来自 `system.info`。速率使用当前蜂窝 WAN 两次字节计数及设备单调时间，启动、设备、连接或计数回退时重建基线。设备最多每秒采一次，样本有效 3 秒。CPU/温度、系统、链路分别沿用 `rgstats.status`、`system.info`、`rg500l.status` 加 `network.interface.wan.status` 的读权限。 |
| `radio` | 总览和指标共享。必须有 `rg500l.mobile.detail` 原生读权限才可取快照或触发采集。一条非排队采集路径调用原生 detail，沿用其非阻塞 `at.lock`。两次开始至少相隔 1 秒，上一次完成后还须经过其耗时的 9 倍才可再采。小区、载波、物理信号使用同一采样戳，有效 5 秒。RAT/运营商沿用 `rg500l.status` 权限和本机 radio 缓存自己的时间戳，有效 60 秒。 |

设备回复包含启动 ID、基带就绪代次、设备单调时间以及样本原始观测时间。重读缓存、锁忙或失败都不会延长原样本寿命。页面在显示期限到达时清空失效字段，隐藏、离页或退出时停止观察，恢复立即读。历史页与配额原有的 30 秒读取及持久计量路径继续独立运行。

采样代码位于 `files/usr/share/ucode/rg500l/live.uc`，固定读路由位于 `luci/controller/rg500l_webui.uc`。前端由 `native/live.ts`、`useOverview.ts` 和 `useMetrics.ts` 消费。原版总览服务每 150 ms 可发一帧，系统快照每秒更新。A34 的三次正常 detail 为 50、50、70 ms。本机记录见 `work/firmware/log/webui-live-r8/check/detail-baseline.txt`。

A34 的 r9 实机回执中，64 秒双页面观察共收到 120 次蜂窝响应，去重后有 61 个原始采样戳，间隔中位数 1.06 秒。桌面总览的 60 个系统采样间隔中位数 1.05 秒。两个页面超过 60 秒后仍有新样本。本机刷新回执见 `work/firmware/log/webui-live-r9/field/browser.json`，锁忙、重启与回退记录见 `work/firmware/log/webui-live-r8/check/native-samples.log`。

### r12 蜂窝观测

首页的快速 `radio` 样本继续使用 5 秒有效期。`cells[]` 和 `carriers[]` 共用一次小区与载波快照。测量按 RAT、PCI、频点关联，SCC 槽号只从载波自己的类型字符串提取。仅有 RAT 和 RSRP 时，使用单独的 `sample.data.signal`，不分配小区角色。

可见页面触发的补充读取在设备上由一个临时工作进程完成。HTTP 不等待可选的慢查询，多个浏览器共享采样。每个补件的原始观测戳和期限与同一帧的 `boot_id/modem_generation` 一起校验。锁忙、超时和重新读取缓存均不延长观测时间。权限下降时，返回值按当前账号重新投影。

| 数据 | 来源与口径 |
| --- | --- |
| 小区与载波 | `rg500l.mobile.detail`。LTE/NR 广播小区 CID、TAC、PLMN、PCI、频点、RSSI/RSRP（dBm）、RSRQ/SINR（dB），LTE eNodeB ID、NR 原生 TA。CA 返回类型、频段、射频身份键、原生 SCC 槽号、状态与 UL 配置。状态 1/2 为已配置未激活/激活。缺值或 255 保持未知。每 CC 的带宽分别按 LTE/NR 码表转 MHz；MIMO 原值、调制、RB、MCS、控制/共享信道 TX 功率、LTE TM、载波吞吐均取当前记录。载波吞吐由原生 KiB/s 乘 8192 转 bit/s；BWP 单位未核实，只给原码。SCC 未启用上行时省略对应上行量。 |
| 独立物理读数 | `radio.band` 是当前 RAT 的服务频段、上下行带宽/信道、CQI、NR Point A 与 SCS 原码。`radio.signal` 是 RAT 级信号与各载波实际返回的四路接收测量。`radio.measurements` 分别报告服务测量、秩和 NR SSB/TRS 指标；`path_loss_raw` 与 `brsrp_raw` 保留厂家原值，两项缩放与单位未证。不同观测戳的记录不能按数组位置并入某个 PCC/SCC。ERRC 明确报告时，`radio.nr_neighbors` 附频点、PCI 与原始 SS 读数。 |
| 注册和状态 | 原 `registration` 使用 COPS 缓存的 RAT、运营商，数值 PLMN 格式已确认时附 MCC/MNC。补充 `network.registration` 及 `network.rrc` 同时要求 `rg500l.status` 与 `rg500l.mobile.plmn`。前者取实际注册状态、所属制式、MCC/MNC、CID/TAC 和漫游态；运营商名称还核对同一 PLMN。后者保留 CSCON 原答的主/次 RAT 记录和实际返回的字段。EN-DC/DCNR 单独检查 `rg500l.mobile.endc`。 |
| QoS 和 AMBR | `frame.context.data.qos[]` 仅在原生 `rg500l.mobile.query` 获准时采集和返回。`cid,qci,five_qi,ambr_downlink_mbps,ambr_uplink_mbps` 按实际返回的每个流独立记录，未报告的字段省略。AMBR 为十进制 Mbit/s。多个流或 RAT 的值不相加。NET/IMS 的独立原生速率在 `data.ambr`，沿用相同权限。仅凭核实的激活 CID 或同接口 PDN 回复、采集前后同一 WAN 并再次核验时，返回 `frame.context.data.wan`，另需状态和 WAN 读权。 |
| MAC、拒绝与诊断 | `data.throughput.lte/nr` 是 800 毫秒内实际收到的本地基带通知，保留接收单调时间。MAC 速率为 bit/s，BLER 为百分比。两向 BLER/调度全零时不把空初始化报告为测量。独立短窗口收到拒绝通知才返回 `network.rejection`（需注册读权）。`detail({part:"tdd"})` 和 `detail({part:"csi"})` 是按需入口，页面不会自动采集。这两项仅经离线验证，本轮未做实机验收，不列为已验证可用的能力。 |

V1.21 的网页没有调用 SDK 样例中的累计 RACH、切换、RRC 和 SCG 计数接口。r11 两次自然发生的现场记录中，该组均未取得有效样本，其调度与 `ql_ril_service` 更替及 WAN 重新上线有时间关联。现场未取得退出信号或调用栈。r12 已移除该查询及手工入口。

无线快采与主动补充查询共用原有的非阻塞 `at.lock`。主动补件有短时限与耗时退让，订阅只接收已存在的本地对象通知。没有可证的 BSR 数据源。各数据来源和单位采用 V1.21 的面板及其配套程序，实际加载的基带库仍由现有挂载流程校验。

独立 WebUI r13 在尚未核实单位或缩放的原码旁显示「原始」。这项显示更新使用相同的 r12 蜂窝接口。

### r14 可见区采样与用量

`radio?view=overview` 请求在网注册和 QoS。快帧已给出服务小区的完整信号或频段时，总览省去相应的独立查询。`radio?sections=...` 传已展开的指标区名称，以逗号分隔。空串表示全部折叠，未传参数兼容旧调用。注册、RRC 与已激活辅载波的测量服务于常显卡片。其他组仅在其内容需要时调度。各组的查看需求合并保留至最后续期后 4.5 秒。每次派发和投影仍按当前读取账号检查相应原生权限。批准的接口与查询参数在后端固定。

设备一次只发一张 1 秒有效的票据，同组未到最小查询周期时让出机会，多个到期组先处理最早到期者。共享派发至少相隔 2 秒，主动查询完成后继续按实耗的 9 倍退让。新接收的 MAC 或拒绝事件保留本身的单调时钟戳。已关闭或隐藏的页面不维持后台采样。

`extras[topic]` 为 `{observed_at_ms,fresh_ms,ttl_ms,data}`。以设备单调时钟计算年龄；达到 `fresh_ms` 后标为最近观测，达到 `ttl_ms` 即移除。没有 `fresh_ms` 的同帧邻区沿用 `ttl_ms`。信号和测量的新鲜期均为 5 秒，RRC 为 7 秒，MAC 为 10 秒，这四组的显示上限均为 26 秒。独立频段为 20 / 32 秒。注册保留 40 秒，QoS、AMBR 与 EN-DC 各 60 秒。快帧仍限 5 秒。不同数据源保留各自的年龄和物理量名称。

只有前后两个快帧包围慢测量的整个采样区间，且中间快帧的 RAT、原生槽号、完整载波键连续匹配时，才给 `radio.measurements.carriers[]` 附 `carrier_key`。忙、快帧间隔超过 1.6 秒、CA 不完整、键不唯一、SCC 未激活或同槽换载波均会断开关联。无法确认的测量仍留在独立测量表。运营商名称按当前注册网络和 PLMN 匹配，未知标识保留数字；原始 MCC、MNC 与 PLMN 保留前导零。

总览以原 `rgstats.status` 读权限调用 `status({summary:true})`，从同一份原子 RAM 状态读取计量头及最后 256 字节。它与 `rgstats.quota` 的权限及失败独立。账期用量取 `period_rx/period_tx`，本次开机已计流量取 `boot_rx/boot_tx`，单位均为十进制字节字符串。开机值只计入历史服务已测得的增量，包括同次开机切换 WAN 时可核实的旧接口尾量。升级时只从仍有原始起点的完整 RAM 环恢复，无法证明起点时省略。跨开机的持久总数另为 `rx/tx`。无参数的 `status` 继续返回历史样本；旧样本的可选射频数组损坏时分别解析其余部分，计量头和持久账本保持原样。

| 操作 | 当前板型接口及授权 |
| --- | --- |
| 总览与历史 | `system.info`、`system.board`、`network.interface.wan.status`、`rg500l.status`、`rgboard.sensors`、`rgstats.status`。历史 `ready/persistent/samples[]`；各采样 `time, cpu, soc_mc, md_5g_mc, csq, rat, rx, tx, valid, gap`，有实测时附 `cells/carriers`。毫摄氏度转换为 °C，字节计数用十进制字符串，缺测保留缺口。 |
| 蜂窝、频段与物理小区 | `rg500l.mobile.capabilities/detail/controls/query/mimo/endc/plmn/flight`。参数以 `rg500l.mobile` 的 `list` 为准。写入 `set_bands({rat,bands,confirm})`、`set_cells({cells,confirm})`、`lock({rat,band,arfcn,pci,confirm})` 等另受该对象写权限和设备策略约束。定时锁 `cell_schedule()` 与 `cell_schedule_set({revision,enabled,rules,confirm})` 应沿用最新版读回并保持工作日、跨夜和物理小区内容。 |
| APN、认证、漫游 | 仅对 `network.wan.proto == 'rg500l'` 显示相应表单。原生 UCI `network.wan` 的 `apn,auth,username,password,iptype,roaming,mtu`。认证 `0/1/2/3` 分别为无/PAP/CHAP/PAP 或 CHAP，IP 类型 `1/2/3` 分别为 v4/v6/双栈。遵循 network UCI 的读、写权限以及现有 apply/confirm 流程，应用可能改变当前 WAN。 |
| 配额与用量 | r7 的配额页与总览共用 `rgstats.quota` 只读解析。RPC 成功后，`enabled/ok/error/quota_gate/gate` 描述计量与数据门控。配置已提交时可返回 `ok:false,error:"waiting"`，有效历史样本继续显示，未上报的用量与剩余值留空。恢复和校准仍要求原生账期、修订号与确认。月账期日从 `rgstats.status.billing` 读取，对应 `rg500l.stats.billing_day`。策略在 `rg500l.quota`，组 `rg500l-settings`。 |
| SIM 短信 | `rg500l.mobile.capabilities/smsc` 可读；收件、归档与操作队列按 `rg500l-sms` 的实际写权限。沿用原有 `send_generation/send/send_status/send_list/send_ack`、确认、操作号与去重协议；写结果不明确时查状态。费用、转发及射频开关来自 `rg500l.mobile` UCI 节。 |
| USB | `rgusb.status` 读回 `active,adb,at,state,speed,address`；`rg_ports.usb.{mode,adb,at}` 持久化，mode 为 ecm/ncm/rndis；布尔项用 UCI 字符串 0/1。共享开关另属 firewall 读写权限，只对类型 forwarding 且源 usb、目的 wan 的 `firewall.usb_wan.enabled` 操作。USB 枚举可能中断。 |
| 客户端限速 | `rg500l.ratelimit.status`、`save({enabled,rules,revision,confirm})`，主机名提示 `luci-rpc.getHostHints`。实际生效与失败原因取自后端状态；区分权限不足和组件缺失。 |
| 面板 | `luci.getLEDs` 与 `rg_panel` 的 UCI 权限。按钮位于 `buttons.{reset,wps}_{short,long}`，值为 none/wan_up/wan_down/reboot。灯节 sim/voice/wifi_mesh/net_mode 的 mode 为 native/on/off/schedule，start/end 为本地 HH:MM。驱动键 `5g_evb_<节名>` 及 `max_brightness` 决定可用性。 |

UCI 使用 `uci.get({config,section?})` 返回的 `values`，只把用户更改过的选项交给 `uci.set({config,section,values})`。原生 `uci.changes` 列出当前会话的暂存更改。发现意外草稿时保留草稿并提示冲突。新增和删除配置节分别调用 `uci.add` 和 `uci.delete`，再按原生 `uci.apply({timeout,rollback:true})` 和 `uci.confirm({})` 流程提交。设备模式、付费和射频门控仍由既有服务决定。

配额校准调用 `quota_calibrate({mode,period,revision,used,confirm})`，恢复与重试调用 `quota_resume/quota_retry({mode,period,revision,confirm})`。等待样本期间，前端保留后端的门控，显示已保存配置与尚未取得的用量。写操作继续检查原生回执。

r7 的实机验收覆盖签包内容与 HTTPS 首页。网页终端保留原页，现场 ttyd 关闭，跨端口内嵌连接未接通。完整互联网和局域网测速、终端交互、固件提交、收费短信下发及本轮实机射频和配额写入未验。按版本区分的本机验收记录见 `work/firmware/log/webui-original-r7/result.json`。

字段、允许值与写入读回顺序可直接参考板型消费者：[蜂窝与短信](../luci-app-rg500l/files/www/luci-static/resources/view/rg500l/)、[定时锁](../luci-app-rg500l/files/www/luci-static/resources/rg500l/cell-schedule.js)、[APN](../luci-app-rg500l/files/www/luci-static/resources/protocol/rg500l.js)、[限速](../rg500l-ratelimit/files/www/luci-static/resources/view/rg500l/ratelimit.js)、[RPC 方法](../rg500l-modem/files/usr/libexec/rpcd/rg500l.mobile)。

## 外接 AP 的 Wi-Fi 页面

主路由的 Wi-Fi 页按频段和接口显示外接 AP 的配置。在「应用设置」下方，每个关联终端各占一行。名称和地址由主路由的 `luci-rpc.getHostHints` 补全，上报超过 45 秒时显示上次记录。设备刷新保留当前草稿。

**终端上报。** 在主路由的 `/etc/config/rg_ap_status` 设置 `ap.address`。AP 运行 `ap/ap-status-export`，通过原 `ap-status-send` 向主路由发送 `ap-status-push`。主路由 Dropbear 对该上报公钥使用 `restrict,command="/usr/libexec/ap-status-receive"`。接收器校验来源与字段，原子更新内存快照。

**配置读写。** 将 `ap/ap-wifi-control` 安装为 AP 上的 `/usr/libexec/ap-wifi-control`（0755）。主路由为这条反向连接单独生成 Dropbear 身份文件 `/etc/rg500l/ap-wifi/id_dropbear`（0600），核对 AP 的 SSH 主机公钥并写入主路由 root 的 known_hosts。在 AP 上创建 0700 的 `/etc/rg-ap-wifi`，将主路由的专用公钥单独写入其中的 `authorized_keys`（0600）。将 `ap/ap-wifi-control.init` 安装为 `/etc/init.d/ap-wifi-control`（0755），启用并启动服务。端口 2223 仅监听 AP 的 LAN 地址，使用专用授权目录、公钥认证和固定命令。主路由的标准配置备份保留专用身份和已核对的主机公钥。配对完成后在主路由设置并提交 `rg_ap_status.ap.control=1`。仅上报的旧 AP 仍显示观测值。

`rgapwifi.get_config` 读取 AP 的 wireless UCI 配置，含已停用的接口。信道与功率选项来自 AP 的 iwinfo，自动功率在表单中显示为「自动」。rpcd 写权限包含 `set_config` 和单独的 `get_key`。提交按接口、配置版本和字段校验，只更新用户修改的选项。AP 拒绝覆盖待提交配置，提交后用独立 UCI 游标核对各项并请求 netifd 重载。Wi-Fi 密钥仅在显式查看或修改时经认证链路传送。
