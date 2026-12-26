# 在电脑上做双向 QEMU 验收

`make firmware-qemu FW_JOBS=8` 用本地回环检查 SSH、LuCI 登录、UCI 和无效镜像拒绝；虚拟 NAND 另需 qemu-arm、qemu-aarch64、qemu-system-aarch64、Clang、LLD 和 fdtput。离线单元校验用 `make test`（[tests/](../tests/)）。

准备两个不同批次、序号递增的 v2 文件，设置 OLD_OTA、OTA 与独立保存的 OLD_PIN、PIN；源版本非系统分区须对应同机快照。PRELOADER 指向同机 AB256 的 228500 字节 GFH 程序，脚本核对摘要后只在用户态 QEMU 运行选槽逻辑。路径用无符号链接的绝对路径，LAB 须是 `work/firmware/` 下尚不存在的目录。

```sh
make firmware-sim OLD_OTA="$OLD_OTA" OLD_PIN="$OLD_PIN" OTA="$OTA" PIN="$PIN" \
    PUBLIC="$PUBLIC_KEY" BACKUP="$BACKUP" PRELOADER="$PRELOADER" LAB="$LAB" FW_JOBS=8
```

首次运行会在 `work/firmware/sim/ab256` 构建模拟内核（换内核用 SIM_KERNEL 指向 `work/firmware/` 内新目录）。检查 LAB 的 `result.json` 和 from-a、from-b 启动回执：每个方向须通过原生 sysupgrade 验包和保留配置升级，核对目标槽主机名、S99 镜像、16 分区内容及四份控制记录。模拟不验证物理 NAND、上电时序、USB 枚举或移动网络。
