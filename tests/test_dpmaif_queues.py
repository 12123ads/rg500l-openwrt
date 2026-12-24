"""Exercise CCCI DPMAIF queue mapping and queue-status dispatch as host C.

No kernel build and no device access.
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
WORK = TOP / "work/firmware"
PORT = TOP / "kernel/src/drivers/misc/mediatek/eccci/port"
RPC = PORT / "port_rpc.c"
CFG = PORT / "port_cfg.c"
PROXY = PORT / "port_proxy.c"


def definition(text, name):
    match = re.search(
        rf"^static [^\n]*\b{name}\([^;{{]*\n\{{.*?^\}}", text, re.M | re.S)
    if not match:
        raise ValueError(name)
    return match[0]


def dpmaif_macros(text):
    marker = "#else //For CPE/MIFI, data plane DPMAIF\n"
    start = text.index(marker) + len(marker)
    end = text.index("#define DATA_AT_CMD_Q", start)
    return text[start:text.index("\n", end) + 1]


QUEUES = r"""
#include <assert.h>
#include <stddef.h>

typedef unsigned int u32;

#define CCCI_NET_MINOR_BASE 200

enum {
	LHIF_HWQ_SW_DL = 0,
	LHIF_HWQ_SW_UL,
	LHIF_HWQ_AP_UL_Q0,
	LHIF_HWQ_AP_UL_Q1,
	LHIF_HWQ_DIRECT_DL,
};

struct port_t {
	unsigned char txq_index;
	unsigned char txq_exp_index;
	char *name;
};

struct ccci_rpc_queue_mapping {
	u32 net_if;
	u32 lhif_q;
};

#define CCCI_NORMAL_LOG(...) do { } while (0)
#define CCCI_ERROR_LOG(...) do { } while (0)

#define PORTS 2
static struct port_t ports[PORTS] = {
	{ .txq_index = 9, .txq_exp_index = 9, .name = "ccmni0" },
	{ .txq_index = 9, .txq_exp_index = 9, .name = "ccmni1" },
};

struct port_t *port_get_by_minor(int md_id, int minor)
{
	if (minor < CCCI_NET_MINOR_BASE ||
	    minor >= CCCI_NET_MINOR_BASE + PORTS)
		return NULL;
	return &ports[minor - CCCI_NET_MINOR_BASE];
}

@MACROS@

@FUNCTION@

static void reset(void)
{
	int i;

	for (i = 0; i < PORTS; i++) {
		ports[i].txq_index = 9;
		ports[i].txq_exp_index = 9;
	}
}

int main(void)
{
	struct ccci_rpc_queue_mapping remap;

	/* The port table and the RPC remap must select the same TX queue. */
#if defined(_DPMAIF_GEN98_CODA_)
	assert(DATA_TX_Q == 2);
	assert(DATA_TX_ACK_Q == 2);
	assert(DATA1_TX_Q == 2);
#else
	assert(DATA_TX_Q == 0);
	assert(DATA_TX_ACK_Q == 1);
	assert(DATA1_TX_Q == 0);
#endif
	assert(DATA_RX_Q == 0);
	assert(DATA1_RX_Q == 0);
	assert(DATA2_Q == 2);
	assert(DATA_MDT_Q == 0);

	reset();
	remap.net_if = 0;
	remap.lhif_q = LHIF_HWQ_AP_UL_Q0;
	assert(ccci_rpc_remap_queue(0, &remap) == 0);
	assert(ports[0].txq_index == DATA_TX_Q);
	assert(ports[0].txq_exp_index == (0xF0 | DATA_TX_ACK_Q));
	assert(ports[1].txq_index == 9);

	reset();
	remap.net_if = 1;
	remap.lhif_q = LHIF_HWQ_AP_UL_Q1;
	assert(ccci_rpc_remap_queue(0, &remap) == 0);
	assert(ports[1].txq_index == 3);
	assert(ports[1].txq_exp_index == (0xF0 | 0x3));
	assert(ports[0].txq_index == 9);

	reset();
	remap.net_if = 7;
	remap.lhif_q = LHIF_HWQ_AP_UL_Q0;
	assert(ccci_rpc_remap_queue(0, &remap) == -1);
	assert(ports[0].txq_index == 9 && ports[1].txq_index == 9);

	reset();
	remap.net_if = 0;
	remap.lhif_q = LHIF_HWQ_SW_DL;
	assert(ccci_rpc_remap_queue(0, &remap) == 0);
	assert(ports[0].txq_index == 9 && ports[0].txq_exp_index == 9);

	return 0;
}
"""

DISPATCH = r"""
#include <assert.h>
#include <stddef.h>

