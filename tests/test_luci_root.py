"""Offline checks for retiring the standalone panel and the shared link controls."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import HERE, WORK, luci_root
from firmware.full import install as full


LINK = HERE / "packages/luci-app-rg500l/files" / luci_root.RESOURCES / "rg500l/link.js"
LINK_BYTES = LINK.read_bytes()
ACL = b'{"rg500l":{"read":{"ubus":{}},"write":{"ubus":{}}}}\n'
CURRENT_DIGEST = "e99bba20187930d376719f062bd8da03c71193c6f174dbcff762221ff39e1ae5"
V6_DIGEST = "3c70678274eb16fe33a28f52f928901c28597fa18e13ddc75d1439cf03138d95"
LEGACY_INDEX_DIGEST = "f378c0e7b5364c960cdb075d39bbbb31e1b338e72ca21310ba525005007795d8"
NATIVE_INDEX_DIGEST = "f68138db6165da195c2b8347ebdfa43b1c1a13e1c96386d2abed09578cb06b30"
LICENSE_DIGEST = "2b91ff10d7dbb7158de03dcf7f3599a427aa81973045a898521c5a7850c95fe3"

CURRENT_TEMPLATE = """{%
  http.header('Cache-Control', 'no-store');
  const groups = ctx.authacl?.['access-group'];
  const overview = ('read' in groups?.['luci-mod-status-index']) ||
                   ('write' in groups?.['luci-mod-status-index']);
%}
{% include('header', { blank_page: true }) %}
<link rel="stylesheet" href="{{ resource }}/rg500l-panel/@PANEL_CSS@">
<div id="maincontent">
  <div id="app" data-overview="{{ overview ? 1 : 0 }}">
    <a href="/cgi-bin/luci/">高级管理</a>
  </div>
</div>
<script type="module" src="{{ resource }}/rg500l-panel/@PANEL_JS@"></script>
{% include('footer', { blank_page: true }) %}
""".encode()

V6_TEMPLATE = """{%
  http.header('Cache-Control', 'no-store');
  const groups = ctx.authacl?.['access-group'];
  const full = true;
  const flash = full && ('write' in groups?.['luci-mod-system-flash']);
  const overview = ('read' in groups?.['luci-mod-status-index']) ||
                   ('write' in groups?.['luci-mod-status-index']);
%}
{% include('header', { blank_page: true }) %}
<link rel="stylesheet" href="{{ resource }}/rg500l-panel/assets/main-CbbCiDUW.css">
<div id="maincontent">
  <div id="app" data-flash="{{ flash ? 1 : 0 }}" data-overview="{{ overview ? 1 : 0 }}">
    <a href="/cgi-bin/luci/">高级管理</a>
  </div>
</div>
<script type="module" src="{{ resource }}/rg500l-panel/assets/main-eIc1DQe2.js"></script>
{% include('footer', { blank_page: true }) %}
""".encode()

LEGACY_INDEX = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
  <meta http-equiv="Pragma" content="no-cache">
  <meta http-equiv="Expires" content="0">
  <meta http-equiv="Expires" content="Thu, 01 Jan 1970 00:00:00 GMT">
  <meta http-equiv="refresh" content="0; URL=/cgi-bin/luci/admin/rg500l">
  <title>RG500L-EU</title>
</head>
<body>
  <a href="/cgi-bin/luci/admin/rg500l">设备总览</a>
  <a href="/cgi-bin/luci/">高级管理</a>
</body>
</html>
""".encode()

NATIVE_INDEX = """<!DOCTYPE html>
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
""".encode()

LICENSE = """MIT License

Copyright (c) 2026 Sankyu

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

Third-party notice:
The above license applies to original project code only. The SF Symbols
artwork in src/assets/symbols.json is supplied by the project owner from
Apple SF Symbols and is not relicensed under MIT. See docs/ICONS.md.
""".encode()

NETWORK = {"title": "5G 蜂窝网络", "order": 12,
           "action": {"type": "view", "path": "rg500l/status"},
           "depends": {"acl": ["rg500l"]}}
SMS = {"title": "SIM 卡短信", "order": 14,
       "action": {"type": "view", "path": "rg500l/sms"},
       "depends": {"acl": ["rg500l-sms"]}}
PAGE = {"action": {"type": "template", "path": "rg500l/panel"},
        "depends": {"acl": ["rg500l"]}, "firstchild_ineligible": True}


