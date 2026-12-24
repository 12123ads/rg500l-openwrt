# RG500L-EU 开发约定

1. 先读 [实机记录](firmware/EL2_FAILURE.md) 文首。最后观察到的启动、控制记录及证据仅在那里维护。历史启动成功位、DA 应答、短测或 QEMU 日志都不能代替新的实机回执。记录已通过的具体范围、实测失败及未验收项。
2. 开发目标为 RG500L-EU、MT6890、1 GiB NAND 的 AB256 布局，保留原厂 LK。优先使用 OpenWrt 的标准 sysupgrade、备份、UCI、netifd、procd、rpcd 和 LuCI；板级差异集中在对应扩展接口。后续功能与未闭合验收见 [规划](ROADMAP.md)。
3. 修改仓库源文件。板型和内核配置在 `firmware/target/`，OpenWrt 系统文件和应用在 `firmware/files/`、`firmware/packages/`；共享设备树、驱动和补丁在 `kernel/`。生成树在 `work/firmware/openwrt/`，不直接修改。保留生产 PPE、射频温控、CCCI 上电前重映射同步和 CCMNI 的 GRO 交付。蜂窝接口取拨号返回的 `ccmni*`，重拨不重启 LAN。
4. 构建入口及环境见 [README](README.md)。保留设备身份绑定、签名格式和独立验签、16 分区 v2 清单、写入顺序与控制记录检查。写入或同步出错即停，不自动回读目标固件分区，不重试被厂商拒绝的任务，不绕过保护。实机操作须有覆盖当前操作的明确授权，并按 [安装](firmware/INSTALL.md) 和 [恢复](firmware/RECOVERY.md) 确认前提。
5. `private/` 存放同机备份、厂商输入和签名材料，`work/` 含构建缓存及原始证据，`dist/` 含既有产物。保留这些目录，不向源码、日志或公开归档复制凭据和固件。源包规则在 [sourcekit.py](kernel/sourcekit.py)。
6. 复用已有接口和命名。Python 四空格、外部命令检查退出状态；主机脚本用 Bash，设备脚本兼容 BusyBox sh。设备瞬时状态在 `/tmp/rg500l/`，以临时文件和重命名发布。LuCI 操作进行中禁止重复提交。
7. 按改动范围运行定向离线测试；QEMU 只验其模型覆盖的行为。默认不做网口压测、循环重启、断电或长稳演练。并行工作先划清文件归属，优先使用原生子代理，最多 12 个。
