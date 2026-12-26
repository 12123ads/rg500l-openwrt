// SPDX-License-Identifier: GPL-2.0-only
// One disposable subscriber on the existing ubus socket. These are vendor
// object notifications, not broadcast events or requests to the radio.
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <libubus.h>
#include <libubox/blobmsg.h>
#include <libubox/uloop.h>

struct source {
	struct ubus_subscriber subscriber;
	const char *path, *topic;
	unsigned message, size;
	uint32_t object;
	int64_t stamp_ms;
	unsigned char data[24];
};

static struct source sources[] = {
	{.path="ril.unsol.nw.nrthroughput", .topic="data.throughput.nr", .message=0x5a5, .size=24},
	{.path="ril.unsol.nw.ltethroughput", .topic="data.throughput.lte", .message=0x5a6, .size=24},
	{.path="ril.unsol.nw.enwrejac", .topic="network.rejection", .message=0x5a9, .size=19}
};

// The vendor declares binary data as STRING. Validate the blob/name/size
// boundaries without imposing the C-string rules on the payload itself.
static const unsigned char *payload(struct blob_attr *msg, const struct source *s)
{
	struct blob_attr *a;
	size_t rem;
	unsigned seen=0;
	const unsigned char *data=NULL;
	blob_for_each_attr(a,msg,rem) {
		if (!blob_is_extended(a) || blob_len(a)<sizeof(struct blobmsg_hdr)) return NULL;
		const struct blobmsg_hdr *header=blob_data(a);
		unsigned n=blobmsg_namelen(header);
		if ((unsigned)blobmsg_hdrlen(n)>blob_len(a) || header->name[n]!=0) return NULL;
		const char *name=(const char *)header->name;
		unsigned bit = n==2 && !memcmp(name,"id",2) ? 1 :
			n==6 && !memcmp(name,"result",6) ? 2 :
			n==8 && !memcmp(name,"data_len",8) ? 4 :
			n==4 && !memcmp(name,"data",4) ? 8 : 0;
		if (!bit) continue;
		if (seen&bit) return NULL;
		seen |= bit;
		size_t len=blobmsg_data_len(a);
		if (bit==8) {
			data=blobmsg_data(a);
			if (blobmsg_type(a)!=BLOBMSG_TYPE_STRING ||
			    (len!=s->size && !(len==s->size+1 && data[s->size]==0))) return NULL;
		} else if (blobmsg_type(a)!=BLOBMSG_TYPE_INT32 || len!=4 ||
			   blobmsg_get_u32(a)!=(bit==1 ? s->message : bit==2 ? 0 : s->size)) return NULL;
	}
	return !rem && seen==15 ? data : NULL;
}

static int notice(struct ubus_context *ctx, struct ubus_object *obj, struct ubus_request_data *req,
		  const char *method, struct blob_attr *msg)
{
	(void)ctx; (void)req; (void)method;
	struct source *s = container_of(obj, struct source, subscriber.obj);
	struct timespec now;
	const unsigned char *p = msg ? payload(msg,s) : NULL;
	if (!p || clock_gettime(CLOCK_BOOTTIME,&now)) return 0;
	memcpy(s->data,p,s->size);
	s->stamp_ms = (int64_t)now.tv_sec*1000 + (now.tv_nsec/10000000)*10;
	return 0;
}

static void finish(struct uloop_timeout *timer) { (void)timer; uloop_end(); }

static void throughput(const unsigned char *data)
{
	uint32_t v[6];
	memcpy(v,data,sizeof(v));
	static const char *const keys[]={"downlink_bps","uplink_bps","dl_bler","ul_bler","dl_grant","ul_grant"};
	int grants = (v[4] && v[4] != UINT32_MAX) || (v[5] && v[5] != UINT32_MAX);
	int quality = grants || (v[2] && v[2] <= 100) || (v[3] && v[3] <= 100);
	unsigned count=0;
	for (unsigned i=0; i<6; i++) {
		if (v[i]==UINT32_MAX || ((i==2 || i==3) && (!quality || v[i]>100)) ||
		    (i>=4 && !grants)) continue;
		printf("%s\"%s\":%u",count++ ? "," : "",keys[i],v[i]);
	}
}

static void rejection(const unsigned char *p)
{
	static const char *const names[] = {
		"auth_rej_cause","mm_lu_rej_cause","attach_rej_cause","reg_update_rej_cause",
		"mm_lu_attempt_counter","attach_attempt_counter","reg_update_attempt_counter","rat",
		NULL,"esm_rej_cause","proc_result","nas_proc"
	};
	// The producer does not write byte 8 in this notification. Remaining
	// text bytes are not needed to display any of the original metrics.
	unsigned count=0;
	for (unsigned i=0; i<sizeof(names)/sizeof(*names); i++)
		if (names[i] && p[i]!=255) printf("%s\"%s\":%u",count++ ? "," : "",names[i],p[i]);
}

int main(int argc, char **argv)
{
	if (argc!=2 || (strcmp(argv[1],"throughput") && strcmp(argv[1],"rejection"))) return 2;
	int first = !strcmp(argv[1],"rejection") ? 2 : 0, last = first ? 3 : 2;
	alarm(2);
	if (uloop_init()) return 1;
	struct ubus_context *ctx = ubus_connect(NULL);
	if (!ctx) { uloop_done(); return 1; }
	ubus_add_uloop(ctx);
	int subscribers=0;
	for (int i=first; i<last; i++) {
		struct source *s=sources+i;
		s->subscriber.cb=notice;
		if (!ubus_lookup_id(ctx,s->path,&s->object) &&
		    !ubus_register_subscriber(ctx,&s->subscriber) &&
		    !ubus_subscribe(ctx,&s->subscriber,s->object)) subscribers++;
	}
	if (subscribers) {
		struct uloop_timeout timer={.cb=finish};
		uloop_timeout_set(&timer,800);
		uloop_run();
		uloop_timeout_cancel(&timer);
	}
	ubus_free(ctx);
	uloop_done();
	if (!subscribers) return 1;
	printf("{\"ok\":true,\"events\":{");
	unsigned count=0;
	for (int i=first; i<last; i++) {
		struct source *s=sources+i;
		if (!s->stamp_ms) continue;
		printf("%s\"%s\":{\"observed_at_ms\":%" PRId64 ",\"data\":{",count++ ? "," : "",s->topic,s->stamp_ms);
		if (i==2) rejection(s->data); else throughput(s->data);
		printf("}}");
	}
	puts("}}");
	return 0;
}
