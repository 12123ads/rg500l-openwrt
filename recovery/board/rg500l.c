// SPDX-License-Identifier: GPL-2.0+
/* LK already set up DRAM, ATF and the running board's DT. No NFI/MMIO here. */
#include <config.h>
#include <cpu_func.h>
#include <init.h>
#include <linux/errno.h>
#include <hang.h>
#include <asm/global_data.h>
#include <asm/armv8/mmu.h>
#include <linux/libfdt.h>
#include <linux/string.h>
#include <stdio.h>

DECLARE_GLOBAL_DATA_PTR;

#define ENTRY 0x40080000UL
#define PAYLOAD (ENTRY + 0x100000)
#define LIMIT 0x41e00000UL
#define DT_COPY 0x42000000UL
#define DT_SPACE 0x210000
#define RAM_END 0x42b00000UL

/* save_prev_bl_data consults this even with caches off. */
static struct mm_region banks[] = {
	{ .virt = CFG_SYS_SDRAM_BASE, .phys = CFG_SYS_SDRAM_BASE, .size = 0x10000000 },
	{ }
};
struct mm_region *mem_map = banks;

int dram_init(void)
{
	/* Bound U-Boot relocation below LK's DT at 0x42f00000. */
	gd->ram_size = RAM_END - CFG_SYS_SDRAM_BASE;
	return 0;
}

int board_fdt_blob_setup(void **fdtp)
{
	ulong ptr = get_prev_bl_fdt_addr();

	if (ptr < RAM_END || ptr > 0x7fc00000 || (ptr & 7))
		return -EINVAL;
	*fdtp = (void *)ptr;
	if (fdt_check_header(*fdtp) || fdt_totalsize(*fdtp) > DT_SPACE - 4096)
		return -EINVAL;
	if (fdt_node_check_compatible(*fdtp, 0, "mediatek,mt6890") &&
	    fdt_node_check_compatible(*fdtp, 0, "linux,dummy-virt"))
		return -EINVAL;
	return 0;
}

int board_late_init(void)
{
	/* This code is now running from the relocated copy. The embedded
	 * Linux Image replaces only the original U-Boot, never the initrd. */
	const u32 *meta = (const u32 *)(PAYLOAD - 16);
	const u8 *kernel = (const u8 *)PAYLOAD;
	ulong len = meta[1], start = meta[2], size = meta[3];
	void *dt = (void *)DT_COPY;
	void (*enter)(void *, ulong, ulong, ulong) = (void *)ENTRY;
	int chosen;

	if (gd->relocaddr < DT_COPY + DT_SPACE || meta[0] != 0x31424752 ||
	    len < 64 || len > LIMIT - PAYLOAD || start < PAYLOAD + len ||
	    !size || start >= LIMIT || size > LIMIT - start ||
	    memcmp(kernel + 56, "ARM\x64", 4) ||
	    *(const u64 *)(kernel + 16) > start - ENTRY ||
	    fdt_open_into((void *)get_prev_bl_fdt_addr(), dt, DT_SPACE))
		hang();

	chosen = fdt_path_offset(dt, "/chosen");
	if (chosen < 0 ||
	    fdt_setprop_u64(dt, chosen, "linux,initrd-start", start) ||
	    fdt_setprop_u64(dt, chosen, "linux,initrd-end", start + size) ||
	    fdt_pack(dt))
		hang();

	printf("RG500L: Linux %lx, initramfs %lx+%lx, DT %lx\n",
	       ENTRY, start, size, DT_COPY);
	memmove((void *)ENTRY, kernel, len);
	cleanup_before_linux();
	asm volatile("dsb sy; ic iallu; dsb sy; isb" ::: "memory");
	enter(dt, 0, 0, 0);
	hang();
}

/* Preserve the LK entry contract: leave the MMU and data caches off. */
void enable_caches(void)
{
	icache_enable();
}

void reset_cpu(void)
{
	asm volatile("mov x0, #9; movk x0, #0x8400, lsl #16; smc #0" ::: "x0", "memory");
	for (;;)
		asm volatile("wfi");
}
