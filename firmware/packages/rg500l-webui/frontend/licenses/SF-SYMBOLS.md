# 图标资源

本项目按用户明确要求使用其 SDK 中已有的 SF Symbols，用于其自用 WebUI 与后续 Apple 平台 App 的统一视觉。

图标源文件位于 SDK 根目录下的 `SF_Symbols`，由 CoreSVG 导出。具体符号名、源文件路径和原文件 SHA-256 记录在 `icon-manifest.json`。

初始化密码要求使用同一对清单图标。导入脚本分别提取 checklist.unchecked.svg 和 checklist.checked.svg 左上角的完整标记，保存为 rulePending 和 ruleMet。两个状态共用相同的视框和尺寸，由 AppIcon 继承主题色。

流量用量卡片通过 editUsage（square.and.pencil）进入校准，未启用限额时用 unlimited（infinity）表示不限量。

## 使用方式

页面只通过 `AppIcon` 的语义名称使用图标。组件读取项目内的 `src/assets/symbols.json`，在构建时打包；运行时无需访问 SDK 绝对路径，也不需要图标服务器。

`scripts/import-symbols.py` 保留 viewBox 和绘制形状，统一 currentColor，剔除文件引用、事件属性和非绘制元素；`scripts/optimize-symbols.mjs` 通过 SVGO 优化路径精度。只有经过构建脚本处理的静态仓库内容允许进入 AppIcon，不向其传入用户 SVG。

```sh
python3 scripts/import-symbols.py --source ../../../SF_Symbols
npm run icons:optimize
npm run build
```

开发机亦可通过脚本的 `--ssh` 参数从指定 SDK 主机读取。

Apple 图标资源保留其原有权利归属，不在本项目原创代码 MIT 授权范围内。没有附带整个 SF Symbols 资源目录；只保留本界面所选符号。此次交付按用户自用范围处理。


测速流程使用同目录的 laptopcomputer、iphone、wifi.router，分别表示桌面客户端、移动客户端和路由器；延时、下载、上传沿用 clock、arrow.down、arrow.up。全部随构建打包。
