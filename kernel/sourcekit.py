"""Reproducible source-only archive, independent of Git and private build inputs."""
import gzip
import hashlib
from pathlib import Path
import tarfile

ROOT = Path(__file__).resolve().parents[1]
NAME = "rg500l-linux-6.18.67"

# Keep explicit inputs grouped by directory. Never walk the whole checkout.
TOP = """
.gitignore
COPYING
Makefile
README.md
ROADMAP.md

firmware/COMPARISON.md
firmware/EL2_FAILURE.md
firmware/HEALTH.md
firmware/INSTALL.md
firmware/MIGRATE.md
firmware/MODEL.md
firmware/PERSISTENCE.md
firmware/README.md
firmware/RAM_LAB.md
firmware/SOAK.md
firmware/UPGRADE.md
firmware/UPGRADE_SIM.md
firmware/__init__.py
firmware/abbackup.py
firmware/adb.py
firmware/ramcheck.py
firmware/adb/gadget.sh
firmware/abhealth.py
firmware/abupdate.py
firmware/abpair.py
firmware/abrelease.py
firmware/abfield.py
firmware/abtransport.py
firmware/abentry.py
firmware/abaccept.py
firmware/abservice.py
firmware/abdiff.py
firmware/abbuild.py
firmware/abmedia.py
firmware/abtools.py
firmware/nand/01_rg500l_ab
firmware/nand/mt6880-ab.patch
firmware/nand/persistboot-ab.patch
firmware/nand/abinner.h
firmware/nand/abinner.c
firmware/nand/abmedia.h
firmware/nand/abmedia.c
firmware/nand/abbridge.c
firmware/nand/abverify.c
firmware/native/ab-identity
firmware/abseed.py
firmware/nand/abtxn.c
firmware/nand/abtxn.h
firmware/nand/abruntime.h
firmware/nand/abmanager.c
firmware/nand/abarchive.c
firmware/nand/abinput.c
firmware/nand/abinput.h
firmware/nand/abboard.c
firmware/nand/abio.c
firmware/nand/abcache.c
firmware/nand/abflow.c
firmware/native/ab-download
firmware/native/rg-ab
firmware/native/ab-config
firmware/native/ab-config-data
firmware/nand/abmanifest.c
firmware/nand/abmanifest.h
firmware/ppe.py
firmware/abvisit.py
firmware/probetrial9.py
firmware/resident9.py
firmware/nand/abfield9.h
firmware/nand/abresident9.c
firmware/nand/preinit-resident9.patch
firmware/audio.py
firmware/backup.py
firmware/bench.py
firmware/board.sh
firmware/check.py
firmware/config
firmware/disk.py
firmware/dual.py
firmware/downloadtrace.py
firmware/downloadreturn.py
firmware/native.py
firmware/native/assemble.sh
firmware/native/99-rg500l-ppe
firmware/native/download-check
firmware/native/dual-download.h
firmware/native/flash.js
firmware/native/identity.sh
firmware/native/rg-abhealth
firmware/native/rg-identity
firmware/native/sysupgrade
firmware/native/ab-sysupgrade
firmware/sim/native.py
firmware/sim/native-check
firmware/sim/abcycle.py
firmware/sim/abfactory.py
firmware/sim/abfactory_inputs.py
firmware/sim/abmigration.py
firmware/sim/abmigration-check
firmware/sim/abmigration-probe.c
firmware/sim/abmigration-current.c
firmware/sim/abpreloader.py
firmware/sim/abpreloader-init
firmware/sim/abpreloader-window.c
firmware/sim/abfactory-check
firmware/sim/abfactory-entry.c
firmware/sim/abfactory-modem.c
firmware/sim/abcycle.c
firmware/sim/abcycle-check
firmware/sim/abvirtual.c
firmware/sim/nativeinit.c
firmware/early.c
firmware/exercise.py
firmware/feed.py
firmware/fullimage.py
firmware/gnss.py
firmware/health.py
firmware/identity.py
firmware/image.py
firmware/install.py
firmware/live.py
firmware/migrate.py
firmware/model.pub
firmware/mtdpolicy.py
firmware/nandprobe.py
firmware/nfitrial.py
firmware/persistcheck.py
firmware/persistimage.py
firmware/persisttrial.py
firmware/persistusb.py
firmware/cooling.py
firmware/cpupm.py
firmware/lvts.py
firmware/ntc.py
firmware/pmif/Makefile
firmware/pmif/adc.py
firmware/pmif/board.h
firmware/pmif/interrupts.h
firmware/pmif/build.py
firmware/pmif/frequency.h
firmware/pmif/lvts-v5.h
firmware/pmif/ntc.h
firmware/pmif/once.h
firmware/pmif/observe.init
firmware/pmif/clock.init
firmware/pmif/rg500l-freq.c
firmware/pmif/rg500l-idle.c
firmware/pmif/rg500l-ntc.c
firmware/pmif/rg500l-pmif.c
firmware/pmif/rg500l-soc.c
firmware/pmif/soc.h
firmware/pmif/snapshot.h
firmware/luci_root.py
firmware/stock618.py
firmware/stockboot.py
firmware/stockmedia.py
firmware/stockmedia_sim.py
firmware/stock/media-sim.c
firmware/stockroot.py
firmware/stockrelease.py
firmware/stockinstall.py
firmware/stock/install.c
firmware/stockrollback.py
firmware/stocktrial.py
firmware/stock/trial.c
firmware/stock/confirm-running.c
firmware/stock/trial-init
firmware/stock/preinit-mount-root
firmware/stock/sysupgrade
firmware/stock/upgraded
firmware/prepare.py
firmware/resident.py
firmware/residentaccept.py
firmware/residentcell.py
firmware/residentstate.py
firmware/residentupgrade.py
firmware/residentusb.py
firmware/returnb.py
firmware/root.py
firmware/soak.py
firmware/throughput.py
firmware/split.py
firmware/stage.py
firmware/trial.py
firmware/ubi.py
firmware/ubiprobe.py
firmware/ubitrial.py
firmware/upgrade.py
firmware/upgrade_sim.py
firmware/vendor.py

firmware/files/etc/config/rg_ports
firmware/files/etc/hotplug.d/iface/90-rg-controls
firmware/files/etc/hotplug.d/power_supply/90-rg-controls
firmware/files/etc/init.d/rg-status
firmware/files/etc/init.d/rg-usb
firmware/files/etc/init.d/rg-usb-at
firmware/files/etc/rc.button/power
firmware/files/etc/rc.button/reset
firmware/files/etc/rc.button/wps
firmware/files/etc/rg-led-status
firmware/files/usr/libexec/rg-usb-at
firmware/files/usr/sbin/rg-ports
firmware/files/etc/rg500l-trial
firmware/files/etc/uci-defaults/98-rg500l
firmware/files/lib/preinit/01_rg500l_trial
firmware/files/lib/preinit/05_set_preinit_iface
firmware/files/lib/upgrade/platform.sh

firmware/full/early.py
firmware/full/inputs.py
firmware/full/install.py
firmware/full/qualification.py
firmware/full/runtime.py
firmware/full/spflash.py

firmware/nand/01_rg500l_resident
firmware/nand/abhealth.c
firmware/nand/abhealth-native.patch
firmware/nand/abvisit.c
firmware/nand/abprobe9.c
firmware/nand/abhealth.init
firmware/nand/slotio.h
firmware/nand/confirm.c
firmware/nand/mt6880-pio.patch
firmware/nand/mt6880-resident.patch
firmware/nand/mt6880-ubi.patch
firmware/nand/persistboot-model.patch
firmware/nand/persistboot-peer.patch
firmware/nand/preinit-native.patch
firmware/nand/mt6880-peer.patch
firmware/nand/01_rg500l_peer
firmware/nand/persistboot.c
firmware/nand/probe.c
firmware/nand/returnb.c
firmware/nand/ubiprobe.c

firmware/packages/luci-app-rg500l/Makefile
firmware/packages/luci-app-rg500l/files/usr/libexec/rpcd/rgslots
firmware/packages/luci-app-rg500l/files/usr/share/luci/menu.d/rg500l-slots.json
firmware/packages/luci-app-rg500l/files/usr/share/rpcd/acl.d/rgslots.json
firmware/packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/slots.js
firmware/packages/luci-app-rg500l/files/usr/share/luci/menu.d/luci-app-rg500l.json
firmware/packages/luci-app-rg500l/files/usr/share/rpcd/acl.d/rg500l-upgrade.json
firmware/packages/luci-app-rg500l/files/www/luci-static/resources/protocol/rg500l.js
firmware/packages/luci-app-rg500l/files/www/luci-static/resources/rg500l/link.js
firmware/packages/luci-app-rg500l/files/www/luci-static/resources/rg500l/metrics.js
firmware/packages/luci-app-rg500l/files/www/luci-static/resources/view/status/include/15_rg500l.js
firmware/packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/mobile.js
firmware/packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/sms.js
firmware/packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/status.js
firmware/packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/upgrade.js

firmware/packages/rg500l-modem/Makefile
firmware/packages/rg500l-modem/ril.c
firmware/packages/rg500l-modem/files/usr/libexec/rpcd/rg500l.mobile
firmware/packages/rg500l-modem/files/usr/share/rpcd/acl.d/rg500l-mobile.json
firmware/packages/rg500l-modem/files/etc/init.d/rg-history
firmware/packages/rg500l-modem/files/etc/init.d/rg-modem
firmware/packages/rg500l-modem/files/lib/netifd/proto/rg500l.sh
firmware/packages/rg500l-modem/files/usr/libexec/rg500l/history
firmware/packages/rg500l-modem/files/usr/libexec/rg500l/history.awk
firmware/packages/rg500l-modem/files/usr/libexec/rg500l/power
firmware/packages/rg500l-modem/files/usr/libexec/rg500l/sensors
firmware/packages/rg500l-modem/files/usr/libexec/rg500l/modem
firmware/packages/rg500l-modem/files/usr/libexec/rg500l/mount
firmware/packages/rg500l-modem/files/usr/libexec/rg500l/radio
firmware/packages/rg500l-modem/files/usr/libexec/rg500l/session
firmware/packages/rg500l-modem/files/usr/libexec/rpcd/rg500l
firmware/packages/rg500l-modem/files/usr/libexec/rpcd/rgstats
firmware/packages/rg500l-modem/files/usr/libexec/rpcd/rgboard
firmware/packages/rg500l-modem/files/usr/share/rpcd/acl.d/rgboard.json
firmware/packages/rg500l-modem/files/usr/share/rpcd/acl.d/rgstats.json
firmware/packages/rg500l-modem/files/usr/share/rpcd/acl.d/rg500l.json

firmware/sim/ab.py
firmware/sim/abinit.c
firmware/sim/abmedium.h
firmware/sim/cycle.py
firmware/sim/cycle.c
firmware/sim/cycle-check
firmware/sim/cycle-migrate
firmware/sim/cycle-watch
firmware/sim/cycle-cache.patch
firmware/sim/adb-check
firmware/sim/restart.py
firmware/sim/restart.c
firmware/sim/restart-check
firmware/sim/controls.py
firmware/sim/controls-check
firmware/sim/lights-check
firmware/sim/fixture.py
firmware/sim/med.c
firmware/sim/med.py
firmware/sim/flows.py
firmware/sim/flows.c
firmware/sim/flows-check
firmware/sim/ppe.py
firmware/sim/ppe.c
firmware/sim/spmi.py
firmware/sim/spmi.c
firmware/sim/spmi-init.c
firmware/sim/common.h
firmware/sim/expanded.py
firmware/sim/fullinit.c
firmware/sim/init.c
firmware/sim/medium.h
firmware/sim/migration.py
firmware/sim/persistent.c
firmware/sim/persistent.py
firmware/sim/prepare.sh
firmware/sim/replay.c
firmware/sim/replay.py
firmware/sim/test.sh

firmware/target/base-files/etc/board.d/02_network
firmware/target/config-6.18
firmware/target/mt6890.mk
firmware/target/mt6890-ppe.diff
firmware/target/mt6890-account.diff
firmware/target/mt6890-usb3.patch
firmware/target/mt6890-eint.patch
firmware/target/mt6890-restart.patch
firmware/target/ppe-api.diff
firmware/target/prepare-network.sh
firmware/target/prepare.mk
firmware/target/procd-download.patch
firmware/target/target.mk


kernel/README.md
kernel/ab256.dtsi
kernel/check_5g.py
kernel/check_ports.py
kernel/configure.sh
kernel/device
kernel/env.sh
kernel/fetch.py
kernel/image.sh
kernel/init.c
kernel/inputs.sha256
kernel/mt6890-usb.h
kernel/mt6890.dtsi
kernel/mtk.py
kernel/openwrt-snapshots.pub
kernel/pack.py
kernel/packages.sh
kernel/phy13.dtsi
kernel/controls.dtsi
kernel/modem-eint.dtsi
kernel/ports.dtsi
kernel/ports-usb3.dtsi
kernel/prepare.sh
kernel/qemu.sh
kernel/ramfs.sh
kernel/rg500l.dts
kernel/sourcekit.py
kernel/trial.py

kernel/files/dial
kernel/files/etc/config/network
kernel/files/etc/config/rg
kernel/files/etc/group
kernel/files/etc/inittab
kernel/files/etc/passwd
kernel/files/etc/rc.d/S10kernelcheck
kernel/files/forward
kernel/files/modem
kernel/files/ports
kernel/files/report
kernel/files/storage
kernel/files/usb

tests/__init__.py
tests/preloader.S
tests/normal_boot.S
tests/test_abbackup.py
tests/test_adb.py
tests/test_cycle.py
tests/test_slots.py
tests/slot_view.mjs
tests/test_rtc.py
tests/test_ramcheck.py
tests/test_usb3.py
tests/test_abhealth.py
tests/test_native.py
tests/test_ppe_report.py
tests/test_abupdate.py
tests/test_abrelease.py
tests/test_abfield.py
tests/test_abtransport.py
tests/test_abentry.py
tests/test_abaccept.py
tests/test_abservice.py
tests/test_abcycle.py
tests/test_abfactory.py
tests/test_abprobe9.py
tests/abprobe9_guest.c
tests/test_probetrial9.py
tests/test_resident9.py
tests/resident9_guest.c
tests/test_abguest.py
tests/test_abdiff.py
tests/test_abmedia.py
tests/test_abmaterial.py
tests/test_abearly.py
tests/test_abtimer.py
tests/test_abkernel.py
tests/test_abroot.py
tests/test_abbridge.py
tests/test_abinner.py
tests/test_abtxn.py
tests/test_abmanager.py
tests/test_abarchive.py
tests/abarchive_guest.c
tests/test_abexpiry.py
tests/test_abboard.py
tests/test_abio.py
tests/test_abcache.py
tests/test_abflow.py
tests/test_abseed.py
tests/test_abconfigdata.py
tests/test_abconfig.py
tests/test_abmanifest.py
tests/test_audio.py
tests/test_gnss.py
tests/test_bench.py
tests/test_boot.py
tests/test_download.py
tests/test_firmware_native.py
tests/test_mt6890_ppe.py
tests/test_foe_factory.py
tests/test_medmcu.py
tests/test_fullearly.py
tests/test_fullimage.py
tests/test_fullinit.py
tests/test_fullinputs.py
tests/test_fullspflash.py
tests/test_luci_root.py
tests/test_stock618.py
tests/test_stockboot.py
tests/test_stock_boot.py
tests/test_stockmedia.py
tests/test_stockrelease.py
tests/test_stockinstall.py
tests/stockinstall_guest.c
tests/test_stockinstall_c.py
tests/test_stockrollback.py
tests/test_stocktrial.py
tests/test_stockroot.py
tests/test_health.py
tests/test_install.py
tests/test_kernel_5g.py
tests/test_migrate.py
tests/test_modem.py
tests/test_modem_service.py
tests/test_model_runtime.py
tests/test_nand_driver.py
tests/test_nand_ubi.py
tests/test_nandprobe.py
tests/test_persistboot_init.py
tests/test_persistcheck.py
tests/test_persistent.py
tests/test_persisttrial.py
tests/test_persistusb.py
tests/test_resident.py
tests/test_residentupgrade.py
tests/test_residentusb.py
tests/test_returnb.py
tests/test_returnb_host.py
tests/test_sim_migration.py
tests/test_soak.py
tests/test_cpupolicy.py
tests/test_metrics.py
tests/test_ntc.py
tests/test_pmif.py
tests/test_pmic_adc.py
tests/test_cpupm.py
tests/test_cooling.py
tests/test_lvts.py
tests/test_mobile.py
tests/test_rgstats.py
tests/test_sensors.py
tests/test_controls.py
tests/test_ports.py
tests/test_preloader.py
tests/test_factory_preloader.py
tests/test_model_observation.py
tests/test_qualification.py
tests/test_trial.py
tests/test_dpmaif_tx.py
tests/test_dpmaif_queues.py
tests/test_ubiprobe.py
tests/test_ubiprobe_init.py
tests/test_ubitrial.py
tests/test_upgrade.py
tests/test_upgrade_sim.py
""".split()


