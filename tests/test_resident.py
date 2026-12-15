"""Host-only checks for the resident image. No device access."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from tests.test_nand_ubi import TOP, WORK, functions, run_c


class ResidentDriver(unittest.TestCase):
    def test_partition_ranges(self):
        patch = (TOP / "firmware/nand/mt6880-resident.patch").read_text()
        src = "\n".join(line[1:] for line in patch.splitlines() if line.startswith((" ", "+")))
        table = src[src.index("struct mt6880_partition {"):src.index("static bool mt6880_resident_range")]
        guards = functions(src, "mt6880_resident_range", "mt6880_ubi_page_allowed",
                           "mt6880_ubi_erase_page")

        # Use the public geometry with a synthetic policy, never a captured device policy.
        layout = (TOP / "kernel/ab256.dtsi").read_text()
        parts = re.findall(r'label = "(\w+)"; reg = <(\w+) (\w+)>; read-only;', layout)
        rows = []
        for name, start, size in parts:
            end = int(start, 0) + int(size, 0)
            writable = "false" if name in ("proinfo", "rootfs_sig_a") else "true"
            rows.append(f'{{ "{name}", {start}ULL, {end:#x}ULL, {writable} }},\n')

        WORK.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            directory = Path(tmp)
            (directory / "rg500l-parts.h").write_text("".join(rows))
            run_c(directory, TYPES + table + guards + RANGES)


class ResidentPreinit(unittest.TestCase):
    def check_boot(self, header, state, *, readback=None, actions=(), message=None):
        # Run the registered hook, including its background timer, in a private
        # directory. Substitute the MTD reader and record all timeout actions.
        source = (TOP / "firmware/nand/01_rg500l_resident").read_text()
        source = source.replace("/tmp/", "./").replace("/dev/kmsg", "kmsg")
        source = source.replace("/proc/cmdline", "cmdline")
        script = r"""
boot_hook_add() { hook=$2; }
""" + source + r"""
control=$1
readback=$2
rg500l_control() { printf '%s\n' "$control"; }
sleep() { echo "sleep $*" >> actions; control=$readback; }
sync() { echo sync >> actions; }
reboot() { echo "reboot $*" >> actions; }
: > actions
"$hook"
status=$?
wait
exit "$status"
"""
        with tempfile.TemporaryDirectory(dir=TOP) as tmp:
            root = Path(tmp)
            (root / "cmdline").write_text("bootslot=a\n")
            result = subprocess.run(
                ["sh", "-c", script, "preinit", header, readback or header],
                cwd=root, capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(result.returncode, 1 if state is None else 0, result.stderr)
            marker = root / "rg500l-resident-state"
            if state is None:
                self.assertFalse(marker.exists())
            else:
                self.assertEqual(marker.read_text(), state + "\n")
            self.assertEqual((root / "kmsg").read_text(),
                             f"RG-RESIDENT {message or state}\n")
            self.assertEqual((root / "actions").read_text().splitlines(), list(actions))

    def test_confirmed_reboot(self):
        for count in range(7):
            with self.subTest(count=count):
                self.check_boot(f"00414230ffffffff0f{count:02x}01000e000100", "confirmed")

    def test_pending_timeout(self):
        for count in (5, 6):
            with self.subTest(count=count):
                self.check_boot(f"00414230ffffffff0f{count:02x}00000e000100", "pending",
                                actions=("sleep 300", "sync", "reboot -f"),
                                message="pending timeout")

    def test_same_boot_readback(self):
        pending = "00414230ffffffff0f0500000e000100"
        self.check_boot(pending, "pending", readback="00414230ffffffff0f0001000e000100",
                        actions=("sleep 300",))
        for changed in ("00414230ffffffff0f0101000e000100", "00414230ffffffff0f0600000e000100"):
            with self.subTest(changed=changed):
                self.check_boot(pending, "pending", readback=changed,
                                actions=("sleep 300",), message="rollback stopped")

    def test_rejected_headers(self):
        for header in (
            "00414230ffffffff0f0701000e000100",  # confirmed A above the limit
            "00414230ffffffff0f1101000e000100",  # high nibble set
            "00414230ffffffff0f0400000e000100",  # pending A below the limit
            "00414230ffffffff0f0700000e000100",
            "00414230ffffffff0f0101000e010100",  # changed B
            "00414231ffffffff0f0101000e000100",  # changed magic
        ):
            with self.subTest(header=header):
                self.check_boot(header, None, message="rejected boot state")


class ResidentConfirmation(unittest.TestCase):
    def test_prepare_confirmation(self):
        source = (TOP / "firmware/nand/confirm.c").read_text()
        WORK.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            run_c(Path(tmp), "#define CONFIRM_HOST_POLICY\n" + source + "\n" + CONFIRMATION)


TYPES = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
typedef uint64_t u64;
#undef static_assert
#define static_assert(expr) _Static_assert(expr, #expr)
#define SZ_4K 4096
#define SZ_256K 262144
#define ARRAY_SIZE(a) (sizeof(a) / sizeof(*(a)))
#define IS_ALIGNED(v, a) (((v) % (a)) == 0)
"""

