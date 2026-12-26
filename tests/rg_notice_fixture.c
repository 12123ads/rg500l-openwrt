// SPDX-License-Identifier: GPL-2.0-only
// Isolated ubus producer for the board's notification wire format.
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <libubus.h>
#include <libubox/blobmsg.h>
#include <libubox/uloop.h>

static struct ubus_context *bus;
static struct ubus_object nr, reject;

static void message(struct ubus_object *object, unsigned id, const void *p, size_t n)
{
	struct blob_buf b = {0};
	blob_buf_init(&b,0);
	blobmsg_add_u32(&b,"id",id);
	blobmsg_add_u32(&b,"result",0);
	blobmsg_add_u32(&b,"data_len",n);
	blobmsg_add_field(&b,BLOBMSG_TYPE_STRING,"data",p,n);
	ubus_notify(bus,object,"notice",b.head,-1);
	blob_buf_free(&b);
}

static void emit(struct uloop_timeout *timer)
{
	(void)timer;
	if (nr.has_subscribers) {
		uint32_t rates[6]={123000,456000,2,0,11,3};
		message(&nr,0x5a5,rates,sizeof(rates));
		rates[0]=999;
		message(&nr,0x5a6,rates,sizeof(rates));
		message(&nr,0x5a5,rates,sizeof(rates)-1);
	}
	if (reject.has_subscribers) {
		unsigned char cause[19]={0};
		cause[2]=7;
		cause[8]=88; // The producer does not write this byte.
		cause[18]=0xf1; // Last binary byte need not be NUL.
		message(&reject,0x5a9,cause,sizeof(cause));
	}
}

static struct uloop_timeout timer={.cb=emit};
static void subscribers(struct ubus_context *ctx, struct ubus_object *obj)
{
	(void)ctx;
	if (obj->has_subscribers) uloop_timeout_set(&timer,20);
}

static int ping(struct ubus_context *ctx, struct ubus_object *o, struct ubus_request_data *r,
		const char *name, struct blob_attr *msg)
{
	(void)ctx; (void)o; (void)r; (void)name; (void)msg;
	return 0;
}

int main(int argc,char **argv)
{
	static const struct ubus_method methods[]={UBUS_METHOD_NOARG("ping",ping)};
	static struct ubus_object_type type=UBUS_OBJECT_TYPE("test_source",methods);
	if (argc!=2 || uloop_init() || !(bus=ubus_connect(argv[1]))) return 1;
	ubus_add_uloop(bus);
	nr=(struct ubus_object){.name="ril.unsol.nw.nrthroughput",.type=&type,.methods=methods,.n_methods=1,.subscribe_cb=subscribers};
	reject=(struct ubus_object){.name="ril.unsol.nw.enwrejac",.type=&type,.methods=methods,.n_methods=1,.subscribe_cb=subscribers};
	if (ubus_add_object(bus,&nr) || ubus_add_object(bus,&reject)) return 1;
	puts("ready"); fflush(stdout);
	uloop_run();
	ubus_free(bus);
	uloop_done();
	return 0;
}
