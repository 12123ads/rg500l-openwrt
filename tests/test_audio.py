import subprocess
import sys
import unittest


def wav(payload):
    fmt = bytes.fromhex("01000200803e000000fa000004001000")
    body = b"WAVEfmt " + (16).to_bytes(4, "little") + fmt
    body += b"data" + len(payload).to_bytes(4, "little") + payload
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def analyze(data):
    return subprocess.run([sys.executable, "-B", "-m", "firmware.audio"],
                          input=data, capture_output=True)


class Audio(unittest.TestCase):
    def test_channels(self):
        result = analyze(wav(bytes.fromhex("00800000ff7f0000")))
        self.assertEqual(result.returncode, 0)
        self.assertIn(b"channel=1 signal=varying ac_rms=32767.500 rail_samples=2", result.stdout)
        self.assertIn(b"channel=2 signal=silent", result.stdout)
        self.assertEqual(analyze(wav(b"\x01" * 8)).stdout.count(b"signal=dc"), 2)

    def test_stereo_relationship(self):
        for payload, relation in (
                ("01000100ffffffff", "identical"),
                ("0100ffffffff0100", "inverted"),
                ("0100ffffffff0200", "different"),
                ("00800080ff7fff7f", "identical"),
                ("0000000000000000", "undetermined"),
                ("0100010001000200", "undetermined")):
            with self.subTest(payload=payload):
                result = analyze(wav(bytes.fromhex(payload)))
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout.splitlines()[-1], f"stereo={relation}".encode())
                self.assertEqual(result.stdout.count(b"rails-only"), 2 if payload.startswith("0080") else 0)

    def test_mono_private_metadata(self):
        fmt = bytes.fromhex("01000100803e0000007d000002001000")
        body = b"WAVEfmt " + (16).to_bytes(4, "little") + fmt
        body += b"JUNK\x07\0\0\0private\0data\x04\0\0\0\xff\xff\x01\0"
        result = analyze(b"RIFF" + len(body).to_bytes(4, "little") + body)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"rate=16000 channels=1 frames=2\n"
                         b"channel=1 signal=varying ac_rms=1.000 rail_samples=0\n")
        self.assertFalse(result.stderr)

    def test_invalid(self):
        for data in (wav(b""), wav(b"ab"), wav(b"abcd")[:-1],
                     wav(b"abcd").replace(b"\x10\x00data", b"\x08\x00data")):
            result = analyze(data)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(result.stdout)
