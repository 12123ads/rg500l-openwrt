"""Offline release DT and physical NAND guards, without opening any device."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from firmware import WORK, disk, mtdpolicy, ubi, ubiprobe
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

            for action, count in zip(PROFILES, (24, 25, 32, None)):
                if count:
                    volume = bytes(count * ubi.LEB)
                    slot = "b" if action == "ab-b" else "a"
                    dt.write_bytes(early.release_tree(KEY, volume, slot,
                                                      rollback=action == "ab-rollback", **BINDING))
                    self.assertEqual(fields("-ts", "/chosen", "rg500l,release"),
                                     ["8", BINDING["batch"], slot, ""])
                    self.assertEqual(fields("-ts", "/chosen", "rg500l,preinit-sha256"),
                                     [BINDING["preinit"]])
                    for prop, value in (("root-lebs", str(count)), ("data-lebs", str(940-count)),
                                        ("root-sha256", hashlib.sha256(volume).hexdigest())):
                        self.assertEqual(fields("-ts", "/chosen", "rg500l," + prop), [value])
                else:
                    dt.write_bytes(early.bridge_tree(KEY))
                    self.assertNotIn("rg500l,root-lebs", fields("-p", "/chosen"))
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
                self.assertEqual([i for i, path in enumerate(paths)
                                  if "read-only" not in fields("-p", path)], PROFILES[action])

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
