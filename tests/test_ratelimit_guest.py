"""Boot the selected kernel and target traffic-control tools in an isolated guest."""
import gzip
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

# Run the package's real acquisition, release and reacquisition algorithms against
# both a single hardware TX queue and two TX queues under an implicit mq root.
DEFAULT_QUEUE_TEST = r"""
'use strict';
import * as fs from 'fs';
import { identity, preflight, queues, releaseQueues, renamed } from 'rg500l.ratequeue';
import { defaultsOf, identicalDefaults } from 'rg500l.ratedefault';
import { checked, command } from 'rg500l.rateio';

let devices=filter(fs.lsdir('/sys/class/net'), dev => dev != 'lo');
if (length(devices)!=2) die('missing isolated network devices');
let plans={}, original={}, owned={}, restored={}, topologies={};
function record() {}
function acquire() {
    preflight(owned,plans,restored);
    queues(owned,plans,record,restored);
}
function release() {
    if (releaseQueues(owned,record,restored) || length(keys(owned))) die('release failed');
}
for (let dev in devices) {
    checked(['ip','link','set','dev',dev,'up']);
    let plan={dev,idx:identity(dev).idx,up:true,wan:dev,clients:[{minor:1,mac:'02:00:00:00:00:01',rate:2000}]};
    plans[dev]=plan;
    let originalTree=defaultsOf(plan);
    original[dev]=originalTree;
    topologies[originalTree.root.kind]=dev;
    for (let pos,q in originalTree) {
        if (q.handle || (q.kind!='fq_codel' && !(pos=='root' && q.kind=='mq')))
            die('unexpected implicit baseline '+sprintf('%J',originalTree));
    }
}
if (!topologies.fq_codel || !topologies.mq || length(keys(original[topologies.mq]))!=3)
    die('expected single and dual TX queue baselines');
acquire();
let sysctl='/proc/sys/net/core/default_qdisc';
if (!fs.writefile(sysctl,'fq\n') || trim(fs.readfile(sysctl))!='fq') die('guest default change failed');
for (let cycle in [1,2]) {
    release();
    for (let dev,p in plans) {
        let got=defaultsOf(p), before=original[dev];
        if (length(keys(got))!=length(keys(before))) die('lost default leaves');
        for (let pos,q in before) {
            let actual=got[pos];
            if (!actual || actual.kind!=q.kind || actual.type!==q.type ||
                actual.options!==q.options || !actual.handle) die('default options or topology changed on '+dev+' '+pos);
        }
        if (trim(fs.readfile(sysctl))!='fq') die('global default was overwritten');
        printf('restored cycle=%d topology=%s options=identical queues=%d\n',cycle,got.root.kind,length(keys(got)));
    }
    if (cycle==1) {
        let dev=topologies.fq_codel, name='moved';
        checked(['ip','link','set','dev',dev,'down']);
        checked(['ip','link','set','dev',dev,'name',name]);
        checked(['ip','link','set','dev',name,'up']);
        topologies.fq_codel=name;
        plans[name]={...plans[dev],dev:name,wan:name};
        original[name]=original[dev];
        delete plans[dev]; delete original[dev];
        renamed(owned,record,restored);
        acquire();
    }
}
let single=topologies.fq_codel, p=plans[single], handle=defaultsOf(p).root.handle;
checked(['tc','qdisc','change','dev',single,'root','handle',sprintf('%x:',handle>>16),'fq_codel','limit','321']);
let admin=defaultsOf(p), refused=false;
try { preflight(owned,plans,restored); } catch { refused=true; }
if (!refused || !identicalDefaults(admin,defaultsOf(p))) die('administrator options lost');
// An explicit admin replacement must also survive a competing exclusive replay.
checked(['tc','qdisc','replace','dev',single,'root','handle','55:','fq']);
admin=defaultsOf(p);
let captured=original[single].root;
let attempt=command(['/usr/libexec/rg500l/rate-qdisc','restore',single,''+p.idx,''+captured.parent,
                     '2147352576',captured.kind,''+captured.type,captured.options]);
if (!attempt.rc || !identicalDefaults(admin,defaultsOf(p))) die('overwrote administrator root');
print('RATE-DEFAULT-PASS\n');
"""

