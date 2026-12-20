# RG500L 本地健康预检

**历史工具说明，不是现机验收结论。** 当前 EL2 稳定性实测失败，排查已停止；不要因本文包含只读探针就自动连接设备。[停止要求](EL2_FAILURE.md) · [最后确认状态](../ROADMAP.md#当前基线和写入保护)

在电脑上从仓库根目录运行。探针只读，不更改网络、闪存、启动计数或确认标志。试用计时器仍会重启设备。不要把结果接到自动确认脚本。

下列密钥登录及候选包核对只适用于旧双槽试用环境。旧版 USB 密码登录观测见[历史工具入口](SOAK.md#usb-密码登录观测)，不代表序号 15 的登录验收。
## 采样

先通过可信渠道核对本次启动的 SSH 主机公钥，将管理 IP 对应的记录保存到独立的 known_hosts。试用版使用内存写层，重启后主机密钥可能变化。不要把首次连接自动接受的密钥当作独立验证。使用已经加载管理员密钥的 ssh-agent。

```sh
python3 -B -m firmware.health --host 192.168.77.1 \
  --known-hosts private/firmware/known_hosts \
  --candidate work/firmware/install
```

可用 `--bind` 指定电脑侧管理网卡。默认只采一次，连续观察可加 `--samples 3 --interval 30`。间隔允许 15 到 60 秒，样本数为 1 到 120。每次带候选包采样都要读取设备的启动分区、根签名分区和只读逻辑卷，需预留时间。省略 `--candidate` 只做状态检查，签名状态为 `unverified`。

## 读结果

- `latest.verified_readonly_trial` 表示本地安装包通过签验，设备摘要、平台、关键分区布局、只读挂载和 ECC 检查均匹配。它不保证网络可用。另查 `latest.checks`、`latest.modem` 和 `latest.network`。
- `latest.storage` 识别两种 fstools 挂载栈：传统 `/rom` 形式（`overlay ... lowerdir=/rom`）和当前实测形式（`overlayfs:/overlay / overlay ... lowerdir=/,upperdir=/overlay/upper,workdir=/overlay/work,uuid=on,xino=off`）。两者都要求 `/rom` 是已验证的 SquashFS、写层只落在 `rootfs_data`，`uuid`/`xino` 不参与持久性判定。
- `latest.storage` 为 `ubifs_trial` 表示带试用标志的可写 UBIFS 限时试用：挂载栈和写层合法，但始终计入 `persistent_root`，不会成为 `resident_candidate`；`ram_trial` 和 `readonly_trial` 同样不算常驻。
- `resident_candidate` 需要同一次开机、至少三个连续有效样本、主机时间和设备运行时间都覆盖至少 60 秒。还须验证签名、UBIFS 写层、分区保护、管理和防火墙、硬件看门狗、基带自检等条件。无卡和运营商未注册会单列。窗口内失败会留在 `blockers`。
- 返回 1 表示常驻条件未满足。只读试用和 `ubifs_trial` 出现 `persistent_root`、单次采样出现 `short_window` 都符合预期。参数或本地预检异常返回 2。返回 0 仅供人工复核，仍需确认恢复能力和配置保持。[长稳观测](SOAK.md)按需使用。

此处的多次采样仅供观测。专用[常驻候选](INSTALL.md#a-槽常驻)沿用带试用标志的签名根卷，由 `firmware.resident` 结合本地签验、启动信息、四份控制记录和同机分区权限区分 `resident_pending` 与 `resident_confirmed`。本机首版缺少启动状态文件时，按[首版复核条件](INSTALL.md#本机已验收的首版)单独识别为 `resident_legacy`。不要用 `resident_candidate` 代替人工确认或重启验收。

离线测试运行 `python3 -B -m unittest tests.test_health`。
