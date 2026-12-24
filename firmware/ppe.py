"""Decode one saved rg_ppe, rg_ppe_probe or rg_ppe_verify sample offline. No packet generation."""
import argparse
import json
from ipaddress import IPv6Address
import re
import sys

from kernel.mtk import require

# From the original get_hash_ipv4 for the single fixed UDP probe. No
# dependence on the driver's bucket calculation in the reported sample.
PREDICTED = 18656
REASONS = {3: "option-header", 7: "unassigned", 13: "miss", 14: "unbound", 22: "bound-to-cpu"}


def fields(line, names):
    items = line.split()
    require(len(items) == len(names), "wrong field count")
    values = {}
    for item, name in zip(items, names, strict=True):
        label, sep, value = item.partition("=")
        require(sep and label == name, "invalid or duplicate field")
        if name in ("src", "dst"):
            values[name] = str(IPv6Address(value))
            continue
        require(re.fullmatch(r"0x[0-9a-f]{1,8}|0|[1-9][0-9]{0,19}", value), "invalid counter")
        n = int(value, 0)
        if name in ("running", "failed", "rx_valid", "mib_valid", "rx", "same_bucket",
                    "ready", "same_flow", "same_flow6"):
            require(n <= 1, "bad status flag")
        if name in ("slot", "learned", "matched_slot", "rx_index", "bound_slot"):
            require(n < 32768, "out-of-range table slot")
        if name in ("ib1", "ib2", "rxd4", "last_drop_rxd4", "other_rxd4"):
            require(n < 2**32, "invalid hardware word")
        require(n < 2**64, "counter overflow")
        values[name] = n
    return values


def decode(word):
    reason = (word >> 14) & 31
    source = (word >> 19) & 15
    index = (word & 0x3fff) | ((word >> 15) & 0x4000)
    return dict(reason=REASONS.get(reason, f"0x{reason:02x}"), source=source, index=index)


def descriptor(values):
    word = values["rxd4"]
    decoded = decode(word)
    source, index = decoded["source"], decoded["index"]
    reason = (word >> 14) & 31
    require(values["reason"] == reason and values["rx_index"] == index and
            values.get("sport", source) == source, "inconsistent RXD4 fields")
    return decoded


def translation(line):
    """No proof from a cumulative counter or a CPU return alone."""
    names = ["bound_slot", "rx", "translated", "rxd4", "mib_valid", "before", "packets", "discarded"]
    prebound = " prebind_vid=" in line
    if prebound:
        names.append("prebind_vid")
        if " rx_vid=" in line:
            names.append("rx_vid")
    v = fields(line, names)
    require(v["translated"] <= 1, "invalid translation flag")
    if prebound:
        require(v["prebind_vid"] == 7 and v["bound_slot"] == PREDICTED, "wrong static probe or way")
        require(("rx_vid" in v) == bool(v["translated"]) and v.get("rx_vid", 0) in (0, 7),
                "inconsistent translated frame layout")
    require(max(v["before"], v["packets"]) < 2**40 and
            (v["mib_valid"] or not v["packets"]), "invalid translation counters")
    if v["rx"]:
        rx = v["return"] = decode(v["rxd4"])
        require(not v["translated"] or
                (rx["reason"] == "bound-to-cpu" and rx["index"] == v["bound_slot"]
                 and rx["source"] in (0, 5)), "inconsistent bound return")
    else:
        require(not v["translated"] and not v["rxd4"], "missing translation return")
    if v["mib_valid"]:
        v["delta"] = (v["packets"] - v["before"]) % 2**40
    if v["discarded"]:
        status = "ambiguous"
    elif not v["rx"]:
        status = "no-return"
    elif not v["translated"]:
        status = "translation-mismatch"
    elif v.get("delta") != 1:
        status = "counter-unconfirmed"
    elif prebound:
        status = "static-snat-tag-preserved" if v["rx_vid"] else "static-snat-tag-stripped"
    else:
        status = "fixed-snat-verified"
    return dict(v, result=status)


def learning(line):
    names = ["predicted", "occupied", "matches", "rx"]
    if " rx=1 " in line:
        names += ["rxd4", "reason", "rx_index"]
    if " matches=1 " in line:
        names += ["learned", "same_bucket", "ib1", "ib2"]
    if " tx_vid=" in line:
        names += ["tx_vid", "discarded"]
        if " other_vid=" in line:
            names += ["other_vid", "other_rxd4"]
    v = fields(line, names)
    require(v["predicted"] == PREDICTED and v["matches"] <= v["occupied"] <= 32768,
            "unexpected probe or entry count")
    report = dict(predicted=PREDICTED, matches=v["matches"], occupied=v["occupied"])
    if "tx_vid" in v:
        require(v["tx_vid"] in (0, 7), "unknown fixed probe VLAN")
        report.update(tx_vid=v["tx_vid"], discarded=v["discarded"])
        if "other_vid" in v:
            other = decode(v["other_rxd4"])
            require(v["discarded"] and v["other_vid"] in (0, 7) and
                    v["other_vid"] != v["tx_vid"] and other["source"] in (0, 5),
                    "inconsistent alternate frame")
            report.update(other_vid=v["other_vid"], other_return=other)
    if v["rx"]:
        report["return"] = descriptor(v)
        if "tx_vid" in v:
            require(report["return"]["source"] in (0, 5), "unexpected fixed probe source")
    if v["matches"] == 1:
        same = v["learned"] // 4 == PREDICTED // 4
        require(v["ib1"] & 0x7e000000 == 0x50000000 and same == v["same_bucket"],
                "not a matching unbound UDP entry")
        report.update(learned=v["learned"], result="same-bucket" if same else "different-bucket")
    else:
        report["result"] = "ambiguous" if v["matches"] else "not-observed"
    if v.get("discarded"):
        report["result"] = "ambiguous"
    return report