@unittest.skipUnless(os.environ.get("RG_RATE_GUEST_LINUX"), "requires the matching candidate kernel and packaged tc")
class TargetKernel(unittest.TestCase):
    def test_native_htb_flower(self):
        self.guest(defaults=False)

    @unittest.skipUnless(os.environ.get("RG_RATE_GUEST_FIXTURE"), "requires the test-only fq module and target rate-qdisc")
    def test_kernel_default_change_and_reenable(self):
        self.guest(defaults=True)

    def guest(self, defaults):
        linux = Path(os.environ["RG_RATE_GUEST_LINUX"])
        openwrt = Path(os.environ.get("RG_RATE_OPENWRT", ROOT/"work/firmware/openwrt"))
        target = openwrt/"build_dir/target-aarch64_cortex-a53_musl/root-mediatek"
        tool = Path(os.environ["RG_RATE_GUEST_TC"])
        cpio = Path(os.environ["RG_RATE_CPIO"])
        work = Path(os.environ.get("RG_RATE_TMP", ROOT/"work"))
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as folder:
            tmp = Path(folder)
            files = {"/bin/busybox":target/"bin/busybox", "/sbin/tc":tool,
                     "/sbin/ip":target/"usr/libexec/ip-full", "/sbin/kmodloader":target/"sbin/kmodloader"}
            if defaults:
                fixture = Path(os.environ["RG_RATE_GUEST_FIXTURE"])
                package = ROOT/"firmware/packages/rg500l-ratelimit/files/usr/share/ucode/rg500l"
                files.update({"/bin/ucode":target/"usr/bin/ucode", "/usr/lib/ucode/fs.so":target/"usr/lib/ucode/fs.so",
                              "/usr/libexec/rg500l/rate-qdisc":fixture/"rate-qdisc"})
            libs = set()
            def addlibs(path):
                data = subprocess.check_output(["readelf","-d",path], text=True)
                for name in re.findall(r"\(NEEDED\).*?\[([^]]+)\]",data):
                    if name in libs: continue
                    libs.add(name)
                    for parent in ("lib","usr/lib"):
                        src = target/parent/name
                        if not src.is_file(): continue
                        src = src.resolve()
                        files["/lib/"+name] = src
                        addlibs(src)
                        break
                    else: self.fail("Missing target library "+name)
            for src in list(files.values()): addlibs(src)
            module_dir = Path(os.environ["RG_RATE_GUEST_KMOD_DIR"])
            for name in ["sch_htb","cls_flower"]:
                files["/lib/modules/6.18.67/"+name+".ko"] = module_dir/(name+".ko")
            if defaults:
                files["/lib/modules/6.18.67/sch_fq.ko"] = fixture/"sch_fq.ko"
                for name in ("rateio","ratequeue","ratedefault"):
                    files["/usr/share/ucode/rg500l/"+name+".uc"] = package/(name+".uc")
                probe=tmp/"defaults.uc"
                probe.write_text(DEFAULT_QUEUE_TEST)
                files["/defaults.uc"]=probe
            directories={"dev","proc","sys","tmp"}
            for dest in files:
                directories.update(str(p).lstrip("/") for p in Path(dest).parents if p!=Path("/"))
            lines = [f"dir /{name} 755 0 0" for name in sorted(directories)]
            for dest,src in files.items():
                self.assertTrue(src.is_file(),src)
                lines.append(f"file {dest} {src} 755 0 0")
            lines.extend(["nod /dev/console 600 0 0 c 5 1","slink /lib/ld-musl-aarch64.so.1 libc.so 777 0 0",
                          "slink /sbin/insmod kmodloader 777 0 0"])
            for name in ["sh","cat","grep","mount","poweroff","uname","mkdir","timeout"]:
                lines.append(f"slink /bin/{name} busybox 777 0 0")
            init = tmp/"init"
            boot="""#!/bin/sh
set -eu
export PATH=/sbin:/bin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
trap 'echo RATE-GUEST-STOP; poweroff -f' EXIT
test "$(uname -r)" = 6.18.67
insmod /lib/modules/6.18.67/sch_htb.ko
insmod /lib/modules/6.18.67/cls_flower.ko
grep '^sch_htb ' /proc/modules
grep '^cls_flower ' /proc/modules
"""
            if defaults:
                boot+="""insmod /lib/modules/6.18.67/sch_fq.ko
mkdir -p /tmp/rg500l/ratelimit
ucode -L '/usr/lib/ucode/*.so' -L '/usr/share/ucode/*.uc' /defaults.uc
"""
            else:
                boot+="""
ip link set dev lo up
tc qdisc add dev lo root handle 7a02: htb default 0
tc class add dev lo parent 7a02: classid 7a02:1 htb rate 2000kbit ceil 2000kbit
tc filter add dev lo parent 7a02: protocol ipv6 pref 101 flower skip_hw indev lo dst_mac 02:00:00:00:00:02 classid 7a02:1
tc -j class show dev lo
tc -j filter show dev lo parent 7a02:
tc qdisc del dev lo root handle 7a02:
tc -j qdisc show dev lo
echo RATE-GUEST-PASS
"""
            init.write_text(boot+"trap - EXIT\npoweroff -f\n")
            lines.append(f"file /init {init} 755 0 0")
            listing = tmp/"list"
            listing.write_text("\n".join(lines)+"\n")
            rd = tmp/"rd"
            rd.write_bytes(gzip.compress(subprocess.check_output([cpio,"-t","0",listing]),mtime=0))
            local = Path(os.environ.get("RG_RATE_QEMU",ROOT/"work/qemu/usr"))
            env = dict(os.environ)
            if (local/"bin/qemu-system-aarch64").is_file():
                env["LD_LIBRARY_PATH"]=str(local/"lib")
                qemu=[local/"bin/qemu-system-aarch64","-L",local/"share/qemu"]
            else:
                qemu=["qemu-system-aarch64"]
            network=["-nic","none"]
            if defaults:
                # The fresh namespace contains only loopback and QEMU's two tap
                # endpoints. Nothing is bridged, addressed or routed to the host.
                qemu=["unshare","--map-root-user","--net",*qemu]
                network=[]
                for name,queues in [("single",1),("multi",2)]:
                    network+=["-netdev",f"tap,id={name},ifname={name},queues={queues},script=no,downscript=no,vhost=off",
                              "-device",f"virtio-net-device,netdev={name},mq={'on' if queues==2 else 'off'}"]
            proc = subprocess.run([*qemu,"-no-user-config","-nodefaults","-nographic","-no-reboot",
                                   "-machine","virt,gic-version=3","-cpu","cortex-a55","-smp","2","-m","768",
                                   *network,"-monitor","none","-serial","stdio","-kernel",linux/"arch/arm64/boot/Image",
                                   "-initrd",rd,"-append","rdinit=/init console=ttyAMA0 loglevel=4 panic=1"],
                                  env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=45)
            out=proc.stdout.decode(errors="replace").replace("\r","")
            if defaults:
                self.assertIn("RATE-DEFAULT-PASS",out,out[-4500:])
                print("\n".join(line for line in out.splitlines() if line.startswith(("restored cycle=","RATE-DEFAULT-PASS"))))
                return
            self.assertIn("RATE-GUEST-PASS",out,out[-2500:])
            self.assertRegex(out,r'"rate"\s*:\s*250000')
            self.assertRegex(out,r'"dst_mac"\s*:\s*"02:00:00:00:00:02"')
            self.assertIn('"ipv6"',out)
            print("\n".join(line for line in out.splitlines() if line.startswith(("sch_htb ","cls_flower ","[","RATE-GUEST-PASS")))[-1700:])

if __name__ == "__main__": unittest.main()
