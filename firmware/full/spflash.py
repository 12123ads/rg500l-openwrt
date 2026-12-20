"""Read-only checks for the original AB256 scatter and download agents."""
import hashlib
import xml.etree.ElementTree as ET

from kernel.mtk import require
from .. import upgrade
from ..fullimage import load_layout

SCATTER = "MT6890_openwrt_scatter.xml"
FACTORY_SHA = "2617988ec7c5bfb187f84a66690a102d343f1e3b7e99aab631c1dec06f74fdb5"
AGENTS = {
    "DA_BR.bin": "347943d6c5b36b099a9480cc56319151af494b967392f1eadf1a4a1b9b6aeeab",
    "flash.xml": "abc477f594f98e8f1bbb1865de2876e17ff22e5d8cb222eba4b426ec435cc6d0",
    "flash.xsd": "2834de6fb4ec7d12262c648c0f9088a1f9673c14dcf5d146445519519d6d09f7",
}


def _pinned(path, digest):
    data = upgrade.read(path, 512 * 1024)
    require(hashlib.sha256(data).hexdigest() == digest, "unexpected SPFT input")
    return data


def verify_factory(factory, layout):
    require(layout == load_layout(), "unexpected SPFT layout")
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
    for name, digest in AGENTS.items():
        _pinned(factory / "download_agent" / name, digest)