def snapshot(text):
    lines = text.strip().splitlines()
    require(0 < len(lines) <= 6, "expected one sysfs snapshot")
    if len(lines) == 1:
        if lines[0].startswith("bound_slot="):
            return translation(lines[0])
        return learning(lines[0])
    header = ["running", "returned", "discarded", "collisions"]
    modern = " bridge_submitted=" in lines[0]
    if modern:
        header.append("bridge_submitted")
        if " same_flow=" in lines[0]:
            header.append("same_flow")
    directions = ("up", "down")
    if " same_flow6=" in lines[0]:
        header.append("same_flow6")
        directions += ("up6", "down6")
    result = fields(lines[0], header)
    if modern and result["discarded"]:
        result.update(fields(lines.pop(1), ["last_drop_rxd4"]))
    require(len(lines) == len(directions) + 1, "expected one record per direction")
    for direction, line in zip(directions, lines[1:], strict=True):
        label, _, raw = line.partition(" ")
        require(label == direction, "wrong direction")
        names = ["submitted", "misses", "failed", "slot", "mib_valid", "packets"]
        if modern:
            names += ["fallback", "rx_valid"]
            if " flow_packets=" in line:
                names += ["flow_packets", "before", "translated", "ready"]
                if direction.endswith("6"):
                    names += ["proto", "src", "src_port", "dst", "dst_port", "probe_hlim", "return_hlim"]
            if " rx_valid=1 " in line:
                names += ["rxd4", "reason", "sport", "rx_index", "matched_slot"]
        v = fields(raw, names)
        require(v["misses"] <= v.get("fallback", v["submitted"]) <= v["submitted"] and
                v["packets"] < 2**40 and (not v["packets"] or v["mib_valid"]),
                "inconsistent hardware counters")
        if v.get("rx_valid"):
            v["return"] = descriptor(v)
        if "flow_packets" in v:
            require(0 < v["flow_packets"] <= v["submitted"] and v["before"] < 2**40 and
                    v["translated"] <= v["flow_packets"] and
                    (not v["translated"] if direction.startswith("down") else
                     v["translated"] <= result["returned"]), "inconsistent per-flow counters")
            if direction.endswith("6"):
                require(v["proto"] in (6, 17) and max(v["src_port"], v["dst_port"]) <= 65535
                        and 1 < v["probe_hlim"] <= 255 and v["return_hlim"] <= 255,
                        "invalid IPv6 flow fields")
            if v["mib_valid"]:
                v["delta"] = (v["packets"] - v["before"]) % 2**40
        if not result["running"]:
            status = "stopped"
        elif not v["submitted"]:
            status = "not-submitted"
        elif v["failed"] or ("flow_packets" not in v and (v.get("fallback") or v["misses"])):
            status = "software-fallback"
        elif not v["mib_valid"]:
            status = "counter-unavailable"
        elif "flow_packets" in v:
            if not v["ready"]:
                status = "probe-pending"
            elif result["discarded"] or not (0 < v["delta"] <= v["flow_packets"]):
                status = "counter-unconfirmed"
            elif direction.startswith("up") and not v["translated"]:
                status = "missing-translation"
            elif direction == "up6" and v["probe_hlim"] != v["return_hlim"] + 1:
                status = "hop-limit-mismatch"
            else:
                status = "flow-counter-advanced"
        else:
            status = "counter-nonzero" if v["packets"] else "zero-packets"
        v["result"] = status
        result[direction] = v
    if "same_flow" in result:
        result["bidirectional_counter_evidence"] = bool(result["same_flow"] and all(
            result[direction]["result"] == "flow-counter-advanced" for direction in ("up", "down")))
    if "same_flow6" in result:
        result["bidirectional_counter_evidence6"] = bool(result["same_flow6"] and all(
            result[direction]["result"] == "flow-counter-advanced" for direction in ("up6", "down6")))
    return result


def probe_pair(text):
    """Correlate one learning report and one translation report, in order."""
    lines = text.strip().splitlines()
    require(len(lines) == 2, "need rg_ppe_probe and rg_ppe_verify in order")
    learned, verified = learning(lines[0]), translation(lines[1])
    original = learned.get("return", {})
    require(not learned.get("tx_vid") and not learned.get("discarded") and
            learned["matches"] == learned["occupied"] == 1 and
            original.get("source") in (0, 5) and original.get("reason") in ("miss", "unbound"),
            "learning evidence would not permit translation")
    require("prebind_vid" not in verified, "static binding has no learning phase")
    require(learned["learned"] == verified["bound_slot"], "translation used a different row")
    # An observed row in a different bucket is useful evidence, but a
    # successful translation there cannot validate the software hash.
    if verified["result"] != "fixed-snat-verified":
        verdict = verified["result"]
    elif learned["result"] == "different-bucket":
        verdict = "snat-at-unexpected-bucket"
    else:
        verdict = "fixed-snat-at-expected-bucket"
    return dict(result=verdict, learning=learned, translation=verified)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--pair", action="store_true", help="match saved learn and verify records")
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(4097)
        require(len(raw) <= 4096, "snapshot exceeds one page")
        decode_report = probe_pair if args.pair else snapshot
        print(json.dumps(decode_report(raw.decode("ascii")), sort_keys=True))
    except ValueError as error:
        raise SystemExit(f"STOP: {error}") from None
