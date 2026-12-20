"""离线解析 MT6880 LVTS v5。python3 -B -m firmware.lvts < snapshot.json

输入 e_data1 为 NVMEM 单元原始字节的十六进制串，edata、msr 分别为同次
采集的 11 个校准和测量寄存器整数，按传感器 ID 1..11 排列。只接受完整帧。
结果是参考公式的毫摄氏度估算，不能证明采样新鲜度或硬件已经稳定。
"""

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from struct import unpack

from firmware import upgrade


# 6.18.55 Image 0x123d820，三个 60 字节控制器项。域为 DTS reg 索引。
# 每路 EDATA/MSR 位于控制器内 0x54/0x90 + 4 * slot。
CONTROLLERS = ((1, 0x000, 4), (0, 0x000, 4), (0, 0x100, 3))
CHANNELS = sum(size for _, _, size in CONTROLLERS)


@dataclass(frozen=True)
class Calibration:
    golden_half_c: int
    count_r: tuple[int, ...]
    count_rc: tuple[int, ...]  # 每个控制器一项，对应零基索引 0、4、8


def parse_efuse(cell: bytes) -> Calibration:
    """仅接受 data1 (0x1e0, 0x24)，拒绝空白、残缺及整套回退值。"""
    if not isinstance(cell, bytes) or len(cell) != 36:
        raise ValueError("expected 36 bytes of e_data1")
    if 0xeeeeeeee in unpack("<9I", cell):
        raise ValueError("unavailable devinfo word")
    # mt6880_efuse_to_cal_data (0x7363b0)。末组只有三个 R。
    fields = unpack("<4HI4HI3H2xI", cell)
    golden = fields[4] >> 24
    r = fields[:4] + fields[5:9] + fields[10:13]
    rc = tuple(fields[i] & 0xffffff for i in (4, 9, 13))
    if golden in (0, 255) or any(v in (0, 0xffff) for v in r) or any(
        v in (0, 0xffffff) for v in rc
    ):
        raise ValueError("missing or erased LVTS calibration")
    # prepare_calibration_data (0x735c7c)，默认值表 0x123d800。
    if golden == 50 and r == (35000,) * CHANNELS and rc == (2750,) * 3:
        raise ValueError("default LVTS calibration")
    return Calibration(golden, r, rc)


def temperatures(cell: bytes, edata: list[int], msr: list[int]) -> list[int]:
    cal = parse_efuse(cell)
    for name, words in (("edata", edata), ("msr", msr)):
        if not isinstance(words, list) or len(words) != CHANNELS or any(
            type(w) is not int or not 0 <= w <= 0xffffffff for w in words
        ):
            raise ValueError(f"expected {CHANNELS} unsigned 32-bit {name} words")

    # v5 feature bit 0 已置位 (0x123d7c8)，0x736888 直接选各路 R。
    # 硬件已使用 R，不能在软件公式中重复补偿。
    result = []
    for sensor, (expected, actual, word) in enumerate(zip(cal.count_r, edata, msr), 1):
        if actual != expected:
            raise ValueError(f"sensor {sensor}: EDATA mismatch")
        raw = word & 0xffff
        # 参考机只拒绝零。额外沿用 Linux lvts_thermal.c 的 BIT(16)
        # 有效位，并保守拒绝满码，MT6880 上的状态语义仍待实测。
        if not word & (1 << 16) or raw in (0, 0xffff):
            raise ValueError(f"sensor {sensor}: invalid MSR")
        # 0x7356d8..0x7356f0，0x123d810。负乘积右移后取低 32 位。
        value = 250460 + 500 * cal.golden_half_c + ((-250460 * raw) >> 14)
        if not -40000 <= value <= 150000:
            raise ValueError(f"sensor {sensor}: outside qualified temperature range")
        result.append(value)
    return result


def unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate LVTS field")
    return fields


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--efuse", type=Path, help="same-board binary e_data1 for lvts_snapshot")
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(2049)
        if len(raw) > 2048:
            raise ValueError("oversized LVTS snapshot")
        frame = json.loads(raw, object_pairs_hook=unique)
        expected = {"edata", "msr"} if args.efuse else {"e_data1", "edata", "msr"}
        if not isinstance(frame, dict) or set(frame) != expected:
            raise ValueError("expected edata, msr and one calibration source")
        cell = (upgrade.read(args.efuse.absolute(), 36) if args.efuse
                else bytes.fromhex(frame["e_data1"]))
        values = temperatures(cell, frame["edata"], frame["msr"])
    except (OSError, TypeError, ValueError) as error:
        print(f"LVTS: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"sensor_mC": values, "max_mC": max(values)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
