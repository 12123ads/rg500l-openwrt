"""Convert bench resistance samples using the four RG500L board NTC tables."""
import argparse
from bisect import bisect_left
from pathlib import Path
import subprocess
import tempfile

from kernel.mtk import require
from firmware import TOP, WORK

ZONES = ("soc_dram_ntc", "nrpa_ntc", "ltepa_ntc", "rf_ntc")


def table(channel):
    require(type(channel) is int and 1 <= channel <= 4, "unknown NTC input")
    return _tables([channel])[0]


def _tables(channels):
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        dtb = Path(tmp) / "board.dtb"
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", dtb,
                        TOP / "kernel/rg500l.dts"], check=True)

        def value(path, prop, kind="i"):
            return subprocess.check_output(["fdtget", "-t", kind, dtb, path, prop], text=True).strip()

        provider = value("/spmi@10026000/mt6330/pmic_auxadc", "phandle")
        return [_lookup(channel, provider, value) for channel in channels]


def _lookup(channel, provider, value):
    node = "/thermal-ntc" + str(channel)
    require(value(node, "compatible", "s") == "mediatek,mt6880-board-ntc",
            "wrong NTC binding")
    require(value(node, "pmic_auxadc") == provider, "wrong MT6330 AUXADC provider")
    require(value(node, "reg").split() == ["0", str(0x1001c0d4 + 4 * (channel - 1)), "0", "4"],
            "wrong TIA channel address")
    require(value("/thermal-zones/" + ZONES[channel - 1], "thermal-sensors") ==
            value(node, "phandle"), "wrong thermal zone")
    words = [int(v) for v in value(node, "temperature-lookup-table").split()]
    require(len(words) >= 4 and len(words) % 2 == 0, "incomplete lookup table")
    readings = list(zip(words[1::2], words[::2]))
    require(all(hi > lo > 0 and cold < hot for (hi, cold), (lo, hot) in
                zip(readings, readings[1:])), "non-monotonic NTC table")
    return readings[::-1]


def tia_resistance(word, calibration):
    """Decode an MT6880 TIA sample with simultaneous MT6330 calibration bytes."""
    require(type(word) is int and 0 <= word < (1 << 32) and word & (1 << 15),
            "missing valid TIA conversion")
    selector = (word >> 16) & 3
    require(selector < 3, "unknown TIA resistor selection")
    require(isinstance(calibration, (list, tuple, bytes)) and len(calibration) == 3
            and all(type(v) is int and 0 <= v <= 255 for v in calibration)
            and set(calibration) not in ({0}, {255}), "missing or invalid MT6330 calibration")
    # MT6330 0x11f8, 0x11d2, 0x11d4 in that order. The reference firmware
    # also notifies SSPM. Only process captures from an already initialized board.
    trim, low, high = calibration
    aux_mv = 1840 + ((trim >> 1) & 63)
    rbuf = 1000000 + ((high << 8) | low) * 10
    nominal = (100000, 30000, 400000)[selector]
    pull_ohms = nominal * rbuf // (nominal + rbuf)
    pull_mv = (rbuf + nominal // 2) * aux_mv // (nominal + rbuf)
    measured_mv = 1900 - (((word & 0x7fff) * 1000) >> 14)
    require(0 < measured_mv < pull_mv, "open or shorted sensor")
    return measured_mv * pull_ohms // (pull_mv - measured_mv)


def temperature(readings, ohms):
    require(type(ohms) is int and readings[0][0] <= ohms <= readings[-1][0],
            "short, open or sample outside calibrated table")
    i = bisect_left(readings, (ohms,))
    high, cold = readings[i]
    if high == ohms:
        return cold
    low, hot = readings[i - 1]
    return cold + ((high - ohms) * (hot - cold) + (high - low) // 2) // (high - low)


def snapshot(words, calibration):
    """One initialized board, in thermal-ntc1..4 order. None means no capture."""
    require(len(words) == len(ZONES), "expected four TIA slots")
    results = {}
    for zone, lut, word in zip(ZONES, _tables(range(1, 5)), words):
        try:
            require(word is not None, "no sample")
            ohms = tia_resistance(word, calibration)
            results[zone] = (ohms, temperature(lut, ohms))
        except ValueError as exc:
            results[zone] = str(exc)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("channel", type=int, nargs="?", choices=range(1, 5))
    readings = parser.add_mutually_exclusive_group(required=True)
    readings.add_argument("ohms", type=int, nargs="?", help="measured resistance in ohms")
    readings.add_argument("--tia", type=lambda s: int(s, 0), nargs=4,
                          metavar=("WORD", "TRIM", "R_LOW", "R_HIGH"),
                          help="TIA word plus calibrated MT6330 inputs from one board")
    readings.add_argument("--snapshot", nargs=7,
                          metavar=("TIA1", "TIA2", "TIA3", "TIA4", "TRIM", "R_LOW", "R_HIGH"),
                          help="same-board TIA words (- if missing) then ntc_trim sysfs values")
    args = parser.parse_args()
    try:
        if args.snapshot is not None:
            require(args.channel is None, "snapshot covers all channels")
            words = [None if s == "-" else int(s, 0) for s in args.snapshot[:4]]
            values = snapshot(words, [int(s, 0) for s in args.snapshot[4:]])
            failed = False
            for zone, result in values.items():
                if isinstance(result, str):
                    print(f"{zone} invalid: {result}")
                    failed = True
                else:
                    ohms, temp = result
                    print(f"{zone} {temp} m°C {ohms} ohm")
            return int(failed)
        require(args.channel is not None, "expected channel")
        ohms = args.ohms if args.tia is None else tia_resistance(args.tia[0], args.tia[1:])
        temp = temperature(table(args.channel), ohms)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(f"{ZONES[args.channel-1]} {temp} m°C")


if __name__ == "__main__":
    raise SystemExit(main())
