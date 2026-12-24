// SPDX-License-Identifier: GPL-2.0-only
// Only kernel default qdiscs accepted by the rate manager can be replayed.
// Preserve TCA_OPTIONS in its native form, including fields tc does not print.
#include <errno.h>
#include <inttypes.h>
#include <linux/netlink.h>
#include <linux/pkt_sched.h>
#include <linux/rtnetlink.h>
#include <net/if.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

enum { MAX_OPTIONS = 4096 };
struct request {
	struct nlmsghdr nl;
	struct tcmsg tc;
	unsigned char attrs[MAX_OPTIONS + 128];
};

static bool supported(const char *kind)
{
	return !strcmp(kind,"fq_codel") || !strcmp(kind,"fq") || !strcmp(kind,"pfifo_fast") ||
	       !strcmp(kind,"mq") || !strcmp(kind,"noqueue");
}

static bool number(const char *text, uint32_t *out)
{
	char *end;
	if (!*text || strspn(text,"0123456789") != strlen(text)) return false;
	errno=0;
	unsigned long v=strtoul(text,&end,10);
	if (errno || *end || v>UINT32_MAX) return false;
	*out=(uint32_t)v;
	return true;
}

static bool attr(struct request *r, unsigned type, const void *data, size_t len)
{
	size_t offset=NLMSG_ALIGN(r->nl.nlmsg_len);
	size_t next=offset+RTA_ALIGN(RTA_LENGTH(len));
	if (next>sizeof(*r)) return false;
	struct rtattr *a=(void *)((char *)r+offset);
	a->rta_type=type;
	a->rta_len=RTA_LENGTH(len);
	if (len) memcpy(RTA_DATA(a),data,len);
	r->nl.nlmsg_len=next;
	return true;
}

static int nibble(char c)
{
	if (c>='0' && c<='9') return c-'0';
	if (c>='a' && c<='f') return c-'a'+10;
	return -1;
}

/* fq_codel dumps whole microseconds, rounded down from 1024 ns ticks.
 * Its setter rounds down a second time. Recover the original tick first
 * and supply the smallest input that programs that tick. */
static bool codel_times(void *data, size_t len)
{
	int remaining = (int)len;
	struct rtattr *a = data;

	for (; RTA_OK(a,remaining); a=RTA_NEXT(a,remaining)) {
		unsigned type = a->rta_type & NLA_TYPE_MASK;
		if (type != TCA_FQ_CODEL_TARGET && type != TCA_FQ_CODEL_INTERVAL &&
		    type != TCA_FQ_CODEL_CE_THRESHOLD) continue;
		uint32_t usecs;
		if (RTA_PAYLOAD(a) != sizeof(usecs)) return false;
		memcpy(&usecs,RTA_DATA(a),sizeof(usecs));
		uint64_t ticks = ((uint64_t)usecs*1000 + 1023)/1024;
		uint64_t input = (ticks*1024 + 999)/1000;
		if (input > UINT32_MAX) return false;
		usecs = (uint32_t)input;
		memcpy(RTA_DATA(a),&usecs,sizeof(usecs));
	}
	return remaining == 0;
}

static bool restore_request(struct request *r, char **argv)
{
	uint32_t parent, handle, type;
	const char *kind=argv[6], *hex=argv[8];
	size_t len=strlen(hex);
	if (!number(argv[4],&parent) || !number(argv[5],&handle) || !handle || TC_H_MIN(handle) ||
	    !number(argv[7],&type) || !supported(kind) ||
	    (type && (type & NLA_TYPE_MASK)!=TCA_OPTIONS) || type>UINT16_MAX ||
	    (len&1) || len/2>MAX_OPTIONS || (!type && len)) return false;
	_Alignas(struct rtattr) unsigned char data[MAX_OPTIONS];
	for (size_t i=0; i<len/2; i++) {
		int a=nibble(hex[2*i]), b=nibble(hex[2*i+1]);
		if (a<0 || b<0) return false;
		data[i]=(a<<4)|b;
	}
	if (!strcmp(kind,"fq_codel") && !codel_times(data,len/2)) return false;
	r->tc.tcm_parent=parent;
	/* A zero requested handle can graft over a different kind even with
	 * EXCL. A nonzero handle also requires REPLACE to displace it. */
	r->tc.tcm_handle=handle;
	r->nl.nlmsg_type=RTM_NEWQDISC;
	r->nl.nlmsg_flags=NLM_F_REQUEST|NLM_F_ACK|NLM_F_CREATE|NLM_F_EXCL;
	return attr(r,TCA_KIND,kind,strlen(kind)+1) && (!type || attr(r,type,data,len/2));
}

