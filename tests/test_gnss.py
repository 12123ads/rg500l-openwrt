import subprocess
import sys
import unittest


def sentence(body):
    checksum = 0
    for byte in body.encode():
        checksum ^= byte
    return f"${body}*{checksum:02X}\r\n".encode()


def analyze(data):
    return subprocess.run([sys.executable, "-B", "-m", "firmware.gnss"],
                          input=data, capture_output=True)


FIX = "GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,"
VOID = "GNGGA,123520,,,,,0,00,,,,,,,"


class GNSS(unittest.TestCase):
    def test_transition(self):
        result = analyze(sentence(FIX))
        self.assertEqual(result.stdout, b"position=fix visibility=unknown\n")
        result = analyze(sentence(FIX) + sentence(VOID) + sentence("GNGSV,1,1,00"))
        self.assertEqual(result.stdout, b"position=no-fix visibility=zero-reported\n")
        self.assertIn(b"visibility=unknown", analyze(sentence(VOID)).stdout)
        self.assertIn(b"unverified", analyze(sentence(FIX.replace(",1,08", ",8,08"))).stdout)

    def test_visibility_cycles(self):
        zero = "GNGSV,1,1,00"
        first = "GNGSV,2,1,05,01,44,141,47,02,14,049,44,03,31,255,46,04,25,280,44"
        last = "GNGSV,2,2,05,05,49,046,"
        for lines, expected in (
                ((VOID, zero, FIX), "fix visibility=unknown"),
                ((FIX, zero), "fix visibility=unknown"),
                ((VOID, zero, VOID), "no-fix visibility=unknown"),
                ((VOID, zero, "GPGSV,1,1,01,01,44,141,47"), "no-fix visibility=unknown"),
                ((VOID, zero, first), "no-fix visibility=unknown"),
                ((VOID, first, last), "no-fix visibility=in-view"),
                ((VOID, first, VOID, last), "no-fix visibility=unknown"),
                ((VOID, first, last.replace("05,49", "01,49")), "no-fix visibility=unknown"),
                ((VOID, first, last.replace("046", "360")), "no-fix visibility=unknown"),
                ((VOID, zero + ",1"), "no-fix visibility=unknown"),
                ((VOID, "GNGSV,1,1,01,01,44,141,"), "no-fix visibility=in-view")):
            with self.subTest(lines=lines):
                result = analyze(b"".join(map(sentence, lines)))
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, f"position={expected}\n".encode())
                self.assertFalse(result.stderr)

    def test_reject(self):
        for data in (b"", sentence(FIX).replace(b"4807", b"4808"),
                     sentence(FIX.replace("4807", "9001")), sentence(FIX.replace("01131", "01160"))):
            result = analyze(data)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(b"01131", result.stderr + result.stdout)
