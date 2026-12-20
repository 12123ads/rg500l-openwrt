# RG500L-EU A 槽限时试用包离线验签

[双槽签名和 nandsim 演练](UPGRADE_SIM.md#签名镜像和双向-nand-演练)使用独立的 `rg500l-ab256-lab-v1` 格式，限隔离环境。以下旧试用包不能用于现行常驻 A 或 B。

序号 7 的私有构建及验证见[双槽候选](UPGRADE_SIM.md#序号-7-双槽候选)，不能交给本文的验包器或旧安装器。

**本文仅适用于旧双槽试用包的主机离线验签，不适用于序号 15。** 后续 v2 CLI 升级已实测，LuCI 刷写未开放。EL2 排查已停止，不重放本文旧版命令。[现状](../README.md) · [停止要求](EL2_FAILURE.md)

此格式只接受 MT6890、1 GiB NAND、AB256 的 **A 槽限时试用镜像**。包内系统使用 RAM overlay，保留约 300 秒的回退计时器。验包成功仅说明签名、内容和当前构建匹配。它不能确认常驻、启用设备写入，或证明 B 槽和独立恢复通道可用。不要把这个包交给[旧双槽同根卷升级](INSTALL.md#从原-b-升级)、首次安装工具、LuCI 或 sysupgrade。

## 在构建主机上使用

在仓库根目录运行，使用 Linux、Python 3.11+、cryptography、dtc、fdtget 和 `work/firmware/openwrt/staging_dir/host/bin/` 中的 usign、unsquashfs4。需要 Linux memfd 和 /proc/self/fd。两条命令都依赖可信且与镜像配套的本地构建。保留以下材料，运行期间不要重新构建。

- 原生 OpenWrt 构建树里由 `firmware/board.sh` 准备的 DTS 和包含文件。
- `work/firmware/installed-kernel/` 下的 `arch/arm64/boot/Image`、`usr/initramfs_inc_data` 和 `work/firmware/early/init`。
- 本仓库的试用计时脚本、禁写脚本和 MTK 公钥指纹。

封装时另需来自同一次构建的 `work/firmware/install/`，仅含三件套和 `SHA256SUMS`。这份目录本身不具备升级包的发布签名。用独立保管的 usign 发布密钥签名，通过可信渠道取得并核对公钥。将 `RELEASE_SECRET` 和 `RELEASE_PUBLIC` 设为密钥文件路径。私钥只交给 usign 签名，验包仅需公钥。没有默认密钥，也不会从包内选择公钥。

```sh
python3 -B -m firmware.upgrade pack \
  --input work/firmware/install \
  --secret-key "$RELEASE_SECRET" --public-key "$RELEASE_PUBLIC" \
  work/firmware/trial-a.tar

python3 -B -m firmware.upgrade verify \
  --public-key "$RELEASE_PUBLIC" work/firmware/trial-a.tar
```

成功时输出 JSON 清单，失败时返回非零。输出文件必须不存在，父目录必须已存在。文件路径不允许含符号链接或 `..`，输入须为无硬链接的普通文件。封装会复验发布签名，再以仅属主可读写的权限创建包。验包不解包到磁盘、不执行包内代码、不访问设备。请私下保管生成物，根卷可能包含本机凭据和厂商组件，签名不提供加密或再分发授权。

## 格式与校验边界

外层是固定的无压缩 USTAR，依次为 `manifest.json`、`manifest.sig`、`boot-verified.img`、`root_ro.sig`、`rootfs.ubi`。普通文件头的 uid、gid、mtime 均为 0，权限 0644，按 512 字节补零，结尾恰好两个零块。逐字节检查文件头、填充和结束位置。拒绝路径别名、重复、链接、扩展头、重排、额外内容、截断和超限。清单最多 4096 字节，签名最多 256 字节，三件套按 32 MiB、1 MiB、256 MiB 限制，boot 必须严格小于分区容量。

- usign 签署清单的原始字节。清单采用键排序的紧凑 JSON 和一个末尾换行。校验方用实际内容、固定格式 `rg500l-upgrade-v1`、板名 `cyber,rg500l-eu-aa`、目标 `mediatek/mt6890`、布局 `AB256`、兼容版本 `1.0`、槽位 `a` 和模式 `trial` 重建清单，逐字节比较。每项包含 MTD 编号、分区名、偏移、容量、实际长度与 SHA-256。
- 版本固定为 `firmware/board.sh` 对应的 OpenWrt SNAPSHOT 修订号 `r39359-16caa1fe55`。在已验签的 SquashFS 中核对 `/etc/openwrt_version` 和 `/etc/openwrt_release`，检查 `/etc/rg500l-trial`、试用计时器和禁用通用升级的脚本。没有外部版本覆盖选项。兼容版本只描述此包的检查规则。修订号不区分同一源码上的多次构建，也不提供防重放或防降级计数。
- 发布签名之外，独立验证 MTK boot 和根卷签名、Android v2 头、设备树、内核、UBI 新卷布局和 SquashFS 填充。核对当前内核包含配套 initramfs，且其中的早期 init 绑定完整只读卷的 SHA-256。常驻候选、B 槽和首次安装格式都会被拒绝。
- 相同三件套和同一 usign 密钥生成字节相同的包。可复现范围从已签名三件套开始，重新生成 MTK RSA-PSS 签名会改变输入。现有 MTK 测试信任仅供本机验证，正式发布仍需确认信任链、分发条件和恢复能力。

## 离线测试

```sh
python3 -B -m unittest -v tests.test_upgrade
```

测试在 `work/firmware/` 下创建独立临时目录，生成一次性 usign 密钥。容器测试隔离 MTK 校验，SquashFS 故障测试还需 mksquashfs4。存在本机已签名三件套时，另跑真实 CLI 和重新签名的损坏镜像测试。缺失工具或本地样本时注意查看跳过项。测试不调用设备接口，也不生成 MTK 签名。
