"""Install the single-slot profile only in a disposable source export."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from kernel.mtk import require
from .. import TOP, fullimage, upgrade, ubiprobe

FULL = Path(__file__).resolve().parent
PACKAGES = "ucert fwtool usign ubi-utils libmbedtls luci-ssl jsonfilter zlib".split()
BASE = "package/base-files/files"
APP = "package/luci-app-rg500l/files"
MENU = "usr/share/luci/menu.d/luci-app-rg500l.json"
OLD = ("usr/share/rpcd/acl.d/rg500l-upgrade.json",
       "www/luci-static/resources/view/rg500l/upgrade.js")
TRIAL = ("etc/rg500l-trial", "lib/preinit/01_rg500l_trial")
HOOKS = {"lib/upgrade/platform.sh": "platform.sh", "lib/rg500l/config.sh": "config.sh",
         "etc/init.d/rg-full-restore": "rg-full-restore"}
KEYS = ("etc/rg500l/release-keys", "etc/opkg/keys")
PATCH = "package/system/procd/patches/990-rg-full-failure.patch"
TARGET = "target-aarch64_cortex-a53_musl"
FLASH = "luci-static/resources/view/system/flash.js"
ACL = "usr/share/rpcd/acl.d/luci-mod-system.json"
# A clean hunk alone cannot detect edits outside the patch context.
BASE_HASHES = {
    "lib/preinit/10_indicate_preinit": "90474796721353487704778ec36a9023658cb6c8857b0b635ee36b4898ad4438",
    "sbin/sysupgrade": "efa7ea757a6ae0b7aca9e4b4bde893091899ff2a18331155cb1d2c9e2fd9adf2",
    "lib/upgrade/stage2": "c494d3cc230b30da3f5b44f6d5d97f2e05d5a4abb87259111375df69fb2c668c",
    "lib/upgrade/do_stage2": "b849b405446a5e6b1467d67bdd712e3ade9d215c78cf2bf80264914e21dfeed3",
    "lib/upgrade/fwtool.sh": "46c12af239165cf612fe4d375c99ed8f210c58c616f9e7cfdfe41a354c20e2ba",
}
LUCI_HASHES = {
    "modules/luci-mod-system/htdocs/" + FLASH: (
        "95b57f735d9780508d6fe9e6937dcaca57bbdac25a5b0f9c0155c9d78632708b",
        "2c8f552df30e609c30dd563a8378f21b9670fe729f872ce5580dd3bdd21459f7"),
    "modules/luci-mod-system/root/" + ACL: (
        "1cac5bf9a39f553742b437f2fd9650e6b412cc3ed516d86787fc5dd0cc0dbd28",
        "52a537538bc74ee20001c84edcac0fd715ba0b6367d09a1e6aff6b7bb118ec0a"),
}


def isolated(tree, luci):
    require(TOP.name == "src" and TOP.parent.parent.parts[-3:] == ("work", "firmware", "full")
            and TOP == TOP.resolve(strict=True), "isolated source export required")
    work = TOP / "work/firmware"
    require(tree == work / "openwrt" and luci == work / "luci", "unexpected build path")
    for directory in (tree, luci, tree / BASE, tree / APP, tree / "files"):
        upgrade.directory(directory)


def put(path, data, mode=0o644):
    require(path.resolve() == path, "unsafe installation path")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


def patched(directory, filename, paths):
    # Work on copies so a bad second hunk never leaves a half-applied patch.
    with tempfile.TemporaryDirectory(dir=TOP / "work/firmware") as tmp:
        tmp = Path(tmp)
        inputs = {path: upgrade.read(directory / path, 1 << 20) for path in paths}
        if filename == "luci.patch" and all(fullimage.sha(data) == LUCI_HASHES[path][1]
                                             for path, data in inputs.items()):
            return inputs
        for path, data in inputs.items():
            expected = LUCI_HASHES[path][0] if path in LUCI_HASHES else BASE_HASHES[path]
            require(fullimage.sha(data) == expected, filename)
            put(tmp / path, data)
        subprocess.run(["patch", "-p1", "--forward", "--batch", "--fuzz=0", "-i", FULL / filename],
                       cwd=tmp, stdout=subprocess.PIPE, check=True)
        result = {path: (tmp / path).read_bytes() for path in paths}
        for path, data in result.items():
            if path in LUCI_HASHES:
                require(fullimage.sha(data) == LUCI_HASHES[path][1], filename)
        return result


def overlays(tree, layout, simulated):
    base = tree / BASE
    files = patched(base, "sysupgrade.patch", ["sbin/sysupgrade"])
    files.update(patched(base, "preinit.patch", ["lib/preinit/10_indicate_preinit"]))
    files.update(patched(base, "stage2.patch", ["lib/upgrade/stage2", "lib/upgrade/do_stage2"]))
    if simulated:
        # Keep board_name intact for network defaults and the independent C guard.
        path = "lib/upgrade/fwtool.sh"
        data = upgrade.read(base / path, 65536)
        line = b'device="$(cat /tmp/sysinfo/board_name)"'
        require(fullimage.sha(data) == BASE_HASHES[path] and data.count(line) == 1, "fwtool board check")
        files[path] = data.replace(line, line + b'\n\t[ "$device" = linux,dummy-virt ] || return 1'
                                   + f'\n\toem=\n\tdevice="{layout.board}"'.encode())
    for path, name in HOOKS.items():
        files[path] = (FULL / name).read_bytes()
    return files


def configure(config):
    options = {f"CONFIG_PACKAGE_{name}" for name in PACKAGES}
    lines = upgrade.read(config, 4 << 20).decode().splitlines()
    kept = [line for line in lines if line.removeprefix("# ").partition("=")[0]
            .removesuffix(" is not set") not in options]
    put(config, ("\n".join(kept + [name + "=y" for name in sorted(options)]) + "\n").encode())


def key_material(public):
    require(public.is_absolute(), "absolute RELEASE_PUBLIC required")
    key = upgrade.read(public, 4096)
    require(re.fullmatch(rb"untrusted comment: [ -~]+\n[A-Za-z0-9+/]{56}\n", key), "release key")
    raw = upgrade.decode(key.splitlines()[1], "release key")
    require(raw[:2] == b"Ed", "release key")
    return raw[2:10].hex(), key


def check_keys(root, name, key):
    require(list(upgrade.directory(root / KEYS[0]).iterdir()) == [root / KEYS[0] / name],
            "unexpected trusted key")
    for folder in KEYS:
        require(upgrade.read(root / folder / name, 4096) == key, "release key changed")


def stage(tree, luci, layout, public, *, simulated=False):
    isolated(tree, luci)
    require(layout == (fullimage.simulation_layout() if simulated else fullimage.load_layout()),
            "layout mismatch")
    name, key = key_material(public)
    root = tree / "files"
    if (root / KEYS[0]).exists():
        check_keys(root, name, key)
    files = overlays(tree, layout, simulated)
    changes = patched(luci, "luci.patch", LUCI_HASHES)
    app = tree / APP
    menu = json.loads(upgrade.read(app / MENU, 65536))
    require("admin/network/rg500l" in menu, "missing cellular management")
    menu.pop("admin/system/rg500l-upgrade", None)
    for folder, paths in ((app, OLD), (root, TRIAL)):
        for path in paths:
            require((folder / path).resolve() == folder / path, "unsafe legacy file")
            (folder / path).unlink(missing_ok=True)
    put(app / MENU, (json.dumps(menu, ensure_ascii=False, indent=2) + "\n").encode())
    for path, data in changes.items():
        put(luci / path, data)
    put(tree / PATCH, (FULL / "procd-failure.patch").read_bytes())
    for path, data in files.items():
        put(root / path, data, 0o755)
    link = root / "etc/rc.d/S10rg-full-restore"
    require(link.parent.resolve() == link.parent, "unsafe rc.d")
    link.parent.mkdir(parents=True, exist_ok=True)
    target = Path("../init.d/rg-full-restore")
    if not link.is_symlink():
        link.symlink_to(target)
    require(link.readlink() == target, "wrong restore link")
    for folder in KEYS:
        put(root / folder / name, key)
    configure(tree / ".config")


def link(tree, layout, public, simulated):
    name, key = fullimage.public_key(public)
    check_keys(tree / "files", name, key)
    cc, env = ubiprobe.toolchain()
    sdk = tree / "staging_dir" / TARGET / "usr"
    header = (layout.header() + f'#define RG_SIMULATED {int(simulated)}\n'
              f'#define RG_KEY_NAME "{name}"\n#define RG_KEY_SHA256 "{fullimage.sha(key)}"\n'
              f'#define RG_REVISION "{upgrade.VERSION}"\n')
    if "RG_MODEL_PROFILE" in os.environ:
        profile = os.environ["RG_MODEL_PROFILE"]
        version = os.environ.get("RG_MODEL_VERSION", "")
        require(profile in ("management", "cellular") and
                re.fullmatch("[1-9][0-9]{0,9}", version) and int(version) <= 2147483647,
                "invalid model build policy")
        header += f'#define RG_MODEL_PROFILE "{profile}"\n#define RG_MODEL_VERSION {version}\n'
    with tempfile.TemporaryDirectory(dir=tree.parent) as tmp:
        tmp = Path(tmp)
        (tmp / "layout.h").write_text(header)
        subprocess.run([cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror", "-static", "-s",
                        "-I", tmp, "-I", sdk / "include", FULL / "rgfull.c", FULL / "verify.c",
                        FULL / "write.c", sdk / "lib/libmbedcrypto.a",
                        *([] if simulated else [sdk / "lib/libz.a"]), "-o", tmp / "rgfull"],
                       check=True, env=env)
        put(tree / "files/sbin/rgfull", (tmp / "rgfull").read_bytes(), 0o755)


def dependencies(root, paths):
    pending = list(paths)
    seen = set()
    while pending:
        path = pending.pop().resolve(strict=True)
        require(path.is_relative_to(root) and path.is_file(), "unsafe dependency")
        if path in seen:
            continue
        seen.add(path)
        info = subprocess.check_output(["readelf", "-hld", path], env=dict(os.environ, LC_ALL="C"))
        require(b"AArch64" in info, "wrong target architecture")
        needed = re.findall(rb"\(NEEDED\).*?\[(.*?)\]", info)
        interp = re.findall(rb"Requesting program interpreter: /(.*?)\]", info)
        if path == root / "sbin/rgfull":
            require(not needed and not interp, "dynamic rgfull")
        pending.extend(root / item.decode() for item in interp)
        for item in needed:
            candidates = [root / folder / item.decode() for folder in ("lib", "usr/lib")]
            dep = next((p for p in candidates if p.is_file()), None)
            require(dep is not None, "missing shared library")
            pending.append(dep)


def check_shadow(source, installed):
    # OpenWrt appends service accounts while installing packages.
    def admin(path):
        rows = [line for line in upgrade.read(path, 1 << 20).splitlines()
                if line.startswith(b"root:")]
        require(len(rows) == 1 and rows[0].startswith(b"root:$6$"), "root account")
        return rows[0]

    require(installed.stat().st_mode & 0o077 == 0 and admin(installed) == admin(source),
            "administrator credentials changed")


def check(tree, layout, public, simulated):
    root = upgrade.directory(tree / "build_dir" / TARGET / "root-mediatek")
    check_keys(root, *fullimage.public_key(public))
    for name in (".", "bin", "etc", "lib", "sbin", "usr", "usr/lib", "usr/sbin"):
        require((root / name).stat().st_mode & 0o001, f"service path inaccessible: {name}")
    config = (tree / ".config").read_text().splitlines()
    require(all(f"CONFIG_PACKAGE_{p}=y" in config for p in PACKAGES), "missing package")
    for path in OLD + TRIAL:
        require(not os.path.lexists(root / path), "legacy upgrade installed")
    menu = json.loads((root / MENU).read_bytes())
    require("admin/network/rg500l" in menu and "admin/system/rg500l-upgrade" not in menu,
            "cellular menu")
    require(b"--rg-sha256=" in (root / "www" / FLASH).read_bytes()
            and (root / ACL).read_bytes().count(b"[0-9a-f]" * 64) == 2, "LuCI upgrade")
    for path, data in overlays(tree, layout, simulated).items():
        require((root / path).read_bytes() == data, path)
    for entry in "S10boot S10rg-full-restore S10system S13rg-usb S19dropbear S20network S95done".split():
        path = root / "etc/rc.d" / entry
        require(path.readlink() == Path("../init.d") / entry[3:] and os.access(path, os.X_OK), entry)
    check_shadow(tree / "files/etc/shadow", root / "etc/shadow")
    identity = ("etc/dropbear/authorized_keys", "etc/rg500l/usb0", "etc/rg500l/host")
    if "RG_MODEL_PROFILE" in os.environ:
        identity = ("etc/rg500l/model",)
        require(not os.path.lexists(root / "etc/dropbear/authorized_keys"),
                "model cannot contain an SSH authorization file")
    for path in (*identity, "etc/uci-defaults/98-rg500l", "sbin/rgfull"):
        require((root / path).read_bytes() == (tree / "files" / path).read_bytes(), path)
    require(b"RG-FULL STOP" in (root / "sbin/upgraded").read_bytes(), "unpatched upgraded")
    for path in ("lib/netifd/proto/rg500l.sh", "usr/libexec/rpcd/rg500l", "sbin/sysupgrade"):
        require(os.access(root / path, os.X_OK), path)
    tools = ("sbin/rgfull sbin/upgraded sbin/procd sbin/uci usr/sbin/dropbear usr/sbin/uhttpd "
             "usr/bin/ucert usr/bin/usign usr/bin/fwtool usr/bin/dropbearkey usr/bin/jsonfilter "
             "usr/bin/sha256sum usr/sbin/ubinfo usr/sbin/ubiblock usr/sbin/ubiupdatevol "
             "usr/sbin/ubimkvol usr/sbin/ubirmvol usr/sbin/ubirsvol").split()
    require(all(os.access(root / path, os.X_OK) for path in tools), "missing upgrade utility")
    dependencies(root, [root / path for path in tools])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--link", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        profile = os.environ.get("RG_FULL_PROFILE")
        require(profile in ("sim", "aonly"), "invalid RG_FULL_PROFILE")
        simulated = profile == "sim"
        layout = fullimage.simulation_layout() if simulated else fullimage.load_layout()
        public = Path(os.environ.get("RELEASE_PUBLIC", ""))
        require(public.is_absolute(), "absolute RELEASE_PUBLIC required")
        tree = TOP / "work/firmware/openwrt"
        luci = tree.parent / "luci"
        if args.link or args.check:
            isolated(tree, luci)
            (link if args.link else check)(tree, layout, public, simulated)
        else:
            stage(tree, luci, layout, public, simulated=simulated)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"STOP: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
