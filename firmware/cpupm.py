"""Offline MT6890 CPU power checks. No device access or driver activation."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

from kernel.mtk import require


STATES = {
    "cpuoff_l": (0x10001, 50, 100, 1600),
    "clusteroff_l": (0x1010001, 100, 250, 2100),
    "mcusysoff": (0x1010002, 300, 1200, 2600),
}
NAMES = ("WFI", *STATES)


def check_tree(tree, dtb):
    def get(node, prop, kind="x", default=None):
        args = ["fdtget", "-t", kind]
        if default is not None:
            args.extend(["-d", default])
        value = subprocess.check_output([*args, str(dtb.resolve()), node, prop],
                                        text=True).strip()
        return tuple(int(x, 16) for x in value.split()) if kind == "x" else value

    def enabled(node):
        require(get(node, "status", "s", "okay") in ("ok", "okay"), node + " disabled")

    def check(node, **props):
        enabled(node)
        for key, expected in props.items():
            value = get(node, key, "s" if isinstance(expected, str) else "x")
            require(value == expected, f"{node} {key}: {value}")

    def handle(node):
        value = get(node, "phandle")
        require(len(value) == 1 and 0 < value[0] < 0xffffffff, node + " phandle")
        return value[0]

    controller = "/performance-controller@0011bc00"
    check(controller, compatible="mediatek,cpufreq-hw", reg=(0, 0x11bc10, 0, 0x120),
          **{"#performance-domain-cells": (1,)})
    domain = (handle(controller), 0)
    check("/psci", compatible="arm,psci-0.2", method="smc")
    check("/cpus/idle-states", **{"entry-method": "arm,psci"})
    ids = []
    for name, (param, entry, exit_us, residency) in STATES.items():
        node = "/cpus/idle-states/" + name
        check(node, compatible="arm,idle-state", **{
            "arm,psci-suspend-param": (param,), "local-timer-stop": (),
            "entry-latency-us": (entry,), "exit-latency-us": (exit_us,),
            "min-residency-us": (residency,)})
        ids.append(handle(node))
    require(len(set([*ids, domain[0]])) == 4, "duplicate phandle")
    cpus = subprocess.check_output(["fdtget", "-l", str(dtb.resolve()), "/cpus"],
                                   text=True).splitlines()
    nodes = [n for n in cpus if n.startswith("cpu@")]
    require(len(nodes) == 4, "expected four CPUs")
    for cpu, node in enumerate(sorted(nodes)):
        check("/cpus/" + node, device_type="cpu", reg=(cpu << 8,), **{
            "enable-method": "psci", "performance-domains": domain,
            "cpu-idle-states": tuple(ids)})

    config = (tree / ".config").read_text()
    options = {}
    for key in ("CPU_FREQ", "ARM_MEDIATEK_CPUFREQ_HW", "CPU_IDLE", "ARM_PSCI_FW",
                "ARM_PSCI_CPUIDLE", "PM_SLEEP", "SUSPEND"):
        match = re.findall(rf"^CONFIG_{key}=([ymn])$|^# CONFIG_{key} is not set$", config, re.M)
        require(len(match) <= 1, "duplicate CONFIG_" + key)
        options[key] = (match[0] or "n") if match else "unknown"
    require(options["CPU_FREQ"] == options["CPU_IDLE"] == options["ARM_PSCI_FW"] == "y",
            "CPU_FREQ, CPU_IDLE and ARM_PSCI_FW required")
    require(options["ARM_MEDIATEK_CPUFREQ_HW"] == "n", "hardware CPUFreq must be disabled")
    return {"config": options, "shared_domain": 0, "psci_states": list(STATES)}


def table(values):
    require(1 <= len(values) <= 32 and all(0 < v <= 4095000 and v % 1000 == 0
                                          for v in values), "invalid LUT frequency")
    require(all(a > b for a, b in zip(values, values[1:])), "expected descending LUT")
    return values


def registers(data):
    require(len(data) == 0x120, "expected 0x120 bytes from 0x11bc10")

    def word(offset):
        return int.from_bytes(data[offset:offset + 4], "little")

    return _frequency((word(offset) for offset in range(0, 0x80, 4)),
                      word(0x84), word(0x88), word(0x8c), word(0x110))


def snapshot(data):
    fields = data.split()
    require(len(fields) == 36 and all(re.fullmatch(rb"[0-9]{1,10}", f) for f in fields),
            "expected 32 LUT entries, enable, index, status and latency")
    words = [int(f) for f in fields]
    require(max(words) <= 0xffffffff, "invalid 32-bit frequency word")
    return _frequency(words[:32], *words[32:])


def _frequency(lut, enabled, index, status, latency):
    values = []
    previous = 0
    for entry in lut:
        freq = (entry & 0xfff) * 1000
        if freq == previous:
            break
        values.append(freq)
        previous = freq
    table(values)
    require(index < len(values), f"invalid performance index {index}")
    require(enabled == 1, "frequency controller enable != 1")
    require(status & 1, "CPUFreq not ready")
    require(status & 2, "SVS not ready (driver may continue after timeout)")
    return {"table_khz": values, "index": index, "nominal_khz": values[index],
            "status": status, "latency_raw_us": latency}


def ceiling(values, limit):
    return next((v for v in values if v <= limit), None)


def simulate_limit(values, limit, baseline):
    """Model a constant maximum request with a temporary additional cap."""
    require(values, "limit simulation requires a validated frequency table")
    before = ceiling(values, baseline)
    limited = ceiling(values, min(limit, baseline))
    require(limited is not None and limited < before, "limit must remove an available step")
    return {"requested_limit_khz": limit, "baseline_limit_khz": baseline,
            "before_khz": before, "limited_khz": limited,
            "released_khz": ceiling(values, baseline)}


def replay(lines, expected=None):
    previous = {}
    current = {}
    frames = []
    policy = None
    for line in lines:
        fields = line.split()
        require(fields, "empty record")
        if fields[0] == "policy":
            require(policy is None, "missing end")
            policy = {}
            parts = [p.strip() for p in line.split("|")]
            if parts == ["policy ?", "?", "?", "?"]:
                continue
            require(len(parts) == 4 and parts[0] == "policy 0 1 2 3", "invalid shared policy")
            require(all(re.fullmatch(r"[0-9]{1,10}", x)
                        for x in [*parts[1].split(), *parts[2:]]), "invalid policy number")
            values = table([int(x) for x in parts[1].split()])
            if expected is None:
                expected = values
            require(values == expected, "frequency table mismatch")
            freq, limit = map(int, parts[2:])
            require(freq in values and freq <= limit <= values[0], "invalid current frequency or limit")
            policy = {"table_khz": values, "current_khz": freq, "limit_khz": limit,
                      "ceiling_khz": ceiling(values, limit)}
            continue
        require(policy is not None, "missing policy record")
        if fields[0] == "idle":
            require(len(fields) == 5, "invalid idle record")
            _, path, name, usage, time = fields
            match = re.fullmatch(r"cpu([0-3])/cpuidle/state([0-3])", path)
            require(match and name == NAMES[int(match[2])] and path not in current,
                    "invalid idle state " + path)
            require(all(re.fullmatch(r"[0-9]{1,20}", v) and int(v) < 1 << 64
                        for v in (usage, time)), "invalid idle counters")
            current[path] = (int(usage), int(time))
        elif fields == ["end"]:
            wfi_only = current.keys() == {f"cpu{i}/cpuidle/state0" for i in range(4)}
            require(not current or wfi_only or len(current) == 16, "incomplete idle states")
            require(not frames or previous.keys() == current.keys(), "idle state set changed")
            if frames:
                prior = frames[-1]["policy"]
                require(bool(prior) == bool(policy), "policy availability changed")
                if policy:
                    policy["current_changed"] = policy["current_khz"] != prior["current_khz"]
                    policy["fell_under_new_cap"] = prior["current_khz"] > policy["ceiling_khz"]
                    policy["rose_above_prior_cap"] = policy["current_khz"] > prior["ceiling_khz"]
            deltas = {}
            for key, (count, duration) in current.items():
                if key in previous:
                    old, start = previous[key]
                    require(count >= old and duration >= start, "idle counters reset " + key)
                    deltas[key] = {"entries": count - old, "time_us": duration - start}
            require(policy or current, "no CPU observations")
            frames.append({"policy": policy or None, "idle_states": len(current),
                           "idle_delta": deltas,
                           "deep_residency_observed": any(
                               not path.endswith("/state0") and d["entries"] and d["time_us"]
                               for path, d in deltas.items())})
            previous, current, policy = current, {}, None
        else:
            require(fields[0] in ("zone", "cooler"), "unknown record")
    require(frames and policy is None, "empty or truncated capture")
    return frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tree", type=Path, help="kernel build directory containing .config")
    parser.add_argument("dtb", type=Path, help="compiled RG500L DTB")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--registers", type=Path, help="saved 0x120-byte LE image at 0x11bc10")
    inputs.add_argument("--snapshot", type=Path, help="saved rg500l-soc frequency_snapshot")
    parser.add_argument("--power", type=Path, help="saved power raw snapshots, each ending in end")
    parser.add_argument("--simulate-limit-khz", type=int, metavar="KHZ",
                        help="model a temporary cap at maximum demand using the saved LUT "
                             "and first policy limit if available")
    args = parser.parse_args()
    try:
        for path in (args.dtb, args.tree / ".config", args.registers, args.snapshot, args.power):
            if path is not None:
                require(path.is_file(), f"expected regular file: {path}")
        report = check_tree(args.tree, args.dtb)
        expected = None
        if args.registers or args.snapshot:
            path = args.registers or args.snapshot
            with path.open("rb") as source:
                data = source.read(513)
            require(len(data) <= 512, "oversized frequency snapshot")
            report["registers"] = registers(data) if args.registers else snapshot(data)
            expected = report["registers"]["table_khz"]
        if args.power:
            report["frames"] = replay(args.power.read_text().splitlines(), expected)
        if args.simulate_limit_khz is not None:
            first = report["frames"][0]["policy"] if args.power else None
            require(first or expected, "limit simulation requires a validated frequency table")
            values = first["table_khz"] if first else expected
            baseline = first["limit_khz"] if first else values[0]
            report["simulated_max_demand"] = simulate_limit(values, args.simulate_limit_khz, baseline)
        report["unverified"] = ["physical_frequency", "voltage", "load_response",
                                "thermal_causality", "wake_clock_watchdog_usb_modem", "energy_savings"]
        print(json.dumps(report, indent=2))
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
