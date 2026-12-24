"""Run board defaults with real target UCI in a private configuration directory."""
from pathlib import Path
import os
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / 'work/firmware/openwrt/build_dir/target-aarch64_cortex-a53_musl/root-mediatek'


class Defaults(unittest.TestCase):
    def test_firstboot_upgrade_and_reset(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'work/firmware') as name:
            root = Path(name)
            config = root / 'config'
            config.mkdir()
            fixtures = {
                'system': "config system\n option hostname 'OpenWrt'\n",
                'network': ("config interface 'lan'\n option proto 'static'\n option ip6assign '60'\n"
                            "config interface 'usb'\n option proto 'static'\n option ip6assign '60'\n"),
                'dhcp': "config dnsmasq\n",
                'firewall': "config defaults\n",
                'dropbear': "config dropbear\n",
                'luci': "config core 'main'\n",
            }
            def reset():
                for key, value in fixtures.items():
                    (config / key).write_text(value)
            reset()
            command = ['qemu-aarch64', '-L', str(TARGET), '-E',
                       f'LD_LIBRARY_PATH={TARGET}/usr/lib:{TARGET}/lib',
                       str(TARGET / 'sbin/uci'), '-c', str(config), '-t', str(root / 'delta')]
            wrapper = root / 'uci'
            wrapper.write_text('#!/bin/sh\nexec ' + shlex.join(command) + ' "$@"\n')
            wrapper.chmod(0o700)
            env = dict(os.environ, PATH=str(root) + ':' + os.environ['PATH'])
            def uci(*args):
                return subprocess.check_output([str(wrapper), *args], text=True).strip()
            script = (ROOT / 'firmware/files/etc/uci-defaults/98-rg500l').read_text()
            for original, relative in (
                ('/rom/etc/rg500l/model', 'model'),
                ('/lib/netifd/proto/rg500l.sh', 'protocol'),
                ('/opt/rg500l/vendor/usr/bin/ql_datacall', 'modem'),
                ('/etc/rg500l/', 'identity/'),
            ):
                script = script.replace(original, str(root / relative))
            for leaf in ('protocol', 'modem'):
                (root / leaf).touch(mode=0o700)
            def boot():
                subprocess.run(['sh', '-c', script], env=env, check=True,
                               capture_output=True, text=True, timeout=10)
                uci('commit')  # OpenWrt's uci_apply_defaults commits successful scripts.
            boot()
            self.assertEqual(uci('get', 'network.wan.proto'), 'rg500l')
            self.assertEqual(uci('get', 'network.lan.ipaddr'), '192.168.78.1')
            self.assertEqual(uci('get', 'system.@system[0].rg500l_defaults'), '1')
            self.assertEqual(uci('get', 'network.lan.ip6assign'), '64')
            self.assertEqual(uci('get', 'network.usb.ip6assign'), '60')
            self.assertEqual(uci('get', 'network.usb.ip6class'), 'local')
            self.assertEqual(uci('get', 'dhcp.usb.ra'), 'server')
            self.assertEqual(uci('get', 'dhcp.usb.dhcpv6'), 'server')
            self.assertEqual(uci('get', 'firewall.usb_wan.src'), 'usb')
            self.assertEqual(uci('get', 'firewall.usb_wan.dest'), 'wan')
            self.assertNotIn('firewall.usb_wan.family=', uci('show', 'firewall.usb_wan'))
            for option, value in (
                ('dhcp.usb.ra', 'disabled'),
                ('firewall.usb_wan.family', 'ipv4'),
                ('network.wan.apn', 'private.apn'),
                ('network.lan.ipaddr', '192.168.25.1'),
                ('network.usb.ipaddr', '192.168.26.1'),
                ('network.usb.ip6class', 'wan'),
                ('dropbear.@dropbear[0].PasswordAuth', 'off'),
                ('dropbear.@dropbear[0].Port', '2222'),
                ('system.@system[0].hostname', 'my-router'),
            ):
                uci('set', option + '=' + value)
            uci('commit')
            saved = {p.name: p.read_bytes() for p in config.iterdir()}
            boot()
            self.assertEqual({p.name: p.read_bytes() for p in config.iterdir()}, saved)
            reset()
            boot()
            self.assertEqual(uci('get', 'network.lan.ipaddr'), '192.168.78.1')
            self.assertEqual(uci('get', 'dropbear.@dropbear[0].PasswordAuth'), 'on')
            (root / 'modem').unlink()
            reset()
            boot()
            self.assertNotIn('dhcp.usb.ra=', uci('show', 'dhcp.usb'))
            self.assertNotIn('dhcp.usb.dhcpv6=', uci('show', 'dhcp.usb'))
            self.assertNotIn('firewall.usb_wan=', uci('show', 'firewall'))

    def test_pio_migration(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'work/firmware') as tmp:
            root = Path(tmp)
            old, new = root / 'volatile', root / 'persistent'
            old.mkdir()
            record = 'odhcpd.pio.br-lan'
            contents = b'{"slaac":[{"prefix":"2001:db8:1::","length":64}]}'
            (old / record).write_bytes(contents)
            (old / '.odhcpd.tmp').write_bytes(b'incomplete')
            (root / 'dhcp').write_text(f"config odhcpd 'odhcpd'\n option piodir '{old}'\n")
            command = ['qemu-aarch64', '-L', str(TARGET), '-E',
                       f'LD_LIBRARY_PATH={TARGET}/usr/lib:{TARGET}/lib',
                       str(TARGET / 'sbin/uci'), '-c', tmp, '-t', str(root / 'delta')]
            wrapper = root / 'uci'
            wrapper.write_text('#!/bin/sh\nexec ' + shlex.join(command) + ' "$@"\n')
            wrapper.chmod(0o700)
            env = dict(os.environ, PATH=tmp + ':' + os.environ['PATH'])
            script = (ROOT / 'firmware/packages/rg500l-modem/files/etc/uci-defaults/'
                      '99-rg500l-pio').read_text().replace('/tmp/odhcpd-piodir', str(old)).replace(
                          '/etc/odhcpd-piodir', str(new))
            def migrate():
                subprocess.run(['sh', '-c', script], env=env, check=True, timeout=5)
            migrate()
            self.assertEqual(subprocess.check_output(command + ['get', 'dhcp.odhcpd.piodir'],
                                                     text=True).strip(), str(new))
            self.assertEqual([p.name for p in new.iterdir()], [record])
            self.assertEqual((new / record).read_bytes(), contents)
            (new / record).write_bytes(b'newer state')
            migrate()
            self.assertEqual((new / record).read_bytes(), b'newer state')
            subprocess.run(command + ['set', 'dhcp.odhcpd.piodir=/etc/custom-pio'], check=True)
            subprocess.run(command + ['commit', 'dhcp'], check=True)
            migrate()
            self.assertEqual(subprocess.check_output(command + ['get', 'dhcp.odhcpd.piodir'],
                                                     text=True).strip(), '/etc/custom-pio')

            # A restored default LAN keeps DHCPv6 information and IPv4 DHCP.
            # A previously chosen address or RA policy remains the user's.
            (root / 'network').write_text("config interface 'wan'\n option proto 'rg500l'\n")
            script = (ROOT / 'firmware/packages/rg500l-modem/files/etc/uci-defaults/'
                      '99-rg500l-lan-slaac').read_text()
            lan = ("config dhcp 'lan'\n option interface 'lan'\n option ra 'server'\n"
                   " option ra_slaac '1'\n option dhcpv6 'server'\n option dhcpv4 'server'\n"
                   " list ra_flags 'managed-config'\n list ra_flags 'other-config'\n")
            usb = "config dhcp 'usb'\n option dhcpv6 'server'\n list ra_flags 'managed-config'\n"
            for cfg in (lan + " option dhcpv6_na '1'\n", lan + " option dhcpv6_pd_preferred '1'\n",
                        lan.replace("'server'", "'relay'"), lan.replace("'other-config'", "'home-agent'")):
                (root / 'dhcp').write_text(cfg + usb)
                migrate()
                self.assertEqual((root / 'dhcp').read_text(), cfg + usb)
            (root / 'dhcp').write_text(lan + usb)
            migrate()
            def get(option):
                return subprocess.check_output(command + ['get', 'dhcp.' + option], text=True).strip()
            self.assertEqual(get('lan.ra_flags'), 'other-config')
            self.assertEqual(get('lan.dhcpv6_na'), '0')
            self.assertEqual((get('lan.dhcpv6'), get('lan.dhcpv4'), get('lan.ra_slaac')),
                             ('server', 'server', '1'))
            self.assertEqual(get('usb.ra_flags'), 'managed-config')
            after = (root / 'dhcp').read_bytes()
            migrate()
            self.assertEqual((root / 'dhcp').read_bytes(), after)

    def test_stats_section_migration(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'work/firmware') as name:
            root = Path(name)
            config = root / 'config'
            config.mkdir()
            (config / 'rg500l').write_text("config mobile 'mobile'\n option send '1'\n")
            command = ['qemu-aarch64', '-L', str(TARGET), '-E',
                       f'LD_LIBRARY_PATH={TARGET}/usr/lib:{TARGET}/lib',
                       str(TARGET / 'sbin/uci'), '-c', str(config), '-t', str(root / 'delta')]
            wrapper = root / 'uci'
            wrapper.write_text('#!/bin/sh\nexec ' + shlex.join(command) + ' "$@"\n')
            wrapper.chmod(0o700)
            env = dict(os.environ, PATH=str(root) + ':' + os.environ['PATH'])
            def uci(*args):
                return subprocess.check_output([str(wrapper), *args], text=True).strip()
            script = (ROOT / 'firmware/packages/rg500l-modem/files/etc/uci-defaults/'
                      '99-rg500l-stats').read_text()
            def boot():
                subprocess.run(['sh', '-c', script], env=env, check=True,
                               capture_output=True, text=True, timeout=10)
            boot()
            self.assertEqual(uci('get', 'rg500l.stats.billing_day'), '1')
            self.assertEqual(uci('get', 'rg500l.mobile.send'), '1')
            before = uci('show', 'rg500l')
            boot()
            self.assertEqual(uci('show', 'rg500l'), before)
            uci('set', 'rg500l.stats.billing_day=17')
            uci('commit', 'rg500l')
            boot()
            self.assertEqual(uci('get', 'rg500l.stats.billing_day'), '17')
            self.assertEqual(uci('get', 'rg500l.mobile.send'), '1')

    def test_factory_reset_keeps_only_board_metadata(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'work/firmware') as name:
            root = Path(name)
            source = subprocess.check_output([
                'tar', '-xOf', ROOT / 'work/firmware/openwrt/dl/fstools-2026.11.28~b5f65a44.tar.zst',
                '--wildcards', '*/libfstools/overlay.c'], text=True)
            path = root / 'libfstools/overlay.c'
            path.parent.mkdir()
            path.write_text(source)
            subprocess.run(['patch', '-s', '--batch', '--fuzz=0', '-p1', '-i',
                            ROOT / 'firmware/target/fstools-rg500l-state.patch'],
                           cwd=root, check=True, capture_output=True)
            patched = path.read_text()
            part = patched[patched.index('static bool keep_sysupgrade;'):
                           patched.index('static int\noverlay_mount(')]
            marker = root / 'release'
            part = part.replace('/rom/etc/rg500l/release', str(marker)).replace(
                '/etc/rg500l/release', str(marker))
            program = root / 'reset.c'
            program.write_text('#define _GNU_SOURCE\n#include <stdio.h>\n#include <stdlib.h>\n'
                               '#include <stdbool.h>\n#include <string.h>\n#include <unistd.h>\n'
                               '#include <fcntl.h>\n#include <glob.h>\n#include <dirent.h>\n'
                               '#include <sys/stat.h>\n' + part +
                               '\nint main(int argc,char **argv) { if(argc!=2)return 2; '
                               'overlay_delete(argv[1],false); return 0; }\n')
            binary = root / 'reset'
            subprocess.run(['cc', '-Wall', '-Werror', '-Wno-unused-function',
                            program, '-o', binary], check=True, capture_output=True)
            for board in (True, False):
                overlay = root / 'overlay'
                cache = overlay / 'rg-ab/current/manifest.sig'
                config = overlay / 'upper/etc/config/network'
                unrelated = overlay / 'upper/rg-ab/user-data'
                for p in (cache, config, unrelated):
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text('fixture\n')
                if board:
                    marker.touch()
                else:
                    marker.unlink()
                subprocess.run([binary, str(overlay)], check=True)
                self.assertFalse(config.exists())
                self.assertFalse(unrelated.exists())
                self.assertEqual(cache.exists(), board)
                if board:
                    self.assertEqual(cache.read_text(), 'fixture\n')
