/* SPDX-License-Identifier: GPL-2.0-only */
/* These layouts are shared by the pinned libqlril, sample_nw and modem_webapi.
 * The chroot installer checks the library before making the helper available. */
#include <ctype.h>
#include <inttypes.h>
#include <strings.h>
#include <math.h>

struct json_fields { unsigned count; };
static void field(struct json_fields *f, const char *name)
{
	printf("%s\"%s\":", f->count++ ? "," : "", name);
}

static void field_int(struct json_fields *f, const char *name, int64_t value)
{
	field(f, name);
	if (value > INT64_C(9007199254740991)) printf("\"%" PRId64 "\"", value);
	else printf("%" PRId64, value);
}

static void bounded_field(struct json_fields *f, const char *name, int64_t value, int64_t low, int64_t high)
{
	if (value >= low && value <= high) field_int(f, name, value);
}

static size_t text_size(const char *s, size_t capacity)
{
	size_t n = strnlen(s, capacity);
	if (!n || n == capacity) return 0;
	for (size_t i = 0; i < n; i++) {
		unsigned a = (unsigned char)s[i];
		if (a < 32 || a == 127) return 0;
		if (a < 128) continue;
		unsigned k = a >= 194 && a <= 223 ? 1 : a >= 224 && a <= 239 ? 2 : a >= 240 && a <= 244 ? 3 : 0;
		if (!k || k >= n - i) return 0;
		unsigned b = (unsigned char)s[i+1];
		if ((a == 224 && b < 160) || (a == 237 && b >= 160) || (a == 240 && b < 144) || (a == 244 && b > 143)) return 0;
		while (k--) if (((unsigned char)s[++i] & 192) != 128) return 0;
	}
	return n;
}

static void field_text(struct json_fields *f, const char *name, const char *s, size_t capacity)
{
	size_t n = text_size(s, capacity);
	if (!n || !strcasecmp(s,"UNKNOWN")) return;
	field(f, name);
	putchar('"');
	for (size_t i = 0; i < n; i++) {
		if (s[i] == '"' || s[i] == '\\') putchar('\\');
		putchar((unsigned char)s[i]);
	}
	putchar('"');
}

static int digits(const char *s, size_t capacity, unsigned low, unsigned high)
{
	size_t n = strnlen(s, capacity);
	if (n < low || n > high || n == capacity) return 0;
	for (size_t i = 0; i < n; i++) if (s[i] < '0' || s[i] > '9') return 0;
	return 1;
}

static uint16_t half(const unsigned char *p)
{
	uint16_t value;
	memcpy(&value, p, sizeof(value));
	return value;
}

static uint64_t wide(const unsigned char *p)
{
	uint64_t value;
	memcpy(&value, p, sizeof(value));
	return value;
}

enum signal_metric { RSRP, RSRQ, RSSI, SNR };
static int signal_valid(int n, enum signal_metric kind)
{
	if (kind == SNR) return n >= -50 && n <= 50;
	return n != -1 && n < 0 && n >= (kind == RSSI ? -140 : kind == RSRP ? -180 : -50);
}

static void signal_field(struct json_fields *f, const char *key, int n, enum signal_metric kind)
{
	if (signal_valid(n, kind)) field_int(f, key, n);
}

static int available_uint(uint64_t value)
{
	return value != UINT16_MAX && value != UINT32_C(0xfffffff) &&
		value != UINT32_MAX && value != UINT64_MAX;
}

static int valid_carrier_frequency(int nr, uint64_t arfcn)
{
	return nr ? arfcn > 0 && arfcn <= 3279165u : arfcn <= 262143u;
}

