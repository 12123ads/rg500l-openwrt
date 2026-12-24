import unittest

from firmware.ppe import probe_pair, snapshot

LEGACY = """running=1 returned=0 discarded=0 collisions=0
up submitted=1 misses=1 failed=1 slot=14576 mib_valid=1 packets=0
down submitted=1 misses=1 failed=1 slot=17188 mib_valid=1 packets=0"""
PROBE = ("predicted=18656 occupied=1 matches=1 rx=1 rxd4=0x202b4001 reason=0x0d "
         "rx_index=16385 learned=18658 same_bucket=1 ib1=0x50001234 ib2=0x00000000")


class PPEReport(unittest.TestCase):
    def test_no_false_hits(self):
        for direction in ("up", "down"):
            self.assertEqual(snapshot(LEGACY)[direction]["result"], "software-fallback")
        for bad in ("mib_valid=2", "mib_valid=-1", "mib_valid=01", "slot=1"):
            with self.assertRaises(ValueError):
                snapshot(LEGACY.replace("mib_valid=1", bad))

    def test_physical_option_header_fallback(self):
        header = "running=1 returned=0 discarded=0 collisions=0 bridge_submitted=0 same_flow=0"
        row = ("submitted=1 misses=0 failed=1 slot={slot} mib_valid=1 packets=0 fallback=1 rx_valid=1 "
               "flow_packets=1 before=0 translated=0 ready=0 rxd4=0x2028ffff reason=0x03 sport=5 "
               "rx_index=32767 matched_slot={slot}")
        report = snapshot(header + "\nup " + row.format(slot=22040) + "\ndown " + row.format(slot=24260))
        for direction in ("up", "down"):
            self.assertEqual(report[direction]["return"], dict(source=5, index=32767, reason="option-header"))
            self.assertEqual(report[direction]["result"], "software-fallback")
        self.assertFalse(report["bidirectional_counter_evidence"])

    def test_independent_index(self):
        value = snapshot(PROBE)
        self.assertEqual(value["result"], "same-bucket")
        self.assertEqual(value["return"], dict(source=5, index=16385, reason="miss"))
        self.assertEqual(snapshot(PROBE.replace("18658", "100").replace("bucket=1", "bucket=0"))
                         ["result"], "different-bucket")
        for bad in ("18656", "0x0d", "16385", "0x50001234", "18658"):
            with self.assertRaises(ValueError):
                snapshot(PROBE.replace(bad, "0"))

    def test_missing_or_multiple(self):
        for n, result in ((0, "not-observed"), (2, "ambiguous")):
            self.assertEqual(snapshot(f"predicted=18656 occupied=2 matches={n} rx=0")["result"], result)
        with self.assertRaises(ValueError):
            snapshot("predicted=18656 occupied=1 matches=1 rx=0")

    def test_translation_requires_one_packet_and_exact_return(self):
        raw = (1 << 29) | (5 << 19) | (22 << 14) | (18658 & 0x3fff)
        proof = (f"bound_slot=18658 rx=1 translated=1 rxd4={raw:#010x} "
                 "mib_valid=1 before=41 packets=42 discarded=0")
        self.assertEqual(snapshot(proof)["result"], "fixed-snat-verified")
        wrap = proof.replace("before=41 packets=42", f"before={2**40-1} packets=0")
        self.assertEqual(snapshot(wrap)["delta"], 1)
        for bad in ("packets=41", "packets=0", "packets=43"):
            self.assertEqual(snapshot(proof.replace("packets=42", bad))["result"], "counter-unconfirmed")
        self.assertEqual(snapshot(proof.replace("translated=1", "translated=0"))["result"],
                         "translation-mismatch")
        self.assertEqual(snapshot(proof.replace("discarded=0", "discarded=1"))["result"], "ambiguous")
        for value in ("bound_slot=18659", "translated=2", "rx=0", "mib_valid=0",
                      f"before={2**40}", "rxd4=0x00000000"):
            name = value.split("=")[0]
            with self.assertRaises(ValueError):
                snapshot(" ".join(value if word.startswith(name+"=") else word for word in proof.split()))

    def test_static_vlan_proof(self):
        raw = ("bound_slot=18656 rx=1 translated=1 rxd4=0x202d88e0 mib_valid=1 "
               f"before={2**40-1} packets=0 discarded=0 prebind_vid=7")
        for vid, result in ((0, "static-snat-tag-stripped"), (7, "static-snat-tag-preserved")):
            report = snapshot(raw + f" rx_vid={vid}")
            self.assertEqual((report["result"], report["delta"]), (result, 1))
        keep = raw + " rx_vid=7"
        for bad in (raw, keep.replace("rx_vid=7", "rx_vid=8"), keep.replace("prebind_vid=7", "prebind_vid=0"),
                    keep.replace("18656", "18659"), keep.replace("0x202d88e0", "0x202d88e3"),
                    keep.replace("0x202d88e0", "0x202b48e0"), keep.replace("translated=1", "translated=0")):
            with self.assertRaises(ValueError):
                snapshot(bad)
        miss = raw.replace("translated=1", "translated=0").replace("0x202d88e0", "0x202b48e3")
        self.assertEqual(snapshot(miss)["result"], "translation-mismatch")
        self.assertEqual(snapshot(keep.replace("mib_valid=1", "mib_valid=0"))["result"], "counter-unconfirmed")
        self.assertEqual(snapshot(keep.replace("packets=0", "packets=1"))["result"], "counter-unconfirmed")
        self.assertEqual(snapshot(keep.replace("discarded=0", "discarded=1"))["result"], "ambiguous")
        with self.assertRaises(ValueError):
            probe_pair(PROBE.replace("learned=18658", "learned=18656") + "\n" + keep)

    def test_correlation(self):
        def verified(index):
            raw = ((index & 0x4000) << 15) | (5 << 19) | (22 << 14) | (index & 0x3fff)
            return (f"bound_slot={index} rx=1 translated=1 rxd4={raw:#010x} "
                    "mib_valid=1 before=41 packets=42 discarded=0")
        ok = verified(18658)
        unexpected = PROBE.replace("learned=18658 same_bucket=1", "learned=23 same_bucket=0")
        self.assertEqual(probe_pair(PROBE+"\n"+ok)["result"], "fixed-snat-at-expected-bucket")
        plain = PROBE + " tx_vid=0 discarded=0"
        tagged = PROBE + " tx_vid=7 discarded=0"
        self.assertEqual(probe_pair(plain+"\n"+ok)["result"], "fixed-snat-at-expected-bucket")
        self.assertEqual(snapshot(tagged)["tx_vid"], 7)
        self.assertEqual(snapshot(plain.replace("discarded=0", "discarded=1"))["result"], "ambiguous")
        with self.assertRaises(ValueError):
            snapshot(tagged.replace("tx_vid=7", "tx_vid=8"))
        other = "predicted=18656 occupied=0 matches=0 rx=0 tx_vid=7 discarded=1 other_vid=0 other_rxd4=0x2028ffff"
        self.assertNotIn("return", snapshot(other))
        self.assertEqual(snapshot(other)["other_return"]["reason"], "option-header")
        for bad in (other.replace("discarded=1", "discarded=0"), other.replace("other_vid=0", "other_vid=7"),
                    other.replace("0x2028ffff", "0x2018ffff")):
            with self.assertRaises(ValueError):
                snapshot(bad)
        with self.assertRaises(ValueError):
            probe_pair(tagged+"\n"+ok)
        with self.assertRaises(ValueError):
            probe_pair(plain.replace("discarded=0", "discarded=1")+"\n"+ok)
        self.assertEqual(probe_pair(unexpected+"\n"+verified(23))["result"], "snat-at-unexpected-bucket")
        self.assertEqual(probe_pair(PROBE+"\n"+ok.replace("42", "41"))["result"], "counter-unconfirmed")
        for bad in (ok, ok+"\n"+PROBE, PROBE+"\n"+verified(18659), PROBE+"\n"+ok+"\n"+ok,
                    PROBE.replace("occupied=1", "occupied=2")+"\n"+ok,
                    PROBE.replace("0x202b4001", "0x20134001")+"\n"+ok):
            with self.assertRaises(ValueError):
                probe_pair(bad)

    def test_ipv6_route_snapshot(self):
        # Five-line resident sysfs format. Slots and MIB baselines differ by direction.
        sample = """running=1 returned=7 discarded=0 collisions=0 bridge_submitted=7 same_flow=0 same_flow6=1
up submitted=0 misses=0 failed=0 slot=0 mib_valid=0 packets=0 fallback=0 rx_valid=0
down submitted=0 misses=0 failed=0 slot=0 mib_valid=0 packets=0 fallback=0 rx_valid=0
up6 submitted=7 misses=0 failed=0 slot=11 mib_valid=1 packets=97 fallback=0 rx_valid=1 flow_packets=7 before=90 translated=7 ready=1 proto=17 src=2001:db8::ff12 src_port=41005 dst=2001:db8:400::f dst_port=53 probe_hlim=61 return_hlim=60 rxd4=0x002d800b reason=0x16 sport=5 rx_index=11 matched_slot=11
down6 submitted=5 misses=0 failed=0 slot=12 mib_valid=1 packets=22 fallback=0 rx_valid=0 flow_packets=5 before=17 translated=0 ready=1 proto=17 src=2001:db8:400::f src_port=53 dst=2001:db8::ff12 dst_port=41005 probe_hlim=58 return_hlim=0"""
        result = snapshot(sample)
        self.assertEqual((result["up6"]["delta"], result["down6"]["delta"]), (7, 5))
        self.assertEqual(result["up6"]["src"], result["down6"]["dst"])
        self.assertEqual(result["up6"]["src_port"], result["down6"]["dst_port"])
        self.assertEqual(result["up6"]["return"]["index"], 11)
        self.assertTrue(result["bidirectional_counter_evidence6"])
        self.assertFalse(result["bidirectional_counter_evidence"])
        changed = snapshot(sample.replace("return_hlim=60", "return_hlim=61"))
        self.assertEqual(changed["up6"]["result"], "hop-limit-mismatch")
        self.assertFalse(changed["bidirectional_counter_evidence6"])

    def test_modern(self):
        header, up, down = LEGACY.splitlines()
        lines = [header + " bridge_submitted=1",
                 up + " fallback=1 rx_valid=1 rxd4=0x202b4001 reason=0x0d sport=5 "
                 "rx_index=16385 matched_slot=14576",
                 down + " fallback=1 rx_valid=0"]
        self.assertEqual(snapshot("\n".join(lines))["up"]["return"]["index"], 16385)
        with self.assertRaises(ValueError):
            snapshot("\n".join(lines).replace("sport=5", "sport=3"))

    def test_per_flow_no_stale_evidence(self):
        header = "running=1 returned=1 discarded=0 collisions=0 bridge_submitted=1"
        row = ("submitted=5 misses=0 failed=0 slot=11 mib_valid=1 packets=42 fallback=0 "
               "rx_valid=0 flow_packets=2 before=41 translated=0 ready=1")
        def report(up, down=row):
            return snapshot(header + "\nup " + up + "\ndown " + down)
        up = row.replace("translated=0", "translated=1").replace("rx_valid=0", "rx_valid=1")
        up += " rxd4=0x002d800b reason=0x16 sport=5 rx_index=11 matched_slot=11"
        self.assertEqual(report(up)["up"]["result"], "flow-counter-advanced")
        self.assertEqual(report(up)["down"]["delta"], 1)
        text = header + " same_flow=1\nup " + up + "\ndown " + row.replace("slot=11", "slot=12")
        self.assertTrue(snapshot(text)["bidirectional_counter_evidence"])
        self.assertFalse(snapshot(text.replace("same_flow=1", "same_flow=0"))["bidirectional_counter_evidence"])
        self.assertFalse(snapshot(text.replace("ready=1", "ready=0"))["bidirectional_counter_evidence"])
        self.assertNotIn("bidirectional_counter_evidence", report(up))
        self.assertEqual(report(row)["up"]["result"], "missing-translation")
        for case in (up.replace("before=41", "before=42"), up.replace("before=41", "before=39")):
            self.assertEqual(report(case)["up"]["result"], "counter-unconfirmed")
        self.assertEqual(report(up.replace("ready=1", "ready=0"))["up"]["result"], "probe-pending")
        with self.assertRaises(ValueError):
            report(up, row.replace("translated=0", "translated=1"))
