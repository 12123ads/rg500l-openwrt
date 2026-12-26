# 独立首页设计约定

视觉基线是 39Wrt FWA WebUI `fwa-ui@170d51478c16e746088ed9b096011626b566e1dc`（FWA UI 1.2.3-r1）。原样源、blob 校验和 SHA-256 清单为本机记录 `work/firmware/log/webui-original-170d514/`（不随仓库发布）。

- 保留原版模板、样式、卡片顺序、网格、字号、响应式断点、导航、图表、文案及 39Wrt/FWA 品牌。设备型号作为数据呈现。生产路由使用原有页面和组件。
- 本机适配限于接口、真实能力和缺值。12 小时历史、短信 8 段、缺少短信时间戳、SMSC 只读、配额暂停与账期日均在原节点内绑定。例外仅改变取值、原位置文字或禁用状态，保留节点、class、间距与 CSS。布局对照与配额绑定允许清单在 `work/firmware/log/webui-original-170d514/evidence/parity/adapted-report.json`、`work/firmware/log/webui-original-r7/check/layout-bindings.json`。
- 外接 AP 沿用原 Wi-Fi 频段页及表单。在「应用设置」下方，用原设置卡片的分行样式显示当前接口的关联设备。
- 首页网速数字即时显示实测值。仅曲线在 1.3 秒内平滑到达每个读数，上下行共用最近 15 秒峰值的线性刻度，遇到新峰值提前 300 毫秒换尺，缺测处留空。
- 原版工具箱里的 LuCI 项是唯一后台入口，桌面和手机分别按原导航结构渲染，目标为 `/cgi-bin/luci/`。独立站标识返回首页。
- `src/assets/symbols.json` 的 Apple SF Symbols 来自原版素材，许可单列，仅本机自用；公开 checkout 不含该资产，源码、模板与 CSS 不变。
- LuCI 后台沿用原版组件：首页存储段只显示「磁盘空间」「临时空间」两项真实统计，板型和分区信息留在板型页；默认主题为 Argon，首次启动或恢复出厂后设置，升级保留用户显式选择。
