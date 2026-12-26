/* The driver, its bounded register polls, start transition and fault/retire
 * decision are compiled from the current HIF sources. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <string.h>

#define _DPMAIF_GEN98_CODA_ 1
#ifdef RG_TEST_DIRECT
#define CONFIG_MTK_TINYSYS_MEDMCU_SUPPORT 0
#else
#define CONFIG_MTK_TINYSYS_MEDMCU_SUPPORT 1
#define _DPMAIF_MED_SUPPORT_ 1
#endif
#define IS_ENABLED(x) (x)
#define HW_FRG_FEATURE_ENABLE 1
#define BAT_CNT_BURST_UPDATE 1
#define DPMAIF_HIF_ID 2
#define DPMAIF_RXQ_NUM 1
#define DPMAIF_TXQ_NUM 4
#define DUMP_FLAG_REG 1
#define HW_REG_TIME_OUT (-5)
#define DMA_MAPPING_ERR (-9)
#define LOW_MEMORY_BAT (-13)
#define LOW_MEMORY 2
#define DPMAIF_HW_PKT_ALIGN 64
#define DPMAIF_DL_BAT_INIT_ALLSET 1U
#define DPMAIF_DL_BAT_FRG_INIT (1U << 16)
#define DPMAIF_DL_BAT_INIT_EN (1U << 31)
#define DPMAIF_DL_BAT_INIT_NOT_READY (1U << 31)
#define DPMAIF_DL_PIT_INIT_ALLSET 1U
#define DPMAIF_DL_PIT_INIT_EN (1U << 31)
#define DPMAIF_DL_PIT_INIT_NOT_READY (1U << 31)
enum { DPMAIF_PD_DL_BAT_INIT, DPMAIF_PD_DL_PIT_INIT };
enum { HIFDPMAIF_STATE_MIN, HIFDPMAIF_STATE_PWRON };
enum { RG_MED_IDLE, RG_MED_ARMED, RG_MED_REPLY, RG_MED_FROZEN, RG_MED_FAULT };
enum command { BAT, PIT, FRAG, COMMANDS };
static int busy = -1;
static bool after_write, configuring_frag, fail_head, fail_frag;
static unsigned int commands[COMMANDS], enables, reports, ready, irq, discarded, arms;
struct request { unsigned int bat_size_cnt, check_bid_fail_cnt; };
struct dpmaif_rx_queue {
	bool que_started;
	unsigned int index, budget;
	struct request bat_req, bat_frag;
};
struct dpmaif_tx_queue { bool que_started; };
struct ops { void (*dump_status)(int, int, void *, int); };
static void dump(int a, int b, void *c, int d) { reports++; }
static struct ops ops = {.dump_status = dump};
static struct {
	struct dpmaif_rx_queue rxq[DPMAIF_RXQ_NUM];
	struct dpmaif_tx_queue txq[DPMAIF_TXQ_NUM];
	struct ops *ops;
	int dpmaif_state;
} ctrl = {.ops = &ops}, *dpmaif_ctrl = &ctrl;
struct rg_med_link {
	bool remote_ready;
	int state, lock;
	struct { bool (*stopped)(void); void (*retire)(void); } resources;
};
static bool stopped(void) { return false; }
static void retire(void) { discarded++; }
static struct rg_med_link med_link = {.resources = {stopped, retire}, .remote_ready = true};
static int med_error;

static int phase(int reg) { return reg == DPMAIF_PD_DL_PIT_INIT ? PIT : (configuring_frag ? FRAG : BAT); }
static unsigned int read_reg(int reg)
{
	int stage = phase(reg);
	return busy == stage && (!after_write || commands[stage]) ? (1U << 31) : 0;
}
static void write_reg(int reg, unsigned int value)
{
	int stage = phase(reg);
	assert(value == (0x80000001U | (stage == FRAG ? 0x10000U : 0)));
	commands[stage]++;
}
#define DPMA_READ_PD_DL read_reg
#define DPMA_WRITE_PD_DL write_reg
#define CCCI_ERROR_LOG(...) ((void)0)
#define CCCI_NORMAL_LOG(...) ((void)0)
#define CCCI_REPEAT_LOG(...) ((void)0)
#define CCCI_HISTORY_LOG(...) ((void)0)
#define drv_dpmaif_dl_set_remain_minsz(...) ((void)0)
#define drv_dpmaif_dl_set_bat_bufsz(...) ((void)0)
#define drv_dpmaif_dl_set_bat_rsv_len(...) ((void)0)
#define drv_dpmaif_dl_set_bid_maxcnt(...) ((void)0)
#define drv_dpmaif_dl_set_pkt_align(...) ((void)0)
#define drv_dpmaif_dl_set_mtu(...) ((void)0)
#define drv_dpmaif_dl_set_pit_chknum(...) ((void)0)
#define drv_dpmaif_dl_set_bat_chk_thres(...) ((void)0)
#define drv_dpmaif_dl_set_chk_rbnum(...) ((void)0)
#define drv_dpmaif_dl_set_performance(...) ((void)0)
#define drv_dpmaif_dl_set_bat_base_addr(...) ((void)0)
#define drv_dpmaif_dl_set_pit_base_addr(...) ((void)0)
#define drv_dpmaif_dl_set_bat_size(...) ((void)0)
#define drv_dpmaif_dl_set_pit_size(...) ((void)0)
#define drv_dpmaif_dl_pit_en(...) ((void)0)
#define drv_dpmaif_dl_bat_en(...) ((void)0)
#define drv_dpmaif_dl_set_ao_frg_bat_feature(...) (configuring_frag = true)
#define drv_dpmaif_dl_set_ao_frg_bat_bufsz(...) ((void)0)
#define drv_dpmaif_dl_set_ao_frag_check_thres(...) ((void)0)
#define spin_lock_irqsave(lock, flags) ((flags) = 0)
#define spin_unlock_irqrestore(lock, flags) ((void)(flags))
#define wait_event_timeout(queue, condition, timeout) ((condition) ? 1 : 0)
#define mutex_trylock(lock) 1
#define mutex_unlock(lock) ((void)0)
#define READ_ONCE(x) (x)
#define rg_med_unchanged(link) true
#define rg_med_arm(link) (arms++, (link)->state = RG_MED_ARMED, 0)
static int dpmaif_late_init(unsigned char hif_id) { return 0; }
#define ccci_hif_dpmaif_set_clk(on) ((void)(on))
#define dpmaif_alloc_rx_buf(...) (fail_head ? DMA_MAPPING_ERR : 0)
#define dpmaif_alloc_rx_frag(...) (fail_frag ? LOW_MEMORY_BAT : 0)
#define med_enable_clocks() 0
#define ccci_read32(...) 0
#define INFRA_PROT_DPMAIF_BIT 0x400
#define ccci_write32(base, reg, val) ((void)(val))
#define drv_dpmaif_common_hw_init() ((void)0)
#define drv_dpmaif_intr_hw_init() 0
#define dpmaif_alloc_med_rx_buf(...) (fail_head ? DMA_MAPPING_ERR : 0)
#define dpmaif_alloc_med_rx_frag(...) (fail_frag ? LOW_MEMORY_BAT : 0)
#define drv_dpmaif_dl_add_frg_bat_cnt(...) 0
#define drv_dpmaif_dl_add_bat_cnt(...) 0
#define drv_dpmaif_dl_all_frg_queue_en(...) (enables++, 0)
#define drv_dpmaif_dl_all_queue_en(...) (enables++, 0)
#define dpmaif_tx_hw_init(q) ((void)(q))
#define drv_dpmaif_hw_init_done() ((void)0)
#define drv_dpmaif_clear_ip_busy() ((void)0)
#define dpmaif_enable_irq(ctrl) (irq++)
#define rg_med_send(link, stop) (ready++, 0)

#include "med-init-driver.h"

int main(int argc, char **argv)
{
	assert(argc == 2);
	const char *name = argv[1];
#ifndef RG_TEST_DIRECT
	int want = 0;
#endif
#ifndef RG_TEST_DIRECT
	if (!strcmp(name, "missing-ready")) {
		med_link.remote_ready = false;
		assert(med_transition(DPMAIF_HIF_ID, med_start_locked) == -ETIMEDOUT);
		assert(!arms && !enables && !irq && !ready);
		return 0;
	}
#endif
	if (!strncmp(name, "bat-", 4)) busy = BAT;
	else if (!strncmp(name, "pit-", 4)) busy = PIT;
	else if (!strncmp(name, "frag-before", 11) || !strncmp(name, "frag-after", 10)) busy = FRAG;
	else if (!strcmp(name, "head-map")) fail_head = true;
	else if (!strcmp(name, "frag-alloc")) fail_frag = true;
	else assert(!strcmp(name, "ready"));

	if (busy >= 0) {
		after_write = strstr(name, "-after") != NULL;
#ifndef RG_TEST_DIRECT
		want = HW_REG_TIME_OUT;
	} else if (fail_head || fail_frag) {
		want = fail_head ? DMA_MAPPING_ERR : LOW_MEMORY_BAT;
#endif
	}
	ctrl.rxq[0].bat_req.bat_size_cnt = ctrl.rxq[0].bat_frag.bat_size_cnt = 8192;
#ifdef RG_TEST_DIRECT
	/* Direct owns its BAT ring and preserves its deployed INIT behavior. */
	assert(dpmaif_start(DPMAIF_HIF_ID) == (fail_head || fail_frag ? LOW_MEMORY : 0));
	assert(reports == (unsigned int)(busy >= 0));
	assert(irq == (unsigned int)(!fail_head && !fail_frag));
	assert(enables == 2 * irq && !ready && !arms && !discarded);
	assert(!med_error && med_link.state == RG_MED_IDLE);
#else
	assert(med_transition(DPMAIF_HIF_ID, med_start_locked) == want);
	for (int i = 0; i < COMMANDS; i++)
		assert(commands[i] == (unsigned int)(busy < 0 || i < busy || (i == busy && after_write)));
	assert(reports == (unsigned int)(busy >= 0));
	if (!want) {
		assert(ready == 1 && enables == 2 && irq == 1 && ctrl.dpmaif_state == HIFDPMAIF_STATE_PWRON);
	} else {
		assert(!ready && !enables && !irq && !discarded && med_link.state == RG_MED_FAULT);
		assert(med_transition(DPMAIF_HIF_ID, med_start_locked) == want && arms == 1);
		assert(!ready && !discarded);
	}
#endif
}