RANGES = r"""
int main(void)
{
    assert(mt6880_resident_range(0, 0x400000));
    assert(mt6880_resident_range(0x700000, 0x100000));
    assert(mt6880_resident_range(0x13600000, 0x10000000));
    assert(mt6880_resident_range(0x3ff00000 - SZ_4K, SZ_4K));
    assert(!mt6880_resident_range(0x600000, SZ_4K));
    assert(!mt6880_resident_range(0x13500000, SZ_256K));
    /* Even two writable neighbors cannot share a request. */
    assert(!mt6880_resident_range(0x800000 - SZ_4K, 2 * SZ_4K));
    assert(!mt6880_resident_range(0x3ff00000, SZ_4K));
    assert(!mt6880_resident_range(0x700000, 0));
    assert(!mt6880_resident_range(0x700001, SZ_4K));
    assert(!mt6880_resident_range(0x700000, SZ_4K - 1));
    assert(!mt6880_resident_range(0x700000, UINT64_MAX - SZ_4K + 1));
    assert(!mt6880_resident_range(UINT64_MAX - SZ_4K + 1, SZ_4K));

    assert(mt6880_ubi_page_allowed(0x13680000 / SZ_4K));
    assert(!mt6880_ubi_page_allowed(0x600000 / SZ_4K));
    assert(!mt6880_ubi_page_allowed(1U << 20));
    assert(mt6880_ubi_erase_page(0x7c0000 / SZ_4K));
    assert(!mt6880_ubi_erase_page(0x700000 / SZ_4K + 1));
    assert(!mt6880_ubi_erase_page(0x600000 / SZ_4K));
    assert(!mt6880_ubi_erase_page(0x3ff00000 / SZ_4K));
}
"""

CONFIRMATION = r"""
#include <assert.h>

static unsigned char misc[4 * 262144], want[sizeof(misc)];

static void fill(const unsigned char control[8])
{
    /* Nonzero sentinels differ even at corresponding offsets in each block. */
    for (size_t i = 0; i < sizeof(misc); i++)
        misc[i] = 1 + i % 251;
    for (size_t pos = 2048; pos < sizeof(misc); pos += 262144) {
        memcpy(misc + pos, "\0AB0\xff\xff\xff\xff", 8);
        memcpy(misc + pos + 8, control, 8);
    }
}

static void reject(size_t len, const unsigned char expected[8])
{
    /* Only success permits entry to commit(), which contains the first erase. */
    memcpy(want, misc, sizeof(misc));
    assert(prepare_confirmation(misc, len, expected) == -1);
    assert(!memcmp(misc, want, sizeof(misc)));
}

int main(void)
{
    const unsigned char pending[2][8] = {
        {15, 5, 0, 0, 14, 0, 1, 0},
        {15, 6, 0, 0, 14, 0, 1, 0},
    };
    const unsigned char done[8] = {15, 0, 1, 0, 14, 0, 1, 0};

    for (int i = 0; i < 2; i++) {
        fill(pending[i]);
        reject(sizeof(misc) - 1, pending[i]);
        reject(sizeof(misc), pending[1 - i]);
        for (size_t pos = 0; pos < sizeof(misc); pos += 262144) {
            misc[pos + 2057] = pending[1 - i][1];
            reject(sizeof(misc), pending[i]);
            misc[pos + 2057] = pending[i][1];
            misc[pos + 2048] ^= 1;
            reject(sizeof(misc), pending[i]);
            misc[pos + 2048] ^= 1;
        }

        memcpy(want, misc, sizeof(misc));
        for (size_t pos = 0; pos < sizeof(misc); pos += 262144) {
            want[pos + 2057] = 0;
            want[pos + 2058] = 1;
        }
        assert(prepare_confirmation(misc, sizeof(misc), pending[i]) == 0);
        assert(!memcmp(misc, want, sizeof(misc)));
        reject(sizeof(misc), pending[i]);
        reject(sizeof(misc), done);

        /* Even unanimous copies matching the caller must be pending A.
           Flipping the low bit of the count tests both 4 and 7. */
        for (size_t j = 0; j < 8; j++) {
            unsigned char invalid[8];
            memcpy(invalid, pending[i], 8);
            invalid[j] ^= 1;
            fill(invalid);
            reject(sizeof(misc), invalid);
        }
    }
}
"""