static bool print_queue(struct nlmsghdr *msg, unsigned idx, unsigned *count)
{
	if (msg->nlmsg_len<NLMSG_LENGTH(sizeof(struct tcmsg))) return false;
	struct tcmsg *t=NLMSG_DATA(msg);
	if (t->tcm_ifindex!=(int)idx) return true;
	struct rtattr *a=TCA_RTA(t), *options=NULL;
	const char *kind=NULL;
	int len=TCA_PAYLOAD(msg);
	for (;RTA_OK(a,len);a=RTA_NEXT(a,len)) {
		unsigned type=a->rta_type & NLA_TYPE_MASK;
		if (type==TCA_KIND && RTA_PAYLOAD(a)>0 &&
		    memchr(RTA_DATA(a),0,RTA_PAYLOAD(a))) kind=RTA_DATA(a);
		if (type==TCA_OPTIONS) options=a;
		if (type==TCA_STAB || type==TCA_INGRESS_BLOCK || type==TCA_EGRESS_BLOCK) return false;
	}
	if (len || !kind || !supported(kind) || (options && RTA_PAYLOAD(options)>MAX_OPTIONS)) return false;
	printf("%s{\"parent\":%" PRIu32 ",\"handle\":%" PRIu32 ",\"kind\":\"%s\",\"type\":%u,\"options\":\"",
	       (*count)++ ? "," : "",t->tcm_parent,t->tcm_handle,kind,options ? options->rta_type : 0);
	if (options) {
		const unsigned char *p=RTA_DATA(options);
		for (size_t n=0;n<RTA_PAYLOAD(options);n++) printf("%02x",p[n]);
	}
	fputs("\"}",stdout);
	return true;
}

static int communicate(int fd, struct request *r, bool dump)
{
	struct sockaddr_nl kernel={.nl_family=AF_NETLINK};
	if (sendto(fd,r,r->nl.nlmsg_len,0,(struct sockaddr *)&kernel,sizeof(kernel))!=(ssize_t)r->nl.nlmsg_len) return 1;
	unsigned count=0;
	if (dump) putchar('[');
	for (;;) {
		union { struct nlmsghdr align; char data[65536]; } buf;
		struct sockaddr_nl from={0};
		struct iovec iov={.iov_base=buf.data,.iov_len=sizeof(buf.data)};
		struct msghdr packet={.msg_name=&from,.msg_namelen=sizeof(from),.msg_iov=&iov,.msg_iovlen=1};
		ssize_t n=recvmsg(fd,&packet,0);
		if (n<0 && errno==EINTR) continue;
		if (n<=0 || (packet.msg_flags&MSG_TRUNC) || from.nl_pid) return 1;
		int rem=(int)n;
		for (struct nlmsghdr *m=(void *)buf.data;NLMSG_OK(m,rem);m=NLMSG_NEXT(m,rem)) {
			if (m->nlmsg_seq!=1 || (m->nlmsg_flags & NLM_F_DUMP_INTR)) return 1;
			if (m->nlmsg_type==NLMSG_ERROR) {
				if (m->nlmsg_len<NLMSG_LENGTH(sizeof(struct nlmsgerr))) return 1;
				int err=((struct nlmsgerr *)NLMSG_DATA(m))->error;
				if (err) { errno=-err; perror("qdisc"); return 1; }
				return dump ? 1 : 0;
			}
			if (m->nlmsg_type==NLMSG_DONE && dump) {
				if (m->nlmsg_len>=NLMSG_LENGTH(sizeof(int)) && *(int *)NLMSG_DATA(m)) return 1;
				puts("]");
				return count ? 0 : 1;
			}
			if (!dump || m->nlmsg_type!=RTM_NEWQDISC || !print_queue(m,r->tc.tcm_ifindex,&count)) return 1;
		}
		if (rem) return 1;
	}
}

int main(int argc, char **argv)
{
	if (argc!=4 && argc!=9) return 2;
	bool dump=argc==4 && !strcmp(argv[1],"capture");
	uint32_t idx;
	if ((!dump && (argc!=9 || strcmp(argv[1],"restore"))) || !number(argv[3],&idx) ||
	    !idx || idx!=if_nametoindex(argv[2])) return 2;
	struct request r={.nl={.nlmsg_len=NLMSG_LENGTH(sizeof(struct tcmsg)),.nlmsg_seq=1},
	                  .tc={.tcm_family=AF_UNSPEC,.tcm_ifindex=(int)idx}};
	if (dump) {
		r.nl.nlmsg_type=RTM_GETQDISC;
		r.nl.nlmsg_flags=NLM_F_REQUEST|NLM_F_DUMP;
		if (!attr(&r,TCA_DUMP_INVISIBLE,NULL,0)) return 1;
	} else if (!restore_request(&r,argv)) return 2;
	int fd=socket(AF_NETLINK,SOCK_RAW|SOCK_CLOEXEC,NETLINK_ROUTE);
	if (fd<0) return 1;
	int result=communicate(fd,&r,dump);
	close(fd);
	return idx==if_nametoindex(argv[2]) ? result : 1;
}
