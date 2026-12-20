"""Retire the standalone RG500L panel from merged OpenWrt roots."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat

from kernel.mtk import require
from . import HERE, WORK, upgrade
from .full import install as full
from .prepare import TREE

LIMIT = 4 << 20
INDEX = Path("www/index.html")
TEMPLATE = Path("usr/share/ucode/luci/template/rg500l/panel.ut")
RESOURCES = Path("www/luci-static/resources")
PANEL = RESOURCES / "rg500l-panel"
MENU = Path(full.MENU)
ROUTE = "admin/rg500l"
NETWORK_ROUTE = "admin/network/rg500l"
PAGE = {"type": "template", "path": "rg500l/panel"}

LEGACY_INDEX_DIGEST = "f378c0e7b5364c960cdb075d39bbbb31e1b338e72ca21310ba525005007795d8"
NATIVE_INDEX_DIGEST = "f68138db6165da195c2b8347ebdfa43b1c1a13e1c96386d2abed09578cb06b30"
LICENSE_DIGEST = "2b91ff10d7dbb7158de03dcf7f3599a427aa81973045a898521c5a7850c95fe3"
TEMPLATE_DIGESTS = {
    "e99bba20187930d376719f062bd8da03c71193c6f174dbcff762221ff39e1ae5": "current",
    "3c70678274eb16fe33a28f52f928901c28597fa18e13ddc75d1439cf03138d95": "v6",
}

RESOURCE_REF = re.compile(rb"\{\{ resource \}\}/rg500l-panel/"
                          rb"(assets/[A-Za-z0-9][A-Za-z0-9._-]*\.(?:js|css))")
RESOURCE_PREFIX = b"{{ resource }}/rg500l-panel/"
STALE_HOOKS = ("lib/rg500l/config.sh", "etc/init.d/rg-full-restore",
               "etc/rc.d/S10rg-full-restore", "sbin/rgfull")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _safe(root, path):
    """Return a path inside root only when every component is a real entry."""
    current = root
    parts = Path(path).parts
    for number, part in enumerate(parts):
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            return None
        require(not stat.S_ISLNK(info.st_mode),
                f"symbolic link: {current.relative_to(root)}")
        if number < len(parts) - 1:
            require(stat.S_ISDIR(info.st_mode),
                    f"expected directory: {current.relative_to(root)}")
    return current


def _file(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, f"unsafe file: {path.name}")
    return upgrade.read(path, LIMIT)


def _directory(path):
    require(path.is_dir() and not path.is_symlink(), f"expected directory: {path.name}")
    return path


def _panel_names(root, folder):
    entries = list(folder.iterdir())
    for entry in entries:
        require(not entry.is_symlink(), f"symbolic link: {entry.relative_to(root)}")
    return {entry.name for entry in entries}


def _template(data):
    """Return the rendered asset paths, or None for the placeholder template."""
    if b"@PANEL_JS@" in data or b"@PANEL_CSS@" in data:
        require(data.count(b"@PANEL_JS@") == 1 and data.count(b"@PANEL_CSS@") == 1,
                "unexpected panel template")
        require(_digest(data) in TEMPLATE_DIGESTS, "unexpected panel template")
        return None
    require(data.count(RESOURCE_PREFIX) == 2, "unexpected panel template")
    references = RESOURCE_REF.findall(data)
    require(len(references) == 2, "unexpected panel template")
    scripts = [name for name in references if name.endswith(b".js")]
    styles = [name for name in references if name.endswith(b".css")]
    require(len(scripts) == 1 and len(styles) == 1, "unexpected panel template")

    def restore(match):
        token = b"JS" if match.group(1).endswith(b".js") else b"CSS"
        return b"{{ resource }}/rg500l-panel/@PANEL_" + token + b"@"

    require(_digest(RESOURCE_REF.sub(restore, data)) in TEMPLATE_DIGESTS,
            "unexpected panel template")
    return scripts[0].decode(), styles[0].decode()


def _panel(root, assets):
    folder = _safe(root, PANEL)
    if folder is None:
        return False
    _directory(folder)
    require(_panel_names(root, folder) == {"assets", "LICENSE"},
            f"unrelated panel files: {PANEL}")
    license_path = _safe(root, PANEL / "LICENSE")
    require(license_path is not None, f"unrelated panel files: {PANEL}")
    require(_digest(_file(license_path)) == LICENSE_DIGEST, f"unexpected panel license: {PANEL}")
    require(assets is not None, f"unattributable panel assets: {PANEL}")
    scripts, styles = assets
    folder = _safe(root, PANEL / "assets")
    require(folder is not None, f"unattributable panel assets: {PANEL}")
    _directory(folder)
    require(_panel_names(root, folder) == {Path(scripts).name, Path(styles).name},
            f"unexpected panel assets: {PANEL}")
    for name in (scripts, styles):
        path = _safe(root, PANEL / name)
        require(path is not None, f"unexpected panel assets: {PANEL}")
        _file(path)
    return True


def _menu(root):
    path = _safe(root, MENU)
    if path is None:
        return None, None
    data = _file(path)
    try:
        menu = json.loads(data)
    except (UnicodeDecodeError, ValueError) as error:
        raise ValueError(f"unexpected LuCI menu: {MENU}") from error
    require(isinstance(menu, dict), f"unexpected LuCI menu: {MENU}")
    entry = menu.get(ROUTE)
    if entry is None:
        return path, None
    require(isinstance(entry, dict), f"unexpected LuCI menu route: {ROUTE}")
    action = entry.get("action")
    legacy = (isinstance(action, dict) and action.get("type") == PAGE["type"]
              and action.get("path") == PAGE["path"])
    return path, (menu, data, legacy) if legacy else None


def check_overlay(root):
    """Keep the non-UI build guards that used to live in the panel module."""
    require(not os.environ.get("RG_FULL_PROFILE"), "unsupported RG_FULL_PROFILE")
    platform = Path("lib/upgrade/platform.sh")
    require(upgrade.read(Path(root) / platform, LIMIT)
            == upgrade.read(HERE / "files" / platform, LIMIT),
            "unexpected platform upgrade hook")
    for name in STALE_HOOKS:
        try:
            (Path(root) / name).lstat()
        except FileNotFoundError:
            continue
        raise ValueError(f"obsolete upgrade hook: {name}")


def packages(tree):
    config = upgrade.read(Path(tree) / ".config", LIMIT).decode().splitlines()
    for name in ("luci-ssl", "luci-app-rg500l"):
        require(f"CONFIG_PACKAGE_{name}=y" in config, f"missing package: {name}")


NATIVE_INDEX = b"""<!DOCTYPE html>
<html>
\t<head>
\t\t<meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate" />
\t\t<meta http-equiv="Pragma" content="no-cache" />
\t\t<meta http-equiv="Expires" content="0" />
\t\t<meta http-equiv="Expires" content="Thu, 01 Jan 1970 00:00:00 GMT" />
\t\t<meta http-equiv="refresh" content="0; URL=cgi-bin/luci/" />
\t\t<style>
\t\t\tbody { background: white; font-family: arial, helvetica, sans-serif; }
\t\t\ta { color: black; }

