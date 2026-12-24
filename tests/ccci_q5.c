/* Process-local bindings for the production CCIF collector and port operations.
 * A ring entry holds two payload words so truncation and ordering are observable.
 * No modem, device node or network connection is opened.
 */
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include "constants.inc"

enum { NORMAL_DATA, CLDMA_NET_DATA, GATED, READY, INVALID };
enum { CRIT_USR_FS, CRIT_USR_MUXD, CRIT_USR_MDLOG, CRIT_USR_META };
enum { CCCI_ERR_CHANNEL_NUM_MIS_MATCH = 311, CCCI_ERR_DROP_PACKET = 317,
       CCCI_ERR_PORT_RX_FULL = 318, CCCI_ERR_INVALID_QUEUE_INDEX = 321,
       CCCI_ERR_HIF_NOT_POWER_ON = 322, CCCI_ERR_INVALID_PARAM = 1 };
enum { AP_IPC_LWAPROXY = 4, CCCI_IPC_MINOR_BASE = 100, ERESTARTSYS = 512 };
#define CCCI_MAGIC_NUM 0xffffffffU
#define atomic_read atomic_load
#define atomic_set atomic_store
#define atomic_inc(p) atomic_fetch_add(p, 1)
#define atomic_dec(p) atomic_fetch_sub(p, 1)
#define atomic_cmpxchg(p, old, newval) __sync_val_compare_and_swap((int *)(p), old, newval)
#define set_bit(n, p) __atomic_fetch_or(p, 1UL << (n), __ATOMIC_SEQ_CST)
#define clear_bit(n, p) __atomic_fetch_and(p, ~(1UL << (n)), __ATOMIC_SEQ_CST)
#define test_bit(n, p) (!!(__atomic_load_n(p, __ATOMIC_SEQ_CST) & (1UL << (n))))
#define READ_ONCE(p) __atomic_load_n(&(p), __ATOMIC_SEQ_CST)
#define spin_lock_irqsave(lock, flags) pthread_mutex_lock(lock)
#define spin_unlock_irqrestore(lock, flags) pthread_mutex_unlock(lock)
#define spin_lock_irq(lock) pthread_mutex_lock(lock)
#define spin_unlock_irq(lock) pthread_mutex_unlock(lock)
#define wait_event_interruptible_locked_irq(...) (abort(), 0)
#define likely(x) (x)
#define unlikely(x) (x)
#define CCCI_ERROR_LOG(...)
#define CCCI_DEBUG_LOG(...)
#define CCCI_NORMAL_LOG(...)
#define CCCI_NOTICE_LOG(...)
#define ccci_event_log(...)
#define WARN_ON(x) assert(!(x))
#define CHECK_MD_ID(x) assert((x) == 0)
#define __pm_wakeup_event(...)
#define wake_up_all_locked(...)
#define port_ch_dump(...)
#define set_udc_status(...) abort()
#define nonseekable_open(...)
#define strscpy(dst, src) snprintf(dst, sizeof(dst), "%s", src)
#define copy_to_user(dst, src, n) (memcpy(dst, src, n), 0)
#define iminor(n) ((n)->minor)
#define imajor(n) 0
#define ccci_fsm_get_md_state(md) READY
#define ccci_get_ccmni_channel(...) (abort(), -1)
#define ccci_hif_get_by_id(id) (&controller)
#define ccci_get_per_md_data(id) NULL
#define IS_PASS_SKB(...) 0
#define local_clock() 0
#define ccci_md_get_cap_by_id(md) 0
#define MODEM_CAP_TXBUSY_STOP 1
#define ccif_check_flow_ctrl(...) abort()
#define ccci_md_check_rx_seq_num(...)
#define ccci_md_add_log_history(...)
#define ccci_channel_update_packet_counter(...)

