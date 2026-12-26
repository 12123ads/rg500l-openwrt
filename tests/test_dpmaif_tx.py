"""Exercise dpmaif TX reservation and rollback as host C. No kernel build or device."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
WORK = TOP / "work/firmware"
SOURCE = TOP / "kernel/src/drivers/misc/mediatek/eccci/hif/ccci_hif_dpmaif.c"
HEADER = SOURCE.with_suffix(".h")
PORT = SOURCE.parents[1] / "port/port_net.c"


def definition(text, name):
    match = re.search(
        rf"^[\w *]+\b{name}\([^;{{]*\n\{{.*?^\}}", text, re.M | re.S)
    if not match:
        raise ValueError(name)
    return match[0]


def structure(text, name):
    match = re.search(rf"^struct {name} \{{.*?^\}};", text, re.M | re.S)
    if not match:
        raise ValueError(name)
    return match[0]


HARNESS = r"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef unsigned long long dma_addr_t;

#define MAX_SKB_FRAGS 17
#define DPMAIF_TXQ_NUM 4
#define DPMAIF_TRAFFIC_MONITOR_INTERVAL 0
#define DPMAIF_UL_DRB_ENTRY_WORD 2
#define UIDMASK 0x80000000u
#define DMA_TO_DEVICE 1
#define likely(x) (x)
#define unlikely(x) (x)
#define OUT 1
#define TX_FULL 1
#define TX_IRQ 2
#define DATA_CHECK_FAIL -7
#define CCCI_DUMP_MEM_DUMP 0
#define READ_ONCE(n) (n)
#define wq_has_sleeper(q) (false)
#define wake_up_interruptible_all(q) (++(q)->wakes)
#define CCCI_DEBUG_LOG(...) do { } while (0)
#define dpmaif_dump_register(...) do { } while (0)
#define dpmaif_dump_txq_history(...) do { } while (0)
#define dpmaif_dump_txq_remain(...) do { } while (0)
#define MODEM_CAP_TXBUSY_STOP 1
#define HW_REG_CHK_FAIL -2
#define MD_FORCE_ASSERT_BY_AP_Q0_BLOCKED 1
#define CCCI_ERR_INVALID_QUEUE_INDEX -1
#define CCCI_ERR_HIF_NOT_POWER_ON 200
#define DPMAIF_HIF_ID 2
#define CCMNI_ERR_TX_OK 0
#define CCMNI_ERR_TX_BUSY 1
#define CCMNI_ERR_MD_NO_READY 2
#define CCMNI_ERR_TX_INVAL 3
#define NET "net"
#define skb_cow_head(skb,n) (0)
#define TAG "dpmaif"
#define DES_DTYP_PD 0x00
#define DES_DTYP_MSG 0x01
#define smp_mb() do { } while (0)
#define wmb() do { } while (0)
#ifdef _DPMAIF_MED_SUPPORT_
#define wait_event_interruptible_exclusive(wq, cond) \
    ((cond) ? 0 : (fault_while_waiting(&(wq)), assert(cond), 0))
#else
#define wait_event_interruptible_exclusive(wq, cond) (0)
#endif
#define CCCI_NOTICE_LOG(...) do { } while (0)
#define CCCI_ERROR_LOG(md, tag, ...) test_log(&err_logs, __VA_ARGS__)
#define ERESTARTSYS 512

typedef struct { int value; } atomic_t;
#define ATOMIC_INIT(i) { (i) }
#define atomic_read(a) ((a)->value)
#define atomic_set(a, i) ((a)->value = (i))
#define atomic_sub(i, a) ((a)->value -= (i))
#define atomic_add(i, a) ((a)->value += (i))
#define atomic_cmpxchg(a, old, new) ((a)->value == (old) ? ((a)->value = (new), (old)) : (a)->value)
#define atomic_inc_return(a) (++(a)->value)

typedef struct { int locked; } spinlock_t;
typedef struct { unsigned int wakes; } wait_queue_head_t;
struct workqueue_struct { int dummy; };
struct delayed_work { int dummy; };
struct device { int dummy; };
struct sk_buff;

typedef struct {
    void *addr;
    unsigned int size;
} skb_frag_t;

struct skb_shared_info {
    unsigned char nr_frags;
    struct sk_buff *frag_list;
    skb_frag_t frags[MAX_SKB_FRAGS];
};

struct sk_buff {
    unsigned char *data;
    unsigned int len;
    unsigned int data_len;
    unsigned int mark;
    unsigned short protocol;
    struct skb_shared_info shinfo;
};

struct ccci_header {
    u32 data[2];
    u16 channel:16;
    u16 seq_num:15;
    u16 assert_bit:1;
    u32 reserved;
} __attribute__((packed));

@STRUCTS@

struct rg_med_link;
#ifdef _DPMAIF_MED_SUPPORT_
#include <linux/rg500l_med.h>
@LINK_TYPES@
static struct rg_med_owner owner;
static struct rg_med_link med_link = {.owner = &owner, .state = RG_MED_UP};
#endif

enum hifdpmaif_state {
    HIFDPMAIF_STATE_PWROFF,
    HIFDPMAIF_STATE_PWRON,
};

struct ccci_hif_traffic {
    unsigned long logic_ch_pkt_pre_cnt[32];
};

struct test_ops { void (*dump_status)(int, int, void *, int); };
struct hif_dpmaif_ctrl {
    const struct test_ops *ops;
    enum hifdpmaif_state dpmaif_state;
    atomic_t wakeup_src;
    struct dpmaif_tx_queue txq[DPMAIF_TXQ_NUM];
    unsigned char md_id;
    struct ccci_hif_traffic traffic_info;
    unsigned int tx_pre_traffic_monitor[DPMAIF_TXQ_NUM];
};

static struct hif_dpmaif_ctrl *dpmaif_ctrl;
static struct hif_dpmaif_ctrl ctrl;
static struct device test_dev;

static atomic_t dpmaif_tx_dma_fail_cnt = ATOMIC_INIT(0);

#define RING_MAX 16
static unsigned char drb_mem[RING_MAX * 8] __attribute__((aligned(8)));
static struct dpmaif_drb_skb skb_records[RING_MAX];
static unsigned char packet[128];
static unsigned char frags[3][32];
static unsigned char header_copy[16];
static struct sk_buff skb;
static unsigned char *orig_data;
static unsigned int orig_len;

static int map_count;
static int map_fail = -1;
static dma_addr_t map_addr[MAX_SKB_FRAGS + 1];
static unsigned int map_len[MAX_SKB_FRAGS + 1];
static int unmap_count;
static dma_addr_t unmap_addr[MAX_SKB_FRAGS + 1];
static unsigned int unmap_len[MAX_SKB_FRAGS + 1];
static int wcnt_calls;
static int doorbell_error;
static int release_at_stop, deferred_release, wakes, frees;
static bool queue_stopped;
static int dpmaif_relase_tx_buffer(unsigned char q_num, unsigned int release_cnt);
static unsigned int wcnt_words;
static int warn_logs;
static int err_logs;
static int tx_wr_during_map;
static int expected_wcnt_wr = -1;
static void (*lock_hook)(void);

static void test_log(int *counter, const char *fmt, ...)
{
    (void)fmt;
    (*counter)++;
}

#define pr_warn_ratelimited(fmt, ...) test_log(&warn_logs, fmt, ##__VA_ARGS__)
#define pr_err_ratelimited(fmt, ...) test_log(&err_logs, fmt, ##__VA_ARGS__)

static inline struct skb_shared_info *skb_shinfo(struct sk_buff *skb)
{
    return &skb->shinfo;
}

static inline unsigned int skb_headlen(const struct sk_buff *skb)
{
    return skb->len - skb->data_len;
}

static inline unsigned int skb_frag_size(const skb_frag_t *frag)
{
    return frag->size;
}

static inline void *skb_frag_address(const skb_frag_t *frag)
{
    return frag->addr;
}

static inline unsigned char *skb_pull(struct sk_buff *skb, unsigned int len)
{
    assert(skb->len >= len);
    skb->len -= len;
    skb->data += len;
    return skb->data;
}

static inline unsigned char *skb_push(struct sk_buff *skb, unsigned int len)
{
    skb->len += len;
    skb->data -= len;
    return skb->data;
}

static void lock_acquire(spinlock_t *lock)
{
    assert(!lock->locked);
    lock->locked = 1;
    if (lock_hook) {
        void (*hook)(void) = lock_hook;

        lock_hook = NULL;
        hook();
    }
}

static void lock_release(spinlock_t *lock)
{
    assert(lock->locked);
    lock->locked = 0;
    if (deferred_release) {
        int count = deferred_release;
        deferred_release = 0;
        assert(dpmaif_relase_tx_buffer(2, count) == count);
    }
}

#define spin_lock_irqsave(lock, flags) \
    do { (flags) = 0; lock_acquire(lock); } while (0)
#define spin_unlock_irqrestore(lock, flags) \
    do { (void)(flags); lock_release(lock); } while (0)

static inline struct device *ccci_md_get_dev_by_id(int md_id)
{
    (void)md_id;
    return &test_dev;
}

static inline unsigned int ccci_md_get_cap_by_id(int md_id)
{
    (void)md_id;
    /* The final completion arrives after the space check, before TX_FULL.
     * Deliver it as soon as its CPU can obtain the producer's lock. */
    if (release_at_stop) {
        int count = release_at_stop;
        release_at_stop = 0;
        if (ctrl.txq[2].tx_lock.locked)
            deferred_release = count;
        else
            assert(dpmaif_relase_tx_buffer(2, count) == count);
    }
    return MODEM_CAP_TXBUSY_STOP;
}

static void dpmaif_queue_broadcast_state(struct hif_dpmaif_ctrl *hif_ctrl,
    int state, int dir, int qno)
{
    assert(hif_ctrl == &ctrl && dir == OUT && qno == 2);
    if (state == TX_IRQ)
        wakes++;
    queue_stopped = state == TX_FULL;
}

static void ccci_free_skb(struct sk_buff *done)
{
    assert(done == &skb);
    frees++;
}

static void ccci_md_add_log_history(struct ccci_hif_traffic *tinfo, int dir,
    int queue_index, struct ccci_header *msg, int is_droped)
{
    (void)tinfo;
    (void)dir;
    (void)queue_index;
    (void)msg;
    (void)is_droped;
}

static void ccci_channel_update_packet_counter(unsigned long *cnt,
    struct ccci_header *ccci_h)
{
    cnt[ccci_h->channel]++;
}

static void ccci_md_force_assert(int md_id, int type, const char *str, int value)
{
    (void)md_id;
    (void)type;
    (void)str;
    (void)value;
}

#ifdef _DPMAIF_MED_SUPPORT_
#define ccci_hif_get_by_id(id) dpmaif_ctrl
#define smp_load_acquire(p) (*(p))
#define dma_rmb() ((void)0)
@MED_DRIVER@

enum tx_event { NO_EVENT, FAULT_MAPPING, FAULT_BUSY, FREEZE_READY, FAULT_POSTED, FAULT_WAITING };
static enum tx_event event;
static bool post_stuck;

static void fault_irq(void)
{
    const u32 request[] = {5, 5};

    event = NO_EVENT;
    assert(rg_med_irq(&owner, RG_MED_MBOX, rg_med_reply_pin.bit, request, 2) == -EIO);
    assert(med_link.state == RG_MED_FAULT);
}

static void fault_while_waiting(wait_queue_head_t *wq)
{
    assert(event == FAULT_WAITING && !ctrl.txq[2].tx_lock.locked && !wq->wakes);
    fault_irq();
    assert(wq->wakes);
}
#endif

#define DPMAIF_UL_ADD_UPDATE (1u << 31)
#define DPMAIF_UL_ADD_NOT_READY (1u << 31)
#define DPMAIF_ULQ_ADD_DESC_CH_n(qno) (0xb0 + 4 * (qno))
#define DPMAIF_PD_UL_DBG_STA2 0x88
#define DUMP_FLAG_REG 4
static void dump_status(int id, int flag, void *data, int len)
{
    assert(id == DPMAIF_HIF_ID && flag == DUMP_FLAG_REG && !data && len == -1);
}
static const struct test_ops ops = { dump_status };

static unsigned int read_ul(unsigned int reg)
{
    if (reg == DPMAIF_PD_UL_DBG_STA2)
        return 0;
    assert(reg == DPMAIF_ULQ_ADD_DESC_CH_n(2) && ctrl.txq[2].tx_lock.locked);
#ifdef _DPMAIF_MED_SUPPORT_
    assert(!med_link.lock.locked);
    if (event == FAULT_BUSY) {
        fault_irq();
        return DPMAIF_UL_ADD_NOT_READY;
    }
    if (event == FREEZE_READY) {
        event = NO_EVENT;
        assert(!rg_med_freeze(&med_link));
    }
    if (event == FAULT_POSTED && wcnt_calls) {
        fault_irq();
        post_stuck = true;
    }
    if (post_stuck)
        return DPMAIF_UL_ADD_NOT_READY;
#endif
    return doorbell_error ? DPMAIF_UL_ADD_NOT_READY : 0;
}

static void write_ul(unsigned int reg, unsigned int cmd)
{
    assert(reg == DPMAIF_ULQ_ADD_DESC_CH_n(2) && (cmd & DPMAIF_UL_ADD_UPDATE));
    assert(ctrl.txq[2].tx_lock.locked);
#ifdef _DPMAIF_MED_SUPPORT_
    assert(med_link.lock.locked && med_link.state == RG_MED_UP);
#endif
    if (expected_wcnt_wr >= 0)
        assert(ctrl.txq[2].drb_wr_idx == expected_wcnt_wr);
    wcnt_calls++;
    wcnt_words = cmd & 0xffff;
}
#define DPMA_READ_PD_UL(reg) read_ul(reg)
#define DPMA_WRITE_PD_UL(reg, value) write_ul(reg, value)
@DOORBELL@

static dma_addr_t dma_map_single(struct device *dev, void *addr, size_t len,
    int dir)
{
    int index = map_count;

    (void)dev;
    (void)addr;
    (void)dir;
    assert(index < MAX_SKB_FRAGS + 1);
    assert(dpmaif_ctrl->txq[2].tx_lock.locked);
    assert(dpmaif_ctrl->txq[2].drb_wr_idx == tx_wr_during_map);
    map_addr[index] = 0x10000000 + (dma_addr_t)index * 0x1000;
    map_len[index] = len;
    map_count++;
#ifdef _DPMAIF_MED_SUPPORT_
    if (event == FAULT_MAPPING && index == 1)
        fault_irq();
#endif
    if (index == map_fail)
        return (dma_addr_t)-1;
    return map_addr[index];
}

static int dma_mapping_error(struct device *dev, dma_addr_t addr)
{
    (void)dev;
    return addr == (dma_addr_t)-1;
}

static void dma_unmap_single(struct device *dev, dma_addr_t addr, size_t len,
    int dir)
{
    (void)dev;
    (void)dir;
    /* Completions unmap outside the lock, rollback still owns the writer. */
    if (ctrl.txq[2].tx_lock.locked)
        assert(ctrl.txq[2].drb_wr_idx == tx_wr_during_map);
    assert(unmap_count < MAX_SKB_FRAGS + 1);
    unmap_addr[unmap_count] = addr;
    unmap_len[unmap_count] = len;
    unmap_count++;
}

@FUNCTIONS@

struct port_t { int hif_id; const char *name; };
struct ccmni_ch { unsigned short tx, dl_ack; };
static struct ccmni_ch *get_ch(int md_id, int index) {
    static struct ccmni_ch channel = { 26, 26 };
    return &channel;
}
static struct { struct ccmni_ch *(*get_ch)(int, int); } ccmni_ops = {get_ch};
static struct port_t *find_net_port_by_ccmni_idx(int md, int index) {
    static struct port_t port = { DPMAIF_HIF_ID, "ccmni1" };
    return &port;
}
static int port_net_send_skb_to_md(struct port_t *port, int ack, struct sk_buff *packet) {
    return dpmaif_tx_send_skb(0, 2, packet, 0, 0);
}

@PORT_SEND@

static void race(void)
{
    assert(dpmaif_ctrl->txq[2].tx_lock.locked);
    dpmaif_ctrl->txq[2].drb_wr_idx = 6;
    dpmaif_ctrl->txq[2].tx_budget.value--;
}

static void reset_state(int ring, int wr, int rel, int nr_frags)
{
    struct dpmaif_tx_queue *q = &ctrl.txq[2];
    struct ccci_header *ccci_h;
    unsigned int i, data_len = 0;

    memset(&ctrl, 0, sizeof(ctrl));
    memset(drb_mem, 0xee, sizeof(drb_mem));
    memset(skb_records, 0xee, sizeof(skb_records));
    memset(&skb, 0, sizeof(skb));
    memset(packet, 0, sizeof(packet));
    dpmaif_ctrl = &ctrl;
    ctrl.ops = &ops;
    ctrl.dpmaif_state = HIFDPMAIF_STATE_PWRON;
    ctrl.md_id = 0;

    q->index = 2;
    q->que_started = true;
    q->drb_base = drb_mem;
    q->drb_skb_base = skb_records;
    q->drb_size_cnt = ring;
    q->drb_wr_idx = wr;
    q->drb_rel_rd_idx = rel;
    q->drb_rd_idx = rel;
    q->tx_budget.value = ringbuf_writeable(ring, rel, wr);

    for (i = 0; i < (unsigned int)nr_frags; i++) {
        memset(frags[i], 0x80 + i, sizeof(frags[i]));
        skb.shinfo.frags[i].addr = frags[i];
        skb.shinfo.frags[i].size = 8 + i;
        data_len += 8 + i;
    }
    skb.shinfo.nr_frags = nr_frags;
    skb.shinfo.frag_list = NULL;
    skb.data = packet + 8;
    skb.len = 16 + 24 + data_len;
    skb.data_len = data_len;
    skb.protocol = 0x0800;
    ccci_h = (struct ccci_header *)skb.data;
    ccci_h->data[0] = 5;
    ccci_h->data[1] = 0x1234;
    memcpy(header_copy, skb.data, sizeof(header_copy));
    orig_data = skb.data;
    orig_len = skb.len;

    map_count = 0;
    map_fail = -1;
    unmap_count = 0;
    wcnt_calls = 0;
    wcnt_words = 0;
    warn_logs = 0;
    err_logs = 0;
    tx_wr_during_map = wr;
    expected_wcnt_wr = -1;
    lock_hook = NULL;
    release_at_stop = deferred_release = wakes = frees = doorbell_error = 0;
    queue_stopped = false;
    dpmaif_tx_dma_fail_cnt.value = 0;
}

static int drb_is_zero(unsigned int index)
{
    unsigned int i;

    for (i = 0; i < 8; i++) {
        if (drb_mem[index * 8 + i] != 0)
            return 0;
    }
    return 1;
}

static int skb_record_is_zero(unsigned int index)
{
    unsigned int i;

    for (i = 0; i < sizeof(struct dpmaif_drb_skb); i++) {
        if (((unsigned char *)&skb_records[index])[i] != 0)
            return 0;
    }
    return 1;
}

static void success(void)
{
    struct dpmaif_drb_msg *msg;
    struct dpmaif_drb_pd *pd;
    struct dpmaif_drb_skb *rec;

    reset_state(16, 14, 12, 2);
    expected_wcnt_wr = 2;
    assert(dpmaif_tx_send_skb(0, 2, &skb, 0, 0) == 0);

    assert(skb.data == orig_data + sizeof(struct ccci_header));
    assert(skb.len == orig_len - sizeof(struct ccci_header));
    assert(map_count == 3);
    assert(map_len[0] == 24 && map_len[1] == 8 && map_len[2] == 9);
    assert(unmap_count == 0);
    assert(wcnt_calls == 1 && wcnt_words == 8);
    assert(ctrl.txq[2].drb_wr_idx == 2);
    assert(ctrl.txq[2].tx_budget.value == 9);
    assert(!ctrl.txq[2].tx_lock.locked);
    assert(warn_logs == 0 && err_logs == 0);
    assert(dpmaif_tx_dma_fail_cnt.value == 0);

    msg = (struct dpmaif_drb_msg *)(drb_mem + 14 * 8);
    assert(msg->dtyp == DES_DTYP_MSG && msg->c_bit == 1);
    assert(msg->channel_id == 5);
    assert((unsigned int)msg->packet_len == orig_len - 16);

    pd = (struct dpmaif_drb_pd *)(drb_mem + 15 * 8);
    assert(pd->dtyp == DES_DTYP_PD && pd->c_bit == 1);
    assert((unsigned int)pd->data_len == 24);
    assert((u32)pd->p_data_addr == (u32)map_addr[0]);

    pd = (struct dpmaif_drb_pd *)(drb_mem + 0 * 8);
    assert(pd->dtyp == DES_DTYP_PD && pd->c_bit == 1);
    assert((unsigned int)pd->data_len == 8);
    assert((u32)pd->p_data_addr == (u32)map_addr[1]);

    pd = (struct dpmaif_drb_pd *)(drb_mem + 1 * 8);
    assert(pd->dtyp == DES_DTYP_PD && pd->c_bit == 0);
    assert((unsigned int)pd->data_len == 9);
    assert((u32)pd->p_data_addr == (u32)map_addr[2]);

    rec = &skb_records[14];
    assert(rec->skb == &skb && rec->is_msg);
    assert(!rec->is_frag && !rec->is_last_one);
    assert(rec->drb_idx == 14 && rec->data_len == 0);
    rec = &skb_records[15];
    assert(rec->skb == &skb && !rec->is_msg && !rec->is_frag);
    assert(!rec->is_last_one && rec->data_len == 24);
    assert(rec->phy_addr == map_addr[0]);
    rec = &skb_records[0];
    assert(rec->skb == &skb && !rec->is_msg && rec->is_frag);
    assert(!rec->is_last_one && rec->data_len == 8);
    assert(rec->phy_addr == map_addr[1]);
    rec = &skb_records[1];
    assert(rec->skb == &skb && !rec->is_msg && rec->is_frag);
    assert(rec->is_last_one && rec->data_len == 9);
    assert(rec->phy_addr == map_addr[2]);
}

static void locked_full(void)
{
    unsigned int i;

    reset_state(8, 5, 0, 0);
    lock_hook = race;
    assert(dpmaif_tx_send_skb(0, 2, &skb, 0, 0) == -EBUSY);

    assert(skb.data == orig_data && skb.len == orig_len);
    assert(memcmp(skb.data, header_copy, sizeof(header_copy)) == 0);
    assert(ctrl.txq[2].drb_wr_idx == 6);
    assert(ctrl.txq[2].tx_budget.value == 1 && queue_stopped);
    assert(!ctrl.txq[2].tx_lock.locked);
    assert(map_count == 0 && unmap_count == 0 && wcnt_calls == 0);
    assert(err_logs == 0 && dpmaif_tx_dma_fail_cnt.value == 0);
    for (i = 0; i < sizeof(drb_mem); i++)
        assert(drb_mem[i] == 0xee);
    for (i = 0; i < sizeof(skb_records); i++)
        assert(((unsigned char *)skb_records)[i] == 0xee);
}

static void map_first(void)
{
    static const unsigned int used[] = {14, 15, 0, 1};
    unsigned int i;

    reset_state(16, 14, 12, 2);
    map_fail = 0;
    assert(dpmaif_tx_send_skb(0, 2, &skb, 0, 0) == -1);

    assert(skb.data == orig_data && skb.len == orig_len);
    assert(memcmp(skb.data, header_copy, sizeof(header_copy)) == 0);
    assert(map_count == 1 && unmap_count == 0 && wcnt_calls == 0);
    assert(ctrl.txq[2].drb_wr_idx == 14);
    assert(ctrl.txq[2].tx_budget.value == 13);
    assert(!ctrl.txq[2].tx_lock.locked);
    assert(warn_logs == 0 && err_logs == 1);
    assert(dpmaif_tx_dma_fail_cnt.value == 1);
    for (i = 0; i < 4; i++) {
        assert(drb_is_zero(used[i]));
        assert(skb_record_is_zero(used[i]));
    }
}

static void map_later(void)
{
    static const unsigned int used[] = {14, 15, 0, 1};
    unsigned int i;

    reset_state(16, 14, 12, 2);
    map_fail = 2;
    assert(dpmaif_tx_send_skb(0, 2, &skb, 0, 0) == -1);

    assert(skb.data == orig_data && skb.len == orig_len);
    assert(memcmp(skb.data, header_copy, sizeof(header_copy)) == 0);
    assert(map_count == 3 && unmap_count == 2 && wcnt_calls == 0);
    assert(unmap_addr[0] == map_addr[0] && unmap_len[0] == 24);
    assert(unmap_addr[1] == map_addr[1] && unmap_len[1] == 8);
    assert(ctrl.txq[2].drb_wr_idx == 14);
    assert(ctrl.txq[2].tx_budget.value == 13);
    assert(!ctrl.txq[2].tx_lock.locked);
    assert(warn_logs == 0 && err_logs == 1);
    assert(dpmaif_tx_dma_fail_cnt.value == 1);
    for (i = 0; i < 4; i++) {
        assert(drb_is_zero(used[i]));
        assert(skb_record_is_zero(used[i]));
    }
}

/* The ring contains seven previously submitted linear packets; one credit
 * remains, so another two-descriptor packet must be returned intact. */
static void fill_ring(void)
{
    reset_state(16, 14, 0, 0);
    for (unsigned int i = 0; i < 14; i += 2) {
        set_drb_msg(2, i, 24, 0, 1, 0);
        set_drb_payload(2, i + 1, 0x1000 + i, 24, 1);
        record_drb_skb(2, i + 1, &skb, 0, 0, 1, 0x1000 + i, 24);
    }
}

static void last_completion(void)
{
    fill_ring();
    release_at_stop = 14;
    assert(dpmaif_tx_send_skb(0, 2, &skb, 0, 0) == -EBUSY);
    assert(skb.data == orig_data && skb.len == orig_len);
    assert(memcmp(skb.data, header_copy, sizeof(header_copy)) == 0);
    assert(!queue_stopped); /* no more completions can wake a stranded queue */
    assert(frees == 7 && unmap_count == 7 && wakes == 1);
    assert(dpmaif_tx_send_skb(0, 2, &skb, 0, 0) == 0);
}

static void port_retry(void)
{
    unsigned char old_header[sizeof(struct ccci_header)];
    fill_ring();
    skb_pull(&skb, sizeof(old_header));
    memset(skb.data - sizeof(old_header), 0xa5, sizeof(old_header));
    memcpy(old_header, skb.data - sizeof(old_header), sizeof(old_header));
    assert(ccmni_send_pkt(0, 1, &skb, 0) == CCMNI_ERR_TX_BUSY);
    assert(skb.data == orig_data + sizeof(old_header) && skb.len == orig_len - sizeof(old_header));
    assert(!memcmp(skb.data - sizeof(old_header), old_header, sizeof(old_header)));
    assert(dpmaif_relase_tx_buffer(2, 14) == 14);
    map_fail = 0;
    assert(ccmni_send_pkt(0, 1, &skb, 0) == CCMNI_ERR_TX_INVAL);
    map_fail = -1;
    assert(ccmni_send_pkt(0, 1, &skb, 0) == CCMNI_ERR_TX_OK);
    assert(wcnt_calls == 1);
}

static void reclaim_threshold(void)
{
    fill_ring();
    assert(dpmaif_tx_send_skb(0, 2, &skb, 0, 0) == -EBUSY && queue_stopped);
    assert(dpmaif_relase_tx_buffer(2, 1) == 1);
    assert(queue_stopped && wakes == 0); /* exactly size / 8 */
    assert(dpmaif_relase_tx_buffer(2, 3) == 3);
    assert(!queue_stopped && frees == 2 && wakes == 1);
    assert(dpmaif_relase_tx_buffer(2, 10) == 10);
    assert(frees == 7 && wakes == 1 && ctrl.txq[2].tx_budget.value == 15);
}

static void doorbell_refused(void)
{
    reset_state(16, 14, 12, 2);
    doorbell_error = HW_REG_CHK_FAIL;
    assert(dpmaif_tx_send_skb(0, 2, &skb, 0, 0) == HW_REG_CHK_FAIL);
    assert(skb.data == orig_data && skb.len == orig_len && wcnt_calls == 0);
    assert(memcmp(skb.data, header_copy, sizeof(header_copy)) == 0);
    assert(unmap_count == 3 && ctrl.txq[2].drb_wr_idx == 14);
    assert(ctrl.txq[2].tx_budget.value == 13);
    for (unsigned int i = 0; i < 4; i++) {
        unsigned int index = (14 + i) % 16;
        assert(drb_is_zero(index) && skb_record_is_zero(index));
    }
}

#ifdef _DPMAIF_MED_SUPPORT_
static void med_stop_race(const char *name)
{
    if (!strcmp(name, "med_wait")) {
        fill_ring();
        event = FAULT_WAITING;
        assert(dpmaif_tx_send_skb(0, 2, &skb, 0, 1) == -CCCI_ERR_HIF_NOT_POWER_ON);
        assert(!map_count && !wcnt_calls && ctrl.txq[2].tx_budget.value == 1);
        assert(skb.data == orig_data && skb.len == orig_len);
        return;
    }

    reset_state(16, 14, 12, 2);
    if (!strcmp(name, "med_posted")) {
        event = FAULT_POSTED;
        assert(!dpmaif_tx_send_skb(0, 2, &skb, 0, 0));
        assert(post_stuck && med_link.state == RG_MED_FAULT && wcnt_calls == 1);
        assert(map_count == 3 && !unmap_count && ctrl.txq[2].tx_budget.value == 9);
        assert(ctrl.txq[2].drb_wr_idx == 2 && skb_records[1].skb == &skb);
        assert(dpmaif_tx_send_skb(0, 2, &skb, 0, 0) == -CCCI_ERR_HIF_NOT_POWER_ON);
        assert(wcnt_calls == 1 && !unmap_count);
        return;
    }

    if (!strcmp(name, "med_mapping"))
        event = FAULT_MAPPING;
    else if (!strcmp(name, "med_busy"))
        event = FAULT_BUSY;
    else {
        assert(!strcmp(name, "med_freeze"));
        event = FREEZE_READY;
    }
    assert(dpmaif_tx_send_skb(0, 2, &skb, 0, 0) == -ENODEV);
    assert(event == NO_EVENT && !wcnt_calls && map_count == 3 && unmap_count == 3);
    assert(skb.data == orig_data && skb.len == orig_len && !memcmp(skb.data, header_copy, 16));
    assert(ctrl.txq[2].drb_wr_idx == 14 && ctrl.txq[2].tx_budget.value == 13);
    for (int i = 0; i < map_count; i++)
        assert(map_addr[i] == unmap_addr[i] && map_len[i] == unmap_len[i]);
    for (int i = 0; i < 4; i++)
        assert(drb_is_zero((14 + i) % 16) && skb_record_is_zero((14 + i) % 16));
}
#endif

int main(int argc, char **argv)
{
    assert(sizeof(struct ccci_header) == 16);
    assert(sizeof(struct dpmaif_drb_pd) == 8);
    assert(sizeof(struct dpmaif_drb_msg) == 8);
    if (argc != 2)
        return 2;
    if (!strcmp(argv[1], "success"))
        success();
    else if (!strcmp(argv[1], "locked_full"))
        locked_full();
    else if (!strcmp(argv[1], "map_first"))
        map_first();
    else if (!strcmp(argv[1], "map_later"))
        map_later();
    else if (!strcmp(argv[1], "last_completion"))
        last_completion();
    else if (!strcmp(argv[1], "port_retry"))
        port_retry();
    else if (!strcmp(argv[1], "reclaim_threshold"))
        reclaim_threshold();
    else if (!strcmp(argv[1], "doorbell_refused"))
        doorbell_refused();
#ifdef _DPMAIF_MED_SUPPORT_
    else if (!strncmp(argv[1], "med_", 4))
        med_stop_race(argv[1]);
#endif
    else
        return 2;
    return 0;
}
"""


