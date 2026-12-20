// SPDX-License-Identifier: GPL-2.0-only
// Private chroot helper. Layouts are specific to the libqlril digest in mount.
// Reference modem_webapi: cellinfo 9b90, SMS bc30/d0f0, bands 8614/d6d8,
// cell lock db34. No vendor headers or objects are linked into the image.
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void *lib;
static void *symbol(const char *name)
{
	void *p = dlsym(lib, name);
	if (!p) _exit(2);
	return p;
}

static int invoke(const char *name, void *data)
{
	int (*fn)(void *) = symbol(name);
	return fn(data);
}

struct bands { uint32_t mode, umts, lte[8], nr[32]; };
struct cell_lock { uint8_t opt, act; uint16_t pad; uint32_t arfcn, pci, mode; };
struct sms_request { uint32_t mode; uint16_t index, pad; };
struct sms_reply {
	uint16_t count, index, indices[60];
	uint8_t size, data[255];
};
struct submit { uint32_t format, reserved, size; uint8_t data[256]; };
_Static_assert(sizeof(struct sms_reply) == 380 && sizeof(struct bands) == 168 &&
	       sizeof(struct cell_lock) == 16 && sizeof(struct submit) == 268, "RIL ABI");

static int inbox(void)
{
	int (*read_pdu)(struct sms_request *, struct sms_reply *) = symbol("ql_sms_read_pdu");
	struct sms_request req = {0};
	struct sms_reply list = {0};
	if (read_pdu(&req, &list) || list.count > 60) return 1;
	req.mode = 1;
	for (unsigned i = 0; i < list.count; i++) {
		struct sms_reply msg = {0};
		req.index = list.indices[i];
		if (!req.index) continue;
		if (read_pdu(&req, &msg) || msg.index != req.index || !msg.size) return 1;
		printf("%u ", msg.index);
		for (unsigned j = 0; j < msg.size; j++) printf("%02x", msg.data[j]);
		putchar('\n');
	}
	return 0;
}

static int send_sms(void)
{
	struct submit pdu = { .format = 6 };
	pdu.size = fread(pdu.data, 1, sizeof(pdu.data), stdin);
	if (ferror(stdin) || pdu.size < 12 || pdu.size > 160 ||
	    pdu.data[0] || pdu.data[1] != 0x11 || pdu.data[2]) return 1;
	unsigned n = pdu.data[3], pos = 5 + (n + 1) / 2;
	if (n < 3 || n > 15 || (pdu.data[4] != 0x81 && pdu.data[4] != 0x91) ||
	    pos + 4 >= pdu.size || memcmp(pdu.data + pos, "\0\x08\xaa", 3) ||
	    pdu.data[pos+3] != pdu.size - pos - 4 || pdu.data[pos+3] > 140 ||
	    pdu.data[pos+3] % 2) return 1;
	return invoke("ql_sms_send_pdu", &pdu);
}

static unsigned word(const unsigned char *p)
{
	uint32_t value;
	memcpy(&value, p, sizeof(value));
	return value;
}

static void metric(const char *key, int value, int lo, int hi)
{
	if (value >= lo && value <= hi) printf(",\"%s\":%d", key, value);
}

static int detail(void)
{
	_Alignas(8) unsigned char info[2248] = {0};
	if (invoke("ql_nw_get_cell_info", info)) return 1;
	unsigned rat = word(info), count = 0;
	// ql_nw_get_band_info logs the two leading u16 fields as LTE and NR.
	// These describe the serving carriers only, never the neighbour list.
	_Alignas(8) uint16_t serving[1124] = {0};
	int bands_ok = !invoke("ql_nw_get_band_info", serving);
	putchar('[');
	for (int nr = 0; nr <= 1; nr++) {
		if (rat != 19 && rat != (nr ? 18u : 4u)) continue;
		const unsigned char *group = info + (nr ? 1280 : 452);
		if (group[0] != 1 || group[1] > 20) continue;
		const unsigned char *p = group + (nr ? 8 : 4);
		for (unsigned i = 0; i < group[1]; i++, p += nr ? 48 : 40) {
			unsigned pci = nr ? word(p+20) : word(p+16) >> 16;
			unsigned arfcn = nr ? word(p+24) : word(p+20) & 65535;
			if (pci > (nr ? 1007u : 503u) || arfcn > 3279165) continue;
			printf("%s{\"rat\":\"%s\",\"pci\":%u,\"arfcn\":%u",
			       count++ ? "," : "", nr ? "NR" : "LTE", pci, arfcn);
			if (!i && bands_ok) metric("band", serving[nr], 1, nr ? 1024 : 256);
			const unsigned char *m = p + (nr ? 32 : 24);
			metric("rsrp", word(m), -156, -30);
			metric("rsrq", word(m+4), -43, -1);
			if (word(m) || word(m+4)) metric("sinr", word(m+8), -40, 60);
			putchar('}');
		}
	}
	puts("]");
	return !count;
}

static int restrict_network(void)
{
	int nr, band, arfcn, pci;
	if (scanf("%d %d %d %d", &nr, &band, &arfcn, &pci) != 4 ||
	    (nr != 0 && nr != 1) || band < 0 || band > (nr ? 1024 : 256)) return 1;
	if (arfcn == -1 && pci == -1) {
		struct bands b = { .mode = 1 };
		if (invoke("ql_nw_get_band_mode", &b)) return 1;
		uint32_t *mask = nr ? b.nr : b.lte;
		unsigned size = nr ? sizeof(b.nr) : sizeof(b.lte);
		if (band) {
			unsigned idx = (band-1)/32;
			uint32_t bit = 1u << ((band-1)%32);
			if (!(mask[idx] & bit)) return 1;
			memset(mask, 0, size);
			mask[idx] = bit;
		} else if (!memcmp(mask, (uint32_t[32]){0}, size)) return 1;
		b.mode = nr ? 2 : 1;
		return invoke("ql_nw_set_band_mode", &b);
	}
	struct cell_lock cell = {0};
	if (band) {
		if (arfcn < 1 || arfcn > (nr ? 3279165 : 262143) ||
		    pci < 0 || pci > (nr ? 1007 : 503)) return 1;
		cell = (struct cell_lock){1, nr ? 11 : 7, 0, arfcn, pci, 3};
	} else if (arfcn || pci) return 1;
	return invoke("ql_nw_set_cell_arfcn_lock", &cell);
}

int main(int argc, char **argv)
{
	if (argc != 2 || geteuid()) return 2;
	int sms = !strcmp(argv[1], "sms"), send = !strcmp(argv[1], "send");
	int lock = !strcmp(argv[1], "lock");
	if (!sms && !send && !lock && strcmp(argv[1], "detail")) return 2;
	alarm(18);
	lib = dlopen("/usr/lib/libqlril.so", RTLD_NOW | RTLD_LOCAL);
	if (!lib) return 2;
	int (*init)(int) = symbol(sms || send ? "ql_sms_init" : "ql_nw_init");
	if (init(0)) return 1;
	int rc = sms ? inbox() : send ? send_sms() : lock ? restrict_network() : detail();
	return rc != 0;
}