def snapshot(root):
    state = {}
    for path in sorted(root.rglob("*")):
        relative = str(path.relative_to(root))
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            state[relative] = ("link", os.readlink(path))
        elif stat.S_ISDIR(info.st_mode):
            state[relative] = ("dir", stat.S_IMODE(info.st_mode), info.st_mtime_ns)
        else:
            state[relative] = ("file", stat.S_IMODE(info.st_mode), info.st_mtime_ns,
                               info.st_ino, path.read_bytes())
    return state


class Controls(unittest.TestCase):
    def test_controller(self):
        subprocess.run(["node", "-", LINK], check=True, text=True, input=r"""
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync(process.argv[2], 'utf8');
const calls = [];
let writable = true, refreshed = 0, reply = true;
const m = {modem:'ready', device:'ccmni3'}, on = {up:true}, off = {up:false};
const rpc = { declare: ({ object, method }) => async () => {
    if (method === 'status') return object === 'rg500l' ? m : on;
    calls.push(method);
    if (reply instanceof Error) throw reply;
    return reply;
}};
const link = new Function('rpc','L','baseclass',source)(
    rpc, {hasViewPermission:()=>writable}, {extend: x => x});
async function test() {
    assert.deepEqual(await link.read(), [m,on]);
    const control = link.createController(async () => {
        assert(control.busy());
        refreshed++;
    });
    for (const method of ['up','down','redial']) {
        writable = false;
        assert.equal(await control.run(method,m,off),false);
        writable = true;
        assert.equal(await control.run(method,{modem:'starting'},on),false);
        assert.equal(await control.run(method,m,null),false);
        assert.equal(link.disabled(method,m,on,true),true);
    }
    assert.equal(await control.run('up',m,on),false);
    assert.equal(await control.run('down',m,off),false);
    assert.equal(await control.run('reload',m,on),false);
    await assert.rejects(link.command('constructor'));
    assert.deepEqual(calls,[]);
    const first = control.run('up',m,off);
    assert(control.busy());
    assert.equal(await control.run('redial',m,on),false);
    await first;
    assert.equal(control.busy(),false);
    await control.run('down',m,{up:false,pending:true});
    await control.run('down',m,on);
    await control.run('redial',m,on);
    assert.deepEqual(calls,['up','down','down','redial']);
    assert.equal(refreshed,4);
    for (reply of [false, new Error('request rejected')]) {
        await assert.rejects(control.run('redial',m,off));
        assert.equal(control.busy(),false);
        assert.equal(refreshed,4);
    }
}
test().catch(err => { console.error(err); process.exitCode = 1; });
""")


class Fixtures(unittest.TestCase):
    def test_locked_bytes(self):
        self.assertEqual(hashlib.sha256(CURRENT_TEMPLATE).hexdigest(), CURRENT_DIGEST)
        self.assertEqual(hashlib.sha256(LEGACY_INDEX).hexdigest(), LEGACY_INDEX_DIGEST)
        self.assertEqual(hashlib.sha256(NATIVE_INDEX).hexdigest(), NATIVE_INDEX_DIGEST)
        self.assertEqual(hashlib.sha256(LICENSE).hexdigest(), LICENSE_DIGEST)
        self.assertEqual(luci_root.TEMPLATE_DIGESTS[CURRENT_DIGEST], "current")
        self.assertEqual(luci_root.TEMPLATE_DIGESTS[V6_DIGEST], "v6")
        self.assertEqual(luci_root._template(CURRENT_TEMPLATE), None)
        self.assertEqual(luci_root._template(V6_TEMPLATE),
                         ("assets/main-eIc1DQe2.js", "assets/main-CbbCiDUW.css"))


