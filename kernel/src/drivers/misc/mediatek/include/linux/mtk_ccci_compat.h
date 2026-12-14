/* SPDX-License-Identifier: GPL-2.0 */
/*
 * Compat shim for building the vendor 4.19 CCCI/eCCCI tree against 6.12.
 * Force-included via ccflags (-include linux/mtk_ccci_compat.h) so the
 * driver logic itself stays untouched; only removed/renamed kernel APIs
 * are mapped. Anything a #ifdef CONFIG_... hides needs no shim.
 */
#ifndef __MTK_CCCI_COMPAT_H__
#define __MTK_CCCI_COMPAT_H__

#include <linux/kernel.h>
#include <linux/types.h>
#include <linux/io.h>
#include <linux/fs.h>
#include <linux/time.h>
#include <linux/time64.h>
#include <linux/timekeeping.h>
#include <linux/sched/clock.h>
#include <linux/netdevice.h>
#include <net/gro.h>
#include <asm/cacheflush.h>

/* 4.19 called this; ioremap() is the same on arm64 (removed in 5.6) */
#define ioremap_nocache(addr, size) ioremap((addr), (size))

/* struct timespec/getnstimeofday/timeval paths were migrated to timespec64
 * by our source edits; 6.12 provides timespec64_sub() in linux/time64.h */

/* 4.19's rtc_time_to_tm(secs, struct rtc_time *) is gone (rtc_time64_to_tm needs RTC_LIB, which this kernel does
 * not build). Convert through a real struct tm and copy the fields: struct tm is NOT layout-compatible with struct
 * rtc_time (long tm_year; 40 bytes against 36 on arm64). The earlier cast wrote 4 bytes past the caller's variable
 * and the stack protector killed the kernel in ccci_event_log() as soon as ccci_mdinit closed a port.
 * (parameter must not be named 'tm': callers use local variables named tm) */
#include <uapi/linux/rtc.h>
static inline void mtk_ccci_rtc_time_to_tm(time64_t secs, struct rtc_time *out)
{
	struct tm t;

	time64_to_tm(secs, 0, &t);
	out->tm_sec = t.tm_sec;
	out->tm_min = t.tm_min;
	out->tm_hour = t.tm_hour;
	out->tm_mday = t.tm_mday;
	out->tm_mon = t.tm_mon;
	out->tm_year = (int)t.tm_year;
	out->tm_wday = t.tm_wday;
	out->tm_yday = t.tm_yday;
	out->tm_isdst = 0;
}
#define rtc_time_to_tm(secs, out) mtk_ccci_rtc_time_to_tm((secs), (out))

/* 4.19's __inval_dcache_area(ptr, size): the DPMAIF driver invalidates its receive ring (PIT, in cached memory:
 * PIT_USING_CACHE_MEM) before reading what the modem wrote by DMA. DPMAIF IS the data path on this board (ccmni on
 * HIF2); an earlier version of this shim made it a barrier only, so the AP read stale ring entries and the modem
 * asserted in its data-path driver (dpcopro lhif_dev.c) after a while. 6.12 arm64: dcache_inval_poc(start, end). */
#define __inval_dcache_area(ptr, size) \
	dcache_inval_poc((unsigned long)(ptr), (unsigned long)(ptr) + (unsigned long)(size))

#include <linux/syscore_ops.h>

/* PDE_DATA() renamed (5.17) */
#ifndef PDE_DATA
#define PDE_DATA(inode) pde_data(inode)
#endif

/* netif_napi_add() lost its weight argument (6.7); keep the 4-arg form */
#define netif_napi_add(dev, napi, poll, weight) \
	netif_napi_add_weight((dev), (napi), (poll), (weight))

/* netif_rx_ni() merged into netif_rx() (5.0) */
#define netif_rx_ni(skb) netif_rx(skb)

/* ARPHRD_PUREIP is a MediaTek addition to uapi/if_arp.h (520 in the vendor
 * 4.19 tree, next to ARPHRD_RAWIP 519); mainline does not have it. The value
 * matters: dev->type is 16 bits and userspace may check it */
#ifndef ARPHRD_PUREIP
#define ARPHRD_PUREIP 520
#endif

/* for_primary_ifa()/endfor_ifa() replaced by RCU-safe iterators (5.11) */
#ifndef for_primary_ifa
#define for_primary_ifa(in_dev) \
	in_dev_for_each_ifa_rcu(ifa, in_dev)
#define endfor_ifa(in_dev)
#endif

/* the 32-bit timeval type was dropped from linux/compat.h with the old time
 * APIs; this vendor ioctl path still names it. arm32 ABI: two 32-bit fields */
struct compat_timeval {
	__s32 tv_sec;
	__s32 tv_usec;
};

/* legacy vendor GPIO helper; not available in mainline, board-optional */
static inline void gpio_set_debounce(int gpio, unsigned debounce_us)
{
}

#endif /* __MTK_CCCI_COMPAT_H__ */