struct ccci_header { uint32_t data[2]; uint16_t channel, sequence; uint32_t reserved; };
struct lhif_header { unsigned char netif; };
struct ccmni_ch { int rx; };
struct packet { struct ccci_header header; uint32_t value, check; };
struct sk_buff {
    struct sk_buff *next;
    unsigned char *data;
    size_t len;
    struct packet storage;
};
struct sk_buff_head {
    struct sk_buff *first, *last;
    unsigned int qlen;
    pthread_mutex_t lock;
};
struct port_t;
struct port_ops {
    int (*recv_match)(struct port_t *, struct sk_buff *);
    int (*recv_skb)(struct port_t *, struct sk_buff *);
};
struct port_t {
    int md_id, rx_ch, minor, hif_id, current_pid, rx_length_th;
    unsigned int flags, rx_pkg_cnt, rx_drop_cnt, rx_busy_count;
    atomic_int usage_cnt;
    char current_common[16];
    const char *name;
    struct sk_buff_head rx_skb_list;
    struct { pthread_mutex_t lock; } rx_wq;
    struct port_ops *ops;
    void (*skb_handler)(struct port_t *, struct sk_buff *);
};
struct list_head { struct port_t *port; };
#define list_for_each_entry(p, list, field) for ((p) = (list)->port; (p); (p) = NULL)
struct port_proxy {
    int md_id;
    unsigned long critical_user_active;
    struct list_head rx_ch_ports[CCCI_MAX_CH_NUM];
};
static struct port_proxy proxy;
#define GET_PORT_PROXY(id) (&proxy)
struct file { struct port_t *private_data; int f_flags; };
struct inode { int minor; };
static struct { int pid; char comm[16]; } task = { 10, "q5-test" };
#define current (&task)
static struct port_t *port_get_by_node(int major, int minor) { return proxy.rx_ch_ports[minor].port; }

static void __skb_queue_head_init(struct sk_buff_head *q)
{
    q->first = q->last = NULL;
    q->qlen = 0;
}
static void __skb_queue_tail(struct sk_buff_head *q, struct sk_buff *s)
{
    s->next = NULL;
    if (q->last)
        q->last->next = s;
    else
        q->first = s;
    q->last = s;
    q->qlen++;
}
static struct sk_buff *__skb_dequeue(struct sk_buff_head *q)
{
    struct sk_buff *s = q->first;
    if (s) {
        q->first = s->next;
        s->next = NULL;
        if (!--q->qlen)
            q->last = NULL;
    }
    return s;
}
static void skb_queue_splice_init(struct sk_buff_head *src, struct sk_buff_head *dst)
{
    assert(!dst->qlen);
    dst->first = src->first;
    dst->last = src->last;
    dst->qlen = src->qlen;
    __skb_queue_head_init(src);
}
#define skb_queue_empty(q) (!(q)->qlen)
#define skb_peek(q) ((q)->first)
#define __skb_unlink(s, q) assert(__skb_dequeue(q) == (s))
#define skb_trim(s, n) ((s)->len = (n))
static unsigned char *skb_put(struct sk_buff *s, size_t n)
{
    assert(!s->len && n == sizeof(s->storage));
    s->len = n;
    return s->data;
}
static void skb_pull(struct sk_buff *s, size_t n)
{
    assert(n <= s->len);
    s->data += n;
    s->len -= n;
}
static atomic_int outstanding;
static struct sk_buff *ccci_alloc_skb(size_t size, int pool, int blocking)
{
    assert(size == sizeof(struct packet));
    struct sk_buff *s = calloc(1, sizeof(*s));
    assert(s);
    s->data = (unsigned char *)&s->storage;
    atomic_inc(&outstanding);
    return s;
}
static pthread_barrier_t cleanup_gate;
static _Thread_local int pause_at_free;
static void ccci_free_skb(struct sk_buff *s)
{
    if (pause_at_free) {
        pause_at_free = 0;
        pthread_barrier_wait(&cleanup_gate);
        pthread_barrier_wait(&cleanup_gate);
    }
    free(s);
    atomic_dec(&outstanding);
}

struct ccci_ringbuf { struct packet entries[96]; unsigned read, write; };
struct md_ccif_queue {
    struct ccci_ringbuf *ringbuf;
    unsigned char index, hif_id, debug_id;
    atomic_int rx_on_going;
    pthread_mutex_t rx_lock;
    int worker, qwork;
};
static struct md_ccif_ctrl {
    int md_id;
    atomic_int wakeup_src;
    unsigned wakeup_count;
    struct { long latest_q_rx_time[6]; } traffic_info;
    struct md_ccif_queue rxq[6];
} controller;
static struct md_ccif_queue *const q5 = &controller.rxq[5];
static struct ccci_ringbuf ring;
static long rx_data_cnt, pkg_num;
static int ccci_ringbuf_readable(int md, struct ccci_ringbuf *r)
{
    return r->read < r->write ? (int)sizeof(struct packet) : -1;
}
static int ccci_ringbuf_read(int md, struct ccci_ringbuf *r, void *dst, size_t size)
{
    assert(r->read < r->write && size == sizeof(struct packet));
    memcpy(dst, &r->entries[r->read], size);
    return 0;
}
static void ccci_ringbuf_move_rpointer(int md, struct ccci_ringbuf *r, size_t size)
{
    assert(r->read < r->write && size == sizeof(struct packet));
    r->read++;
}
static void queue_work(int worker, int *job) { *job = 1; }
static int md_ccif_op_give_more(unsigned char, unsigned char);
#define port_get_queue_no(...) 5
#define ccci_hif_ask_more_request(hif, queue) md_ccif_op_give_more(hif, queue)
#include "driver.inc"

