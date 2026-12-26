import fcntl
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


class ModuleInfo(unittest.TestCase):
    def test_private_lookup_and_static_cache(self):
        root = Path(__file__).resolve().parents[1]
        target = root / "work/firmware/openwrt/build_dir/target-aarch64_cortex-a53_musl/root-mediatek"
        src = root / "firmware/packages/luci-app-rg500l/files/usr/libexec/rpcd/rgmodule"
        with tempfile.TemporaryDirectory(dir=root / "work") as tmp:
            base = Path(tmp)
            (base / "modem").write_text("ready\n")
            (base / "module").write_text(src.read_text().replace(
                "/tmp/rg500l/", "./").replace("timeout -s KILL 4 chroot /modemroot /usr/bin/mipc_wan_cli", "./cli"))
            exe = base / "cli"
            exe.write_text("""#!/bin/sh
echo "$*" >>calls
case "$*" in
    '--at_cmd AT+CGMM') printf 'AT response:\\r\\nModule-EU\\r\\nOK\\r\\n';;
    '--at_cmd AT+CGMR') printf 'AT response:\\n+CGMR: Firmware 12.5\\nOK\\n';;
    '--at_cmd AT+CGMI') printf 'AT response:\nQuectel\nOK\n';;
    '--at_cmd AT+EGMR=0,5') cat sn-reply;;
    '--get_imei') cat identifier;;
    *) exit 1;;
esac
""")
            exe.chmod(0o700)
            (base / "identifier").write_text("100000000000009\n")
            def call(method):
                return json.loads(subprocess.check_output(
                    ["qemu-aarch64", "-L", str(target), "-E", f"LD_LIBRARY_PATH={target}/usr/lib:{target}/lib",
                     target / "usr/bin/ucode", "-L", str(target / "usr/lib/ucode/*.so"), "module", "call", method],
                    cwd=base, text=True, timeout=5))

            with (base / "at.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertEqual(call("info"), {"ok": False, "error": "busy"})
            wanted = {"ok": True, "model": "Module-EU", "revision": "Firmware 12.5", "manufacturer": "Quectel"}
            self.assertEqual(call("info"), wanted)
            self.assertEqual(call("info"), wanted)
            self.assertEqual((base / "calls").read_text().splitlines(), ["--at_cmd AT+CGMM", "--at_cmd AT+CGMR", "--at_cmd AT+CGMI"])
            (base / "sn-reply").write_text('AT response:\n+EGMR: "TEST12345"\nOK\n')
            self.assertEqual(call("sn"), {"ok": True, "sn": "TEST12345"})
            self.assertNotIn("TEST12345", (base / "module-info.json").read_text())
            (base / "sn-reply").write_text('AT response:\n+CME ERROR: 100\n')
            self.assertEqual(call("sn"), {"ok": False, "error": "not_reported"})
            self.assertEqual(call("imei")["imei"], "100000000000009")
            self.assertNotIn("100000000000009", (base / "module-info.json").read_text())
            (base / "identifier").write_text("12345\n")
            self.assertEqual(call("imei"), {"ok": False, "error": "not_reported"})
