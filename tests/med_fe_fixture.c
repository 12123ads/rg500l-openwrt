/* Replay the stock cold register tuple. FDMA can accept its ring while
 * either MDMA direction is still busy. Neither MDMA ring may move then. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <linux/rg500l_med_dma.h>

typedef uint32_t u32;
typedef int spinlock_t;
struct device { int id; };
struct mtk_eth { void *base; spinlock_t page_lock; };
#define smp_load_acquire(p) (*(p))
#define __iomem
#define BIT(n) (1U << (n))
#define U32_MAX UINT32_MAX
#define READ_ONCE(x) (x)
#define spin_lock_irqsave(lock, f) ((f) = 0)
#define spin_unlock_irqrestore(lock, f) ((void)(f))
#define dma_wmb() ((void)0)
#define cpu_relax() ((void)0)

struct rg_med_mailbox {
	struct { struct rg_med_layout layout; } owner;
	struct { unsigned int mapped; void *dev; } pool;
	void *dma_dev, *fe, *fe_lock, *set, *clr;
	bool failed;
};
static u32 regs[0x4700 / 4], set, clr;
static unsigned int busy, polls, mdma_writes;
static unsigned int delay;
static bool fdma_published;
static u32 readl(const void *address)
{
	if (address == &regs[0x4204 / 4] && fdma_published && polls++ < delay)
		return *(const u32 *)address | busy;
	return *(const u32 *)address;
}
static void writel(u32 value, void *address)
{
	if (address == &regs[0x124 / 4])
		fdma_published = true;
	if (address >= (void *)&regs[0x4000 / 4] && address < (void *)&regs[0x4300 / 4]) {
		assert(fdma_published && polls > delay);
		mdma_writes++;
	}
	*(u32 *)address = value;
}

#include "med-fe-driver.h"

int main(int argc, char **argv)
{
	assert(argc == 2);
	struct rg_med_mailbox box = {
		.fe = regs, .set = &set, .clr = &clr, .fe_lock = &regs,
		.pool = {.mapped = RG_MED_RX_COUNT, .dev = &regs}, .dma_dev = &regs,
	};
	const unsigned char desc[16] = {
		[2] = 0xab, [3] = 0x61, [10] = 0x33,
	};
	assert(rg_med_layout(desc, sizeof(desc), &box.owner.layout));
	regs[0x4204 / 4] = RG_MED_INITIAL_MDMA;
	regs[0x4604 / 4] = RG_MED_INITIAL_FDMA;
	regs[0x124 / 4] = RG_MED_INITIAL_ROUTE;
	delay = !strcmp(argv[1], "settles") ? 2 : 1002;
	busy = !strcmp(argv[1], "tx-busy") ? BIT(1) : BIT(3);
	struct device med = {}, other = {};
	struct mtk_eth eth = {.base = regs};
	struct mt6890_med_fe supplier = {.eth = &eth, .leased = true, .consumer = &med};
	struct rg_med_fe_handle handle = {.base = regs, .consumer = &other, .lock = &eth.page_lock};
	med_fe = &supplier;
	assert(!rg_med_fe_stopped(&handle) && rg_med_fe_grant(&handle) == -ENODEV);
	handle.consumer = &med;
	assert(rg_med_fe_stopped(&handle) && !rg_med_fe_grant(&handle));
	assert(!rg_med_fe_stopped(&handle));
	int rc = rg_med_fe_start(&box);
	assert(fdma_published);
	assert(regs[0x4500 / 4] == box.owner.layout.block[4].base &&
	       regs[0x4504 / 4] == RG_MED_FD_COUNT && regs[0x4508 / 4] == RG_MED_FD_COUNT - 1);
	if (delay == 2) {
		assert(!rc && mdma_writes && rg_med_fe_ready(&box));
		assert(regs[0x4108 / 4] == RG_MED_RX_COUNT - 1 && regs[0x4204 / 4] == 0x10804825);
	} else {
		assert(rc == -ETIMEDOUT && !mdma_writes);
		assert(!regs[0x4000 / 4] && !regs[0x4100 / 4] && regs[0x4204 / 4] == RG_MED_INITIAL_MDMA);
	}
	/* Even a later readback of the fresh tuple cannot end a published
	 * physical lease. Only an independently proven fence could do that. */
	memset(regs, 0, sizeof(regs));
	regs[0x4204 / 4] = RG_MED_INITIAL_MDMA;
	regs[0x4604 / 4] = RG_MED_INITIAL_FDMA;
	regs[0x124 / 4] = RG_MED_INITIAL_ROUTE;
	fdma_published = false;
	assert(rg_med_fe_initial(regs) && !rg_med_fe_stopped(&handle));
	assert(rg_med_fe_grant(&handle) == -EBUSY);
	return 0;
}
