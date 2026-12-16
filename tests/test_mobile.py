"""Exercise the mobile rpcd executable with isolated local transports only."""
import fcntl
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "work/firmware/openwrt/staging_dir/hostpkg"
FILES = ROOT / "firmware/packages/rg500l-modem/files"
RPC = FILES / "usr/libexec/rpcd/rg500l.mobile"


class Mobile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.cwd = Path(self.tmp.name)
        self.cmd = [HOST / "bin/ucode", "-L", HOST / "lib/ucode/*.so", "mobile"]
        source = RPC.read_text().replace("/tmp/rg500l/", "./").replace(
            "/etc/rg500l-mobile.json", "config").replace(
            "/proc/ccci_log", "ccci_log").replace("/modemroot/usr/bin/rg-ril", "./ril")
        source = source.replace("timeout -s KILL 19 chroot /modemroot /usr/bin/rg-ril", "./ril")
        source = source.replace("timeout -s KILL 4 chroot /modemroot /usr/bin/mipc_wan_cli", "./cli")
        source = source.replace("info.uid != 0", "info.uid != fs.stat('.').uid")
        self.assertNotIn("chroot", source)
        (self.cwd / "mobile").write_text(source)
        (self.cwd / "modem").write_text("ready\n")
        for name in ("ril", "cli"):
            path = self.cwd / name
            path.write_text("""#!/bin/sh
echo "$*" >> trace
case "$1" in
    send|lock) cat >> sent; test ! -f fail;;
    sms) cat inbox;;
    *) cat reply;;
esac
""")
            path.chmod(0o700)

    def invoke(self, *args, data=None):
        p = subprocess.run(self.cmd + list(args), cwd=self.cwd, capture_output=True,
                           input=json.dumps(data or {}) + "\n", text=True, timeout=3, check=True)
        self.assertFalse(p.stderr, p.stderr)
        return json.loads(p.stdout)

    def call(self, method, **data):
        return self.invoke("call", method, data=data)

    def test_whitelist_and_lock(self):
        self.assertEqual(set(self.invoke("list")),
                         {"detail", "query", "sms", "send", "lock", "diagnostics", "capabilities"})
        (self.cwd / "reply").write_text('+COPS: 0,0,"private",11\r\nOK\n')
        self.assertFalse(self.call("query", name="AT+COPS?")["ok"])
        with (self.cwd / "at.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.call("query", name="rat")["error"], "busy")
        self.assertFalse((self.cwd / "trace").exists())
        self.assertEqual(self.call("query", name="rat"), {"ok": True, "value": "11"})
        (self.cwd / "reply").write_text("+CSQ: 99,99\n")
        self.assertFalse(self.call("query", name="csq")["ok"])
        (self.cwd / "ccci_log").write_text("private timeout\nfailed 123456\n")
        self.assertEqual(self.call("diagnostics"), dict(ok=True, records=2, errors=1, timeouts=1))

    def test_send(self):
        args = dict(number="+12345", text="中文")
        for change in (dict(confirm=False), dict(confirm=1), dict(number="12;34"), dict(text="x"*71)):
            self.assertFalse(self.call("send", **(dict(args, confirm=True) | change))["ok"])
        self.assertFalse((self.cwd / "trace").exists())
        self.assertEqual(self.call("send", confirm=True, **args)["error"], "disabled")
        (self.cwd / "config").write_text('{"send":true}')
        self.assertTrue(self.call("send", confirm=True, **args)["ok"])
        self.assertEqual((self.cwd / "sent").read_bytes().hex(), "00110005912143f50008aa044e2d6587")
        (self.cwd / "fail").touch()
        self.assertEqual(self.call("send", confirm=True, **args)["error"], "unconfirmed")
        self.assertEqual((self.cwd / "trace").read_text(), "send\nsend\n")

    def test_sms(self):
        (self.cwd / "inbox").write_text(
            "2 000005912143f5000800000000000000044e2d6587\n"
            "3 000005912143f500000000000000000005e8329bfd06\n"
            "4 0001\n")
        self.assertEqual(self.call("sms"), dict(ok=True, skipped=1, messages=[
            dict(id=2, number="+12345", text="中文"), dict(id=3, number="+12345", text="hello")]))

    def test_background_baseline_and_queue(self):
        (self.cwd / "config").write_text('{"send":true,"forward":true,"from":"+12345","to":"+54321"}')
        self.assertTrue(self.call("capabilities")["forwarding"])
        script = self.cwd / "mobile"
        script.write_text(script.read_text().replace("while (true) { sleep(30000); tick(); }", """
            for (let suffix in ['1','2','2','2']) {
                fs.writefile("inbox", fs.readfile("inbox" + suffix));
                tick();
            }
        """))
        first = "1 000005912143f5000800000000000000020041\n"
        (self.cwd / "inbox1").write_text(first)
        (self.cwd / "inbox2").write_text(first +
            "2 000005912143f5000800000000000000020042\n"
            "3 000005912143f5000800000000000000020043\n"
            "4 000005919999f9000800000000000000020044\n")
        subprocess.run(self.cmd + ["watch"], cwd=self.cwd, check=True, timeout=3)
        self.assertEqual((self.cwd / "sent").read_bytes().hex(),
                         "00110005914523f10008aa02004200110005914523f10008aa020043")

    def test_detail_fallback(self):
        (self.cwd / "ril").unlink()
        (self.cwd / "reply").write_text("RAT 5G, RSRP=-108\nprivate\n")
        self.assertEqual(self.call("detail"), dict(ok=True, cells=[dict(rat="NR", rsrp=-108)]))
        self.assertFalse(self.call("query", name="csq", command="AT")["ok"])

    def test_ril_layout(self):
        # Compile the actual helper against a local ABI fixture. No dynamic
        # loading, modem device, network or vendor binary can be reached.
        source = (FILES.parent / "ril.c").read_text()
        source = source.replace("geteuid()", "0").replace(
            'dlopen("/usr/lib/libqlril.so", RTLD_NOW | RTLD_LOCAL)', "(void *)1")
        source = source.replace("dlsym(lib, name)", "lookup(name)")
        self.assertNotIn("dlopen(", source)
        self.assertNotIn("dlsym(", source)
        source = "static void *lookup(const char *);\n" + source + r"""
static int init(int flag) { return flag; }
static int cells(void *data) {
    unsigned char *p = data;
    p[0] = 19;
    p[452] = p[453] = p[1280] = p[1281] = 1;
    p[474] = 42; p[476] = 250;
    p[1308] = 33; p[1312] = 240;
    int32_t signal[] = {-99, -11, 12};
    memcpy(p+480, signal, sizeof(signal));
    memcpy(p+1320, signal, sizeof(signal));
    return 0;
}
static int serving(void *data) {
    uint16_t *bands = data;
    bands[0] = 3; bands[1] = 78;
    return 0;
}
static int bands(void *data) {
    struct bands *b = data;
    if (b->mode != 1) return 1;
    b->nr[2] = (1u << 13) | 1u;
    return 0;
}
static int set_band(void *data) {
    struct bands *b = data;
    return b->mode != 2 || b->nr[2] != (1u << 13);
}
static int set_cell(void *data) {
    struct cell_lock *c = data;
    return c->opt != 1 || c->act != 11 || c->arfcn != 630000 || c->pci != 42 || c->mode != 3;
}
static int read_sms(struct sms_request *req, struct sms_reply *res) {
    unsigned char bytes[] = {0,0,5,0x91,0x21,0x43,0xf5,0,8,0,0,0,0,0,0,0,2,0,65};
    if (!req->mode) { res->count = 1; res->indices[0] = 8; return 0; }
    if (req->mode != 1 || req->index != 8) return 1;
    res->index = 8; res->size = sizeof(bytes);
    memcpy(res->data, bytes, sizeof(bytes));
    return 0;
}
static int send_pdu(void *data) {
    struct submit *s = data;
    return s->format != 6 || s->size != 14 || s->data[13] != 65;
}
static void *lookup(const char *name) {
    if (!strcmp(name, "ql_sms_init") || !strcmp(name, "ql_nw_init")) return init;
    if (!strcmp(name, "ql_nw_get_cell_info")) return cells;
    if (!strcmp(name, "ql_nw_get_band_info")) return serving;
    if (!strcmp(name, "ql_nw_get_band_mode")) return bands;
    if (!strcmp(name, "ql_nw_set_band_mode")) return set_band;
    if (!strcmp(name, "ql_nw_set_cell_arfcn_lock")) return set_cell;
    if (!strcmp(name, "ql_sms_read_pdu")) return read_sms;
    if (!strcmp(name, "ql_sms_send_pdu")) return send_pdu;
    return NULL;
}
"""
        subprocess.run(["cc", "-x", "c", "-", "-o", "ril"], cwd=self.cwd,
                       env={"PATH": "/usr/bin:/bin", "TMPDIR": str(self.cwd)},
                       input=source, text=True, check=True)
        (self.cwd / "config").write_text('{"rf":true,"send":true}')
        self.assertEqual(self.call("detail")["cells"], [
            dict(rat="LTE", pci=42, arfcn=250, band=3, rsrp=-99, rsrq=-11, sinr=12),
            dict(rat="NR", pci=33, arfcn=240, band=78, rsrp=-99, rsrq=-11, sinr=12)])
        self.assertEqual(self.call("sms")["messages"], [dict(id=8, number="+12345", text="A")])
        self.assertTrue(self.call("send", number="+12345", text="A", confirm=True)["ok"])
        self.assertTrue(self.call("lock", rat="NR", band=78, arfcn=630000, pci=42, confirm=True)["ok"])
        self.assertTrue(self.call("lock", rat="NR", band=78, arfcn=-1, pci=-1, confirm=True)["ok"])
        self.assertFalse(self.call("lock", rat="NR", band=79, arfcn=-1, pci=-1, confirm=True)["ok"])

    def test_rf(self):
        args = dict(rat="NR", band=78, arfcn=630000, pci=42, confirm=True)
        self.assertEqual(self.call("lock", **args)["error"], "disabled")
        (self.cwd / "config").write_text('{"rf":true}')
        for change in (dict(pci=1008), dict(arfcn=-1), dict(confirm=False), dict(rat="GSM")):
            self.assertFalse(self.call("lock", **(args | change))["ok"])
        self.assertFalse((self.cwd / "trace").exists())
        self.assertTrue(self.call("lock", **args)["ok"])
        self.assertEqual((self.cwd / "sent").read_bytes(), b"1 78 630000 42")
