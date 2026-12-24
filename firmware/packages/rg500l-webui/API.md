# RG500L WebUI 调用约定

`frontend/src/rpc.ts` 导出 `getSession()`、`login(username, password)`、`logout()`、`call<T>(object, method, args?)`、`canCall(object, method)` 和 `canUci(config, 'read'|'write')`。会话接口返回 `{username}`，未登录时 `getSession()` 返回 `null`。登录沿用 LuCI 的口令与附加认证检查。原生附加认证若需要交互，可从后台入口完成，其已有会话也适用于首页。浏览器内存保存当前会话的调用凭据，刷新后凭 HttpOnly Cookie 重新取回。退出通过原生防 CSRF 检查。RPC 传输问题抛出 `RpcError`，`code=401` 表示需要重新登录。业务回包中的 `ok:false`、`unconfirmed`、过期修订号、不可用状态由页面区分。写操作只由用户明确触发，读回结果决定显示状态。

权限查询由已认证的 LuCI 会话按当前账号向 rpcd 查询，只返回指定操作是否获准。受限账号无需额外获授查询整个会话权限表的能力。实际读写仍由原生 rpcd 按同一会话执行授权。

### r9 总览与蜂窝指标的实时读取

总览和蜂窝指标页在可见、在线、已登录期间每秒尝试读取。设备按需采样，所有会话共享同一台设备上的易失快照。两个固定 GET 路由位于 `/cgi-bin/luci/admin/rg500l-webui/live/`。控制器按当前 LuCI 会话调用原生 `session.access`，检查通过才返回对应数据。前端沿用原卡片、曲线和导航。

| 路由 | 采样与失效 |
| --- | --- |
| `host` | 总览读取。系统 CPU 使用连续两次 `/proc/stat` 差值，温度使用 `soc_max` 热区，内存和运行时间来自 `system.info`。速率使用当前蜂窝 WAN 两次字节计数及设备单调时间，启动、设备、连接或计数回退时重建基线。设备最多每秒采一次，样本有效 3 秒。CPU/温度、系统、链路分别沿用 `rgstats.status`、`system.info`、`rg500l.status` 加 `network.interface.wan.status` 的读权限。 |
| `radio` | 总览和指标共享。必须有 `rg500l.mobile.detail` 原生读权限才可取快照或触发采集。一条非排队采集路径调用原生 detail，沿用其非阻塞 `at.lock`。两次开始至少相隔 1 秒，上一次完成后还须经过其耗时的 9 倍才可再采。小区、载波、物理信号使用同一采样戳，有效 5 秒。RAT/运营商沿用 `rg500l.status` 权限和本机 radio 缓存自己的时间戳，有效 60 秒。 |

设备回复包含启动 ID、基带就绪代次、设备单调时间以及样本原始观测时间。重读缓存、锁忙或失败都不会延长原样本寿命。页面在显示期限到达时清空失效字段，隐藏、离页或退出时停止观察，恢复立即读。历史页与配额原有的 30 秒读取及持久计量路径继续独立运行。

采样代码位于 `files/usr/share/ucode/rg500l/live.uc`，固定读路由位于 `luci/controller/rg500l_webui.uc`。前端由 `native/live.ts`、`useOverview.ts` 和 `useMetrics.ts` 消费。原版总览服务每 150 ms 可发一帧，系统快照每秒更新。A34 的三次正常 detail 为 50、50、70 ms。本机记录见 `work/firmware/log/webui-live-r8/check/detail-baseline.txt`。

A34 的 r9 实机回执中，64 秒双页面观察共收到 120 次蜂窝响应，去重后有 61 个原始采样戳，间隔中位数 1.06 秒。桌面总览的 60 个系统采样间隔中位数 1.05 秒。两个页面超过 60 秒后仍有新样本。本机刷新回执见 `work/firmware/log/webui-live-r9/field/browser.json`，锁忙、重启与回退记录见 `work/firmware/log/webui-live-r8/check/native-samples.log`。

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