static struct port_ops char_ops = { .recv_skb = port_char_recv_skb };
static struct port_t uart, mipc, fs_port, ccb;
static void init_port(struct port_t *p, int channel, const char *name)
{
    p->rx_ch = channel;
    p->minor = channel;
    p->name = name;
    p->ops = &char_ops;
    p->flags = PORT_F_ADJUST_HEADER;
    p->rx_length_th = MAX_QUEUE_LENGTH;
    pthread_mutex_init(&p->rx_skb_list.lock, NULL);
    pthread_mutex_init(&p->rx_wq.lock, NULL);
    proxy.rx_ch_ports[channel].port = p;
}
static int open_port(struct port_t *p, struct file *f)
{
    struct inode node = { .minor = p->minor };
    f->f_flags = O_NONBLOCK;
    return port_dev_open(&node, f);
}
static void close_port(struct file *f)
{
    struct inode node = { .minor = f->private_data->minor };
    assert(!port_dev_close(&node, f));
}
static void packets(struct port_t *p, unsigned first, unsigned last)
{
    for (unsigned value = first; value <= last; ++value) {
        assert(ring.write < sizeof(ring.entries) / sizeof(ring.entries[0]));
        ring.entries[ring.write++] = (struct packet){
            .header.channel = p->rx_ch, .value = value, .check = ~value
        };
    }
}
static void collect(int expected_rc, int expected_count)
{
    q5->qwork = 0;
    int count = -1;
    int rc = ccif_rx_collect(q5, 96, 1, &count);
    if (rc != expected_rc || count != expected_count) {
        fprintf(stderr, "Q5 consumed %d, rc=%d, next=%u/%u; expected %d, rc=%d\n",
                count, rc, ring.read, ring.write, expected_count, expected_rc);
        abort();
    }
}
static void read_packets(struct file *f, unsigned first, unsigned last)
{
    for (unsigned expected = first; expected <= last; ++expected) {
        uint32_t payload[2];
        assert(port_dev_read(f, (char *)payload, sizeof(payload), NULL) == sizeof(payload));
        if (payload[0] != expected || payload[1] != ~expected) {
            fprintf(stderr, "%s: first mismatching packet %u, expected %u\n",
                    f->private_data->name, payload[0], expected);
            abort();
        }
    }
}
static void empty(struct file *f)
{
    char buf;
    assert(port_dev_read(f, &buf, 1, NULL) == -EAGAIN);
}
static void reset_ring(void)
{
    assert(ring.read == ring.write && !atomic_load(&outstanding));
    ring.read = ring.write = 0;
    q5->qwork = 0;
}
static void rolling_window(void)
{
    struct file at, control;
    assert(!open_port(&mipc, &control));
    packets(&uart, 1, 40);
    packets(&mipc, 501, 501);
    collect(0, 41);
    read_packets(&control, 501, 501);
    assert(!open_port(&uart, &at));
    read_packets(&at, 9, 40);
    empty(&at);
    assert(uart.rx_drop_cnt == 8 && !(uart.flags & PORT_F_RX_FULLED));
    close_port(&at);
    close_port(&control);
    reset_ring();
    puts("ownerless: 1..40 consumed; MIPC 501 delivered; first open read 9..40; drops=8");
}
static void active_backpressure(void)
{
    struct file at, control;
    unsigned drops = uart.rx_drop_cnt;
    assert(!open_port(&uart, &at) && !open_port(&mipc, &control));
    packets(&uart, 1, 33);
    packets(&mipc, 502, 502);
    collect(-CCCI_ERR_PORT_RX_FULL, 32);
    empty(&control);
    uint32_t word;
    assert(port_dev_read(&at, (char *)&word, sizeof(word), NULL) == sizeof(word) && word == 1);
    assert(port_dev_read(&at, (char *)&word, sizeof(word), NULL) == sizeof(word) && word == ~1U);
    read_packets(&at, 2, 32);
    assert(q5->qwork);
    collect(0, 2);
    read_packets(&at, 33, 33);
    read_packets(&control, 502, 502);
    assert(uart.rx_drop_cnt == drops);
    close_port(&at);
    close_port(&control);
    reset_ring();
    puts("owned: 33 held; partial reads + 2..32 drain; retry delivered 33 then MIPC; drops=0");
}
static void *cleanup_thread(void *f)
{
    pause_at_free = 1;
    close_port(f);
    return NULL;
}
static void close_reopen(void)
{
    struct file old, fresh, control;
    unsigned drops = uart.rx_drop_cnt;
    assert(!open_port(&uart, &old) && !open_port(&mipc, &control));
    packets(&uart, 1, 33);
    packets(&mipc, 503, 503);
    collect(-CCCI_ERR_PORT_RX_FULL, 32);
    pthread_barrier_init(&cleanup_gate, NULL, 2);
    pthread_t thread;
    assert(!pthread_create(&thread, NULL, cleanup_thread, &old));
    pthread_barrier_wait(&cleanup_gate);
    assert(q5->qwork && !open_port(&uart, &fresh));
    collect(0, 2);
    packets(&uart, 34, 65);
    collect(-CCCI_ERR_PORT_RX_FULL, 31);
    pthread_barrier_wait(&cleanup_gate);
    assert(!pthread_join(thread, NULL));
    pthread_barrier_destroy(&cleanup_gate);
    assert(proxy_get_critical_user(&proxy, CRIT_USR_MUXD));
    read_packets(&fresh, 33, 64);
    assert(q5->qwork);
    collect(0, 1);
    read_packets(&fresh, 65, 65);
    read_packets(&control, 503, 503);
    assert(uart.rx_drop_cnt == drops + 32);
    close_port(&fresh);
    close_port(&control);
    assert(!proxy_get_critical_user(&proxy, CRIT_USR_MUXD));
    reset_ring();
    puts("close/reopen: held 33 + MIPC delivered; reopened owner read 33..65; only old 32 freed");
}
static void other_ports(void)
{
    struct file fs, a, b;
    packets(&mipc, 504, 504); /* Closed ordinary char port. */
    packets(&fs_port, 1, 33);
    collect(-CCCI_ERR_PORT_RX_FULL, 33);
    assert(!mipc.rx_skb_list.qlen);
    assert(!open_port(&fs_port, &fs));
    read_packets(&fs, 1, 32);
    assert(q5->qwork);
    collect(0, 1);
    read_packets(&fs, 33, 33);
    assert(!fs_port.rx_drop_cnt);
    close_port(&fs);
    assert(!open_port(&ccb, &a) && !open_port(&ccb, &b));
    close_port(&a);
    assert(atomic_read(&ccb.usage_cnt) == 1);
    close_port(&b);
    reset_ring();
    puts("other ports: closed MIPC dropped; FS retained 1..33 in order; CCB_CTRL allowed two owners");
}
struct opener { pthread_barrier_t *gate; struct file file; int rc; };
static void *contend(void *arg)
{
    struct opener *op = arg;
    pthread_barrier_wait(op->gate);
    op->rc = open_port(&uart, &op->file);
    return NULL;
}
static void exclusive_open(void)
{
    pthread_barrier_t gate;
    pthread_t threads[2];
    struct opener openers[2] = {{ .gate = &gate }, { .gate = &gate }};
    pthread_barrier_init(&gate, NULL, 2);
    for (int i = 0; i < 2; ++i)
        assert(!pthread_create(&threads[i], NULL, contend, &openers[i]));
    for (int i = 0; i < 2; ++i)
        assert(!pthread_join(threads[i], NULL));
    int winner = openers[0].rc == 0 ? 0 : 1;
    assert(!openers[winner].rc && openers[1-winner].rc == -EBUSY);
    assert(atomic_read(&uart.usage_cnt) == 1);
    close_port(&openers[winner].file);
    pthread_barrier_destroy(&gate);
    puts("simultaneous UART2 opens: one owner, one EBUSY");
}
int main(void)
{
    q5->ringbuf = &ring;
    q5->index = 5;
    pthread_mutex_init(&q5->rx_lock, NULL);
    init_port(&uart, CCCI_UART2_RX, "ttyC0");
    init_port(&mipc, CCCI_MIPC0_CHANNEL_RX, "ttyCMIPC0");
    init_port(&fs_port, CCCI_FS_RX, "fs");
    init_port(&ccb, CCCI_CCB_CTRL, "ccb_ctrl");
    rolling_window();
    active_backpressure();
    close_reopen();
    other_ports();
    exclusive_open();
    return 0;
}