enum { IN = 0, OUT = 1 };

#define CCIF_HIF_ID 1
#define MD1_NET_HIF 2
#define MAX_HIF_NUM 5
#define MAX_QUEUE_NUM 16

enum MD_STATE {
	INVALID = 0,
	GATED,
	BOOT_WAITING_FOR_HS1,
	BOOT_WAITING_FOR_HS2,
	READY,
	EXCEPTION,
	RESET,
	WAITING_TO_STOP,
};

enum HIF_STATE {
	RX_IRQ,
	RX_FLUSH,
	TX_IRQ,
	TX_FULL,
};

struct list_head {
	struct list_head *next;
	struct list_head *prev;
};

#define LIST_HEAD_INIT(name) { &(name), &(name) }

static void list_add_tail(struct list_head *new, struct list_head *head)
{
	new->prev = head->prev;
	new->next = head;
	head->prev->next = new;
	head->prev = new;
}

static void list_init(struct list_head *head)
{
	head->next = head;
	head->prev = head;
}

#define list_entry(ptr, type, member) \
	((type *)((char *)(ptr) - offsetof(type, member)))

#define list_for_each_entry(pos, head, member)				\
	for (pos = list_entry((head)->next, typeof(*pos), member);	\
	     &pos->member != (head);					\
	     pos = list_entry(pos->member.next, typeof(*pos), member))

struct port_t;

struct port_ops {
	void (*queue_state_notify)(struct port_t *port, int dir, int qno,
				   unsigned int state);
};

struct port_t {
	int hif_id;
	unsigned char txq_index;
	unsigned char rxq_index;
	unsigned char txq_exp_index;
	unsigned char rxq_exp_index;
	struct list_head queue_entry;
	struct list_head exp_entry;
	struct port_ops *ops;
};

struct port_proxy {
	int md_id;
	int port_number;
	struct port_t *ports;
	struct list_head queue_ports[MAX_HIF_NUM][MAX_QUEUE_NUM];
	struct list_head exp_ports;
};

#define unlikely(x) (x)

static int ccci_fsm_get_md_state(int md_id)
{
	(void)md_id;
	return READY;
}

@FUNCTION@

#define PORTS 3
static struct port_t ports[PORTS];
static struct port_proxy proxy;
static unsigned int notices[PORTS];

static void count_notify(struct port_t *port, int dir, int qno,
			 unsigned int state)
{
	(void)dir;
	(void)qno;
	(void)state;
	notices[port - ports]++;
}

static struct port_ops net_ops = { .queue_state_notify = count_notify };

static void reset_proxy(unsigned char txq, unsigned char ack)
{
	int i, hif, q;

	for (hif = 0; hif < MAX_HIF_NUM; hif++)
		for (q = 0; q < MAX_QUEUE_NUM; q++)
			list_init(&proxy.queue_ports[hif][q]);
	list_init(&proxy.exp_ports);
	proxy.md_id = 0;
	proxy.port_number = PORTS;
	proxy.ports = ports;

	for (i = 0; i < PORTS; i++) {
		notices[i] = 0;
		list_init(&ports[i].queue_entry);
		list_init(&ports[i].exp_entry);
		ports[i].ops = &net_ops;
	}
	ports[0].hif_id = CCIF_HIF_ID;
	ports[0].txq_index = 4;
	ports[0].rxq_index = 4;
	ports[0].txq_exp_index = 0xF4;
	ports[0].rxq_exp_index = 0xF4;
	ports[1].hif_id = MD1_NET_HIF;
	ports[1].txq_index = txq;
	ports[1].rxq_index = 0;
	ports[1].txq_exp_index = 0xF0 | ack;
	ports[1].rxq_exp_index = 0xF0;
	ports[2].hif_id = MD1_NET_HIF;
	ports[2].txq_index = txq;
	ports[2].rxq_index = 0;
	ports[2].txq_exp_index = 0xF0 | ack;
	ports[2].rxq_exp_index = 0xF0;

	for (i = 1; i < PORTS; i++)
		list_add_tail(&ports[i].queue_entry,
			      &proxy.queue_ports[MD1_NET_HIF][0]);
}

static void expect(unsigned int normal, unsigned int data, unsigned int data1)
{
	assert(notices[0] == normal);
	assert(notices[1] == data);
	assert(notices[2] == data1);
}

