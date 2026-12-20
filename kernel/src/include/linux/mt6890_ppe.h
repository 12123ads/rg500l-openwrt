/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_MT6890_PPE_H
#define _LINUX_MT6890_PPE_H

#include <linux/types.h>

struct flow_offload;
struct net_device;
struct sk_buff;

bool mt6890_ccmni_rawip(const struct net_device *dev);
bool mt6890_ppe_xmit(struct flow_offload *flow, int dir, struct sk_buff *skb, bool account);
void mt6890_ppe_forget(struct flow_offload *flow);

#endif