static void cell_values(struct json_fields *f, const unsigned char *p, int nr, unsigned index)
{
	uint64_t cid = nr ? wide(p) : word(p);
	const char *plmn = (const char *)p + 8;
	unsigned tac = nr ? word(p + 16) : half(p + 16);
	int good_plmn = digits(plmn, 8, 5, 6);
	int valid_cid = cid > 0 && available_uint(cid) &&
		cid < (nr ? UINT64_C(0xfffffffff) : UINT32_C(0xfffffff));
	if (valid_cid) field_int(f, "cell_id", cid);
	if (good_plmn) field_text(f, "broadcast_plmn", plmn, 8);
	if (tac && available_uint(tac) && tac < (nr ? 0xffffffu : 0xffffu)) field_int(f, "tac", tac);
	if (!nr) {
		unsigned enb = word(p + 4);
		if (enb > 0 && available_uint(enb) && enb < 0xfffffu) field_int(f, "enodeb_id", enb);
	} else {
		uint32_t ta = word(p + 44);
		if (available_uint(ta) && (ta || valid_cid || good_plmn)) field_int(f,"timing_advance",ta);
	}
	signal_field(f, "rssi", (int16_t)half(p + (nr ? 28 : 22)), RSSI);
	const unsigned char *m = p + (nr ? 32 : 24);
	int power = (int32_t)word(m), quality = (int32_t)word(m + 4), snr = (int32_t)word(m + 8);
	signal_field(f, "rsrp", power, RSRP);
	signal_field(f, "rsrq", quality, RSRQ);
	/* The provider writes zero for SINR on non-first LTE cell records. */
	if (snr || ((nr || !index) && (signal_valid(power,RSRP) || signal_valid(quality,RSRQ))))
		signal_field(f, "sinr", snr, SNR);
}

/* The native CC type identifies the radio slot; the CA array position can
 * change when a different secondary disappears. Caller knows the RAT group. */
static void carrier_label(char label[11], const char type[10])
{
	size_t begin=0, end=strnlen(type,10);
	while (begin<end && (type[begin]==' ' || type[begin]=='"' || type[begin]=='\'')) begin++;
	while (end>begin && (type[end-1]==' ' || type[end-1]=='"' || type[end-1]=='\'')) end--;
	memcpy(label,type+begin,end-begin);
	label[end-begin]=0;
}

static int carrier_slot(const char *label, int nr)
{
	if (!*label) return -1;
	const char *p = label;
	if (nr && !strncasecmp(p,"NR5G",4)) p += 4;
	else if (!strncasecmp(p, nr ? "NR" : "LTE", nr ? 2 : 3)) p += nr ? 2 : 3;
	while (*p == ' ' || *p == '-' || *p == '_') p++;
	if (!strcasecmp(p, "PCC")) return 0;
	if (strncasecmp(p, "SCC", 3)) return -1;
	p += 3;
	while (*p == ' ' || *p == '-' || *p == '_') p++;
	return p[0] >= '1' && p[0] <= '8' && !p[1] ? p[0] - '0' : -1;
}

struct carrier_metrics {
	uint16_t dl_bw, ul_bw, dl_mimo, ul_mimo, dl_mod, ul_mod, dl_rb, ul_rb, dl_mcs, ul_mcs;
	int16_t pucch;
	uint16_t dl_tm, ul_tm;
	int16_t pusch;
	uint16_t dl_tput, ul_tput, dl_bwp, ul_bwp;
};

static void carrier_bw(struct json_fields *f, const char *name, unsigned nr, unsigned code)
{
	static const double lte_bw[] = {1.4,3,5,10,15,20};
	static const double nr_bw[] = {5,10,15,20,25,30,40,50,60,80,90,100,200,400,70};
	if (code >= (nr ? sizeof(nr_bw)/sizeof(*nr_bw) : sizeof(lte_bw)/sizeof(*lte_bw))) {
		if (code != UINT16_MAX && code != 255)
			field_int(f, !strcmp(name,"dl_bandwidth") ? "dl_bandwidth_raw" : "ul_bandwidth_raw", code);
		return;
	}
	field(f, name);
	printf("%g", nr ? nr_bw[code] : lte_bw[code]);
}

