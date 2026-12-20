"""Check the offline clock gate without accessing the host clock or any device."""
import gzip
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, TOP, dual, upgrade
from firmware.full import inputs

CLOCK = (HERE / "pmif/clock.init").read_text()
OBSERVE = (HERE / "pmif/observe.init").read_text()


class BootClock(unittest.TestCase):
    def shell(self, directory, script):
        # Never invoke host date(1) with arguments that can set time.
        self.assertNotIn("/bin/date", script)
        return subprocess.check_output(["/bin/sh", "-ec", script], text=True, cwd=directory)

    def test_clock_policy(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            clock = CLOCK.replace("/tmp/rg500l-rtc-applied", "./applied")
            body = r'''
logger() { :; }
rg_clock_ready() { [ "$ready" = yes ]; }
sleep() { :; }
rg_clock_read() {
    if [ -f sampled ]; then echo "$sample_b"; else touch sampled; echo "$sample_a"; fi
}
date() {
    [ "$1" = -u ] || exit 90
    case "$2" in
        +%s) echo "$utc" ;;
        -s) echo "$3" >>changed ;;
        *) exit 91 ;;
    esac
}
run() {
    rm -f sampled changed
    [ ! -d applied ] || rmdir applied
    sample_a=$1 sample_b=$2 utc=$3 ready=$4
    rg_clock_compare "$5" || :
    if [ -f changed ]; then echo "set $(cat changed)"; else echo kept; fi
}
run 1797451000 1797451001 1797201930 yes boot
run 1797451000 1797451001 1797450999 yes boot
run 1797451000 1797451001 1797452000 yes boot
run 1797451000 1797451000 1797201930 yes boot
run 1797451000 1797451005 1797201930 yes boot
run 1797451000 1797450999 1797201930 yes boot
run 1997451000 1997451001 1797201930 yes boot
run 1797451000 1797451001 1797201930 no boot
run 1797451000 1797451001 1797201930 yes check
'''
            output = self.shell(tmp, clock + body).splitlines()
            self.assertEqual(output[0], "set @1797451001")
            self.assertEqual(output[1:8], ["kept"] * 7)
            self.assertIn("read-only", output[-2])
            self.assertEqual(output[-1], "kept")

    def test_rtc_source(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            path = Path(tmp)
            (path / "name").write_text("rg500l-rtc-ro 10026000.spmi:mt6330:mt6330rtc\n")
            clock = CLOCK.replace("rtc=/sys/class/rtc/rtc0", "rtc=.")
            body = '\nreadlink() { echo /sys/bus/platform/drivers/rg500l-rtc-ro; }\nrg_clock_read || echo rejected\n'
            for epoch in ("0", "1797201927", "3976214400", "1234x56789", "01797451001",
                          "1797451001"):
                (path / "since_epoch").write_text(epoch + "\n")
                result = self.shell(path, clock + body).strip()
                self.assertEqual(result, epoch if epoch == "1797451001" else "rejected")
            (path / "name").write_text("other-rtc\n")
            self.assertEqual(self.shell(path, clock + body).strip(), "rejected")

    def test_handover(self):
        # Execute both service paths against only a synthetic sysfs tree.
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            script = (OBSERVE.replace("/sys/", tmp + "/fake/").replace("/tmp/rg500l-", tmp + "/rg500l-")
                      .replace("/proc/uptime", tmp + "/uptime")
                      .replace("/usr/lib/rg500l-observe", tmp)
                      .replace("/usr/libexec/rg500l/sensors", "sensors"))
            body = r'''
observe_identity() { :; }
sha256sum() { :; }
sensors() { echo sample; }
jsonfilter() { echo 33100; }
logger() { :; }
insmod() {
    local mod
    mod=$(basename "$1" .ko | tr - _)
    mkdir "fake/module/$mod" || return 1
    echo "$mod" >> loads
    if [ "$mod" = rg500l_adc_demand ]; then
        mkdir -p fake/module/rg500l_adc_demand/parameters fake/class/rtc/rtc0
        echo Y > fake/module/rg500l_adc_demand/parameters/sample
        echo 1797451001 > fake/class/rtc/rtc0/since_epoch
    fi
}
rmmod() { echo "$1" >> unloads; }
mkdir -p fake/bus/spmi/devices/0-04 fake/module fake/devices/system/cpu/cpuidle
echo 3030 > fake/bus/spmi/devices/0-04/revision
echo rg500l-wfi > fake/devices/system/cpu/cpuidle/current_driver
echo "6.85 23.40" > uptime
prepare_rtc
[ "$(cat loads)" = rg500l_adc_demand ]
[ -f "$observe_state/rtc-ready" ]
start
[ ! -e "$observe_state/rtc-ready" ]
[ ! -e unloads ]
cat loads
'''
            self.assertEqual(self.shell(tmp, script + body).splitlines(),
                             ["rg500l_adc_demand", "rg500l_ntc", "rg500l_lvts", "rg500l_idle"])

    @unittest.skipUnless(os.environ.get("RG_RTC_LINUX") and os.environ.get("RG_CELLULAR_PACKAGE"),
                         "needs an isolated PL031 kernel and the pinned userland")
    def test_qemu_offline(self):
        linux = Path(os.environ["RG_RTC_LINUX"]).absolute()
        config = (linux / ".config").read_text().splitlines()
        self.assertIn("CONFIG_RTC_DRV_PL031=y", config)
        self.assertNotIn("CONFIG_RTC_HCTOSYS=y", config)
        self.assertNotIn("CONFIG_RTC_SYSTOHC=y", config)
        _, squash, _ = dual.components(Path(os.environ["RG_CELLULAR_PACKAGE"]))
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            folder = Path(name)
            lines = [f"dir /{d} 755 0 0" for d in ("dev", "sys", "proc", "tmp", "bin", "lib")]
            with upgrade.memory(squash) as fd:
                for p in ("bin/busybox", "lib/libc.so", "lib/libgcc_s.so.1"):
                    f = folder / Path(p).name
                    f.write_bytes(inputs._read(fd, p, 4 << 20))
                    lines.append(f"file /{p} {f} 755 0 0")
            lines += ["slink /bin/sh busybox 777 0 0", "slink /lib/ld-musl-aarch64.so.1 libc.so 777 0 0",
                      "nod /dev/console 600 0 0 c 5 1", f"file /init {folder}/init 755 0 0"]
            for app in ("mount", "poweroff", "cat", "mkdir", "touch", "readlink", "date", "sleep", "wc", "pidof"):
                lines.append(f"slink /bin/{app} busybox 777 0 0")
            # Replace only the device-specific identity checks for QEMU.
            clock = CLOCK.replace("/sys/bus/platform/drivers/rg500l-rtc-ro", "/sys/bus/amba/drivers/rtc-pl031")
            clock = clock.replace("[ \"$name\" = 'rg500l-rtc-ro 10026000.spmi:mt6330:mt6330rtc' ]",
                                  '[ "$name" != "${name#rtc-pl031 }" ]')
            clock = clock.replace("/sys/class/ubi/ubi0/mtd_num", "/tmp/mtd_num")
            init = r'''#!/bin/sh
set -eu
export PATH=/bin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
trap 'echo RG-CLOCK-STOP; poweroff -f' EXIT
mkdir -p /tmp/rg500l
touch /tmp/rg500l/management-ready
echo confirmed >/tmp/rg500l-resident-state
echo 29 >/tmp/mtd_num
cat /sys/class/rtc/rtc0/name
readlink -f /sys/class/rtc/rtc0/device/driver
''' + clock + r'''
logger() { echo "$@"; }
before=$(date -u +%s)
[ "$before" -lt 120 ]
rg_clock_compare boot
now=$(date -u +%s)
rtc=$(rg_clock_read)
[ "$now" -ge 1797487200 ] && [ "$now" -le 1797487320 ]
[ "$((rtc-now))" -le 2 ] && [ "$((rtc-now))" -ge -2 ]
if rg_clock_ready; then exit 1; fi
echo "RG-CLOCK-PASS before=$before utc=$now rtc=$rtc"
trap - EXIT
poweroff -f
'''
            (folder / "init").write_text(init)
            (folder / "list").write_text("\n".join(lines) + "\n")
            cpio = subprocess.check_output([linux / "usr/gen_init_cpio", "-t", "0", folder / "list"])
            (folder / "rd").write_bytes(gzip.compress(cpio, mtime=0))
            env = dict(os.environ)
            qemu = ["qemu-system-aarch64"]
            local = TOP / "work/qemu/usr"
            if (local / "bin/qemu-system-aarch64").is_file():
                env["LD_LIBRARY_PATH"] = str(local / "lib")
                qemu = [local / "bin/qemu-system-aarch64", "-L", local / "share/qemu"]
            result = subprocess.run([*qemu, "-no-user-config", "-nodefaults", "-nographic", "-no-reboot",
                                     "-machine", "virt,gic-version=3", "-cpu", "cortex-a55", "-m", "768",
                                     "-nic", "none", "-monitor", "none", "-serial", "stdio",
                                     "-rtc", "base=2026-12-17T06:00:00,clock=vm",
                                     "-kernel", linux / "arch/arm64/boot/Image", "-initrd", folder / "rd",
                                     "-append", "console=ttyAMA0 loglevel=4 panic=1"], env=env, timeout=45,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertIn(b"RG-CLOCK-PASS", result.stdout, result.stdout[-850:])
            print(result.stdout.split(b"RG-CLOCK-PASS")[-1][:50].strip().decode())
