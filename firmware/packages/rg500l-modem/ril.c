// SPDX-License-Identifier: GPL-2.0-only
// Private chroot helper. Layouts are specific to the libqlril digest in mount.
// Reference modem_webapi: cellinfo 9b90, SMS bc30/d0f0, bands 8614/d6d8,
// cell lock db34. No vendor headers or objects are linked into the image.
#include <dlfcn.h>
#include <errno.h>
#include <signal.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/time.h>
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
struct cell_lock { uint8_t opt, act; uint16_t pad; uint32_t arfcn, pci; uint8_t mode, reserved[3]; };
struct frequency { uint32_t arfcn, pci; };
struct frequency_list {
	uint8_t enabled, lte_count, nr_count, pad;
	struct frequency lte[32];
	struct { struct frequency cell; uint32_t band; } nr[32];
};
_Static_assert(sizeof(struct frequency_list) == 644, "cell whitelist ABI");
struct sms_request { uint32_t mode; uint16_t index, pad; };
struct sms_reply {
	uint16_t count, index, indices[60];
	uint8_t size, data[255];
};
struct submit { uint32_t format, reserved, size; uint8_t data[256]; };
struct sms_store { uint16_t max, used; };
_Static_assert(sizeof(struct sms_reply) == 380 && sizeof(struct bands) == 168 &&
	       sizeof(struct cell_lock) == 16 && sizeof(struct submit) == 268 &&
	       sizeof(struct sms_store) == 4, "RIL ABI");

static int inbox(void)
{
	int (*read_pdu)(struct sms_request *, struct sms_reply *) = symbol("ql_sms_read_pdu");
	struct sms_request req = {0};
	struct sms_reply list = {0};
	if (read_pdu(&req, &list)) return 1;
	/* The vendor list reply has 60 index slots. Report an explicit incomplete
	 * list instead of failing the whole inbox; the ucode side keeps the flag. */
	if (list.count > 60) {
		printf("#truncated %u\n", list.count);
		list.count = 60;
	}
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
	    pdu.data[0] || (pdu.data[1] != 0x11 && pdu.data[1] != 0x51) ||
	    pdu.data[2]) return 1;
	unsigned n = pdu.data[3], pos = 5 + (n + 1) / 2;
	if (n < 3 || n > 15 || (pdu.data[4] != 0x81 && pdu.data[4] != 0x91) ||
	    pos + 4 >= pdu.size || memcmp(pdu.data + pos, "\0\x08\xaa", 3) ||
	    pdu.data[pos+3] != pdu.size - pos - 4 || pdu.data[pos+3] > 140 ||
	    pdu.data[pos+3] % 2) return 1;
	return invoke("ql_sms_send_pdu", &pdu);
}

static int sms_delete(void)
{
	unsigned index;
	if (scanf("%u", &index) != 1 || !index || index > 65535) return 1;
	int (*drop)(uint16_t) = symbol("ql_sms_delete_pdu");
	return drop((uint16_t)index);
}

