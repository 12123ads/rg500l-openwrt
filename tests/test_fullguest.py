"""Exercise the full rehearsal across the SSH and HTTPS boundary."""
import subprocess
import unittest
from unittest.mock import patch

from firmware.sim import fullguest as guest


class Guest(unittest.TestCase):
    def setUp(self):
        self.boot = 1
        self.custom = False
        self.prefix = "fd01:2:3"
        self.host = "a"
        self.extra = b""
        self.auth = "b"
        self.addCleanup(patch.stopall)
        patch.object(guest.check, "ssh", self.ssh).start()
        patch.object(guest.check, "service_checks").start()
        patch.object(guest.check, "login").start()
        self.saved = guest.configure(2222, 4443)
        self.boot += 1

    def ssh(self, host, port, command, hosts, **kwargs):
        self.assertEqual((host, port), ("127.0.0.1", 2222))
        out = ""
        if command.startswith("set -") or command.startswith("\nset -"):
            subprocess.run(["sh", "-n"], input=command, text=True, check=True)
        if "uci commit system" in command:
            self.custom = True
            self.auth = "c"
        elif command.startswith("cat /proc/sys/kernel/random"):
            out = "00000000-0000-0000-0000-%012d\n" % self.boot
        elif command == guest._IDENTITY:
            out = (self.auth * 64 + "  authorized_keys\n" +
                   self.host * 64 + "  dropbear_ed25519_host_key\n" + "d" * 64 + "  -\n")
        elif command.startswith("p=/etc/config/"):
            out = "file\n"
        elif command.startswith("uci export "):
            self.assertEqual(kwargs["stdin"], b"")
            out = f"{command} {self.custom}\n".encode()
            if command == "uci export network":
                out += f"\toption ula_prefix '{self.prefix}::/48'\n".encode() + self.extra
        return subprocess.CompletedProcess([], 0, out)

    def accept(self, keep, again=False):
        guest.accept(2222, 4443, self.saved, keep, again)

    def test_keep(self):
        self.auth = "b"
        with self.assertRaisesRegex(ValueError, "administrator"):
            self.accept(True)
        self.auth = "c"
        self.host = "e"
        with self.assertRaisesRegex(ValueError, "host identity"):
            self.accept(True)
        self.host = "a"
        self.accept(True)
        with self.assertRaisesRegex(ValueError, "reboot"):
            self.accept(True, True)
        self.boot += 1
        self.accept(True, True)

    def test_reset(self):
        self.custom = False
        self.host = "e"
        self.prefix = "fd33:ab:0"
        with self.assertRaisesRegex(ValueError, "administrator"):
            self.accept(False)
        self.auth = "b"
        self.extra = b"\toption apn 'persist.invalid'\n"
        with self.assertRaisesRegex(ValueError, "UCI"):
            self.accept(False)
        self.extra = b""
        self.accept(False)
        self.boot += 1
        self.prefix = "fd01:2:3"
        with self.assertRaisesRegex(ValueError, "configuration changed"):
            self.accept(False, True)
        self.prefix = "fd33:ab:0"
        self.accept(False, True)