class DpmaifTX(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        WORK.mkdir(parents=True, exist_ok=True)
        cls.tmp = tempfile.TemporaryDirectory(dir=WORK)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.directory = Path(cls.tmp.name)
        source = SOURCE.read_text()
        header = HEADER.read_text()
        code = HARNESS.replace("@STRUCTS@", "\n".join(
            structure(header, name) for name in (
                "dpmaif_drb_pd", "dpmaif_drb_msg", "dpmaif_drb_skb",
                "dpmaif_tx_queue"))).replace("@FUNCTIONS@", "\n".join(
                    definition(source, name) for name in (
                        "set_drb_msg", "set_drb_payload", "record_drb_skb",
                        "ringbuf_get_next_idx", "ringbuf_writeable",
                        "dpmaif_relase_tx_buffer", "dpmaif_txq_running", "dpmaif_tx_send_skb")))
        includes = TOP / "kernel/src/include"
        link = (includes / "linux/rg500l_med_link.h").read_text()
        code = (code.replace("@PORT_SEND@", definition(PORT.read_text(), "ccmni_send_pkt"))
                .replace("@LINK_TYPES@", "\n".join(structure(link, name) for name in (
                    "rg_med_owner", "rg_med_link")))
                .replace("@MED_DRIVER@", "\n".join([
                    *(definition(link, name) for name in (
                        "rg_med_poison", "rg_med_freeze", "rg_med_reset_request", "rg_med_receive")),
                    definition(source, "med_wake_tx_waiters"), definition(source, "rg_med_irq")]))
                .replace("@DOORBELL@", definition(SOURCE.with_name("dpmaif_drv.c").read_text(),
                                                  "drv_dpmaif_ul_add_wcnt")))
        for exe, flags in (("dpmaif_tx", []), ("med_tx", ["-D_DPMAIF_MED_SUPPORT_"])):
            subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter",
                 "-O2", "-I", str(includes), *flags, "-x", "c", "-", "-o", exe],
                input=code, text=True, cwd=cls.directory, check=True, timeout=20)

    def run_case(self, name):
        subprocess.run([str(self.directory / "dpmaif_tx"), name],
                       cwd=self.directory, check=True, timeout=10)

    def test_success_publishes_after_all_mappings(self):
        self.run_case("success")

    def test_locked_recheck_shortage_keeps_header_and_queue(self):
        self.run_case("locked_full")

    def test_first_mapping_failure_rolls_back(self):
        self.run_case("map_first")

    def test_later_mapping_failure_unmaps_and_rolls_back(self):
        self.run_case("map_later")

    def test_last_completion_before_stop(self):
        self.run_case("last_completion")

    def test_port_retries_only_backpressure_and_preserves_header(self):
        self.run_case("port_retry")

    def test_batch_reclaim_and_wake_threshold(self):
        self.run_case("reclaim_threshold")

    def test_refused_doorbell_returns_all_mappings(self):
        self.run_case("doorbell_refused")

    def test_med_fault_and_freeze_order_tx_publication(self):
        for case in ("success", "med_mapping", "med_busy", "med_freeze", "med_posted", "med_wait"):
            with self.subTest(case=case):
                subprocess.run([self.directory / "med_tx", case], check=True, timeout=3)
