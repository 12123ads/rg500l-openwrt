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
                'rg_ports': (ROOT / 'firmware/files/etc/config/rg_ports').read_text(),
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
            self.assertEqual(uci('get', 'network.lan.ipaddr'), '10.0.0.1')
            self.assertEqual(uci('get', 'system.@system[0].rg500l_defaults'), '1')
            self.assertEqual(uci('get', 'network.lan.ip6assign'), '64')
            self.assertEqual(uci('get', 'network.usb.ip6assign'), '60')
            self.assertEqual(uci('get', 'network.usb.ip6class'), 'local')
            self.assertEqual(uci('get', 'dhcp.usb.ra'), 'server')
            self.assertEqual(uci('get', 'dhcp.usb.dhcpv6'), 'server')
            self.assertEqual(uci('get', 'firewall.usb_wan.src'), 'usb')
            self.assertEqual(uci('get', 'firewall.usb_wan.dest'), 'wan')
            self.assertEqual(uci('get', 'firewall.usb_wan.enabled'), '0')
            self.assertEqual(uci('get', 'rg_ports.usb.adb'), '1')
            self.assertEqual(uci('get', 'rg_ports.usb.at'), '1')
            self.assertNotIn('firewall.usb_wan.family=', uci('show', 'firewall.usb_wan'))
            self.check_usb_advertisements(root, env, uci)
            for option, value in (
                ('dhcp.usb.ra', 'disabled'),
                ('firewall.usb_wan.family', 'ipv4'),
                ('firewall.usb_wan.enabled', '1'),
                ('rg_ports.usb.adb', '0'),
                ('rg_ports.usb.at', '0'),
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
            self.assertEqual(uci('get', 'network.lan.ipaddr'), '10.0.0.1')
            self.assertEqual(uci('get', 'dropbear.@dropbear[0].PasswordAuth'), 'on')
            self.assertEqual(uci('get', 'firewall.usb_wan.enabled'), '0')
            (root / 'modem').unlink()
            reset()
            boot()
            self.assertNotIn('dhcp.usb.ra=', uci('show', 'dhcp.usb'))
            self.assertNotIn('dhcp.usb.dhcpv6=', uci('show', 'dhcp.usb'))
            self.assertNotIn('firewall.usb_wan=', uci('show', 'firewall'))

    def check_usb_advertisements(self, root, env, uci):
        # Run both installed init generators with isolated UCI and netifd inputs.
        packages = ROOT / 'work/firmware/openwrt/package'
        lib = root / 'functions.sh'
        lib.write_text((packages / 'base-files/files/lib/functions.sh').read_text() +
                       (packages / 'system/uci/files/lib/config/uci.sh').read_text().replace('/sbin/uci', 'uci'))
        source_helper = ROOT / 'firmware/files/lib/rg500l/usb-management-only'
        helper = root / 'usb-management-only'
        helper.write_text(source_helper.read_text().replace('#!/bin/sh', '#!/bin/bash')
                          .replace('/lib/functions.sh', str(lib)))
        helper.chmod(source_helper.stat().st_mode & 0o777)
        for service in ('dnsmasq', 'odhcpd'):
            path = root / service
            subprocess.run(['patch', '-s', '--batch', '--fuzz=0', '-o', path,
                            packages / f'network/services/{service}/files/{service}.init',
                            '-i', ROOT / f'firmware/target/{service}-usb-sharing.patch'], check=True)
            path.write_text(path.read_text().replace('/lib/rg500l/usb-management-only', str(helper))
                            .replace('/etc/config/dhcp', str(root / 'config/dhcp'))
                            .replace('/tmp/odhcpd', str(root / 'run')))
        for assignment in ('lan=dhcp', 'lan.interface=lan', 'lan.dhcpv4=server', 'lan.ra=server',
                           'usb.dhcpv6=relay'):
            uci('set', 'dhcp.' + assignment)
        for option in ('lan.dhcp_option=3,192.168.78.1', 'usb.dhcp_option=42,192.168.77.2',
                       'usb.dhcp_option_force=option:dns-server,192.168.77.3'):
            uci('add_list', 'dhcp.' + option)
        uci('commit', 'dhcp')
        persistent = root / 'config/dhcp'
        saved = persistent.read_bytes()
        script = r'''
. ./functions.sh
. ./dnsmasq
CONFIGFILE_TMP=$PWD/dns.conf
: >"$CONFIGFILE_TMP"
dnsmasq_features=" DHCP "
dnsmasq_has_dhcp=1
ADD_LOCAL_FQDN=0
network_get_device() { printf -v "$1" %s "$2"; }
network_get_protocol() { printf -v "$1" static; }
network_get_subnet() { [ "$2" = usb ] && subnet=192.168.77.1/24 || subnet=192.168.78.1/24; }
dhcp_check() { return 0; }
ipcalc() { START=${1%.*}.100; END=${1%.*}.124; NETMASK=255.255.255.0; }
config_load dhcp || exit 1
dhcp_add usb
dhcp_add lan

. ./odhcpd
ODHCPD_CFGDIR=$PWD/private/odhcpd
# Keep the real jail config writer, mapping its service group inside this user namespace.
odhcpd_jailed() { return 0; }
chgrp() { command chgrp 0 "$2"; }
procd_open_instance() { :; }
procd_close_instance() { :; }
procd_add_jail() { :; }
procd_set_param() {
    [ "$1" != command ] || [ "$2 $3 $4" = "/usr/sbin/odhcpd -c $ODHCPD_CFGDIR" ] || exit 1
}
start_service
'''
        for enabled in ('0', '1', '0'):
            with self.subTest(usb_sharing=enabled):
                uci('set', 'firewall.usb_wan.enabled=' + enabled)
                uci('commit', 'firewall')
                subprocess.run(['unshare', '--user', '--map-root-user', 'bash', '-c', script],
                               cwd=root, env=env, check=True, timeout=10)
                dns = (root / 'dns.conf').read_text().splitlines()
                self.assertIn('dhcp-range=set:usb,192.168.77.100,192.168.77.124,255.255.255.0,10m', dns)
                self.assertIn('dhcp-option=lan,3,192.168.78.1', dns)
                self.assertIn('dhcp-option=usb,42,192.168.77.2', dns)
                for option in ('dhcp-option=usb,3,192.168.77.1', 'dhcp-option=usb,6,192.168.77.1',
                               'dhcp-option-force=usb,option:dns-server,192.168.77.3'):
                    self.assertEqual(option in dns, enabled == '1')
                for option in ('dhcp-option=usb,3', 'dhcp-option=usb,6'):
                    self.assertEqual(option in dns, enabled == '0')
                for key, active in (('usb.ra', 'server'), ('usb.dhcpv6', 'relay'), ('lan.ra', 'server')):
                    value = uci('-c', str(root / 'private/odhcpd'), 'get', 'dhcp.' + key)
                    self.assertEqual(value, active if enabled == '1' or key == 'lan.ra' else 'disabled')
                self.assertEqual(persistent.read_bytes(), saved)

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
