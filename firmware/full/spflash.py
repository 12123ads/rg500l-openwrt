"""Offline SPFT V6.2124 package. The caller authenticates the supplied boot."""
import hashlib
from pathlib import Path
import shutil
import stat
import xml.etree.ElementTree as ET

from kernel.mtk import require
from .. import mtdpolicy, upgrade
from ..fullimage import Layout

SCATTER = "MT6890_openwrt_scatter.xml"
FACTORY_SHA = "2617988ec7c5bfb187f84a66690a102d343f1e3b7e99aab631c1dec06f74fdb5"
BOOT_ONLY_SHA = "5630d4559337ea1d9b1b7ffda18657d17586fc8cde53cd20bc07fd3c146c946b"
AGENTS = {
    "DA_BR.bin": "347943d6c5b36b099a9480cc56319151af494b967392f1eadf1a4a1b9b6aeeab",
    "flash.xml": "abc477f594f98e8f1bbb1865de2876e17ff22e5d8cb222eba4b426ec435cc6d0",
    "flash.xsd": "2834de6fb4ec7d12262c648c0f9088a1f9673c14dcf5d146445519519d6d09f7",
}
COMMAND = f"""<?xml version="1.0" encoding="utf-8"?>
<cflashtool-config version="1.0">
<general>
<connect-args baud_rate="115200" conn_stage="2nd DA" version="1.0" timeout_ms="180000" com_port_name="" com_port_type="USB-PCIE">
<flash-xml>/package/download_agent/flash.xml</flash-xml><auth-file/><cert-file/>
</connect-args>
<runtime-parameter log_channel="UART" version="1.0" da_log_level="INFO" battery_status="0" system_os="LINUX" checksum_level="1"/>
<log-info version="1.0" clean_hours="720" log_path="/work/logs"/>
</general>
<commands><WRITE-PARTITIONS version="1.0">
<source-file version="1.0" file_type="LOCAL_FILE" file_name="/package/{SCATTER}"/>
<flash_list><pt name="boot_a">/package/{upgrade.BOOT}</pt></flash_list>
</WRITE-PARTITIONS></commands>
</cflashtool-config>
""".encode("ascii")


def _private(path):
    require(stat.S_IMODE(upgrade.directory(path).stat().st_mode) == 0o700,
            "SPFT directory must be private")


def _check(boot, layout):
    roles = ("boot_a", "rootfs_sig_a", "rootfs_a")
    parts = tuple((*p, p[0] in roles) for p in mtdpolicy.geometry())
    require(type(layout) is Layout and layout.board == "cyber,rg500l-eu-aa"
            and layout.parts == parts and tuple(parts[i][0] for i in
            (layout.boot_index, layout.sig_index, layout.ubi_index)) == roles,
            "unexpected SPFT layout")
    require(type(boot) is bytes and 0 < len(boot) < parts[layout.boot_index][2],
            "invalid SPFT boot size")


def _pinned(path, digest):
    data = upgrade.read(path, 512 * 1024)
    require(hashlib.sha256(data).hexdigest() == digest, "unexpected SPFT input")
    return data


def _scatter(factory, layout):
    tree = ET.fromstring(_pinned(factory / SCATTER, FACTORY_SHA))
    nodes = tree.findall("storage_type/partition_index")
    for i, (node, (name, start, size, _)) in enumerate(zip(nodes, layout.parts, strict=True)):
        if name == "user_data":
            # NEEDRESIZE gives a minimum. The deployed partition ends at PMT.
            require(node.findtext("operation_type") == "NEEDRESIZE" and size >= 0x2000000,
                    "unexpected user_data")
            size = 0x2000000
        elif name == "pmt":
            # Vendor sentinel for the four reserved tail blocks.
            require(node.findtext("operation_type") == "RESERVED"
                    and start + size == (1 << 30) - 4 * layout.peb, "unexpected PMT")
            start = 0xFFFF0004
        require(node.get("name") == f"SYS{i}" and node.findtext("partition_name") == name
                and int(node.findtext("linear_start_addr"), 16) == start
                and int(node.findtext("physical_start_addr"), 16) == start
                and int(node.findtext("partition_size"), 16) == size, "wrong scatter geometry")
        if name != "boot_a":
            node.find("file_name").text = "NONE"
            node.find("is_download").text = "false"
    return ET.tostring(tree, encoding="utf-8", xml_declaration=True)


def verify(output: Path, boot: bytes, layout: Layout) -> None:
    _check(boot, layout)
    _private(output.parent)
    _private(output)
    agent = output / "download_agent"
    _private(agent)
    require({p.name for p in output.iterdir()} == {SCATTER, upgrade.BOOT, "write.xml", agent.name}
            and {p.name for p in agent.iterdir()} == set(AGENTS), "unexpected SPFT files")
    for name, digest in AGENTS.items():
        _pinned(agent / name, digest)
    _pinned(output / SCATTER, BOOT_ONLY_SHA)
    require(upgrade.read(output / "write.xml", len(COMMAND)) == COMMAND
            and upgrade.read(output / upgrade.BOOT, len(boot)) == boot, "wrong SPFT command or boot")


def create(output: Path, boot: bytes, factory: Path, layout: Layout) -> None:
    _check(boot, layout)
    _private(output.parent)
    files = {SCATTER: _scatter(factory, layout), upgrade.BOOT: boot, "write.xml": COMMAND}
    for name, digest in AGENTS.items():
        path = Path("download_agent") / name
        files[path] = _pinned(factory / path, digest)
    output.mkdir(mode=0o700)
    try:
        (output / "download_agent").mkdir(mode=0o700)
        for path, data in files.items():
            with (output / path).open("xb") as stream:
                stream.write(data)
        verify(output, boot, layout)
    except BaseException:
        shutil.rmtree(output)
        raise
