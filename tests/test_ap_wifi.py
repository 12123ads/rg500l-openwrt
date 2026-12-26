"""Consume the AP's push format and the original Wi-Fi page's data contract offline."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / 'firmware/packages/rg500l-webui/files'
OPENWRT = Path(os.environ.get('RG_WIFI_OPENWRT', ROOT / 'work/firmware/openwrt'))
HOST = OPENWRT / 'staging_dir/hostpkg'


class ApWifi(unittest.TestCase):
    def test_key_and_config_changes_require_write_permission(self):
        acl = json.loads((FILES / 'usr/share/rpcd/acl.d/rg500l-ap-status.json').read_text())['rg500l-ap-status']
        self.assertEqual(acl['read']['ubus']['rgapwifi'], ['get_config'])
        self.assertCountEqual(acl['write']['ubus']['rgapwifi'], ['get_key', 'set_config'])
        rpc = subprocess.check_output([FILES / 'usr/libexec/rpcd/rgapwifi', 'list'], text=True)
        self.assertEqual(set(json.loads(rpc)), {'get_config', 'set_config', 'get_key'})

    @unittest.skipUnless(shutil.which('node'), 'requires the WebUI Node.js runtime')
    def test_original_view_contract(self):
        subprocess.run(['node', '--experimental-strip-types', Path(__file__).with_name('wifi_ap.mjs')], check=True)

    @unittest.skipUnless((HOST / 'bin/ucode').is_file(), 'requires the OpenWrt host ucode tools')
    def test_receiver_keeps_only_observed_settings(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            cache = folder / 'runtime'
            libs = folder / 'lib/rg500l'
            libs.mkdir(parents=True)
            (libs / 'apstatus.uc').write_text(
                f"export const directory = {json.dumps(str(cache / 'ap-status'))};\n"
                "export function address() { return '192.0.2.10'; }\n"
                "export function uptime() { return 50; }\n")
            receiver = folder / 'receive'
            receiver.write_text((FILES / 'usr/libexec/ap-status-receive').read_text()
                                .replace("'/tmp/rg500l'", json.dumps(str(cache))))
            cmd = ['unshare', '--map-root-user', HOST / 'bin/ucode', '-L', str(HOST / 'lib/ucode/*.so'),
                   '-L', str(libs.parent / '*.uc'), receiver]
            env = dict(os.environ, SSH_CONNECTION='192.0.2.10 54321 192.0.2.1 22',
                       SSH_ORIGINAL_COMMAND='ap-status-push')
            radio = dict(device='radio0', ssid='test', channel=36, frequency=5180, stations=[])
            report = dict(schema=1, radios=[radio])

            def receive():
                return subprocess.run(cmd, input=json.dumps(report), env=env,
                                      text=True, capture_output=True, timeout=5).returncode

            stored = cache / 'ap-status/status.json'
            self.assertEqual(receive(), 0)
            self.assertIsNone(json.loads(stored.read_bytes())['radios'][0]['settings'])
            observed = dict(power_dbm=17, broadcast=False, isolation=True, country='AU',
                            encryption='psk2', filter=dict(policy='allow', macs=['02:00:00:00:00:AC']))
            radio['settings'] = dict(observed, unused='not part of the protocol')
            self.assertEqual(receive(), 0)
            good = stored.read_bytes()
            self.assertEqual(json.loads(good)['radios'][0]['settings'], observed)
            for wrong in ({'power_dbm': 128}, {'broadcast': 'true'}, {'filter': {'policy': 'add', 'macs': []}}):
                with self.subTest(settings=wrong):
                    radio['settings'] = wrong
                    self.assertNotEqual(receive(), 0)
                    self.assertEqual(stored.read_bytes(), good)


if __name__ == '__main__':
    unittest.main()