static void carrier_values(struct json_fields *f, int nr, int uplink, const struct carrier_metrics *v)
{
	carrier_bw(f, "dl_bandwidth", nr, v->dl_bw);
	bounded_field(f, "dl_mimo", v->dl_mimo, 0, 8);
	bounded_field(f, "dl_modulation", v->dl_mod, 0, 4);
	bounded_field(f, "dl_rb", v->dl_rb, 0, 275);
	bounded_field(f, "dl_mcs", v->dl_mcs, 0, 31);
	if (v->dl_tput != UINT16_MAX) field_int(f, "dl_tput", (uint32_t)v->dl_tput * 8192u);
	if (nr) bounded_field(f, "dl_bwp_bandwidth_raw", v->dl_bwp, 0, 65534);
	else bounded_field(f, "lte_dl_tm", v->dl_tm, 1, 10);
	if (!uplink) return;
	carrier_bw(f, "ul_bandwidth", nr, v->ul_bw);
	bounded_field(f, "ul_mimo", v->ul_mimo, 0, 8);
	bounded_field(f, "ul_modulation", v->ul_mod, 0, 4);
	bounded_field(f, "ul_rb", v->ul_rb, 0, 275);
	bounded_field(f, "ul_mcs", v->ul_mcs, 0, 31);
	if (v->pucch != -1) bounded_field(f, "pucch_tx_pwr", v->pucch, -80, 40);
	if (v->pusch != -1) bounded_field(f, "pusch_tx_pwr", v->pusch, -80, 40);
	if (v->ul_tput != UINT16_MAX) field_int(f, "ul_tput", (uint32_t)v->ul_tput * 8192u);
	if (nr) bounded_field(f, "ul_bwp_bandwidth_raw", v->ul_bwp, 0, 65534);
	else bounded_field(f, "lte_ul_tm", v->ul_tm, 1, 10);
}

static void topic_start(const char *name)
{
	printf("{\"ok\":true,\"topics\":{\"%s\":{", name);
}

static void topic_end(void) { puts("}}}"); }

/* The band report uses separate text representations of MHz and kbit/s.
 * Keep CA codes, channel numbers and rates on their respective scales. */
struct band_report {
	uint16_t lte_band, nr_band;
	char lte_dl[8], lte_ul[8], nr_dl[8], nr_ul[8];
	uint8_t lte_cqi, nr_cqi;
	uint32_t lte_ul_earfcn, lte_dl_earfcn, nr_ul_arfcn, nr_dl_arfcn, point_a, spacing;
	uint16_t wcdma_band;
	char net_dl[15], net_ul[15], ims_dl[15], ims_ul[15];
};
_Static_assert(sizeof(struct band_report) == 128 && offsetof(struct band_report, net_dl) == 66, "band ABI");

static double quantity(const char *s, size_t capacity, const char *unit)
{
	if (!text_size(s,capacity)) return -1;
	while (*s == ' ') s++;
	if (!isdigit((unsigned char)*s)) return -1;
	char *end;
	double value = strtod(s,&end);
	if (!isfinite(value) || value <= 0 || value >= UINT32_MAX ||
	    value == UINT16_MAX || value == UINT32_C(0xfffffff)) return -1;
	while (*end == ' ') end++;
	return !*end || !strcasecmp(end,unit) ? value : -1;
}

static void quantity_field(struct json_fields *f, const char *name, const char *s, size_t capacity, const char *unit, double divisor)
{
	double value = quantity(s,capacity,unit);
	if (value <= 0 && !strcmp(unit,"kbps")) {
		value = quantity(s,capacity,"Mbps");
		divisor = 1;
	}
	if (value > 0) { field(f,name); printf("%.12g",value/divisor); }
}

static void band_width(struct json_fields *f, int uplink, const char text[8])
{
	const char *name=uplink ? "ul_bandwidth" : "dl_bandwidth";
	double value=quantity(text,8,"MHz");
	if (value>0) { field(f,name); printf("%.12g",value); return; }
	// The service copies this text directly from MIPC. A new spelling is
	// allowed as raw data without guessing its scale or blindly stripping
	// letters as the factory presentation does.
	if (!text_size(text,8) || !strcmp(text,"-") || !strcmp(text,"-1") || !strcmp(text,"-9999") ||
	    !strcmp(text,"65535") || !strcmp(text,"0") || !strcasecmp(text,"N/A")) return;
	field_text(f,uplink ? "ul_bandwidth_raw" : "dl_bandwidth_raw",text,8);
}

