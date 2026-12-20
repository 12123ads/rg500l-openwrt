"""Decode captured MT6330 AUXADC words. No device access, requests or defaults."""
import argparse
import json
from pathlib import Path
import sys

from firmware import upgrade
from kernel.mtk import require

# t_e_data1@6c is a single 12-byte little-endian cell. Channels 5..8
# correspond to these indexes, not four interchangeable die temperatures.
FACTORS = {"chip": 1681, "vcore": 1863, "vproc": 1863, "vgpu": 1863}


def millivolts(channel, word):
    require(channel in FACTORS or channel == "batadc", "unknown channel")
    require(type(word) is int and 0 <= word <= 65535 and word & 0x8000,
            "conversion not ready")
    bits, multiplier = (15, 3) if channel == "batadc" else (12, 1)
    code = word & ((1 << bits) - 1)
    require(0 < code < (1 << bits) - 1, "saturated conversion")
    return (code * 1800 * multiplier) >> bits


def temperature(channel, mv, efuse):
    require(channel in FACTORS and type(mv) is int and 0 < mv < 1800,
            "invalid thermal input")
    require(type(efuse) is bytes and len(efuse) == 12 and efuse[1] & 0x40,
            "temperature calibration absent or disabled")
    golden = efuse[1] & 63
    require(38 <= golden <= 60, "unqualified calibration temperature")
    offset = 3 + 2 * tuple(FACTORS).index(channel)
    vts = efuse[offset] | ((efuse[offset + 1] & 31) << 8)
    reference_mv = (vts * 1800) >> 12
    require(0 < reference_mv and vts < 4095, "invalid channel calibration")
    slope = (efuse[2] >> 1) & 63 if efuse[2] & 1 else 0
    if efuse[2] & 0x80:
        slope = -slope
    factor = FACTORS[channel]
    # Preserve both integer divisions. The intercept uses ten times the
    # signed slope, while the live sample uses the unscaled slope.
    baseline = reference_mv * 1000000 // (factor + 10 * slope)
    result = golden * 500 + baseline - mv * 1000000 // (factor + slope)
    require(-40000 <= result <= 150000, "out-of-range temperature")
    return result


def decode(data, efuse=None):
    require(type(data) is dict and data and set(data) <= {*FACTORS, "batadc"},
            "expected named raw sample words")
    result = {}
    for name, word in data.items():
        mv = millivolts(name, word)
        if name == "batadc":
            require(2500 <= mv <= 5400, "battery input out of range")
            result["batadc_mv"] = mv
        else:
            key = "pmic_mc" if name == "chip" else "pmic_" + name + "_mc"
            result[key] = temperature(name, mv, efuse)
    return result


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate sample channel")
    return dict(pairs)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--efuse", type=Path, help="same-board t_e_data1@6c binary cell, 12 bytes")
    args = parser.parse_args(argv)
    try:
        cell = upgrade.read(args.efuse.absolute(), 12) if args.efuse else None
        raw = sys.stdin.buffer.read(1025)
        require(len(raw) <= 1024, "oversized ADC record")
        print(json.dumps(decode(json.loads(raw, object_pairs_hook=unique), cell), sort_keys=True))
    except (ValueError, OSError) as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