\t\t\t@media (prefers-color-scheme: dark) {
\t\t\t\tbody { background: black; }
\t\t\t\ta { color: white; }
\t\t\t}
\t\t</style>
\t</head>
\t<body>
\t\t<a href="cgi-bin/luci/">LuCI - Lua Configuration Interface</a>
\t</body>
</html>
"""
assert _digest(NATIVE_INDEX) == NATIVE_INDEX_DIGEST


def package_index():
    """Read the fixed LuCI homepage that must replace the retired panel page."""
    path = WORK / "luci/modules/luci-base/root" / INDEX
    try:
        data = upgrade.read(path, LIMIT)
    except FileNotFoundError:
        data = NATIVE_INDEX
    require(_digest(data) == NATIVE_INDEX_DIGEST, f"unexpected packaged homepage: {path}")
    return data


def remove_legacy_panel(root: Path, *, package_index: bytes | None) -> None:
    """Remove only attributable panel files, or fail before changing anything."""
    root = upgrade.directory(Path(root))
    if package_index is not None:
        require(isinstance(package_index, bytes)
                and _digest(package_index) == NATIVE_INDEX_DIGEST,
                "unexpected package homepage")

    index_path = _safe(root, INDEX)
    replace_index = False
    remove_index = False
    if index_path is not None:
        require(index_path.is_file(), f"unexpected homepage: {INDEX}")
        digest = _digest(_file(index_path))
        if digest == LEGACY_INDEX_DIGEST:
            replace_index = package_index is not None
            remove_index = package_index is None
        else:
            require(digest == NATIVE_INDEX_DIGEST, f"unexpected homepage: {INDEX}")

    template_path = _safe(root, TEMPLATE)
    assets = None
    if template_path is not None:
        require(template_path.is_file(), f"unexpected panel template: {TEMPLATE}")
        assets = _template(_file(template_path))

    remove_panel = _panel(root, assets)

    menu_path, menu_state = _menu(root)
    legacy_menu = menu_state is not None

    # Every check above succeeded. Only now touch the root.
    if replace_index:
        full.put(root / INDEX, package_index)
    elif remove_index:
        (root / INDEX).unlink()
    if template_path is not None:
        template_path.unlink()
    if remove_panel:
        shutil.rmtree(root / PANEL)
    if legacy_menu:
        menu, data, _ = menu_state
        del menu[ROUTE]
        text = json.dumps(menu, indent=2, ensure_ascii=False)
        if data.endswith(b"\n"):
            text += "\n"
        full.put(menu_path, text.encode(), stat.S_IMODE(menu_path.stat().st_mode))


def check_root(root):
    """Fail when a final root still serves the retired panel or lost LuCI."""
    root = upgrade.directory(Path(root))
    require(_safe(root, TEMPLATE) is None, f"legacy panel template: {TEMPLATE}")
    require(_safe(root, PANEL) is None, f"legacy panel assets: {PANEL}")
    index = _safe(root, INDEX)
    require(index is not None and index.is_file(), f"missing homepage: {INDEX}")
    require(_digest(_file(index)) == NATIVE_INDEX_DIGEST, f"unexpected homepage: {INDEX}")
    menu_path, menu_state = _menu(root)
    require(menu_path is not None, f"missing LuCI menu: {MENU}")
    require(menu_state is None, f"legacy panel route: {ROUTE}")
    menu = json.loads(_file(menu_path))
    require(NETWORK_ROUTE in menu, f"missing LuCI menu route: {NETWORK_ROUTE}")
    for name in ("rg500l/link.js", "view/rg500l/status.js"):
        path = _safe(root, RESOURCES / name)
        require(path is not None and path.is_file(), f"missing LuCI resource: {name}")
        _file(path)


def prepare(tree=None):
    tree = TREE if tree is None else Path(tree)
    packages(tree)
    overlay = upgrade.directory(tree / "files")
    check_overlay(overlay)
    remove_legacy_panel(overlay, package_index=None)


def check(tree=None):
    tree = TREE if tree is None else Path(tree)
    packages(tree)
    check_overlay(upgrade.directory(tree / "files"))
    root = upgrade.directory(tree / "build_dir" / full.TARGET / "root-mediatek")
    check_overlay(root)
    check_root(root)


def resident(tree):
    tree = Path(tree)
    remove_legacy_panel(tree, package_index=package_index())
    check_root(tree)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="retire the panel from the OpenWrt overlay")
    commands.add_parser("check", help="check the final installed root")
    command = commands.add_parser("resident", help="retire the panel from a merged resident tree")
    command.add_argument("tree", type=Path)
    arguments = parser.parse_args(argv)
    if arguments.command == "prepare":
        prepare()
    elif arguments.command == "check":
        check()
    else:
        require(arguments.tree.is_absolute(), "resident tree must be absolute")
        resident(arguments.tree)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