static int band_values(int ambr)
{
	struct band_report b = {0};
	if (invoke("ql_nw_get_band_info", &b)) return 1;
	struct json_fields groups = {0};
	if (ambr) {
		printf("{\"ok\":true,\"rates\":{");
		quantity_field(&groups, "net_ambr_dl_mbps", b.net_dl, 15, "kbps", 1000);
		quantity_field(&groups, "net_ambr_ul_mbps", b.net_ul, 15, "kbps", 1000);
		quantity_field(&groups, "ims_ambr_dl_mbps", b.ims_dl, 15, "kbps", 1000);
		quantity_field(&groups, "ims_ambr_ul_mbps", b.ims_ul, 15, "kbps", 1000);
		puts("}}");
		return 0;
	}
	topic_start("radio.band");
	for (int nr = 0; nr <= 1; nr++) {
		int band = nr ? b.nr_band : b.lte_band;
		if (!band || band > (nr ? 1024 : 256)) continue;
		field(&groups, nr ? "nr" : "lte");
		putchar('{');
		struct json_fields f = {0};
		field_int(&f, "band", band);
		band_width(&f,0,nr ? b.nr_dl : b.lte_dl);
		band_width(&f,1,nr ? b.nr_ul : b.lte_ul);
		bounded_field(&f,"cqi",nr ? b.nr_cqi : b.lte_cqi,0,15);
		bounded_field(&f,nr ? "dl_arfcn" : "dl_earfcn",nr ? b.nr_dl_arfcn : b.lte_dl_earfcn,nr, nr ? 3279165 : 262143);
		bounded_field(&f,nr ? "ul_arfcn" : "ul_earfcn",nr ? b.nr_ul_arfcn : b.lte_ul_earfcn,nr, nr ? 3279165 : 262143);
		if (nr) {
			bounded_field(&f,"point_a_arfcn",b.point_a,1,3279165);
			bounded_field(&f,"subcarrier_spacing_raw",b.spacing,0,254);
		}
		putchar('}');
	}
	topic_end();
	return 0;
}
static int radio_band(void) { return band_values(0); }
static int radio_ambr(void) { return band_values(1); }

static void rx_values(struct json_fields *f, const char *name, const unsigned char *raw,
		      enum signal_metric kind, const unsigned char *powers)
{
	int values[4], present = 0;
	for (int i=0; i<4; i++) {
		values[i] = (int16_t)half(raw+2*i);
		if (powers && !values[i] && !signal_valid((int16_t)half(powers+2*i),RSRP)) values[i] = -9999;
		present += signal_valid(values[i],kind);
	}
	if (!present) return;
	field(f,name);
	putchar('[');
	unsigned count = 0;
	for (int i=0; i<4; i++) {
		if (signal_valid(values[i],kind))
			printf("%s{\"rx\":%d,\"value\":%d}", count++ ? "," : "", i, values[i]);
	}
	putchar(']');
}