int main(void)
{
	/* RX0 is dispatched from its RX queue bucket, once per CCMNI. */
	reset_proxy(2, 2);
	proxy_dispatch_queue_status(&proxy, MD1_NET_HIF, 0, IN, RX_FLUSH);
	expect(0, 1, 1);

	/* GEN98 TX data and ACK share queue 2; the fallback must reach CCMNI
	 * past the non-network ports and notify each one exactly once.
	 */
	notices[0] = notices[1] = notices[2] = 0;
	proxy_dispatch_queue_status(&proxy, MD1_NET_HIF, 2, OUT, TX_FULL);
	expect(0, 1, 1);
	notices[0] = notices[1] = notices[2] = 0;
	proxy_dispatch_queue_status(&proxy, MD1_NET_HIF, 2, OUT, TX_IRQ);
	expect(0, 1, 1);

	/* Legacy TX queue 0 already matches the RX0 bucket; no second pass. */
	reset_proxy(0, 1);
	proxy_dispatch_queue_status(&proxy, MD1_NET_HIF, 0, OUT, TX_FULL);
	expect(0, 1, 1);

	return 0;
}
"""


def compile_harness(directory, code, name, *flags):
    subprocess.run(
        ["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
         "-Wno-unused-parameter", "-O2", *flags, "-x", "c", "-", "-o", name],
        input=code, text=True, cwd=directory, check=True, timeout=60)


class DpmaifQueues(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        WORK.mkdir(parents=True, exist_ok=True)
        cls.tmp = tempfile.TemporaryDirectory(dir=WORK)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.directory = Path(cls.tmp.name)

        macros = dpmaif_macros(CFG.read_text())
        remap = definition(RPC.read_text(), "ccci_rpc_remap_queue")
        code = QUEUES.replace("@MACROS@", macros).replace("@FUNCTION@", remap)
        for name, flags in (("gen98", ("-D_DPMAIF_GEN98_CODA_",)),
                            ("legacy", ())):
            compile_harness(cls.directory, code, name, *flags)

        dispatch = DISPATCH.replace(
            "@FUNCTION@",
            definition(PROXY.read_text(), "proxy_dispatch_queue_status"))
        compile_harness(cls.directory, dispatch, "dispatch")

    def run_case(self, name):
        subprocess.run([str(self.directory / name)],
                       cwd=self.directory, check=True, timeout=10)

    def test_gen98_data_and_ack_use_queue_two(self):
        self.run_case("gen98")

    def test_legacy_mapping_unchanged(self):
        self.run_case("legacy")

    def test_network_queue_status_dispatch(self):
        self.run_case("dispatch")


class RegisterDump(unittest.TestCase):
    def test_aligned_dpmaif_mmio(self):
        from tests.test_nand_ubi import run_c
        WORK.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            tmp = Path(name)
            dma = TOP / "kernel/src/drivers/misc/mediatek/eccci/hif/ccci_hif_dpmaif.c"
            code = dma.read_text()
            body = code[code.index("static void dpmaif_dump_register("):
                        code.index("void dpmaif_dump_reg(void)")]
            self.assertNotIn("ccci_util_mem_dump(", body)
            self.assertIn("dpmaif_pd_wdma_base, 0x58 + 4", body)
            helper = code[code.index("static void dpmaif_dump_mmio("):
                          code.index("static void dpmaif_dump_register(")]
            run_c(tmp, r"""
#include <assert.h>
#include <stdint.h>
#include <stddef.h>
typedef uint32_t u32;
#define __iomem
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define IS_ALIGNED(n,a) (!((n)% (a)))
static void ccci_dump_write(int id, int t, int f, const char *format, ...)
{
    (void)id; (void)t; (void)f; (void)format;
}
static int pos, limit;
static unsigned int read32(void *base, int off)
{
    assert(base == (void *)0x1000 && !(off & 3) && off == pos && off+4 <= limit);
    pos += 4;
    return pos;
}
#define dpmaif_read32 read32
""" + helper + r"""
int main(void)
{
    int lengths[] = {4, 12, 16, 0x5c, 0xc4, 0x200};
    for (unsigned i=0; i<ARRAY_SIZE(lengths); i++) {
        pos=0; limit=lengths[i];
        dpmaif_dump_mmio(0,5,(void *)0x1000,limit);
        assert(pos==limit);
    }
    pos=0;
    dpmaif_dump_mmio(0,5,NULL,4);
    dpmaif_dump_mmio(0,5,(void *)0x1001,4);
    dpmaif_dump_mmio(0,5,(void *)0x1000,15);
    assert(!pos);
}
""")
