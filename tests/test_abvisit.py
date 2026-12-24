"""An independent boot adds only traffic actually measured since its own baseline."""
import json
import unittest

from firmware.abvisit import carry_meter, carry_pio


class StateCarry(unittest.TestCase):
    def test_cross_period_delta_and_large_counters(self):
        base = b"9007199254740993 50 2026-12-23 20 10 2026-11 20 10 2026-12-23:20:10\n"
        source = b"9007199254741093 80 2026-12-23 120 40 2026-11 120 40 2026-12-23:120:40\n"
        dest = b"9007199254741000 55 2026-12-24 5 4 2026-12 5 4 2026-12-23:22:11 2026-12-24:5:4\n"
        self.assertEqual(carry_meter(source, base, dest, 24),
                         b"9007199254741100 85 2026-12-24 5 4 2026-12 5 4 2026-12-23:122:41 2026-12-24:5:4\n")
        with self.assertRaisesRegex(ValueError, "attribute"):
            carry_meter(source, base, dest.replace(b"1000 55", b"1000 56"), 24)

    def test_pio_preserves_active_and_recorded_expirations(self):
        def data(rows):
            return json.dumps({"slaac": [{"prefix": "2001:db8:%d::" % n, "length": 64,
                                          **({"time": t} if t else {})} for n, t in rows]}).encode()
        source = data([(1, 0), (2, 100), (3, 160), (4, 120)])
        live = data([(2, 0), (3, 120), (4, 150)])
        self.assertEqual(json.loads(carry_pio(source, live)),
                         json.loads(data([(2, 0), (3, 160), (4, 150), (1, 0)])))
        self.assertEqual(carry_pio(live, live), live)