static int radio_signal(void)
{
	_Alignas(8) unsigned char buf[600] = {0};
	int32_t level = -1;
	int (*get)(void *, int32_t *) = symbol("ql_nw_get_signal_strength");
	if (get(buf,&level)) return 1;
	topic_start("radio.signal");
	struct json_fields root = {0};
	bounded_field(&root,"level",level,0,4);
	for (int nr=0; nr<=1; nr++) {
		const unsigned char *p = buf + (nr ? 188 : 6);
		if (p[0] != 1 || p[10] > (nr ? 8 : 5)) continue;
		field(&root,nr ? "nr" : "lte");
		putchar('{');
		struct json_fields f = {0};
		int rssi=(int16_t)half(p+2), rsrq=(int16_t)half(p+4), rsrp=(int16_t)half(p+6);
		signal_field(&f,"rssi",rssi,RSSI);
		signal_field(&f,"rsrq",rsrq,RSRQ);
		signal_field(&f,"rsrp",rsrp,RSRP);
		if ((int16_t)half(p+8) || signal_valid(rssi,RSSI) || signal_valid(rsrp,RSRP))
			signal_field(&f,"snr",(int16_t)half(p+8),SNR);
		field(&f,"carriers");
		putchar('[');
		for (unsigned j=0; j<p[10]; j++) {
			const unsigned char *cc = p+12+j*(nr ? 50 : 34);
			printf("%s{", j ? "," : "");
			struct json_fields c = {0};
			char label[11];
			carrier_label(label,(const char *)cc);
			field_text(&c,"cc_type",label,sizeof(label));
			int slot = carrier_slot(label,nr);
			if (slot >= 0) field_int(&c,"carrier_slot",slot);
			rx_values(&c,nr ? "rssi_rx":"rsrp_rx",cc+10,nr ? RSSI : RSRP,NULL);
			rx_values(&c,nr ? "ssb_snr_rx":"rssi_rx",cc+18,nr ? SNR : RSSI,nr ? cc+26 : NULL);
			rx_values(&c,nr ? "ssb_rsrp_rx":"snr_rx",cc+26,nr ? RSRP : SNR,nr ? NULL : cc+10);
			if (nr) {
				rx_values(&c,"trs_snr_rx",cc+34,SNR,cc+42);
				rx_values(&c,"trs_rsrp_rx",cc+42,RSRP,NULL);
			}
			putchar('}');
		}
		printf("]}");
	}
	topic_end();
	return 0;
}

static int radio_measurements(void)
{
	_Alignas(8) unsigned char buf[476] = {0};
	if (invoke("ql_nw_get_meas_info",buf)) return 1;
	topic_start("radio.measurements");
	printf("\"carriers\":[");
	unsigned count = 0;
	for (unsigned group=0; group<4; group++) {
		int nr = group>=2, secondary = group%2;
		static const int offsets[] = {0,22,184,218};
		const unsigned char *g = buf+offsets[group];
		if (g[0] > (secondary ? 8 : 1)) continue;
		for (unsigned n=0; n<g[0]; n++) {
			const unsigned char *p = g+2+n*(nr ? 32 : 20);
			printf("%s{\"rat\":\"%s\",\"role\":\"%s\"",count++ ? "," : "",nr ? "nr" : "lte",secondary ? "secondary" : "primary");
			struct json_fields f = {1};
			char label[11];
			carrier_label(label,(const char *)p);
			field_text(&f,"cc_type",label,sizeof(label));
			int slot = secondary ? carrier_slot(label,nr) : 0;
			if (!secondary || slot>0) field_int(&f,"rat_index",slot);
			bounded_field(&f,"path_loss_raw",p[10],0,254);
			bounded_field(&f,"rank_indicator",p[11],1,8);
			signal_field(&f,"serv_rsrp",(int16_t)half(p+(nr?14:12)),RSRP);
			signal_field(&f,"serv_rsrq",(int16_t)half(p+(nr?16:14)),RSRQ);
			int snr=(int16_t)half(p+(nr?28:16));
			if (snr || signal_valid((int16_t)half(p+(nr?14:12)),RSRP))
				signal_field(&f,"serv_snr",snr,SNR);
			signal_field(&f,"serv_rssi",(int16_t)half(p+(nr?30:18)),RSSI);
			if (nr) {
				bounded_field(&f,"ssb_best_beam_id",(int16_t)half(p+18),0,63);
				if ((int16_t)half(p+20) || signal_valid((int16_t)half(p+22),RSRP))
					signal_field(&f,"ssb_snr_avg",(int16_t)half(p+20),SNR);
				signal_field(&f,"ssb_rsrp_avg",(int16_t)half(p+22),RSRP);
				if ((int16_t)half(p+24) || signal_valid((int16_t)half(p+26),RSRP))
					signal_field(&f,"trs_snr_avg",(int16_t)half(p+24),SNR);
				signal_field(&f,"trs_rsrp_avg",(int16_t)half(p+26),RSRP);
				int raw=(int16_t)half(p+12);
				if (raw != -1 && raw != -9999 && raw != -255) field_int(&f,"brsrp_raw",raw);
			}
			putchar('}');
		}
	}
	putchar(']');
	topic_end();
	return 0;
}

