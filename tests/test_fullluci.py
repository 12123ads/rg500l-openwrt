import fnmatch
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work/firmware"
LUCI = WORK / "luci"
JS = "modules/luci-mod-system/htdocs/luci-static/resources/view/system/flash.js"
ACL = "modules/luci-mod-system/root/usr/share/rpcd/acl.d/luci-mod-system.json"


class FullLuCI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if WORK.is_symlink() or not WORK.is_dir():
            raise RuntimeError("Expected local work/firmware")
        cls.tree = Path(cls.enterClassContext(tempfile.TemporaryDirectory(dir=WORK)))
        for path, expected in (
            (JS, "95b57f735d9780508d6fe9e6937dcaca57bbdac25a5b0f9c0155c9d78632708b"),
            (ACL, "1cac5bf9a39f553742b437f2fd9650e6b412cc3ed516d86787fc5dd0cc0dbd28"),
        ):
            dest = cls.tree / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(LUCI / path, dest)
            if hashlib.sha256(dest.read_bytes()).hexdigest() != expected:
                raise RuntimeError(f"Unexpected LuCI revision for {path}")
        subprocess.run(["patch", "-p1", "--batch", "--forward", "--fuzz=0",
                        "-i", ROOT / "firmware/full/luci.patch"], cwd=cls.tree, check=True)

    def test_permissions(self):
        expected = json.loads((LUCI / ACL).read_text())
        files = expected["luci-mod-system-flash"]["write"]["file"]
        image = " /tmp/firmware.bin"
        prefix = "/sbin/sysupgrade "
        for cmd in list(files):
            if cmd.startswith(prefix) and cmd.endswith(image) and cmd != prefix + "--test" + image:
                del files[cmd]
        for mode in ("", "-n "):
            files[prefix + mode + "--rg-sha256=" + "[0-9a-f]" * 64 + image] = ["exec"]
        self.assertEqual(json.loads((self.tree / ACL).read_text()), expected)
        for mode in ("", "-n "):
            base = prefix + mode + "--rg-sha256="
            for digest in ("a" * 64, "0" * 63, "f" * 65, "a" * 63 + "g", "F" * 64, "a" * 64 + " -k"):
                self.assertEqual(any(fnmatch.fnmatchcase(base + digest + image, p) for p in files),
                                 digest == "a" * 64)

    def test_flash_dialog(self):
        subprocess.run(["node", "-", self.tree / JS], input=DIALOG, text=True, check=True)


DIALOG = r"""
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync(process.argv[2], 'utf8');
const load = new Function('L', 'rpc', 'view', 'fs', 'ui', 'E', '_', 'window', source);
const sha = 'ab09'.repeat(16);
const path = '/tmp/firmware.bin';
const marker = 'RG-FULL SHA256=' + sha;
async function run(change = {}) {
    const calls = [], removed = [], reconnect = [], nodes = {};
    const image = {valid:true, allow_backup:true, forceable:true,
        tests:{fwtool_device_match:true, fwtool_signature:true, rg500l_aonly:true}, ...change.image};
    const page = load({hasViewPermission:()=>!change.readonly},
        {declare:()=>async p=>{ assert.equal(p,path); return image; }},
        {extend:v=>v},
        {exec:async (cmd,args)=>{
            assert.equal(cmd, '/sbin/sysupgrade');
            calls.push(args);
            if (args[0] === '--test') {
                if (change.error) throw Error();
                return {code:0,stdout:marker+'\n', ...change.test};
            }
            if (change.disconnect) throw Error();
            return {code:change.result || 0};
        }, remove:async p=>removed.push(p)},
        {uploadFile:async p=>{assert.equal(p,path); return {size:12345,sha256sum:sha,...change.upload};},
         createHandlerFn:(obj,fn,...args)=>(typeof fn==='string'?obj[fn]:fn).bind(obj,...args),
         showModal(){}, hideModal(){}, awaitReconnect:(...hosts)=>reconnect.push(hosts)},
        (tag,attrs={},children)=>{
            const el={tag,...attrs,children};
            if (attrs.id) nodes[attrs.id]=el;
            return el;
        }, x=>x, {location:{host:'current'}});
    await page.handleSysupgrade({target:{firstChild:{}}});
    assert.deepEqual(calls,[['--test',path]]);
    const keep=nodes['rg-full-keep'], submit=nodes['rg-full-continue'];
    assert.equal(keep.checked,true);
    assert.equal(submit.disabled,!!change.invalid);
    if (change.cancel) {
        await nodes['rg-full-cancel'].click();
        assert.deepEqual(removed,[path]);
    }
    keep.checked=!change.reset;
    await Promise.all([submit.click(),submit.click()]);
    const expected=[['--test',path]];
    if (!change.invalid && !change.cancel)
        expected.push([...(change.reset?['-n']:[]),'--rg-sha256='+sha,path]);
    assert.deepEqual(calls,expected);
    assert.deepEqual(reconnect,change.invalid||change.cancel||change.result?[]:
        [change.reset?['current','192.168.77.1','192.168.78.1']:['current']]);
}
(async()=>{
    for (const change of [{},{reset:true},{cancel:true},{disconnect:true},{result:1}])
        await run(change);
    for (const change of [{readonly:true},{error:true},{image:{valid:false,forceable:false}},
        {image:{valid:false}},{image:{tests:{}}},{image:{allow_backup:false}},
        {test:{code:74}},{test:{stdout:''}},{test:{stdout:marker+'\n'+marker}},
        {test:{stdout:'prefix '+marker}},{test:{stdout:marker+'0'}},
        {upload:{sha256sum:null}},{upload:{sha256sum:'b'.repeat(64)}},{upload:{size:0}}])
        await run({...change,invalid:true});
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
