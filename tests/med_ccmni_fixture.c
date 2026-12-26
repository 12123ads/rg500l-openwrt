/* Exercise the real port -> CCMNI -> network/GRO callbacks with an skb. */
#include <arpa/inet.h>
#include <assert.h>
#include <linux/if_ether.h>
#include <linux/ip.h>
#include <linux/ipv6.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
#define __packed __attribute__((packed))
#define CHECKSUM_NONE 0
#define CHECKSUM_UNNECESSARY 1
#define DPMAIF_HIF_ID 2
#define MD1_NET_HIF DPMAIF_HIF_ID
#define MODEM_CAP_NAPI 1
#define ENABLE_WQ_GRO
#define IPV4_VERSION 0x40
#define IPV6_VERSION 0x60
#define PACKET_MULTICAST 2
#define NET "net"
#define GET_CCMNI_IDX(port) ((port)->minor - 200)
#define likely(x) (x)
#define unlikely(x) (x)

struct net_device {
	struct { unsigned int rx_packets, rx_bytes, multicast; } stats;
	u8 dev_addr[ETH_ALEN];
};
struct sk_buff {
	u8 *data;
	unsigned int len, ip_summed, pkt_type, protocol;
	struct net_device *dev;
};
struct napi_struct { int gro; };
struct ccmni_instance { struct net_device *dev; struct napi_struct *napi; int *spinlock; };
struct ccmni_ccci_ops { int md_ability; };
struct ccmni_ctl_block {
	struct ccmni_ccci_ops *ccci_ops;
	struct ccmni_instance *ccmni_inst[1];
	int ccmni_wakelock;
};
struct port_t { unsigned int hif_id, minor, md_id; const char *name; };
struct timespec64 { long tv_sec, tv_nsec; };
static struct ccmni_ctl_block *ccmni_ctl_blk[1];
static struct { int (*rx_callback)(int, int, struct sk_buff *, void *); } ccmni_ops;
static int mbim_ccmni_index[1] = {-1};
static unsigned long long rec_data_len;
static struct timespec64 starttime;
static unsigned int ccmni_rx_profile, br_mode;

static void quiet(const char *fmt, ...) {}
#define CCMNI_ERR_MSG(id, ...) quiet(__VA_ARGS__)
#define CCMNI_PR_DBG(id, ...) quiet(__VA_ARGS__)
#define CCCI_DEBUG_LOG(id, tag, ...) quiet(__VA_ARGS__)
#define ktime_get_real_ts64(ts) (*(ts) = (struct timespec64){0})
#define timespec64_sub(a, b) ((struct timespec64){a.tv_sec - b.tv_sec, a.tv_nsec - b.tv_nsec})
#define dev_kfree_skb(s) abort()
#define ccmni_is_multicast_addr(data, type) false
#define ccmni_make_multicast_frame(...) ((void)0)
#define ccmni_is_odu_v6_addr(dev, addr) false
#define ether_addr_copy(dst, src) ((void)0)
#define ccmni_make_etherframe(...) ((void)0)
#define cpu_to_be16 htons
#define skb_set_mac_header(s, n) assert((n) == -ETH_HLEN)
#define skb_reset_network_header(s) ((void)0)
#define ip_hdr(s) ((struct iphdr *)(s)->data)
#define ipv6_hdr(s) ((struct ipv6hdr *)(s)->data)
#define atomic_read(p) (*(p))
#define mbim_start_xmit(s, i) abort()
#define __pm_wakeup_event(...) ((void)0)
#define spin_lock_bh(p) ((void)0)
#define spin_unlock_bh(p) ((void)0)
#define preempt_disable() ((void)0)
#define preempt_enable() ((void)0)
#define ccmni_gro_flush(c) ((void)0)

static void skb_pull(struct sk_buff *s, unsigned int len)
{
	assert(s->len >= len);
	s->data += len;
	s->len -= len;
}

enum destination { NET_RX, WQ_GRO, NAPI_RX };
static enum destination expected_destination;
static unsigned int expected_sum, deliveries, flushes;
static u8 *expected_payload;
static struct net_device dev;

static void receive_skb(enum destination dst, struct sk_buff *skb)
{
	assert(dst == expected_destination && skb->dev == &dev && skb->len == 48);
	assert(skb->data == expected_payload && skb->ip_summed == expected_sum);
	deliveries++;
}

#define netif_rx_ni(s) receive_skb(NET_RX, s)
#define netif_receive_skb(s) receive_skb(NAPI_RX, s)
#define napi_gro_receive(n, s) receive_skb(WQ_GRO, s)
#define gro_normal_list(g) (flushes++)
#include "ccmni-rx-driver.h"

int main(int argc, char **argv)
{
	assert(argc == 2);
	bool med = atoi(argv[1]);
	struct ccmni_ccci_ops ops = {};
	struct napi_struct napi = {};
	struct ccmni_instance instance = {.dev = &dev, .napi = &napi};
	struct ccmni_ctl_block ctl = {.ccci_ops = &ops, .ccmni_inst = {&instance}};
	struct port_t port = {.minor = 200};
	ccmni_ctl_blk[0] = &ctl;
	ccmni_ops.rx_callback = ccmni_rx_callback;

	for (int network = NET_RX; network <= NAPI_RX; network++) {
		ops.md_ability = network == NAPI_RX ? MODEM_CAP_NAPI : 0;
		expected_destination = network;
		for (int transport = 0; transport < 2; transport++) {
			port.hif_id = transport ? DPMAIF_HIF_ID : 1;
			unsigned int hdr = transport ? sizeof(struct lhif_header) : sizeof(struct ccci_header);
			for (unsigned int sum = 0; sum <= 3; sum++) {
				_Alignas(8) u8 bytes[ETH_HLEN + 2 + sizeof(struct ccci_header) + 48] = {};
				struct sk_buff skb = {.data = bytes + 16, .len = hdr + 48, .ip_summed = sum};
				unsigned int old = deliveries, old_flushes = flushes;
				expected_payload = skb.data + hdr;
				expected_payload[0] = 0x45;
				expected_payload[9] = network == WQ_GRO ? IPPROTO_TCP : IPPROTO_UDP;
				expected_sum = med && transport && sum == CHECKSUM_UNNECESSARY ?
					       CHECKSUM_UNNECESSARY : CHECKSUM_NONE;
				assert(port_net_recv_skb(&port, &skb) == 0);
				assert(deliveries == old + 1 && flushes == old_flushes + (network == WQ_GRO));
			}
		}
	}
	assert(dev.stats.rx_packets == 24 && dev.stats.rx_bytes == 24 * 48);
	return 0;
}
