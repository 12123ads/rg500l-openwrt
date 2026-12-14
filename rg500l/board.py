"""Check the original kernel, recompile its device tree, and validate board wiring."""
import gzip
import hashlib
import struct
import subprocess

from . import ROOT
from .mtk import align, boot_tree, sha, u32
from .rootfs import require

DT_SHA256 = '115ed9823a02bcebd49b6cea6ef281691530428014992264167f4201367519e7'
CONFIG = '''MTD_UBI_BLOCK=y SQUASHFS_XZ=y MTK_ETHERNET=y REALTEK_PHY=m
QUEC_REALTEK_RTL822x=y SGMII0_PHY_ADDR=1 SGMII1_PHY_ADDR=3
SGMII0_PHY_INIT_PIN=63 SGMII0_PHY_RESET_PIN=64
SGMII1_PHY_INIT_PIN=65 SGMII1_PHY_RESET_PIN=66
KEYBOARD_GPIO=y LEDS_GPIO=y USB_MTU3=y USB_MTU3_DUAL_ROLE=y
USB_XHCI_MTK=y USB_GADGET=y USB_CONFIGFS_ACM=y USB_CONFIGFS_F_FS=y USB_ROLE_SWITCH=y'''


def boot_id(kernel, table):
    sections = (kernel, b'', b'', b'', table)
    return hashlib.sha1(b''.join(p + struct.pack('<I', len(p)) for p in sections)).digest()


def kernel_info(boot, required=CONFIG):
    length = u32(boot, 8)
    kernel = boot[2048:2048+length]
    start = 2048 + align(length, 2048)
    table = boot[start:start+u32(boot, 1648)]
    require(boot_id(kernel, table) == boot[576:596], 'Android v2 boot id')
    raw = gzip.decompress(kernel)
    require(b'Linux version 5.15.150 ' in raw, 'kernel version')
    config = gzip.decompress(raw.split(b'IKCFG_ST', 1)[1].split(b'IKCFG_ED', 1)[0])
    lines = set(config.decode().splitlines())
    for item in required.split():
        require('CONFIG_' + item in lines, item)
    return table, kernel, config


def validate_tree(dtb):
    def prop(node, key, kind='s'):
        return subprocess.check_output(['fdtget', '-t', kind, dtb, node, key], text=True).strip()

    require(prop('/', 'compatible').split()[-1] == 'cyber,rg500l-eu-aa', 'model')
    eth = '/ethernet@15100000'
    require(prop(eth, 'status') == 'okay', 'ethernet disabled')
    for mac, addr in enumerate((1, 3)):
        port, phy = f'{eth}/mac@{mac}', f'{eth}/mdio-bus/eth-phy@{addr}'
        require(prop(port, 'phy-mode') == prop(phy, 'phy-mode') == 'sgmii' and
                prop(port, 'phy-handle', 'u') == prop(phy, 'phandle', 'u') and
                prop(phy, 'reg', 'u') == str(addr) and
                prop(phy, 'compatible') == 'ethernet-phy-id001c.c849' and
                prop(phy, 'reset-gpios', 'u') == f'2 {64 + mac*2} 1' and
                prop(phy, 'link-gpios', 'u') == f'2 {63 + mac*2} 0', phy)
    usb = '/usb@11201000'
    require(prop(usb, 'dr_mode') == 'otg' and prop(usb, 'maximum-speed') == 'super-speed'
            and prop(usb, 'usb-role-switch') == prop(usb, 'mediatek,usb3-drd') == '', 'USB3 DRD')
    key = '/gpio-keys/button0'
    require(prop(key, 'label') == 'RESTORE_KEY' and prop(key, 'gpios', 'u') == '2 6 1'
            and prop(key, 'linux,code', 'u') == '6', 'reset')
    for i, (label, pin) in enumerate(zip(('sim', 'voice', 'wifi_mesh', 'net_mode'), (12, 5, 13, 4))):
        led = f'/gpio_leds/led{i}'
        require(prop(led, 'label') == '5g_evb_' + label and
                prop(led, 'gpios', 'u') == f'2 {pin} 0', led)


TARGET = ROOT / "openwrt/target/linux/gem6xxx"
OCPU_CONFIG = CONFIG.replace("SGMII1_PHY_ADDR=3", "SGMII1_PHY_ADDR=31").replace("REALTEK_PHY=m", "REALTEK_PHY=y")
OCPU_SHA = "4853938ff8115f80fd38128cebd4b695c1e1886739c2e92a8a303586b0fef1ee"


def compile_tree(profile, output):
    """Build the DTS kept in the project, independent of the original archive."""
    require(profile in ("backup", "current"), "board profile")
    source = TARGET / "dts" / f"mt6890-rg500l-{profile}.dts"
    subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", output, source], check=True)
    return output.read_bytes()


def check_current(boot, lk):
    table, kernel, config = kernel_info(boot, OCPU_CONFIG)
    tree = boot_tree(boot)
    require(sha(tree).hex() == OCPU_SHA and lk.count(table) == 1, "OCPU boot/LK DT mismatch")
    require(config == (TARGET/"profiles/current.kernel").read_bytes(), "OCPU kernel config")
    return {"dtb": OCPU_SHA, "kernel_gz": sha(kernel).hex(), "config": sha(config).hex(),
            "android_boot_id": boot[576:596].hex(), "kernel": "5.15.150",
            "profile": "current", "source": "RG500LEU_OCPU_", "mdio_addresses": [1]}


def rebuild(boot, lk, backup_boot, output):
    """Keep the proven boot chain intact, verifying both editable board sources."""
    info = check_current(boot, lk)
    output.mkdir(parents=True, exist_ok=True)
    for profile, image in (("current", boot), ("backup", backup_boot)):
        dtb = output/f"{profile}.dtb"
        compiled = compile_tree(profile, dtb)
        require(compiled == boot_tree(image), f"{profile}: DTS differs from signed board input")
        if profile == "backup":
            validate_tree(dtb)
            require(sha(compiled).hex() == DT_SHA256, "wrong backup device tree")
            require(kernel_info(image)[2] == (TARGET/"profiles/backup.kernel").read_bytes(), "backup config")
    (output/"kernel.config").write_bytes((TARGET/"profiles/current.kernel").read_bytes())
    info["backup_dtb"] = DT_SHA256
    # Build the Android DT table from the compiled DTS and regenerate the
    # Android boot v2 ID. Keep the stock kernel, certificates and padding.
    tree = (output/"current.dtb").read_bytes()
    table = struct.pack(">16I", 0xd7b7ab1e, len(tree)+64, 32, 32, 1, 32,
                        2048, 0, len(tree), 64, 0, 0, 0, 0, 0, 0) + tree
    old_table, kernel, _ = kernel_info(boot, OCPU_CONFIG)
    start = 2048 + align(len(kernel), 2048)
    assembled = (boot[:576] + boot_id(kernel, table) + boot[596:start]
                 + table + boot[start+len(old_table):])
    assembled_lk = lk.replace(old_table, table, 1)
    require(boot == assembled and lk == assembled_lk, "signed boot chain changed")
    return info, {"boot": assembled, "lk": assembled_lk}