static int radio_registration(void)
{
	_Alignas(8) unsigned char data[64] = {0}, names[138] = {0};
	if (invoke("ql_nw_get_data_reg_status",data)) return 1;
	int state=(int32_t)word(data+16), tech=(int32_t)word(data+4);
	const char *mcc=(const char *)data+20, *mnc=(const char *)data+24;
	int plmn=digits(mcc,4,3,3) && digits(mnc,4,2,3);
	int home=state==2 || state==7 || state==9, roaming=state==6 || state==8 || state==10;
	int named = (home || roaming) && plmn && !invoke("ql_nw_get_mobile_operator_name",names) &&
		digits((char *)names+130,4,3,3) && digits((char *)names+134,4,2,3) &&
		!strcmp(mcc,(char *)names+130) && !strcmp(mnc,(char *)names+134);
	topic_start("network.registration");
	struct json_fields f = {0};
	bounded_field(&f,"reg_state",state,0,10);
	bounded_field(&f,"radio_tech",tech,1,19);
	bounded_field(&f,"forbidden",data[28],0,1);
	if (state==4) bounded_field(&f,"deny_reason",word(data+12),0,65534);
	if (home || roaming) {
		field_int(&f,"roaming",roaming);
		if (plmn) {
			field_text(&f,"mcc",mcc,4);
			field_text(&f,"mnc",mnc,4);
			field(&f,"plmn");
			printf("\"%s%s\"",mcc,mnc);
		}
		if (named) {
			const char *long_name=(char *)names, *short_name=(char *)names+65;
			field_text(&f,"display_name",text_size(long_name,65) && strcasecmp(long_name,"UNKNOWN") ? long_name : short_name,65);
		}
		uint64_t cid=wide(data+32);
		if (cid && available_uint(cid) && cid < UINT64_C(0xfffffffff)) field_int(&f,"cid",cid);
		if (available_uint(word(data+48))) bounded_field(&f,"tac",word(data+48),1,0xfffffe);
	}
	topic_end();
	return 0;
}

static int radio_tdd(void)
{
	int32_t patterns[2][6] = {{0}};
	if (invoke("ql_nw_get_nr_tdd_config",patterns)) return 1;
	topic_start("diagnostics.tdd");
	printf("\"patterns\":[");
	for (unsigned i=0; i<2; i++) {
		printf("%s{",i ? "," : "");
		struct json_fields f = {0};
		int32_t *p=patterns[i];
		bounded_field(&f,"valid",p[0],0,1);
		if (p[0]==1) {
			bounded_field(&f,"transmission_period",p[1],0,254);
			bounded_field(&f,"number_of_dl_slot",p[2],0,320);
			bounded_field(&f,"number_of_ul_slot",p[3],0,320);
			bounded_field(&f,"number_of_dl_symbol",p[4],0,14);
			bounded_field(&f,"number_of_ul_symbol",p[5],0,14);
		}
		putchar('}');
	}
	putchar(']');
	topic_end();
	return 0;
}

static int radio_csi(void)
{
	_Alignas(4) unsigned char buf[36]={0};
	if (invoke("ql_nw_get_csi_report_config",buf)) return 1;
	topic_start("diagnostics.csi");
	printf("\"lte\":{");
	struct json_fields lte={0};
	bounded_field(&lte,"valid_config",buf[0],0,1);
	if (buf[0]==1) bounded_field(&lte,"periodicity",buf[1],0,254);
	printf("},\"nr\":[");
	for (int i=0; i<4; i++) {
		unsigned char *p=buf+4+i*8;
		printf("%s{",i ? "," : "");
		struct json_fields nr={0};
		bounded_field(&nr,"valid_config",p[0],0,1);
		if (p[0]==1) {
			bounded_field(&nr,"config_type",p[1],0,254);
			int32_t period=(int32_t)word(p+4);
			if (period>=0 && available_uint((uint32_t)period)) field_int(&nr,"periodicity",period);
		}
		putchar('}');
	}
	putchar(']');
	topic_end();
	return 0;
}

