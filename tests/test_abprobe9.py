"""Exercise the serial-nine trial binary through its public CLI, entirely offline."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import WORK, abbuild, abhealth, abrelease


class ProbeTrialMedia(unittest.TestCase):
    def test_recovery_install_and_reuse(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            folder = Path(name)
            pins = {n: "1"*64 for n in abrelease.ORDER if n not in abrelease.SYSTEM}
            (folder / "abparts.h").write_bytes(abrelease.header(pins))
            (folder / "abrefs.h").write_text(abhealth.header({49: "a"*64}, "2"*64, abhealth.KERNEL))
            (folder / "abunit.h").write_text('#define AB_UNIT_SHA256 "' + "3"*64 + '"\n')
            calls = """main ab_live_read ab_verify_cached_manifest ab_txn_read ab_applied
                       ab_check_seed ab_services ab_sha256_fd geteuid statvfs statfs getcwd
                       stat lstat opendir readdir closedir fopen open read fstat close fcntl
                       pread pwrite ioctl syscall""".split()
            guest = Path(__file__).resolve().with_name("abprobe9_guest.c")
            abbuild.manager(folder, "abprobe9.c", sources=("abboard.c", "abtxn.c", "abcache.c", guest),
                            flags=[f"-Wl,--wrap={call}" for call in calls])
            result = subprocess.run(["qemu-aarch64", "./rg-ab"], cwd=folder, capture_output=True,
                                    timeout=25)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
