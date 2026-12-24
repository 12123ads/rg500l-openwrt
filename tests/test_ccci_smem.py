"""Match the stock LK cache-layout IDs instead of relying on enum order."""
import re
import subprocess
import tempfile
import unittest

from firmware import TOP, WORK


class CacheRegionABI(unittest.TestCase):
    def test_modem_and_usb_regions_use_lk_identifiers(self):
        base = TOP / "kernel/src/drivers/misc/mediatek"
        header = (base / "include/mt-plat/mtk_ccci_common.h").read_text()
        ids = re.search(r"enum\s+SMEM_USER_ID\s*\{.*?\n\};", header, re.S).group()
        lookup = re.search(r"^int get_md_cache_region_info\([^;{]*\n\{.*?^\}",
                           (base / "ccci_util/ccci_util_lib_fo.c").read_text(),
                           re.M | re.S).group()
        code = r"""
#include <assert.h>
#include <stddef.h>
@IDS@
struct region { unsigned item_cnt, md_offset, csmem_buffer_size; };
/* The seven entries reported by the same-unit LK on both A and B. */
static struct region regions[] = {
    {22, 0x6700000, 0x40000}, {32, 0x2000000, 0x700000},
    {1, 0x2700000, 0x4000000}, {28, 0, 0}, {24, 0x6740000, 0x60000},
    {36, 0, 0x2000000}, {35, 0, 0}
};
static struct region *csmem_layout = regions;
static struct { unsigned item_cnt; } csmem_info = {7};
@LOOKUP@
int main(void)
{
    unsigned offset = 0xdeadbeef, size = 0xdeadbeef;
    assert(get_md_cache_region_info(SMEM_USER_MD_CDMR, &offset, &size) == 0);
    assert(offset == 0 && size == 32U * 1024 * 1024);
    assert(get_md_cache_region_info(SMEM_USER_MD_NVRAM_CACHE, &offset, &size) == 0);
    assert(offset == 0x2000000 && size == 0x700000);
    assert(get_md_cache_region_info(SMEM_USER_USB_DATA, &offset, &size) == 0);
    assert(offset == 0 && size == 0);

    /* A populated USB region must not be mistaken for the adjacent MIDR. */
    regions[6].md_offset = 0x67a0000;
    regions[6].csmem_buffer_size = 4096;
    assert(get_md_cache_region_info(SMEM_USER_USB_DATA, &offset, &size) == 0);
    assert(offset == 0x67a0000 && size == 4096);
    assert(get_md_cache_region_info(SMEM_USER_MD_CDMR, &offset, &size) == 0);
    assert(offset == 0 && size == 32U * 1024 * 1024);

    /* A reserved/unreported identifier does not inherit another region. */
    assert(get_md_cache_region_info(34, &offset, &size) == 0);
    assert(offset == 0 && size == 0);
}
"""
        code = code.replace("@IDS@", ids).replace("@LOOKUP@", lookup)
        WORK.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                            "-Wno-sign-compare", "-O2", "-x", "c", "-", "-o", "regions"], input=code,
                           text=True, cwd=name, check=True, timeout=10)
            subprocess.run(["./regions"], cwd=name, check=True, timeout=3)