def selected():
    names = set(TOP)
    for pattern in ("LICENSES/*", "kernel/src/**/*.c", "kernel/src/**/*.h",
                    "kernel/src/**/Makefile", "kernel/src/**/Kconfig",
                    "kernel/clock/*.c", "kernel/clock/*.h", "kernel/patches/*.patch"):
        for path in ROOT.glob(pattern):
            names.add(path.relative_to(ROOT).as_posix())
    return sorted(names)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def manifest():
    result = {}
    for name in selected():
        path = ROOT / name
        if path.resolve() != path or not path.is_file():
            raise ValueError("unsafe or missing source: " + name)
        with path.open("rb") as fp:
            if fp.read(4) == b"\x7fELF":
                raise ValueError("compiled binary in source tree: " + name)
        if path.suffix in (".pem", ".key", ".apk", ".img", ".ko", ".ubi", ".pyc"):
            raise ValueError("unexpected non-source input: " + name)
        result[name] = digest(path)
    return result


def pack(directory):
    sources = manifest()
    directory.mkdir(exist_ok=True, parents=True)
    out = directory / (NAME+'-source.tar.gz')
    tmp = out.with_name(out.name+'.tmp')
    def clean(info):
        info.uid = info.gid = 0
        info.uname = info.gname = ''
        info.mtime = 1711152000
        info.mode = 0o755 if info.mode & 0o111 else 0o644
        info.pax_headers.clear()
        return info
    with tmp.open("wb") as out_file, gzip.GzipFile(
            filename="", mode="wb", compresslevel=5, fileobj=out_file, mtime=0) as gz, \
            tarfile.open(fileobj=gz, mode="w") as archive:
        for name in sources:
            archive.add(ROOT/name, arcname=NAME+'/'+name, recursive=False, filter=clean)
    with tarfile.open(tmp,'r:gz') as archive:
        seen = {}
        for m in archive:
            name = m.name.removeprefix(NAME+'/')
            with archive.extractfile(m) as f:
                seen[name] = hashlib.file_digest(f, "sha256").hexdigest()
        if seen != sources:
            raise ValueError("source archive content mismatch")
    tmp.replace(out)
    out.with_name(out.name+'.sha256').write_text(f'{digest(out)}  {out.name}\n')
    print(f'{len(sources)} source entries verified: {out}')


if __name__ == '__main__':
    pack(ROOT/'dist')
