"""Run the port and CCIF delivery functions with process-local queues and no I/O."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ECCCI = ROOT / "kernel/src/drivers/misc/mediatek/eccci"
FUNCTIONS = {
    "port/port_proxy.c": (
        "proxy_set_critical_user", "proxy_get_critical_user", "port_user_register",
        "port_user_unregister", "port_ask_more_req_to_md", "port_dev_open",
        "port_dev_close", "port_dev_read", "port_adjust_skb", "port_recv_skb",
        "proxy_dispatch_recv_skb", "ccci_port_recv_skb",
    ),
    "port/port_char.c": ("port_char_recv_skb",),
    "hif/ccci_hif_ccif.c": ("md_ccif_op_give_more", "ccif_rx_collect"),
}


def compile_driver(folder, sources=ECCCI):
    core = (sources / "inc/ccci_core.h").read_text()
    channels = re.search(r"^enum CCCI_CH \{.*?^\};", core, re.M | re.S)
    flags = re.findall(r"^#define PORT_F_.*$", (sources / "port/port_t.h").read_text(), re.M)
    limit = re.search(r"^#define MAX_QUEUE_LENGTH .*", (sources / "port/port_char.c").read_text(), re.M)
    (folder / "constants.inc").write_text("\n".join([channels[0], *flags, limit[0]]))
    definitions = []
    for relative, names in FUNCTIONS.items():
        text = (sources / relative).read_text()
        for name in names:
            match = re.search(rf"^[\w *]+\b{name}\([^;{{]*\n\{{.*?^\}}", text, re.M | re.S)
            if not match:
                raise ValueError(f"missing function {name} in {relative}")
            definitions.append(match[0])
    (folder / "driver.inc").write_text("\n\n".join(definitions))
    binary = folder / "q5"
    subprocess.run(["cc", "-std=gnu11", "-g", "-O1", "-pthread", "-fsanitize=address,undefined",
                    "-fno-sanitize-recover=all", "-I", folder, ROOT / "tests/ccci_q5.c", "-o", binary],
                   check=True)
    return binary


class SharedControlQueue(unittest.TestCase):
    def test_delivery_and_ownership(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            binary = compile_driver(Path(tmp))
            subprocess.run([binary], check=True, timeout=6)
