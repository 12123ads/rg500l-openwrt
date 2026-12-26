"""Run the AP helper with real target libuci and isolated wireless configuration."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
TREE = Path(os.environ.get('RG_WIFI_OPENWRT', ROOT / 'work/firmware/openwrt'))
TARGET = TREE / 'build_dir/target-aarch64_cortex-a53_musl/root-mediatek'
PROGRAM = ROOT / 'firmware/packages/rg500l-webui/ap/ap-wifi-control'


@unittest.skipUnless(shutil.which('qemu-aarch64') and (TARGET / 'usr/bin/ucode').exists(), 'requires OpenWrt target tools')
class ApControl(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cwd = Path(folder.name)
        (self.cwd / 'delta').mkdir()
        self.wireless = self.cwd / 'wireless'
        self.wireless.write_text(
            "config wifi-device 'radio0'\n option band '2g'\n option channel 'auto'\n"
            "config wifi-iface 'test'\n option device 'radio0'\n option mode 'ap'\n"
            " option ssid 'original'\n option encryption 'psk2+ccmp'\n option key 'fixture-only'\n")
        source = PROGRAM.read_text().replace("cursor()", "cursor('.', './delta', '')")
        source = source.replace('/etc/config/wireless', './wireless').replace('/var/run/rg-ap-wifi.lock', './control.lock')
        source = source.replace("system(['/usr/sbin/hostapd', '-vsae'])", '0').replace("system(['/usr/sbin/hostapd', '-vowe'])", '0')
        source = source.replace('bus = connect();', """bus = { call: function(obj, method) {
            if (method == 'freqlist') return { results: [{ band: 2, channel: 6, mhz: 2437 }] };
            if (method == 'txpowerlist') return { results: [{ dbm: 15 }] };
            return {};
        } };""")
        (self.cwd / 'control').write_text(source)

    def call(self, method, payload=None):
        cmd = ['qemu-aarch64', '-L', TARGET, '-E', f'LD_LIBRARY_PATH={TARGET}/usr/lib:{TARGET}/lib',
               TARGET / 'usr/bin/ucode', '-L', TARGET / 'usr/lib/ucode/*.so', 'control']
        out = subprocess.run(cmd, cwd=self.cwd, text=True, input=json.dumps(payload or {}), capture_output=True,
                             check=True, timeout=8, env=dict(os.environ, SSH_ORIGINAL_COMMAND='ap-wifi-' + method))
        return json.loads(out.stdout)

    def test_write_readback_and_conflict(self):
        config = self.call('get_config')
        rev = config['revision']
        self.assertNotIn('fixture-only', json.dumps(config))
        def save(values, revision=rev):
            return self.call('set_config', dict(interface='test', revision=revision, values=values))
        updated = save(dict(ssid='edited', enabled=False, channel='6', txpower=15))
        self.assertEqual(updated['status'], 'applied')
        self.assertIn('error', save(dict(ssid='old-page')))
        observed = self.call('get_config')['configs'][0]
        self.assertEqual((observed['ssid'], observed['enabled'], observed['txpower']), ('edited', False, 15))
        self.assertIn('psk2+ccmp', self.wireless.read_text())
        restored = save(dict(enabled=True, txpower=None), updated['revision'])
        self.assertEqual(restored['status'], 'applied')
        self.assertIsNone(self.call('get_config')['configs'][0]['txpower'])
        self.assertEqual(self.call('get_key', dict(interface='test', revision=restored['revision']))['password'], 'fixture-only')

    def test_two_tabs_save_the_same_revision(self):
        rev = self.call('get_config')['revision']
        start = threading.Barrier(2)

        def save(name):
            start.wait(timeout=5)
            result = self.call('set_config', dict(interface='test', revision=rev, values=dict(ssid=name)))
            return name, result

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, ['first', 'second']))
        winner, = [name for name, reply in results if reply.get('status') == 'applied']
        self.assertEqual([reply['error'] for _, reply in results if 'error' in reply], ['配置已变更，请刷新'])
        self.assertEqual(self.call('get_config')['configs'][0]['ssid'], winner)

    def test_reject_invalid_changes_atomically(self):
        original = self.wireless.read_bytes()
        rev = self.call('get_config')['revision']
        for values in [dict(ssid=''), dict(ssid='a'*33), dict(ssid='a\x00b'), dict(ssid='edit', channel='13'),
                       dict(txpower=16), dict(password='short'), dict(encryption='other'), dict(network='wan')]:
            with self.subTest(values=values):
                self.assertIn('error', self.call('set_config', dict(interface='test', revision=rev, values=values)))
                self.assertEqual(self.wireless.read_bytes(), original)

    def test_key_rotation_and_open_network(self):
        target = dict(interface='test', revision=self.call('get_config')['revision'])
        reply = self.call('set_config', dict(target, values={'encryption': 'sae', 'password': 'fixture-rotated'}))
        self.assertEqual(reply.get('status'), 'applied', reply)
        target['revision'] = reply['revision']
        public = self.call('get_config')
        self.assertEqual(public['configs'][0]['encryption'], 'sae')
        self.assertNotIn('fixture-rotated', json.dumps(public))
        self.assertEqual(self.call('get_key', target)['password'], 'fixture-rotated')
        reply = self.call('set_config', dict(target, values={'encryption': 'none'}))
        self.assertEqual(reply.get('status'), 'applied', reply)
        target['revision'] = reply['revision']
        self.assertIn('error', self.call('get_key', target))
        self.assertFalse(self.call('get_config')['configs'][0]['has_password'])

    def test_pending_wireless_changes_are_preserved(self):
        revision = self.call('get_config')['revision']
        original = self.wireless.read_bytes()
        delta = self.cwd / 'delta/wireless'
        other_edit = "wireless.test.ssid='pending'\\n"
        delta.write_text(other_edit)
        reply = self.call('set_config', dict(interface='test', revision=revision, values={'ssid': 'incoming'}))
        self.assertEqual(reply.get('error'), 'AP 有待提交的无线设置')
        self.assertEqual(delta.read_text(), other_edit)
        self.assertEqual(self.wireless.read_bytes(), original)

    def test_access_settings_round_trip(self):
        access = dict(mode='deny', enabled=True, allow=[], deny=[dict(mac='02:00:00:00:00:AB', note='台灯')])
        rev = self.call('get_config')['revision']
        for enabled in [True, False]:
            access['enabled'] = enabled
            result = self.call('set_config', dict(interface='test', revision=rev, access=access))
            self.assertEqual(result.get('status'), 'applied', result)
            rev = result['revision']
            self.assertEqual(self.call('get_config')['configs'][0]['access'], access)
