"""python3 -B -m firmware.cooling < records

Use power raw frames (zone, cooler, end), optionally augmented from local
traces with 'send DEVICE REQUEST WORD RC' (decimal state, hex word with 0x,
decimal send_throttle_msg return or ?). One transition per device per frame.
Include both MUTT zones for shared-state checks. Power raw includes both
PA zones when exposed. Only the reference default TX table is checked. No modem ACK is
implied by a successful CCCI return or by the driver's cached cur_state.
"""
import sys

# mt6890.dtsi trip 0 -> device, PA id, map ceiling, driver max_state
MAP = {
    "md_5g": (105000, "mutt-pa1", 0, 6, 8),
    "md_4g": (105000, "mutt-pa2", 1, 6, 8),
    "nrpa_ntc": (90000, "tx-pwr-pa2", 1, 3, 3),
    "ltepa_ntc": (90000, "tx-pwr-pa1", 0, 3, 3),
}
CRITICAL = {"md_rf": 117000, "rf_ntc": 105000}
DEVICES = {row[1] for row in MAP.values()}
MUTT_PEER = {"md_5g": "md_4g", "md_4g": "md_5g"}


def number(value):
    if value == "?":
        return None
    return int(value, 10)


def check_word(device, pa, request, word):
    # 6.18.55 mt6297 match 0xb38068 -> 0xb38138, level conversion
    # 0x7381c4, send 0x7384e8. TX 0x7389e0 uses table at 0xb38158.
    if device.startswith("mutt-"):
        expected = 0x103 if not request else (pa << 24) | ((request - 1) << 16) | 3
    else:
        expected = ((0, 4, 6, 8)[request] << 24) | (0x4000a if pa else 0x3000a)
    return word == expected


def frames(lines):
    zones, coolers, sends = {}, {}, {}
    pending = False
    for line in lines:
        fields = line.split()
        if not fields:
            continue
        if fields == ["end"]:
            if not zones:
                raise ValueError("missing thermal samples")
            yield zones, coolers, sends
            zones, coolers, sends = {}, {}, {}
            pending = False
            continue
        pending = True
        kind = fields[0]
        if kind in ("policy", "idle"):
            continue
        if len(fields) != 5 or kind not in ("zone", "cooler", "send"):
            raise ValueError("invalid record")
        _, key, a, b, c = fields
        if kind == "send":
            if key not in DEVICES or key in sends:
                raise ValueError("unmapped or duplicate send")
            sends[key] = number(a), int(b, 0), number(c)
        elif kind == "zone":
            if key in zones or key not in MAP and key not in CRITICAL and key != "md_3g":
                raise ValueError("unknown or duplicate zone")
            zones[key] = number(a), number(b), number(c)
        else:
            if key in coolers or key not in MAP or MAP[key][1] != a:
                raise ValueError("unmapped or duplicate cooler")
            coolers[key] = number(b), number(c)
    if pending:
        raise ValueError("missing end")


def replay(lines):
    hot, failed, previous = {}, set(), {}
    count = 0
    for count, (zones, coolers, sends) in enumerate(frames(lines), 1):
        if coolers.keys() - zones.keys():
            raise ValueError("orphan cooler")
        hot = {z: state for z, state in hot.items() if z in zones}
        current = {}
        for z, (temp, trip, hyst) in zones.items():
            if temp is None or not -273150 < temp < 2147483647:
                print(count, z, "invalid-sample")
                hot.pop(z, None)
                continue
            if z == "md_3g":
                print(count, z, "no-trip")
                continue
            if trip != (MAP[z][0] if z in MAP else CRITICAL[z]) or hyst != 2000:
                print(count, z, "trip-mismatch")
                hot.pop(z, None)
                continue
            before = hot.get(z)
            if temp >= trip:
                hot[z] = True
            elif temp < trip - hyst:
                hot[z] = False
            if z not in hot:
                print(count, z, "hysteresis-unknown")
                continue
            active = hot[z]
            event = ("enter" if active else "exit") if before is not None and before != active else (
                "above-trip" if active else "below-trip")
            if z in CRITICAL:
                print(count, z, event, "critical-only")
                continue
            _, device, pa, limit, maximum = MAP[z]
            state, top = coolers.get(z, (None, None))
            if z.endswith("_ntc") and temp >= 105000:
                print(count, z, "critical")
            if top != maximum or state is None or not 0 <= state <= limit:
                print(count, z, event, "feedback-unavailable")
                continue
            current[device] = state
            status = "cached-active" if state else "cached-idle"
            if active != bool(state):
                status = "no-throttle-observed" if active else "release-unobserved"
            print(count, z, event, device, status)
        for z, (_, device, pa, limit, _) in MAP.items():
            if device not in sends:
                if device in failed:
                    print(count, device, "recovery-pending")
                continue
            request, word, rc = sends[device]
            state = current.get(device)
            old = previous.get(device)
            if request is None or not 0 <= request <= limit or not check_word(device, pa, request, word):
                result = "command-mismatch"
            elif rc != 0:
                result = "return-unknown" if rc is None else f"send-error={rc}"
                if old is not None and state is not None and state != old:
                    result += " cache-changed"
            elif state is None or state != request or bool(request) != hot[z]:
                result = "feedback-mismatch"
            elif z in MUTT_PEER and (
                (peer := MAP[MUTT_PEER[z]][1]) in sends
                or peer in failed or peer not in current
                or bool(current[peer]) != hot[MUTT_PEER[z]]
                or current[peer] > request
                or request and current[peer] == request
            ):
                result = "shared-mutt-unverified"
            elif old == request:
                result = "unchanged-cache"
            else:
                result = "send-ok cache-matched"
                if device in failed:
                    result += " communication-recovered"
                    failed.remove(device)
            if rc != 0:
                failed.add(device)
            print(count, device, result)
        previous = current
    if not count:
        raise ValueError("empty replay")


if __name__ == "__main__":
    try:
        replay(sys.stdin)
    except ValueError as error:
        sys.exit(f"cooling: {error}")