class Root(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        self.root = self.folder / "root"
        self.root.mkdir()
        full.put(self.root / luci_root.RESOURCES / "rg500l/link.js", LINK_BYTES)
        full.put(self.root / luci_root.RESOURCES / "rg500l/other.js", b"other\n")
        full.put(self.root / luci_root.RESOURCES / "view/rg500l/status.js",
                 b"export default {};\n")
        full.put(self.root / "usr/share/rpcd/acl.d/rg500l.json", ACL)
        self.write_menu(self.root, {"admin/network/rg500l": NETWORK,
                                    "admin/network/rg500l-sms": SMS})

    def write_menu(self, root, menu, mode=0o644):
        data = json.dumps(menu, indent=2, ensure_ascii=False) + "\n"
        full.put(root / luci_root.MENU, data.encode(), mode)

    def add_route(self, root=None):
        root = self.root if root is None else root
        menu = json.loads((root / luci_root.MENU).read_text())
        self.write_menu(root, {"admin/rg500l": PAGE, **menu})

    def install_panel(self, root=None, template=CURRENT_TEMPLATE,
                      js="assets/main-Ab12Cd.js", css="assets/main-Xy34.css"):
        root = self.root if root is None else root
        if b"@PANEL_JS@" in template:
            body = template.replace(b"@PANEL_JS@", js.encode()).replace(
                b"@PANEL_CSS@", css.encode())
        else:
            body = template.replace(b"assets/main-eIc1DQe2.js", js.encode()).replace(
                b"assets/main-CbbCiDUW.css", css.encode())
        full.put(root / luci_root.TEMPLATE, body)
        full.put(root / luci_root.PANEL / "LICENSE", LICENSE)
        full.put(root / luci_root.PANEL / js, b"export default 1;\n")
        full.put(root / luci_root.PANEL / css, b"#app { margin: 0 }\n")

    def install_legacy(self, template=CURRENT_TEMPLATE,
                       js="assets/main-Ab12Cd.js", css="assets/main-Xy34.css"):
        full.put(self.root / luci_root.INDEX, LEGACY_INDEX)
        self.install_panel(self.root, template, js, css)
        self.add_route()

    def retained(self):
        self.assertEqual((self.root / luci_root.RESOURCES / "rg500l/link.js").read_bytes(),
                         LINK_BYTES)
        self.assertEqual((self.root / luci_root.RESOURCES / "rg500l/other.js").read_bytes(),
                         b"other\n")
        self.assertEqual((self.root / "usr/share/rpcd/acl.d/rg500l.json").read_bytes(), ACL)


class Retirement(Root):
    def test_current_template_is_retired(self):
        self.install_legacy(CURRENT_TEMPLATE, "assets/main-Current.js",
                            "assets/main-Current.css")
        luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertFalse((self.root / luci_root.INDEX).exists())
        self.assertFalse((self.root / luci_root.TEMPLATE).exists())
        self.assertFalse((self.root / luci_root.PANEL).exists())
        menu = json.loads((self.root / luci_root.MENU).read_text())
        self.assertNotIn("admin/rg500l", menu)
        self.assertEqual(menu["admin/network/rg500l"], NETWORK)
        self.assertEqual(menu["admin/network/rg500l-sms"], SMS)
        self.retained()

    def test_v6_template_is_retired_and_homepage_restored(self):
        self.install_legacy(V6_TEMPLATE, "assets/main-Zz99.js", "assets/main-Qq11.css")
        luci_root.remove_legacy_panel(self.root, package_index=NATIVE_INDEX)
        self.assertEqual((self.root / luci_root.INDEX).read_bytes(), NATIVE_INDEX)
        self.assertEqual(stat.S_IMODE((self.root / luci_root.INDEX).stat().st_mode), 0o644)
        self.assertFalse((self.root / luci_root.TEMPLATE).exists())
        self.assertFalse((self.root / luci_root.PANEL).exists())
        self.assertNotIn("admin/rg500l", json.loads(
            (self.root / luci_root.MENU).read_text()))
        self.retained()

    def test_menu_mode_is_kept(self):
        self.install_legacy()
        os.chmod(self.root / luci_root.MENU, 0o640)
        luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertEqual(stat.S_IMODE((self.root / luci_root.MENU).stat().st_mode), 0o640)

    def test_only_legacy_homepage(self):
        full.put(self.root / luci_root.INDEX, LEGACY_INDEX)
        before = (self.root / luci_root.MENU).read_bytes()
        luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertFalse((self.root / luci_root.INDEX).exists())
        self.assertEqual((self.root / luci_root.MENU).read_bytes(), before)

    def test_only_legacy_homepage_is_restored(self):
        full.put(self.root / luci_root.INDEX, LEGACY_INDEX)
        luci_root.remove_legacy_panel(self.root, package_index=NATIVE_INDEX)
        self.assertEqual((self.root / luci_root.INDEX).read_bytes(), NATIVE_INDEX)

    def test_only_legacy_menu(self):
        self.add_route()
        menu_before = (self.root / luci_root.MENU).read_bytes()
        luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertFalse((self.root / luci_root.INDEX).exists())
        menu = json.loads((self.root / luci_root.MENU).read_text())
        self.assertNotIn("admin/rg500l", menu)
        self.assertIn("admin/network/rg500l", menu)
        self.assertNotEqual((self.root / luci_root.MENU).read_bytes(), menu_before)

    def test_non_panel_route_is_kept(self):
        self.add_route()
        menu = json.loads((self.root / luci_root.MENU).read_text())
        menu["admin/rg500l"] = {"action": {"type": "view", "path": "custom"}}
        self.write_menu(self.root, menu)
        full.put(self.root / luci_root.INDEX, LEGACY_INDEX)
        luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertFalse((self.root / luci_root.INDEX).exists())
        self.assertEqual(json.loads((self.root / luci_root.MENU).read_text())
                         ["admin/rg500l"], {"action": {"type": "view", "path": "custom"}})

    def test_clean_native_root_is_untouched(self):
        full.put(self.root / luci_root.INDEX, NATIVE_INDEX)
        before = snapshot(self.root)
        luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertEqual(snapshot(self.root), before)
        luci_root.remove_legacy_panel(self.root, package_index=NATIVE_INDEX)
        self.assertEqual(snapshot(self.root), before)

    def test_repeated_removal_is_stable(self):
        self.install_legacy(V6_TEMPLATE)
        luci_root.remove_legacy_panel(self.root, package_index=NATIVE_INDEX)
        once = snapshot(self.root)
        luci_root.remove_legacy_panel(self.root, package_index=NATIVE_INDEX)
        self.assertEqual(snapshot(self.root), once)

    def test_unknown_homepage_preserves_everything(self):
        self.install_legacy()
        full.put(self.root / luci_root.INDEX, b"<html>other</html>\n")
        before = snapshot(self.root)
        with self.assertRaisesRegex(ValueError, "unexpected homepage"):
            luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertEqual(snapshot(self.root), before)

    def test_extra_panel_file_preserves_everything(self):
        self.install_legacy()
        full.put(self.root / luci_root.PANEL / "README", b"extra\n")
        before = snapshot(self.root)
        with self.assertRaisesRegex(ValueError, "unrelated panel files"):
            luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertEqual(snapshot(self.root), before)

    def test_extra_asset_preserves_everything(self):
        self.install_legacy()
        full.put(self.root / luci_root.PANEL / "assets/extra.js", b"extra\n")
        before = snapshot(self.root)
        with self.assertRaisesRegex(ValueError, "unexpected panel assets"):
            luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertEqual(snapshot(self.root), before)

    def test_panel_without_template_preserves_everything(self):
        full.put(self.root / luci_root.PANEL / "LICENSE", LICENSE)
        full.put(self.root / luci_root.PANEL / "assets/main-A.js", b"a\n")
        full.put(self.root / luci_root.PANEL / "assets/main-A.css", b"a\n")
        before = snapshot(self.root)
        with self.assertRaisesRegex(ValueError, "unattributable panel assets"):
            luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertEqual(snapshot(self.root), before)

    def test_non_directory_ancestor_preserves_everything(self):
        self.add_route()
        full.put(self.root / "usr/share/ucode", b"unrelated")
        before = snapshot(self.root)
        with self.assertRaisesRegex(ValueError, "expected directory: usr/share/ucode"):
            luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertEqual(snapshot(self.root), before)

    def test_symlink_homepage_preserves_everything(self):
        self.install_legacy()
        target = self.folder / "target.html"
        target.write_bytes(b"target\n")
        (self.root / luci_root.INDEX).unlink()
        os.symlink(target, self.root / luci_root.INDEX)
        before = snapshot(self.root)
        with self.assertRaisesRegex(ValueError, "symbolic link: www/index.html"):
            luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(target.read_bytes(), b"target\n")

    def test_symlink_asset_preserves_everything(self):
        self.install_legacy()
        payload = self.folder / "payload.js"
        payload.write_bytes(b"payload\n")
        asset = self.root / luci_root.PANEL / "assets/main-Ab12Cd.js"
        asset.unlink()
        os.symlink(payload, asset)
        before = snapshot(self.root)
        with self.assertRaisesRegex(ValueError, "symbolic link: .*main-Ab12Cd.js"):
            luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(payload.read_bytes(), b"payload\n")

    def test_wrong_package_homepage_preserves_everything(self):
        self.install_legacy()
        before = snapshot(self.root)
        with self.assertRaisesRegex(ValueError, "unexpected package homepage"):
            luci_root.remove_legacy_panel(self.root, package_index=b"other")
        self.assertEqual(snapshot(self.root), before)

    def test_bad_menu_preserves_everything(self):
        self.install_legacy()
        (self.root / luci_root.MENU).write_bytes(b"{")
        before = snapshot(self.root)
        with self.assertRaisesRegex(ValueError, "unexpected LuCI menu"):
            luci_root.remove_legacy_panel(self.root, package_index=None)
        self.assertEqual(snapshot(self.root), before)


class CheckRoot(Root):
    def test_accepts_native_root(self):
        full.put(self.root / luci_root.INDEX, NATIVE_INDEX)
        luci_root.check_root(self.root)

    def test_rejects_legacy_homepage(self):
        full.put(self.root / luci_root.INDEX, LEGACY_INDEX)
        with self.assertRaisesRegex(ValueError, "unexpected homepage"):
            luci_root.check_root(self.root)

    def test_rejects_legacy_template(self):
        full.put(self.root / luci_root.TEMPLATE, CURRENT_TEMPLATE)
        with self.assertRaisesRegex(ValueError, "legacy panel template"):
            luci_root.check_root(self.root)

    def test_rejects_legacy_assets(self):
        full.put(self.root / luci_root.PANEL / "LICENSE", LICENSE)
        with self.assertRaisesRegex(ValueError, "legacy panel assets"):
            luci_root.check_root(self.root)

    def test_rejects_legacy_route(self):
        full.put(self.root / luci_root.INDEX, NATIVE_INDEX)
        self.add_route()
        with self.assertRaisesRegex(ValueError, "legacy panel route"):
            luci_root.check_root(self.root)

    def test_rejects_missing_network_route(self):
        full.put(self.root / luci_root.INDEX, NATIVE_INDEX)
        self.write_menu(self.root, {"admin/network/rg500l-sms": SMS})
        with self.assertRaisesRegex(ValueError, "missing LuCI menu route"):
            luci_root.check_root(self.root)

    def test_rejects_missing_resources(self):
        full.put(self.root / luci_root.INDEX, NATIVE_INDEX)
        (self.root / luci_root.RESOURCES / "rg500l/link.js").unlink()
        with self.assertRaisesRegex(ValueError, "missing LuCI resource"):
            luci_root.check_root(self.root)


class Guards(unittest.TestCase):
    def setUp(self):
        self.tree = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        self.overlay = self.tree / "files"
        self.overlay.mkdir()
        platform = Path("lib/upgrade/platform.sh")
        full.put(self.overlay / platform, (HERE / "files" / platform).read_bytes(), 0o755)
        self.platform = self.overlay / platform

    def test_packages_require_both(self):
        config = self.tree / ".config"
        config.write_text("CONFIG_PACKAGE_luci-ssl=y\n")
        with self.assertRaisesRegex(ValueError, "luci-app-rg500l"):
            luci_root.packages(self.tree)
        config.write_text("CONFIG_PACKAGE_luci-app-rg500l=y\n")
        with self.assertRaisesRegex(ValueError, "luci-ssl"):
            luci_root.packages(self.tree)
        config.write_text("CONFIG_PACKAGE_luci-ssl=y\n"
                          "CONFIG_PACKAGE_luci-app-rg500l=y\n")
        luci_root.packages(self.tree)

    def test_overlay_guards(self):
        luci_root.check_overlay(self.overlay)
        with patch.dict(os.environ, {"RG_FULL_PROFILE": "sim"}):
            with self.assertRaisesRegex(ValueError, "unsupported RG_FULL_PROFILE"):
                luci_root.check_overlay(self.overlay)
        for name in luci_root.STALE_HOOKS:
            hook = self.overlay / name
            hook.parent.mkdir(parents=True, exist_ok=True)
            hook.symlink_to("missing")
            with self.assertRaisesRegex(ValueError, "obsolete upgrade hook"):
                luci_root.check_overlay(self.overlay)
            hook.unlink()
        self.platform.write_bytes(b"old\n")
        with self.assertRaisesRegex(ValueError, "unexpected platform upgrade hook"):
            luci_root.check_overlay(self.overlay)


class Commands(Root):
    def make_tree(self):
        tree = self.folder / "tree"
        overlay = tree / "files"
        overlay.mkdir(parents=True)
        platform = Path("lib/upgrade/platform.sh")
        full.put(overlay / platform, (HERE / "files" / platform).read_bytes(), 0o755)
        (tree / ".config").write_text("CONFIG_PACKAGE_luci-ssl=y\n"
                                      "CONFIG_PACKAGE_luci-app-rg500l=y\n")
        self.write_menu(overlay, {"admin/network/rg500l": NETWORK})
        full.put(overlay / luci_root.INDEX, LEGACY_INDEX)
        self.install_panel(overlay)
        self.add_route(overlay)
        return tree

    def test_prepare_retires_overlay(self):
        tree = self.make_tree()
        luci_root.prepare(tree)
        overlay = tree / "files"
        self.assertFalse((overlay / luci_root.INDEX).exists())
        self.assertFalse((overlay / luci_root.TEMPLATE).exists())
        self.assertFalse((overlay / luci_root.PANEL).exists())
        self.assertNotIn("admin/rg500l",
                         json.loads((overlay / luci_root.MENU).read_text()))

    def test_check_accepts_final_root(self):
        tree = self.make_tree()
        luci_root.prepare(tree)
        root = tree / "build_dir" / full.TARGET / "root-mediatek"
        root.mkdir(parents=True)
        platform = Path("lib/upgrade/platform.sh")
        full.put(root / platform, (HERE / "files" / platform).read_bytes(), 0o755)
        full.put(root / luci_root.INDEX, NATIVE_INDEX)
        full.put(root / luci_root.MENU,
                 (tree / "files" / luci_root.MENU).read_bytes())
        full.put(root / luci_root.RESOURCES / "rg500l/link.js", LINK_BYTES)
        full.put(root / luci_root.RESOURCES / "view/rg500l/status.js",
                 b"export default {};\n")
        with patch.object(luci_root, "TREE", tree):
            luci_root.main(["check"])

    def test_main_dispatches_prepare(self):
        tree = self.make_tree()
        with patch.object(luci_root, "TREE", tree):
            luci_root.main(["prepare"])
        self.assertFalse((tree / "files" / luci_root.INDEX).exists())

    def test_resident_cli_restores_native_homepage(self):
        self.install_legacy(V6_TEMPLATE)
        with patch.object(luci_root, "package_index", return_value=NATIVE_INDEX):
            luci_root.main(["resident", str(self.root)])
        self.assertEqual((self.root / luci_root.INDEX).read_bytes(), NATIVE_INDEX)
        self.assertFalse((self.root / luci_root.TEMPLATE).exists())
        self.assertFalse((self.root / luci_root.PANEL).exists())
        self.retained()

    def test_resident_requires_absolute_tree(self):
        with self.assertRaisesRegex(ValueError, "resident tree must be absolute"):
            luci_root.main(["resident", "relative/tree"])

    def test_resident_missing_index_does_not_modify(self):
        self.install_legacy()
        before = snapshot(self.root)
        with patch.object(luci_root, "WORK", self.folder / "missing-work"), \
                patch.object(luci_root, "PRIVATE", self.folder / "missing-private"):
            with self.assertRaisesRegex(ValueError, "missing packaged LuCI homepage"):
                luci_root.resident(self.root)
        self.assertEqual(snapshot(self.root), before)


class IndexSource(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        self.work = self.folder / "work"
        self.private = self.folder / "private"

    def feed(self):
        return self.work / "luci/modules/luci-base/root" / luci_root.INDEX

    def archive(self):
        return self.private / "reference-500l-6.18.55/rootfs-src" / luci_root.INDEX

    def test_fixed_feed_is_preferred(self):
        full.put(self.feed(), NATIVE_INDEX)
        full.put(self.archive(), b"other\n")
        with patch.object(luci_root, "WORK", self.work), \
                patch.object(luci_root, "PRIVATE", self.private):
            self.assertEqual(luci_root.package_index(), NATIVE_INDEX)

    def test_archive_is_the_fallback(self):
        full.put(self.archive(), NATIVE_INDEX)
        with patch.object(luci_root, "WORK", self.work), \
                patch.object(luci_root, "PRIVATE", self.private):
            self.assertEqual(luci_root.package_index(), NATIVE_INDEX)

    def test_missing_sources_are_rejected(self):
        with patch.object(luci_root, "WORK", self.work), \
                patch.object(luci_root, "PRIVATE", self.private):
            with self.assertRaisesRegex(ValueError, "missing packaged LuCI homepage"):
                luci_root.package_index()

    def test_wrong_feed_digest_is_rejected(self):
        full.put(self.feed(), b"other\n")
        with patch.object(luci_root, "WORK", self.work), \
                patch.object(luci_root, "PRIVATE", self.private):
            with self.assertRaisesRegex(ValueError, "unexpected packaged homepage"):
                luci_root.package_index()


if __name__ == "__main__":
    unittest.main()
