"""Offline release DT and physical NAND guards, without opening any device."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import WORK, disk, image, mtdpolicy, ubi, ubiprobe
from firmware.full import early


PROFILES = {"ab-a": [3, 29, 40, 41, 42], "ab-b": [3, 27, 28, 29, 42],
            "ab-rollback": [3, 29], "ab-bridge": [3]}
KEY = "a5" * 32
BINDING = dict(serial=8, batch="ab"*16, preinit="cd"*32)


class BootProfiles(unittest.TestCase):
    def test_invalid(self):
        for slot in ("", "A", "ab-a", None, 1, "b\n"):
            with self.assertRaises(ValueError):
                mtdpolicy.release_policy(slot)
        for length in (23 * ubi.LEB, 24 * ubi.LEB + 1, 33 * ubi.LEB):
            with self.assertRaises(ValueError):
                early.release_tree(KEY, bytes(length), "a", **BINDING)
        with self.assertRaises(ValueError):
            early.release_tree(KEY, bytes(24 * ubi.LEB), "b", rollback=True, **BINDING)
        for field, value in (("serial", 7), ("batch", "x"*32), ("preinit", "a"*63)):
            with self.assertRaises(ValueError):
                early.release_tree(KEY, bytes(24 * ubi.LEB), "a", **dict(BINDING, **{field: value}))
        with self.assertRaises(ValueError):
            early.bridge_tree("z" * 64)
        with self.assertRaises(ValueError):
            mtdpolicy.boot_policy("peer-trial")

    def test_trees(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            dt = Path(name) / "board.dtb"

            def fields(option, *args):
                return subprocess.check_output(["fdtget", option, dt, *args], text=True).splitlines()

            cases = (("ab-a", 24, 8), ("ab-b", 25, 8), ("ab-rollback", 32, 8),
                     ("ab-bridge", None, 8), ("ab-b", 24, 12), ("ab-a", 24, 13), ("ab-b", 25, 13))
            for action, count, serial in cases:
                if count:
                    volume = bytes(count * ubi.LEB)
                    slot = "b" if action == "ab-b" else "a"
                    binding = dict(BINDING, serial=serial)
                    dt.write_bytes(early.release_tree(KEY, volume, slot,
                                                      rollback=action == "ab-rollback", **binding))
                    self.assertEqual(fields("-ts", "/chosen", "rg500l,release"),
                                     [str(serial), BINDING["batch"], slot, ""])
                    self.assertEqual({p for p in fields("-p", "/chosen") if p.startswith("rg500l,")},
                                     {"rg500l," + p for p in ("action", "kernel-sha256", "release",
                                      "root-sha256", "preinit-sha256", "root-lebs", "data-lebs")})
                    self.assertEqual(fields("-ts", "/chosen", "rg500l,preinit-sha256"),
                                     [BINDING["preinit"]])
                    for prop, value in (("root-lebs", str(count)), ("data-lebs", str(940-count)),
                                        ("root-sha256", hashlib.sha256(volume).hexdigest())):
                        self.assertEqual(fields("-ts", "/chosen", "rg500l," + prop), [value])
                else:
                    dt.write_bytes(early.bridge_tree(KEY))
                    self.assertNotIn("rg500l,root-lebs", fields("-p", "/chosen"))
                has_ppe = "rg500l,ppe-forward" in fields("-p", "/ethernet@15100000")
                self.assertEqual(has_ppe, serial >= 13)
                if has_ppe:
                    self.assertEqual(fields("-tx", "/ethernet@15100000", "rg500l,ppe-forward"), [""])
                self.assertEqual(fields("-ts", "/chosen", "rg500l,action"), [action])
                self.assertEqual(fields("-ts", "/chosen", "rg500l,kernel-sha256"), [KEY])
                self.assertNotIn("ubi.", fields("-ts", "/chosen", "bootargs")[0])
                self.assertEqual([p for p in fields("-p", ubiprobe.NAND) if p.startswith("rg500l,")],
                                 ["rg500l," + action])
                paths = [ubiprobe.PARTITIONS + "/" + node
                         for node in fields("-l", ubiprobe.PARTITIONS)]
                parts = mtdpolicy.geometry()
                self.assertEqual(fields("-ts", *(v for p in paths for v in (p, "label"))),
                                 [p[0] for p in parts])
                self.assertEqual(fields("-tx", *(v for p in paths for v in (p, "reg"))),
                                 [f"{start:x} {size:x}" for _, start, size in parts])
                allowed = PROFILES[action]
                if serial >= 10:
                    peer = "_a" if slot == "b" else "_b"
                    allowed = [i for i, (name, _, _) in enumerate(parts)
                               if name in {"misc", "rootfs_" + slot} or name.endswith(peer)]
                self.assertEqual([i for i, path in enumerate(paths)
                                  if "read-only" not in fields("-p", path)], allowed)

    def test_release_requires_its_own_ppe_profile(self):
        rd = b"release initramfs"
        boot = b"RG-AB policy ab-a\n" + rd
        ppe = b"mt6890_ppe_xmit\0mt6890_ppe_forget\0rg500l,ppe-forward\0"
        config = image.USB_FFS | ubiprobe.PPE_CONFIG
        with patch.object(ubiprobe, "_check_base", return_value=config - {"CONFIG_NF_CONNTRACK=m"}):
            with self.assertRaises(ValueError):
                ubiprobe.check_release_kernel(boot + ppe, rd, "a", serial=13)
        with patch.object(ubiprobe, "_check_base", return_value=config):
            ubiprobe.check_release_kernel(boot, rd, "a", serial=12)
            for serial in (13, 14):
                ubiprobe.check_release_kernel(boot + ppe, rd, "a", serial=serial)
            for serial, features in ((12, ppe), (13, b""), (13, b"mt6890_ppe_xmit"),
                                     (13, ppe + b"rg500l,ppe-learn-lab"),
                                     (13, ppe + b"rg_ppe_probe_store"),
                                     (13, ppe + image.FORWARD_LAB)):
                with self.subTest(serial=serial, features=features), self.assertRaises(ValueError):
                    ubiprobe.check_release_kernel(boot + features, rd, "a", serial=serial)

    def test_driver(self):
        # Exercise the exact C predicates after applying the real patch stack.
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            folder = Path(name)
            raw = Path("drivers/mtd/nand/raw/mtk_nand.c")
            (folder / raw.parent).mkdir(parents=True)
            for path in (raw, raw.parent.parent / "ecc-mtk.c"):
                shutil.copyfile(disk.KERNEL / path, folder / path)
            for patch in ("pio", "ubi", "resident", "ab"):
                subprocess.run(["patch", "-s", "--batch", "--fuzz=0", "-p1", "-i",
                                ubiprobe.SRC / f"mt6880-{patch}.patch"], cwd=folder, check=True)
            source = (folder / raw).read_text()
            guards = (source[source.index("struct mt6880_partition {"):
                             source.index("static bool mt6880_ubi_page_allowed(")]
                      + source[source.index("static bool mt6880_ubi_arg("):
                               source.index("static void mt6880_setup_ubi(")])
            for action, writable in PROFILES.items():
                (folder / "rg500l-parts.h").write_text(mtdpolicy.boot_header(action))
                mask = sum(1 << i for i in writable)
                subprocess.run(["cc", "-Wall", "-Werror", "-x", "c", "-", "-o", "guards",
                                f"-DMASK={mask}ULL"], input=PRELUDE + guards + MAIN,
                               text=True, check=True, cwd=folder)
                subprocess.run([folder / "guards"], check=True, cwd=folder)


PRELUDE = r"""
#include <assert.h>
#include <ctype.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
typedef uint64_t u64;
#define ARRAY_SIZE(x) (sizeof(x)/sizeof(*(x)))
#define SZ_4K 4096
#define IS_ALIGNED(x,y) (!((x)% (y)))
static const char *saved_command_line, *chosen;
struct property { const char *name; int length; struct property *next; };
struct device_node { struct property *first; };
static struct device_node node, *of_chosen = &node;
#define for_each_property_of_node(n,p) for (p=(n)->first; p; p=p->next)
#define of_property_count_strings(n,k) 1
#define of_property_read_string(n,k,out) (*(out)=chosen,0)
"""

MAIN = r"""
int main(void)
{
    struct property extra = {"rg500l,ubi-test", 0, NULL};
    struct property sel = {"rg500l," RG_ACTION, 0, NULL};
    node.first = &sel;
    chosen = RG_ACTION;
    assert(mt6880_ab_selector(&node));
    chosen = "resident";
    assert(!mt6880_ab_selector(&node));
    chosen = RG_ACTION;
    sel.next = &extra;
    assert(!mt6880_ab_selector(&node));
    extra.name = sel.name;
    assert(!mt6880_ab_selector(&node));
    node.first = &extra;
    extra.name = "rg500l,peer-trial";
    assert(!mt6880_ab_selector(&node));
    saved_command_line = "console=ttyS0 bootslot=" RG_SLOT;
    assert(mt6880_ubi_bootargs_ok());
    const char *bad[] = {"", "bootslot=a bootslot=b", "bootslot=" RG_SLOT " bootslot=" RG_SLOT,
        "bootslot=" RG_SLOT " ubi.mtd=29", "rgtest=1 bootslot=" RG_SLOT,
        "bootslot=" RG_SLOT " rdinit=/bin/sh", "x=\"foo bootslot=" RG_SLOT "\"",
        RG_SLOT[0] == 'a' ? "bootslot=b" : "bootslot=a"};
    for (unsigned i=0; i<ARRAY_SIZE(bad); i++) {
        saved_command_line = bad[i];
        assert(!mt6880_ubi_bootargs_ok());
    }
    for (unsigned i=0; i<50; i++) {
        const struct mt6880_partition *p = &mt6880_parts[i];
        assert(mt6880_resident_range(p->start, p->end-p->start) == !!(MASK & (1ULL<<i)));
        assert(!mt6880_resident_range(p->end-4096, 8192));
        assert(!mt6880_resident_range(p->start+1, 4096));
        assert(!mt6880_resident_range(p->start, UINT64_MAX-4095));
    }
}
"""
