"""Offline checks for the shared link controls and the panel overlay."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import HERE, WORK, panel
from firmware.full import install as full


APP = HERE / "packages/luci-app-rg500l/files"
LINK = APP / panel.RESOURCES / "rg500l/link.js"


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


class Overlay(unittest.TestCase):
    def setUp(self):
        self.tree = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        self.root = self.tree / "files"
        self.root.mkdir()
        self.output = self.tree / "htdocs"
        (self.output / ".vite").mkdir(parents=True)
        (self.output / "assets").mkdir()
        self.manifest = self.output / ".vite/manifest.json"
        self.entry = {"isEntry": True, "file": "assets/main-first.js", "css": ["assets/main-one.css"]}
        self.publish()
        (self.output / self.entry["file"]).write_text("export default 1")
        (self.output / self.entry["css"][0]).write_text(".panel { margin:0 }")
        (self.tree / ".config").write_bytes((HERE / "config").read_bytes())

    def publish(self):
        self.manifest.write_text(json.dumps({"src/main.ts": self.entry}))

    def install(self, profile=""):
        panel.install(self.tree, self.output, profile)

    def test_profiles_and_check(self):
        ucode = WORK / "openwrt/staging_dir/hostpkg/bin/ucode"
        for profile in ("", "sim", "aonly"):
            if profile:
                for dest, name in full.HOOKS.items():
                    full.put(self.root / dest, (full.FULL / name).read_bytes(), 0o755)
            self.install(profile)
            template = (self.root / panel.TEMPLATE).read_text()
            logic = template.split("{%", 1)[1].split("%}", 1)[0]
            for access in ([], ["read"], ["read", "write"]):
                groups = {"luci-mod-system-flash": access, "luci-mod-status-index": ["read"]}
                program = ("const ctx = {authacl: {'access-group': " + json.dumps(groups) +
                           "}}; const http = {header: function() {}};" + logic +
                           "print(flash ? 1 : 0, overview ? 1 : 0);")
                result = subprocess.check_output([ucode, "-e", program], text=True)
                self.assertEqual(result, "11" if profile and "write" in access else "01")
            self.assertNotIn("@PANEL_", template)
            index = (self.root / panel.INDEX).read_text()
            self.assertEqual(index.count("/cgi-bin/luci/admin/rg500l"), 2)
            self.assertNotIn("rg500l-panel", index)
            installed = self.tree / "build_dir" / full.TARGET / "root-mediatek"
            shutil.copytree(self.root, installed, dirs_exist_ok=True)
            shutil.copytree(APP, installed, dirs_exist_ok=True)
            with patch.dict(os.environ, RG_FULL_PROFILE=profile):
                panel.check(self.tree)
                (installed / panel.PANEL / self.entry["file"]).write_text("modified")
                with self.assertRaises(ValueError):
                    panel.check(self.tree)

    def test_replace_only_own_files(self):
        self.install()
        neighbor = self.root / panel.RESOURCES / "other.js"
        neighbor.write_text("keep")
        old = self.entry["file"]
        self.entry["file"] = "assets/main-second.js"
        (self.output / old).rename(self.output / self.entry["file"])
        self.publish()
        self.install()
        self.assertFalse((self.root / panel.PANEL / old).exists())
        self.assertEqual(neighbor.read_text(), "keep")
        self.assertEqual((self.root / panel.INDEX).stat().st_mode & 0o777, 0o644)
        (self.root / panel.PANEL / "other.js").write_text("keep")
        with self.assertRaises(ValueError):
            self.install()

    def test_unsafe_inputs(self):
        with self.assertRaises(ValueError):
            self.install("other")
        with self.assertRaises((ValueError, OSError)):
            self.install("sim")
        js = self.output / self.entry["file"]
        for value in ("../main-bad.js", "/assets/main-bad.js", "https://host/a.js",
                      "assets/missing.js", "assets/main-missing.js"):
            self.entry["file"] = value
            self.publish()
            with self.assertRaises(ValueError):
                self.install()
        self.entry["file"] = "assets/main-first.js"
        self.publish()
        for content in ("39Wrt", "fetch('/api/test')", "'/home/build/src'", "import('https://host/x')"):
            js.write_text(content)
            with self.assertRaises(ValueError):
                self.install()
        js.unlink()
        js.symlink_to(self.tree / ".config")
        with self.assertRaises(ValueError):
            self.install()
        js.unlink()
        js.write_text("export default 1")
        (self.root / "www").symlink_to(self.output)
        with self.assertRaises(ValueError):
            self.install()
        (self.root / "www").unlink()
        full.put(self.root / panel.INDEX, b"other application")
        with self.assertRaises((OSError, ValueError)):
            self.install()
        self.assertEqual((self.root / panel.INDEX).read_bytes(), b"other application")

    def test_missing_packages(self):
        for name in ("luci-ssl", "luci-app-rg500l"):
            config = self.tree / ".config"
            config.write_text((HERE / "config").read_text().replace(f"CONFIG_PACKAGE_{name}=y", ""))
            before = config.read_bytes()
            with self.assertRaisesRegex(ValueError, name):
                panel.build(self.tree, "")
            self.assertEqual(config.read_bytes(), before)
