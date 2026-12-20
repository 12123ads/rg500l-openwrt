"""Compile the guest against the target runtime, without signing a release."""
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, abbuild, abhealth, abrelease, image, ubiprobe
from firmware.full import install
from firmware.sim import ab, cycle

SRC = HERE / "sim"


class Guest(unittest.TestCase):
    def test_adapter(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            tmp = Path(name)
            for slot, action in (("a", "ab-b"), ("b", "ab-rollback"), ("a", "ab-a")):
                status = subprocess.run(["bash", SRC / "abcycle-check", "--prepare-virtual",
                                         tmp, slot, action], timeout=5)
                self.assertEqual(status.returncode == 0, action == "ab-a")
            subprocess.run(["sh", "-n", tmp / "hook"], check=True, timeout=5)
            subprocess.run(["sh", "-n", SRC / "abcycle-check"], check=True, timeout=5)
            # Evaluate the shipped preinit classification function alone.
            parser = (tmp / "hook").read_text().split("rg_ab_begin()", 1)[0]
            for active, peer, expected in (
                ("0f050000", "0e000100", "pending"),
                ("0f060000", "0e000100", "pending"),
                ("0f010100", "0e060000", "recovery"),
                ("0f000100", "0e040100", "confirmed"),
                ("0f070100", "0e000100", None),
                ("0f050000", "0e010100", None),
            ):
                for slot, control in (("a", active + peer), ("b", peer + active)):
                    result = subprocess.run(["sh", "-c", parser + 'rg_ab_state "$1" "$2"',
                                             "parser", slot, control], capture_output=True,
                                            text=True, timeout=5)
                    self.assertEqual(result.returncode == 0, expected is not None)
                    self.assertEqual(result.stdout.strip(), expected or "")

    def test_target(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            tmp = Path(name)
            token = secrets.token_hex(16)
            backup = Path(os.environ.get("RG_AB_BACKUP", "private/firmware/a-only-before"))
            pins = abrelease.pins_from_backup(backup)
            refs = abhealth.references(
                Path(os.environ.get("RG_CELLULAR_PACKAGE", WORK / "rg500l-cellular-v6/sysupgrade.bin")),
                Path(os.environ.get("RG_RESIDENT_BOOT", WORK / "spft-cellular-v6-local/resident-a-v6/boot-verified.img")),
                backup)
            abbuild.headers(tmp, pins, refs, backup)
            (tmp / "disk-id.h").write_text(f'#define RG_TOKEN "{token}"\n#define RG_META {cycle.META}ULL\n')
            (tmp / "inputs.h").write_text(f"""#define EXPECTED_CMD "rgtest={token} bootslot=b\\n"
#define ACTIVE 1
#define INITIAL 0
#define FAULT ""
#define ROOT_LEBS 25
#define NAND_ARGS "{cycle.NAND_ARGS}"
static const unsigned sizes[] = {{{','.join(map(str, ab.PEBS))}}};
static const unsigned char transitions[][8] = {{{{14,0,1,0,15,0,1,0}},{{14,0,1,0,15,1,1,0}}}};
static const struct piece parts[2][3];
static const char *roots[2] = {{ "unused", "{refs[1]}" }};
""")
            subprocess.run(["bash", SRC / "abcycle-check", "--prepare-virtual",
                            tmp, "b", "ab-b"], check=True, timeout=5)
            flags = ("-Wno-unused-function", "-Wno-unused-const-variable")
            cc, env = ubiprobe.toolchain()
            include = image.TREE / "staging_dir" / install.TARGET / "usr/include"
            subprocess.run([cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Os", *flags,
                            "-I", tmp, "-I", include, "-c", SRC / "abcycle.c", "-o", tmp / "init.o"],
                           check=True, env=env, timeout=30)
            sources = ("abtxn.c", "abcache.c", "abarchive.c", "abinput.c", "abflow.c", SRC / "abvirtual.c")
            abbuild.manager(tmp, "abmanager.c", sources=sources, flags=flags)
            # User-mode emulation must never reach a host block device.
            result = subprocess.run(["qemu-aarch64", tmp / "rg-ab", "status"],
                                    cwd=tmp, timeout=5, capture_output=True)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, b"")
            # Legacy B has no release scanner and must link without either
            # scanner symbol. Outside PID 1 fail before any device access.
            inputs = tmp / "inputs.h"
            legacy = inputs.read_text().replace("ROOT_LEBS 25", "ROOT_LEBS 123")
            inputs.write_text(legacy)
            abbuild.program(tmp, "init", (SRC / "abcycle.c",), flags=flags)
            result = subprocess.run(["qemu-aarch64", tmp / "init"], cwd=tmp,
                                    timeout=5, capture_output=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"RG-AB STOP", result.stdout)
            initial = legacy.replace("ROOT_LEBS 123", "ROOT_LEBS 25").replace(
                "ACTIVE 1", "ACTIVE 0").replace("INITIAL 0", "INITIAL 1")
            inputs.write_text(initial + "static const struct piece pinned[26];\n"
                              "static const unsigned offsets[26];\n")
            subprocess.run([cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Os", *flags,
                            "-I", tmp, "-I", include, "-c", SRC / "abcycle.c", "-o", tmp / "first.o"],
                           check=True, env=env, timeout=30)
            (tmp / "first").mkdir()
            abbuild.manager(tmp / "first", "abmanager.c", sources=sources,
                            flags=(*flags, "-I", tmp))