static int sms_store(void)
{
	struct sms_store info = {0};
	int (*count)(void *) = symbol("ql_sms_get_store_message_number");
	if (count(&info)) return 1;
	printf("{\"max\":%u,\"used\":%u}\n", info.max, info.used);
	return 0;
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

#include "telemetry.h"

/* modem_webapi get_cainfo (9048): a 1312-byte response with one 656-byte
 * group per RAT. The PCC starts at +8, the eight 72-byte SCCs at +80. */
struct primary_carrier {
	char type[10];
	uint16_t band;
	uint32_t pci;
	uint64_t arfcn;
	struct carrier_metrics measurements;
};
struct secondary_carrier {
	char type[10];
	uint8_t state, ul_configured;
	uint16_t band;
	uint32_t pci;
	uint64_t arfcn;
	struct carrier_metrics measurements;
};
struct carrier_group {
	uint8_t primary_count;
	struct primary_carrier primary;
	uint8_t secondary_count;
	struct secondary_carrier secondary[8];
};
_Static_assert(sizeof(struct primary_carrier) == 64 && sizeof(struct secondary_carrier) == 72 &&
	       sizeof(struct carrier_group) == 656, "carrier information ABI");

static void carrier(unsigned nr, int secondary, const char type[10], unsigned band, unsigned pci,
		    uint64_t arfcn, unsigned state, unsigned ul, const struct carrier_metrics *measurements)
{
	const char *rat = nr ? "NR" : "LTE";
	int valid_band = band >= 1 && band <= (nr ? 1024u : 256u);
	int valid_pci = pci <= (nr ? 1007u : 503u);
	int valid_freq = valid_carrier_frequency(nr, arfcn);
	printf("{\"rat\":\"%s\",\"role\":\"%s\"", rat, secondary ? "SCC" : "PCC");
	struct json_fields fields = {1};
	char label[11];
	carrier_label(label,type);
	field_text(&fields, "type", label, sizeof(label));
	int slot = secondary ? carrier_slot(label, nr) : 0;
	if (!secondary || slot > 0) field_int(&fields, "rat_index", slot);
	if (valid_band) field_int(&fields, "band", band);
	if (valid_pci) field_int(&fields, "pci", pci);
	if (valid_freq) field_int(&fields, "arfcn", arfcn);
	if (valid_band && valid_pci && valid_freq)
		printf(",\"carrier_key\":\"%s:%u:%u:%u\"", rat, band, (unsigned)arfcn, pci);
	if (secondary) {
		field_int(&fields, "state", state);
		if (state <= 2) printf(",\"active\":%s,\"configured\":%s",
			state == 2 ? "true" : "false", state ? "true" : "false");
		if (ul <= 1) field_int(&fields, "ul_configured", ul);
	}
	carrier_values(&fields, nr, !secondary || ul == 1, measurements);
	putchar('}');
}

static void carriers(const struct carrier_group groups[2])
{
	unsigned count = 0;
	printf(",\"carriers\":[");
	for (unsigned nr = 0; nr < 2; nr++) {
		const struct carrier_group *g = groups + nr;
		if (g->primary_count) {
			const struct primary_carrier *p = &g->primary;
			if (count++) putchar(',');
			carrier(nr, 0, p->type, p->band, p->pci, p->arfcn, 0, 1, &p->measurements);
		}
		for (unsigned i = 0; i < g->secondary_count; i++) {
			const struct secondary_carrier *s = &g->secondary[i];
			if (count++) putchar(',');
			carrier(nr, 1, s->type, s->band, s->pci, s->arfcn, s->state, s->ul_configured, &s->measurements);
		}
	}
	putchar(']');
}

static int cell_carrier(const struct carrier_group *g, int nr, unsigned pci, unsigned arfcn)
{
	const struct primary_carrier *p = &g->primary;
	if (g->primary_count && pci == p->pci && arfcn == p->arfcn) {
		printf(",\"role\":\"serving\"");
		metric("band", p->band, 1, nr ? 1024 : 256);
		return 1;
	}
	for (unsigned i = 0; i < g->secondary_count; i++) {
		const struct secondary_carrier *s = &g->secondary[i];
		if (pci == s->pci && arfcn == s->arfcn) {
			printf(",\"role\":\"secondary\"");
			metric("band", s->band, 1, nr ? 1024 : 256);
			return 1;
		}
	}
	return 0;
}

/* Stock sample_nw (409fc0) reads the 820-byte ERRC NR neighbor report by
 * frequency, with up to eight 16-byte measurements after each NARFCN. */
struct nr_neighbor_cell {
	uint16_t pci;
	uint32_t unused_signal[3];
};
struct nr_neighbor_frequency {
	uint32_t arfcn;
	uint8_t cell_count;
	struct nr_neighbor_cell cells[8];
};
struct nr_neighbor_report {
	uint8_t measured, frequency_count;
	struct nr_neighbor_frequency frequencies[6];
};
_Static_assert(sizeof(struct nr_neighbor_cell) == 16 && offsetof(struct nr_neighbor_cell, pci) == 0 &&
	       sizeof(struct nr_neighbor_frequency) == 136 && offsetof(struct nr_neighbor_frequency, arfcn) == 0 &&
	       offsetof(struct nr_neighbor_frequency, cell_count) == 4 && offsetof(struct nr_neighbor_frequency, cells) == 8 &&
	       sizeof(struct nr_neighbor_report) == 820 && offsetof(struct nr_neighbor_report, measured) == 0 &&
	       offsetof(struct nr_neighbor_report, frequency_count) == 1 && offsetof(struct nr_neighbor_report, frequencies) == 4,
	       "ERRC NR neighbor report ABI");

static int read_nr_neighbors(struct nr_neighbor_report *report)
{
	struct itimerval remaining;
	/* Five seconds for the vendor request, one for returning the detail. */
	if (getitimer(ITIMER_REAL, &remaining) || remaining.it_value.tv_sec < 6) return 0;
	memset(report, 0, sizeof(*report));
	if (invoke("ql_nw_get_errc_nr_meas_info", report) || report->measured != 1 || report->frequency_count > 6)
		return 0;
	for (unsigned i = 0; i < report->frequency_count; i++)
		if (report->frequencies[i].cell_count > 8) return 0;
	return 1;
}

static int is_nr_neighbor(const struct nr_neighbor_report *report, unsigned arfcn, unsigned pci)
{
	for (unsigned i = 0; i < report->frequency_count; i++) {
		const struct nr_neighbor_frequency *frequency = &report->frequencies[i];
		if (arfcn != frequency->arfcn) continue;
		for (unsigned j = 0; j < frequency->cell_count; j++)
			if (pci == frequency->cells[j].pci) return 1;
	}
	return 0;
}

static int read_detail(int live)
{
	_Alignas(8) unsigned char info[2248] = {0};
	struct carrier_group ca[2] = {0};
	int cells_ok = !invoke("ql_nw_get_cell_info", info);
	int ca_ok = !invoke("ql_nw_get_ca_info", ca), ca_complete = ca_ok;
	if (ca_ok) for (int nr=0; nr<=1; nr++) {
		if (ca[nr].primary_count > 1 || ca[nr].secondary_count > 8) {
			memset(&ca[nr],0,sizeof(ca[nr]));
			ca_complete = 0;
		}
	}
	if (!ca_complete) ca_ok = ca_ok && (ca[0].primary_count || ca[0].secondary_count ||
					   ca[1].primary_count || ca[1].secondary_count);
	if (!cells_ok && !ca_ok) return 1;
	unsigned rat = word(info), count = 0;
	// ql_nw_get_band_info logs the two leading u16 fields as LTE and NR.
	// These describe the serving carriers only, never the neighbour list.
	struct band_report serving = {0};
	int bands_ok = cells_ok && !ca_ok && !invoke("ql_nw_get_band_info", &serving);
	struct nr_neighbor_report neighbors;
	int neighbors_ok = -1;
	printf("{\"cells\":[");
	for (int nr = 0; cells_ok && nr <= 1; nr++) {
		if (rat != 19 && rat != (nr ? 18u : 4u)) continue;
		const unsigned char *group = info + (nr ? 1280 : 452);
		if (group[0] != 1 || group[1] > 20) continue;
		const unsigned char *p = group + (nr ? 8 : 4);
		for (unsigned i = 0; i < group[1]; i++, p += nr ? 48 : 40) {
			unsigned pci = nr ? word(p+20) : word(p+16) >> 16;
			unsigned arfcn = nr ? word(p+24) : word(p+20) & 65535;
			if (pci > (nr ? 1007u : 503u) || !valid_carrier_frequency(nr, arfcn)) continue;
			printf("%s{\"rat\":\"%s\",\"pci\":%u,\"arfcn\":%u",
			       count++ ? "," : "", nr ? "NR" : "LTE", pci, arfcn);
			int matched = ca_ok && cell_carrier(&ca[nr], nr, pci, arfcn);
			int neighbor = 0;
			/* The fixed ERRC service clears measured for NR SA (serving RAT 18). */
			if (rat == 19 && nr && !matched) {
				if (neighbors_ok < 0) neighbors_ok = read_nr_neighbors(&neighbors);
				neighbor = neighbors_ok && is_nr_neighbor(&neighbors, arfcn, pci);
			}
			if (neighbor) printf(",\"role\":\"neighbor\"");
			else if (!i && bands_ok && arfcn == (nr ? serving.nr_dl_arfcn : serving.lte_dl_earfcn))
				metric("band", nr ? serving.nr_band : serving.lte_band, 1, nr ? 1024 : 256);
			struct json_fields fields = {1};
			cell_values(&fields, p, nr, i);
			putchar('}');
		}
	}
	putchar(']');
	if (ca_ok) carriers(ca);
	if (live && ca_ok && !ca_complete) printf(",\"carriers_complete\":false");
	if (live && cells_ok && (rat == 4 || rat == 18 || rat == 19))
		printf(",\"serving_rat\":%u",rat);
	if (live && neighbors_ok == 1) {
		unsigned n = 0;
		printf(",\"nr_neighbors\":[");
		for (unsigned i=0; i<neighbors.frequency_count; i++) {
			const struct nr_neighbor_frequency *freq = &neighbors.frequencies[i];
			if (!valid_carrier_frequency(1,freq->arfcn)) continue;
			for (unsigned j=0; j<freq->cell_count; j++) {
				const struct nr_neighbor_cell *cell = &freq->cells[j];
				if (cell->pci > 1007) continue;
				printf("%s{\"arfcn\":%u,\"pci\":%u",n++ ? "," : "",freq->arfcn,cell->pci);
				struct json_fields f = {1};
				for (unsigned k=0; k<3; k++) {
					int value = (int32_t)cell->unused_signal[k];
					static const char *const names[] = {"ss_rsrp_raw","ss_rsrq_raw","ss_sinr_raw"};
					if (value != -9999 && value != 65535 && value != -255 &&
					    (value != -1 || k == 2) && (k == 2 || value))
						field_int(&f,names[k],value);
				}
				putchar('}');
			}
		}
		putchar(']');
	}
	puts("}");
	return !count && !ca_ok;
}

static int detail(void) { return read_detail(0); }
static int live_detail(void) { return read_detail(1); }

static void print_mask(const uint32_t *mask, unsigned words)
{
	int first = 1;
	putchar('[');
	for (unsigned i = 0; i < words; i++) {
		uint32_t bits = mask[i];
		while (bits) {
			unsigned bit = __builtin_ctz(bits);
			printf("%s%u", first ? "" : ",", i * 32 + bit + 1);
			first = 0;
			bits &= bits - 1;
		}
	}
	putchar(']');
}

/* Stock get_bandmode uses selector 0 for the configured masks and 1 for
 * device capabilities. Its single-cell getter uses the same 16-byte record
 * as its setter. The fixed RIL has no hardware list getter. */
static void print_bands(unsigned selector)
{
	struct bands bands = { .mode = selector };
	if (invoke("ql_nw_get_band_mode", &bands)) {
		fputs("null", stdout);
		return;
	}
	fputs("{\"LTE\":", stdout);
	print_mask(bands.lte, 8);
	fputs(",\"NR\":", stdout);
	print_mask(bands.nr, 32);
	putchar('}');
}

static int controls(void)
{
	struct cell_lock cell = {0};
	fputs("{\"bands\":", stdout);
	print_bands(0);
	fputs(",\"supported_bands\":", stdout);
	print_bands(1);
	fputs(",\"single\":", stdout);
	if (invoke("ql_nw_get_cell_arfcn_lock", &cell) || cell.opt > 2)
		fputs("null", stdout);
	else if (cell.opt == 0)
		fputs("{\"enabled\":false}", stdout);
	else {
		printf("{\"enabled\":true,\"mode\":%u,\"rat\":%s",
		       cell.mode, cell.act == 11 ? "\"NR\"" : cell.act == 7 ? "\"LTE\"" : "null");
		metric("arfcn", cell.arfcn, 1, cell.act == 11 ? 3279165 : 262143);
		if (cell.opt == 1) metric("pci", cell.pci, 0, cell.act == 11 ? 1007 : 503);
		putchar('}');
	}
	puts("}");
	return 0;
}

static int set_bands(void)
{
	unsigned nr, count;
	if (scanf("%u %u", &nr, &count) != 2 || nr > 1 ||
	    count > (nr ? 1024u : 256u)) return 1;
	struct bands bands = { .mode = nr ? 2 : 1 };
	uint32_t *mask = nr ? bands.nr : bands.lte;
	for (unsigned i = 0; i < count; i++) {
		unsigned band;
		if (scanf("%u", &band) != 1 || !band || band > (nr ? 1024u : 256u)) return 1;
		mask[(band-1)/32] |= 1u << ((band-1)%32);
	}
	return invoke("ql_nw_set_band_mode", &bands);
}

static int set_cells(void)
{
	struct frequency_list list = {0};
	unsigned count;
	if (scanf("%u", &count) != 1 || count > 64) return 1;
	for (unsigned i = 0; i < count; i++) {
		unsigned nr, arfcn, pci;
		if (scanf("%u %u %u", &nr, &arfcn, &pci) != 3 || nr > 1 ||
		    !arfcn || arfcn > (nr ? 3279165u : 262143u) ||
		    pci > (nr ? 1007u : 503u)) return 1;
		struct frequency entry = {arfcn, pci};
		if (nr) {
			if (list.nr_count == 32) return 1;
			/* Stock e224 sets the optional NR frequency band to zero. */
			list.nr[list.nr_count++].cell = entry;
		} else {
			if (list.lte_count == 32) return 1;
			list.lte[list.lte_count++] = entry;
		}
	}
	list.enabled = count != 0;
	return invoke("ql_nw_set_cell_arfcn_list_lock", &list);
}

static int restrict_network(void)
{
	int nr, band, arfcn, pci;
	if (scanf("%d %d %d %d", &nr, &band, &arfcn, &pci) != 4 ||
	    (nr != 0 && nr != 1) || band < 0 || band > (nr ? 1024 : 256)) return 1;
	struct cell_lock cell = {0};
	if (band) {
		if (arfcn < 1 || arfcn > (nr ? 3279165 : 262143) ||
		    pci < 0 || pci > (nr ? 1007 : 503)) return 1;
		cell = (struct cell_lock){ .opt = 1, .act = nr ? 11 : 7, .arfcn = arfcn, .pci = pci, .mode = 3 };
	} else if (arfcn || pci) return 1;
	return invoke("ql_nw_set_cell_arfcn_lock", &cell);
}

/* Stock sample_nw uses a four-byte mode for these getters and setters.
 * ENDC instead writes two unsigned bytes in the order printed below. */
static const char *const mimo_getters[] = {
	"ql_nw_get_lte_4x4_mimo_mode", "ql_nw_get_nr_4x4_mimo_mode"
};

static const char *const mimo_setters[] = {
	"ql_nw_set_lte_4x4_mimo_mode", "ql_nw_set_nr_4x4_mimo_mode"
};

static int read_mimo(unsigned nr)
{
	int32_t value = -1;
	if (invoke(mimo_getters[nr], &value) || (value != 0 && value != 1))
		return -1;
	return value;
}

static const char *binary_json(int value)
{
	return value == 0 ? "0" : value == 1 ? "1" : "null";
}

static int mimo(void)
{
	int lte = read_mimo(0);
	int nr = read_mimo(1);
	if (lte < 0 && nr < 0)
		puts("{\"ok\":false,\"error\":\"not_reported\"}");
	else
		printf("{\"ok\":true,\"LTE\":%s,\"NR\":%s}\n", binary_json(lte), binary_json(nr));
	return 0;
}

static int endc(void)
{
	struct { uint8_t available, restricted; } report = { UINT8_MAX, UINT8_MAX };
	_Static_assert(sizeof(report) == 2, "ENDC status ABI");
	if (invoke("ql_nw_get_endc_status", &report) || (report.available > 1 && report.restricted > 1))
		puts("{\"ok\":false,\"error\":\"not_reported\"}");
	else
		printf("{\"ok\":true,\"endc_available\":%s,\"dcnr_restricted\":%s}\n",
		       binary_json(report.available), binary_json(report.restricted));
	return 0;
}

static int mimo_set(void)
{
	char input[8];
	size_t size = fread(input, 1, sizeof(input), stdin);
	if (ferror(stdin) || size == sizeof(input)) return 1;
	if (size && input[size - 1] == '\n') size--;
	unsigned nr;
	if (size == 5 && !memcmp(input, "LTE ", 4)) nr = 0;
	else if (size == 4 && !memcmp(input, "NR ", 3)) nr = 1;
	else return 1;
	char digit = input[size - 1];
	if (digit != '0' && digit != '1') return 1;
	int32_t value = digit - '0';
	int requested = value;
	if (invoke(mimo_setters[nr], &value)) {
		printf("{\"ok\":false,\"error\":\"unconfirmed\",\"rat\":\"%s\",\"mode\":null}\n",
		       nr ? "NR" : "LTE");
		return 0;
	}
	int observed = read_mimo(nr);
	printf("{\"ok\":%s,%s\"accepted\":true,\"rat\":\"%s\",\"mode\":%s}\n",
	       observed == requested ? "true" : "false",
	       observed == requested ? "" : "\"error\":\"unconfirmed\",",
	       nr ? "NR" : "LTE", binary_json(observed));
	return 0;
}

/* sample_nw 406df8: x0 points to a zeroed 13-byte static request, x1
 * is the callback. The 0x512 response handler calls it with a borrowed
 * 16-byte record and frees that record immediately after the call. */
struct plmn_request { uint8_t mode, format, act; char operator[10]; };
_Static_assert(sizeof(struct plmn_request) == 13 && offsetof(struct plmn_request, operator) == 3,
               "numeric PLMN selection ABI");

static int parse_plmn(struct plmn_request *request)
{
	char line[18];
	size_t n = fread(line, 1, sizeof(line), stdin);
	if (ferror(stdin) || n == sizeof(line) || memchr(line, '\0', n)) return -1;
	if (n && line[n - 1] == '\n') n--;
	line[n] = '\0';
	if (!strcmp(line, "auto")) return 0;
	if (strncmp(line, "manual ", 7)) return -1;
	const char *digits = line + 7;
	size_t len = strspn(digits, "0123456789");
	if ((len != 5 && len != 6) || digits[len] != ' ') return -1;
	const char *act = digits + len + 1;
	if (!strcmp(act, "0")) request->act = 0;
	else if (!strcmp(act, "7")) request->act = 7;
	else if (!strcmp(act, "12")) request->act = 12;
	else if (!strcmp(act, "13")) request->act = 13;
	else return -1;
	request->mode = 1;
	request->format = 2;
	memcpy(request->operator, digits, len);
	return 0;
}

struct plmn_reply { int32_t status; int present; };
static int plmn_pipe[2];
static const char plmn_unknown[] = "{\"ok\":false,\"error\":\"unconfirmed\",\"callback_status\":null}\n";

static void plmn_callback(const int32_t *result)
{
	struct plmn_reply reply = { .status = result ? *result : 0, .present = result != NULL };
	ssize_t n;
	do {
		n = write(plmn_pipe[1], &reply, sizeof(reply));
	} while (n < 0 && errno == EINTR);
}

static void plmn_timeout(int sig)
{
	(void)sig;
	(void)write(STDOUT_FILENO, plmn_unknown, sizeof(plmn_unknown) - 1);
	_exit(0);
}

static int plmn_set(void)
{
	static struct plmn_request request;
	if (parse_plmn(&request)) {
		puts("{\"ok\":false,\"error\":\"invalid\"}");
		return 0;
	}
	int (*set)(const struct plmn_request *, void (*)(const int32_t *)) = symbol("ql_nw_set_plmn_info");
	if (pipe(plmn_pipe)) {
		puts("{\"ok\":false,\"error\":\"unavailable\"}");
		return 0;
	}
	struct plmn_reply reply = { 0 };
	if (!set(&request, plmn_callback)) {
		ssize_t n;
		do {
			n = read(plmn_pipe[0], &reply, sizeof(reply));
		} while (n < 0 && errno == EINTR);
		if (n != (ssize_t)sizeof(reply)) reply.present = 0;
	}
	/* No more vendor calls. Keep both descriptors valid for the lifetime
	 * of the one-shot process, including a callback racing a late return. */
	signal(SIGALRM, SIG_DFL);
	if (!reply.present) fputs(plmn_unknown, stdout);
	else if (reply.status)
		printf("{\"ok\":false,\"error\":\"callback_error\",\"callback_status\":%d}\n", (int)reply.status);
	else
		puts("{\"ok\":true,\"accepted\":true,\"callback_status\":0}");
	return 0;
}

int main(int argc, char **argv)
{
	if (argc != 2 || geteuid()) return 2;
	int sms = !strcmp(argv[1], "sms") || !strcmp(argv[1], "send") ||
		!strcmp(argv[1], "sms_delete") || !strcmp(argv[1], "sms_store");
	struct { const char *name; int (*run)(void); } commands[] = {
		{"detail", detail}, {"live_detail", live_detail}, {"band", radio_band}, {"signal", radio_signal},
		{"measurements", radio_measurements}, {"registration", radio_registration},
		{"tdd", radio_tdd}, {"csi", radio_csi},
		{"ambr", radio_ambr}, {"quick_endc", endc}, {"controls", controls}, {"lock", restrict_network},
		{"set_bands", set_bands}, {"set_cells", set_cells},
		{"mimo", mimo}, {"endc", endc}, {"mimo_set", mimo_set},
		{"plmn_set", plmn_set},
		{"sms", inbox}, {"send", send_sms}, {"sms_delete", sms_delete},
		{"sms_store", sms_store}
	};
	int (*run)(void) = NULL;
	for (unsigned i = 0; i < sizeof(commands)/sizeof(commands[0]); i++)
		if (!strcmp(argv[1], commands[i].name)) run = commands[i].run;
	if (!run) return 2;
	if (run == plmn_set) {
		struct sigaction action = { .sa_handler = plmn_timeout };
		sigemptyset(&action.sa_mask);
		if (sigaction(SIGALRM, &action, NULL)) return 2;
	}
	int brief = run == radio_band || run == radio_signal || run == radio_measurements ||
		run == radio_registration || run == radio_tdd || run == radio_csi ||
		run == radio_ambr || !strcmp(argv[1], "quick_endc");
	alarm(brief ? 2 : 18);
	lib = dlopen("/usr/lib/libqlril.so", RTLD_NOW | RTLD_LOCAL);
	if (!lib) return 2;
	int (*init)(int) = symbol(sms ? "ql_sms_init" : "ql_nw_init");
	if (init(0)) return 1;
	return run() != 0;
}
