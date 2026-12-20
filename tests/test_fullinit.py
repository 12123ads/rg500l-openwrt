# SPDX-License-Identifier: GPL-2.0-only
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class FullInit(unittest.TestCase):
    def test_guards(self):
        root = Path(__file__).resolve().parents[1]
        work = root / "work/firmware"
        self.assertFalse(work.is_symlink())
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            env = dict(os.environ, TMPDIR=tmp)
            program = Path(tmp) / "guard"
            subprocess.run(["cc", "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror",
                            "-x", "c", "-", "-o", program], cwd=root, env=env,
                           text=True, check=True, input=r"""
#define main media_main
#include "firmware/sim/fullinit.c"
#undef main
#include <assert.h>
#define CMD "console=ttyAMA0 rgtest=expand rdinit=/fullinit nandsim.overridesize=12 nandsim.parts=1024,4,128"
int main(void)
{
    char valid[] = CMD " nandsim.bch=12\n";
    char duplicate[] = "rgtest=qemu " CMD;
    char wrong[] = CMD "0";
    char late[] = "-- " CMD;
    assert(command_ok(valid));
    assert(!command_ok(duplicate));
    assert(!command_ok(wrong));
    assert(!command_ok(late));
    char *args[] = {"media", "extra", NULL};
    return media_main(2, args);
}
""")
            result = subprocess.run([program], capture_output=True, env=env)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(b"RG-EXPAND media STOP", result.stderr)
