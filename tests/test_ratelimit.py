"""Run target ucode and real Linux nft/tc in disposable network namespaces."""
import contextlib
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
OPENWRT = Path(os.environ.get("RG_RATE_OPENWRT", ROOT / "work/firmware/openwrt"))
TARGET = OPENWRT / "build_dir/target-aarch64_cortex-a53_musl/root-mediatek"
PACKAGE = ROOT / "firmware/packages/rg500l-ratelimit/files"
SHARED = Path(os.environ.get("RG_RATE_SHARED", ROOT / "firmware/packages/rg500l-modem/files/usr/share/ucode"))
UCI_ROOT = Path(os.environ.get("RG_RATE_UCI_ROOT", TARGET))
QEMU = ["qemu-aarch64", "-L", str(TARGET), "-E", f"LD_LIBRARY_PATH={UCI_ROOT}/lib:{TARGET}/usr/lib:{TARGET}/lib"]
CLIENT = "02:00:00:10:00:02"
SECOND = "02:00:00:10:00:03"
FW_CONF = """config defaults
 option input ACCEPT
 option output ACCEPT
 option forward ACCEPT
 option flow_offloading '1'
 option flow_offloading_hw '0'
config zone
 option name lan
 list device br-lan
 option input ACCEPT
 option output ACCEPT
 option forward ACCEPT
config zone
 option name wan
 list device ccmni2
 option input ACCEPT
 option output ACCEPT
 option forward ACCEPT
 option masq '1'
config forwarding
 option src lan
 option dest wan
config forwarding usb_wan
 option src usb
 option dest wan
 option enabled '1'
config zone
 option name usb
 list device usb0
 option input ACCEPT
 option output ACCEPT
 option forward ACCEPT
"""

def run(args, **kw):
    result = subprocess.run(list(map(str, args)), text=True, capture_output=True, timeout=20, **kw)
    if result.returncode:
        raise RuntimeError(f"{args[0]} exited {result.returncode}: {result.stderr.strip()}")
    return result

def script(path, content):
    path.write_text("#!/bin/sh\nset -e\n" + content + "\n")
    path.chmod(0o700)

def q(args):
    return shlex.join(list(map(str, args)))

def rule(mac=CLIENT, up=2000, down=4000, network="lan", days=(), start="", end=""):
    return dict(network=network, mac=mac, up_kbit=up, down_kbit=down, days=list(days), start=start, end=end)

class Consumer:
    def __init__(self, work):
        self.work = work
        self.bin = work / "bin"
        self.lib = work / "lib"
        self.conf = work / "config"
        self.run = work / "run"
        for p in (self.bin, self.lib / "rg500l", self.conf, self.run, work / "delta", work / "include"):
            p.mkdir(parents=True, exist_ok=True)
        self.cfg = self.conf / "rg_ratelimit"
        shutil.copyfile(PACKAGE / "etc/config/rg_ratelimit", self.cfg)
        (self.conf / "firewall").write_text(FW_CONF)
        (self.conf / "network").write_text("config interface 'wan'\n option proto 'rg500l'\n")
        (self.work / "bus.json").write_text(json.dumps({"wan":"ccmni2", "up":True}))
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}")
        self.uc = QEMU + [str(TARGET / "usr/bin/ucode"), "-L", str(TARGET / "usr/lib/ucode/*.so"),
                          "-L", str(SHARED / "*.uc"), "-L", str(ROOT / "firmware/packages/rg500l-modem/files/usr/share/ucode/*.uc"),
                          "-L", str(self.lib / "*.uc")]
        firewall_files = work / "fw4/root/usr/share/firewall4"
        self.helper = work / "ratelimit"
        replacements = {
            "'/tmp/rg500l/ratelimit'": repr(str(self.run)),
            "'/etc/config/rg_ratelimit'": repr(str(self.cfg)),
            "'/etc/config/firewall'": repr(str(self.conf / "firewall")),
            "'/etc/config/network'": repr(str(self.conf / "network")),
            "'/usr/share/firewall4/rg500l-ratelimit.abi'": repr(str(firewall_files / "rg500l-ratelimit.abi")),
            "'/usr/share/firewall4/rg500l-offload-check.uc'": repr(str(firewall_files / "rg500l-offload-check.uc")),
            "'/usr/libexec/rg-schedule'": repr(str(self.bin / "schedule")),
            "'/usr/libexec/rg500l/rate-qdisc'": repr(str(self.bin / "rate-qdisc")),
            "mkdir('/tmp/rg500l')": "mkdir(" + repr(str(work)) + ")",
            "import { connect } from 'ubus';": "const connect = require('fixturebus').connect;",
        }
        for src in [*sorted((PACKAGE / "usr/share/ucode/rg500l").glob("*.uc")), PACKAGE / "usr/libexec/rg500l/ratelimit"]:
            dest = self.helper if src.name == "ratelimit" else self.lib / "rg500l" / src.name
            text = src.read_text()
            for old, new in replacements.items():
                text = text.replace(old, new)
            dest.write_text(text)
        self.helper.chmod(0o700)
        (self.lib / "fixturebus.uc").write_text(r"""
const fs=require('fs');
return {connect:function(){return {
 call:function(object, method, args) {
    let data=json(fs.readfile(BUSFILE));
    if(object=='network.device') return {'br-lan':{type:'bridge','bridge-members':['r_lan','r_other']},
        r_lan:{}, r_other:{}, usb0:{}, ccmni2:{}, ccmni3:{}};
    if(object=='network.interface') return {interface:[]};
    if(object=='network.interface.wan') return {up:data.up,proto:'rg500l',l3_device:data.wan};
    if(object=='network.interface.lan') return {up:true,l3_device:'br-lan'};
    if(object=='network.interface.usb') return {up:true,l3_device:'usb0'};
    return {};
 }, disconnect:function(){}, error:function(){return null;}
}}};
""".replace("BUSFILE", repr(str(work / "bus.json"))))
        # Only netifd discovery and the cron service are fixture adapters.
        # The firewall uses its pinned, patched templates and actual nft transactions.
        script(self.bin / "schedule", 'printf "%s\\n" "$*" >' + q([work / "cron-state"]))
        fsync = shutil.which("fsync")
        if not fsync:
            script(self.bin / "fsync", "exec " + q(QEMU + [TARGET / "bin/fsync"]) + ' "$@"')
        tc = os.environ.get("RG_RATE_TC")
        if tc:
            script(self.bin / "tc", "exec " + q(QEMU + [tc]) + ' "$@"')
        else:
            script(self.bin / "tc", "exec " + q([shutil.which("tc")]) + ' "$@"')
        script(self.bin / "ucode", "exec " + q(self.uc) + ' "$@"')
        run(["cc","-std=gnu11","-Wall","-Wextra","-Werror","-O2","-o",self.bin/"rate-qdisc",PACKAGE.parent/"qdisc.c"])
        self.prepare_firewall()

    def prepare_firewall(self):
        src = next((OPENWRT / "build_dir/target-aarch64_cortex-a53_musl").glob("firewall4-*/root/usr/share"))
        base = self.work / "fw4"
        shutil.copytree(src / "firewall4", base / "root/usr/share/firewall4")
        lib = base / "root/usr/share/ucode"
        lib.mkdir(parents=True)
        shutil.copyfile(src / "ucode/fw4.uc", lib / "fw4.uc")
        (base/"root/sbin").mkdir(parents=True)
        shutil.copyfile(src.parent.parent/"sbin/fw4",base/"root/sbin/fw4")
        patch = ROOT / "firmware/target/fw4-ratelimit.patch"
        with patch.open() as stream:
            run(["patch", "--batch", "--fuzz=0", "-p1"], cwd=base, stdin=stream)
        target = self.lib / "fw4.uc"
        code = (lib / "fw4.uc").read_text().replace('require("ubus")', 'require("fixturebus")')
        code = code.replace("uci.cursor()", f"uci.cursor({str(self.conf)!r},{str(self.work/'delta')!r},'')")
        for old, new in {
            "/usr/libexec/rg500l/ratelimit": self.helper, "/etc/config/rg_ratelimit": self.cfg,
            "/etc/config/firewall": self.conf / "firewall",
            "/tmp/rg500l/ratelimit/stopped": self.run / "stopped",
            "/var/run/fw4.state": self.work / "fw.state", "/usr/sbin/nft": shutil.which("nft"),
        }.items():
            code = code.replace(old, str(new))
        target.write_text(code)
        main = base / "root/usr/share/firewall4/main.uc"
        # Keep the real reload shell, its pipeline status and includes.
        # Only absolute paths and netifd discovery move into the fixture.
        template = base / "root/usr/share/firewall4/templates/ruleset.uc"
        template.write_text(template.read_text().replace("/etc/nftables.d/",str(self.work/"include")+"/"))
        native = (base/"root/sbin/fw4").read_text()
        for old,new in {"/usr/share/firewall4/main.uc":main,
                        "/var/run/fw4.state":self.work/"fw.state",
                        "/var/run/fw4.lock":self.work/"fw.lock"}.items():
            native = native.replace(old,str(new))
        (self.bin/"fw4").write_text(native)
        (self.bin/"fw4").chmod(0o700)
        script(self.bin/"utpl","exec "+q(self.uc)+' -T "$@"')

    def call(self, method, data=None):
        p = run(self.uc + [self.helper, "call", method], env=self.env, input=json.dumps(data or {}))
        self.last_stderr = p.stderr
        try:
            return json.loads(p.stdout)
        except ValueError as e:
            raise AssertionError((p.stdout, p.stderr)) from e

    def save(self, enabled, rules, **extra):
        args = dict(enabled=enabled, rules=rules, revision=self.call("status")["revision"], confirm=True)
        return self.call("save", {**args, **extra})

    def reconcile(self):
        return run(self.uc + [self.helper, "reconcile"], env=self.env)

    def removal_hook(self, name):
        recipe=(PACKAGE.parent/"Makefile").read_text()
        body=recipe.split("define Package/rg500l-ratelimit/"+name+"\n",1)[1].split("\nendef",1)[0].replace("$$","$")
        for path,target in {
            "/usr/libexec/rg500l/ratelimit":self.uc+[self.helper],
            "/tmp/rg500l/ratelimit/reload-after-remove":[self.run/"reload-after-remove"],
            "/sbin/fw4":[self.bin/"fw4"],
            "/usr/share/firewall4/rg500l-offload-check.uc":[self.work/"fw4/root/usr/share/firewall4/rg500l-offload-check.uc"],
        }.items():
            body=body.replace(path,q(target))
        return subprocess.run(["sh","-c",body],env={**self.env,"IPKG_INSTROOT":""},text=True,capture_output=True,timeout=20)

@contextlib.contextmanager
def host():
    p = subprocess.Popen(["unshare", "--net", "sh", "-c", "echo ready; exec cat >/dev/null"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "ready"
        yield ["nsenter", "-t", str(p.pid), "-n", "--"], p.pid
    finally:
        p.stdin.close()
        p.wait(timeout=3)
        p.stdout.close()

def make_port(ns, pid, router, remote, address4, address6, mac, bridge=False, queues=1):
    run(["ip","link","add",router,"numtxqueues",queues,"numrxqueues",queues,"type","veth",
         "peer","name",remote,"numtxqueues",queues,"numrxqueues",queues])
    run(["ip","link","set",remote,"netns",pid])
    if bridge:
        run(["ip","link","set",router,"master","br-lan"])
    run(["ip","link","set",router,"up"])
    run(ns + ["ip","link","set","lo","up"])
    run(ns + ["ip","link","set",remote,"address",mac,"up"])
    run(ns + ["ip","addr","add",address4,"dev",remote])
    run(ns + ["ip","-6","addr","add",address6,"dev",remote,"nodad"])

def addr(dev, v4, v6):
    run(["ip","addr","add",v4,"dev",dev])
    run(["ip","-6","addr","add",v6,"dev",dev,"nodad"])

def recv_exact(sock, length):
    read = bytearray()
    while len(read) < length:
        b = sock.recv(min(65536,length-len(read)))
        if not b:
            raise EOFError()
        read.extend(b)
    return bytes(read)

def peer_loop():
    def session(client):
        with client:
            try:
                while True:
                    op, size = struct.unpack("!cI", recv_exact(client,5))
                    if op == b"U":
                        recv_exact(client,size)
                        client.sendall(b"K")
                    else:
                        client.sendall(b"x"*size)
            except (EOFError, OSError):
                pass
    listeners = []
    for family, a in [(socket.AF_INET,"198.51.100.2"),(socket.AF_INET6,"fd23:2::2")]:
        s = socket.socket(family,socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        s.bind((a,32231))
        s.listen()
        listeners.append(s)
    def accept(s):
        while True:
            conn,_ = s.accept()
            threading.Thread(target=session,args=(conn,),daemon=True).start()
    for s in listeners:
        threading.Thread(target=accept,args=(s,),daemon=True).start()
    print("ready", flush=True)
    sys.stdin.read()

def sender_loop():
    sockets = [socket.create_connection((address,32231),timeout=10) for address in ("198.51.100.2","fd23:2::2")]
    print("ready", flush=True)
    for line in sys.stdin:
        op, value = line.split()
        size=int(value)
        def exchange(sock):
            sock.sendall(struct.pack("!cI",op.encode(),size))
            if op == "U":
                sock.sendall(b"x"*size)
                assert recv_exact(sock,1) == b"K"
            else:
                assert len(recv_exact(sock,size)) == size
        start=time.monotonic()
        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(exchange,sockets))
        print(f"{time.monotonic()-start:.6f}", flush=True)

@contextlib.contextmanager
def endpoint(ns, mode):
    p=subprocess.Popen(ns+[sys.executable,"-B",__file__,mode],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        assert p.stdout.readline().strip()=="ready", mode
        yield p
    finally:
        p.stdin.close()
        p.wait(timeout=12)
        p.stdout.close()

def send(p, op, size):
    p.stdin.write(f"{op} {size}\n")
    p.stdin.flush()
    return float(p.stdout.readline())

def connection_flags(port):
    """Read conntrack's native status for the two existing test sockets."""
    def attributes(data):
        out = {}
        offset = 0
        while offset + 4 <= len(data):
            size, kind = struct.unpack_from("=HH",data,offset)
            if size < 4 or offset + size > len(data):
                raise ValueError("short netfilter attribute")
            out[kind & 0x3fff] = data[offset+4:offset+size]
            offset += (size+3) & ~3
        return out

    flags = {}
    with socket.socket(socket.AF_NETLINK,socket.SOCK_RAW,12) as nl:
        nl.settimeout(2)
        nl.bind((0,0))
        # NFNL_SUBSYS_CTNETLINK / IPCTNL_MSG_CT_GET, REQUEST | DUMP
        nl.sendto(struct.pack("=IHHII",20,0x101,0x301,1,0) + bytes(4),(0,0))
        while True:
            data = nl.recv(65536)
            offset = 0
            while offset + 16 <= len(data):
                size,kind,_,_,_ = struct.unpack_from("=IHHII",data,offset)
                if size < 16 or offset + size > len(data):
                    raise ValueError("short netfilter message")
                body = data[offset+16:offset+size]
                offset += (size+3) & ~3
                if kind == 3:
                    return flags
                if kind == 2:
                    err = struct.unpack_from("=i",body)[0]
                    if err: raise OSError(-err,os.strerror(-err))
                    continue
                row = attributes(body[4:])
                if 1 not in row or 3 not in row: continue
                orig = attributes(row[1])
                proto = attributes(orig.get(2,b""))
                if proto.get(1) == b"\x06" and proto.get(3) == struct.pack("!H",port):
                    flags[body[0]] = int.from_bytes(row[3],"big")

def policy_cases(lab):
    first = lab.call("status")
    assert not first["enabled"] and first["rules"] == []
    late = rule(days=[7], start="23:00", end="01:00")
    adjacent = rule(days=[1], start="01:00", end="02:00")
    assert lab.save(False,[late, adjacent])["rules"] == [late,adjacent]
    for rows in ([late,rule(days=[1],start="00:59",end="02:00")], [rule(up=-1)],
                 [rule(up="20")], [rule(up=0,down=0)], [rule(up=10000001)], [rule(mac="ff:00:00:00:00:01")],
                 [rule(days=[1,1],start="08:00",end="09:00")], [rule()]*65):
        assert lab.save(False,rows) == {"ok":False,"error":"invalid"}, rows[:1]
    assert lab.save(False,[],revision=first["revision"]) == {"ok":False,"error":"stale"}
    assert lab.save(False,[],confirm=False) == {"ok":False,"error":"invalid"}
    # A genuine global delta must be visible to an ordinary named cursor but
    # not to the production absolute-path reader or the fw4 capability gate.
    code = """import {cursor} from 'uci'; let u=cursor(ARGV[0],'/tmp/.uci','');
    if(!u.load('rg_ratelimit')||!u.set('rg_ratelimit','main','enabled','1')||!u.save('rg_ratelimit')) exit(2);
    let v=cursor(ARGV[0],'/tmp/.uci','');v.load('rg_ratelimit');print(v.get('rg_ratelimit','main','enabled'));"""
    assert run(lab.uc+["-e",code,str(lab.conf)],env=lab.env).stdout=="1"
    staged=Path("/tmp/.uci/rg_ratelimit")
    before=staged.read_bytes()
    assert lab.call("status")["enabled"] is False
    assert lab.save(False,[])["rules"]==[]
    assert staged.read_bytes()==before
    run([lab.bin/"fw4","reload"],env=lab.env)
    assert "flowtable ft" in run(["nft","list","table","inet","fw4"]).stdout
    staged.unlink()
    firewall_draft=Path("/tmp/.uci/firewall")
    stage_fw = """import {cursor} from 'uci';let u=cursor(ARGV[0],'/tmp/.uci','');
    if(!u.load('firewall')||!u.set('firewall','@defaults[0]','flow_offloading','0')||!u.save('firewall')) exit(2);"""
    run(lab.uc+["-e",stage_fw,str(lab.conf)],env=lab.env)
    untouched=firewall_draft.read_bytes()
    waiting=lab.save(True,[late])
    assert waiting["state"]=="waiting_clock" and waiting["active_count"]==0, waiting
    assert "flowtable ft" not in run(["nft","list","table","inet","fw4"]).stdout
    assert lab.save(False,[])["state"]=="disabled"
    assert "flowtable ft" in run(["nft","list","table","inet","fw4"]).stdout
    assert firewall_draft.read_bytes()==untouched
    firewall_draft.unlink()

def failure_cases(lab):
    tc=lab.bin/"tc"
    saved_tc=tc.read_text()
    marker=lab.work/"fail-one-batch"
    marker.touch()
    prefix=("#!/bin/sh\nif [ -e "+q([marker])+" ] && [ \"$1\" = -batch ] && grep -q 'dev br-lan ' \"$2\"; then\n"
            "rm -f "+q([marker])+"\nhead -n 1 \"$2\" > "+q([lab.work/"prefix.batch"])+"\n"+
            q([shutil.which("tc"),"-batch",lab.work/"prefix.batch"])+"\nexit 1\nfi\n")
    tc.write_text(prefix+saved_tc)
    qlen=Path("/sys/class/net/br-lan/tx_queue_len").read_text()
    try:
        assert lab.save(True,[rule()])=={"ok":False,"error":"apply"}, lab.last_stderr
        assert not marker.exists()
        assert not lab.call("status")["enabled"]
        for dev in ("ccmni2","br-lan"):
            assert "htb" not in run(["tc","qdisc","show","dev",dev]).stdout
        assert Path("/sys/class/net/br-lan/tx_queue_len").read_text()==qlen
    finally:
        tc.write_text(saved_tc)
    assert lab.save(True,[rule()])["state"]=="active"
    run(["tc","class","change","dev","br-lan","parent","7a02:","classid","7a02:1","htb","rate","777kbit","ceil","777kbit"])
    failed_disable = lab.save(False,[])
    assert failed_disable=={"ok":False,"error":"conflict"}, (failed_disable,lab.last_stderr)
    status=lab.call("status")
    assert status["enabled"] is False and status["state"]=="conflict",status
    remaining=json.loads(run(["tc","-j","class","show","dev","br-lan"]).stdout)
    assert remaining[0]["rate"]==777*125
    assert "htb" not in run(["tc","qdisc","show","dev","ccmni2"]).stdout
    run(["tc","qdisc","del","dev","br-lan","root","handle","7a02:"])
    lab.reconcile()
    assert lab.call("status")["state"]=="disabled"

def conflicts(lab):
    run(["tc","qdisc","add","dev","ccmni2","root","handle","55:","htb"])
    assert lab.save(True,[rule()]) == {"ok":False,"error":"conflict"}
    assert "55:" in run(["tc","qdisc","show","dev","ccmni2"]).stdout
    run(["tc","qdisc","del","dev","ccmni2","root","handle","55:"])
    run(["nft","add","table","inet","external"])
    run(["nft","add","flowtable","inet","external","kept","{","hook","ingress","priority","3;","devices","=","{","ccmni2","}",";","}"])
    assert lab.save(True,[rule()]) == {"ok":False,"error":"conflict"}
    assert "external" in run(["nft","list","flowtables"]).stdout
    run(["nft","delete","flowtable","inet","external","kept"])
    run(["nft","add","chain","inet","external","admin_mark","{","type","filter","hook","forward","priority","1;","}"])
    run(["nft","add","rule","inet","external","admin_mark","meta","priority","set","7a01:1"])
    assert lab.save(True,[rule()]) == {"ok":False,"error":"conflict"}
    assert "priority set" in run(["nft","list","table","inet","external"]).stdout
    run(["nft","delete","table","inet","external"])
    # If another writer commits during a failing apply, preserve that exact
    # file. A restore of the old byte stream here would lose the newer edit.
    original=(lab.bin/"tc").read_text()
    newer=lab.work/"newer"
    newer.write_text("config policy 'main'\n option enabled '0'\n# concurrent admin commit\n")
    marker=lab.work/"change-and-fail"
    marker.touch()
    (lab.bin/"tc").write_text("#!/bin/sh\nif [ \"$1\" = -batch ] && [ -f "+q([marker])+" ]; then\n"+
        "rm "+q([marker])+"\ncp "+q([newer,lab.cfg])+"\nexit 1\nfi\n"+original)
    try:
        assert lab.save(True,[rule()])["error"]=="apply"
        assert lab.cfg.read_bytes()==newer.read_bytes()
        assert lab.call("status")["state"]=="disabled"
    finally:
        (lab.bin/"tc").write_text(original)

def owner_tree_case(lab):
    for change in ("quantum","class-filter"):
        assert lab.save(True,[rule()])["state"]=="active"
        if change=="quantum":
            run(["tc","class","change","dev","br-lan","parent","7a02:","classid","7a02:1","htb",
                 "rate","4000kbit","ceil","4000kbit","quantum","4321"])
        else:
            run(["tc","filter","add","dev","br-lan","parent","7a02:1","protocol","ip","pref","339",
                 "flower","skip_hw","ip_proto","tcp","action","pass"])
        result=lab.save(False,[])
        assert result=={"ok":False,"error":"conflict"},(result,lab.last_stderr)
        if change=="quantum":
            classes=json.loads(run(["tc","-d","-j","class","show","dev","br-lan"]).stdout)
            assert any(c["handle"]=="7a02:1" and c["quantum"]==4321 for c in classes)
        else:
            filters=json.loads(run(["tc","-d","-j","filter","show","dev","br-lan","parent","7a02:1"]).stdout)
            assert any(f.get("pref")==339 and f.get("options",{}).get("keys",{}).get("ip_proto")=="tcp" for f in filters), filters
        run(["tc","qdisc","del","dev","br-lan","root","handle","7a02:"])
        lab.reconcile()

def fw4_failure_case(lab):
    enabled=lab.save(True,[rule()])
    assert enabled.get("state")=="active",(enabled,lab.last_stderr)
    lab.cfg.write_text(lab.cfg.read_text().replace("option enabled '1'","option enabled '0'"))
    real=shutil.which("nft")
    script(lab.bin/"nft",'if [ "$1" = -f ]; then cat >/dev/null; exit 42; fi\nexec '+q([real])+' "$@"')
    failure=subprocess.run(lab.uc+[lab.helper,"reconcile"],env=lab.env,text=True,capture_output=True,timeout=15)
    assert failure.returncode!=0 and json.loads(failure.stdout)["error"]=="apply", (failure.stdout,failure.stderr)
    assert json.loads((lab.run/"owned.json").read_text())["masked"]
    assert "flowtable ft" not in run(["nft","list","table","inet","fw4"]).stdout
    (lab.bin/"nft").unlink()
    fw4=lab.bin/"fw4"
    original=fw4.read_text()
    script(fw4,"exit 0")
    pretend=subprocess.run(lab.uc+[lab.helper,"reconcile"],env=lab.env,text=True,capture_output=True,timeout=15)
    assert pretend.returncode!=0 and json.loads((lab.run/"owned.json").read_text())["masked"],pretend.stdout
    fw4.write_text(original)
    run([fw4,"reload"],env={**lab.env,"RG500L_RATE_COMMITTED":"1"})
    rules=json.loads(run(["nft","-j","-a","list","chain","inet","fw4","forward"]).stdout)["nftables"]
    handle=next(r["rule"]["handle"] for r in rules if any(e.get("flow",{}).get("flowtable")=="@ft" for e in r.get("rule",{}).get("expr",[])))
    run(["nft","delete","rule","inet","fw4","forward","handle",str(handle)])
    script(fw4,"exit 0")
    missing=lab.removal_hook("prerm")
    marker=lab.run/"reload-after-remove"
    assert missing.returncode and marker.is_file() and json.loads((lab.run/"owned.json").read_text())["masked"],missing
    # The package may already have disappeared when post-deinstall runs.
    # The fw4-owned checker still detects the missing TCP/UDP admission rule.
    lab.helper.rename(lab.work/"removed-helper")
    assert lab.removal_hook("postrm").returncode and marker.is_file()
    fw4.write_text(original)
    post=lab.removal_hook("postrm")
    assert post.returncode==0 and not marker.exists(),(post.stdout,post.stderr)
    actual=run(["nft","list","table","inet","fw4"]).stdout
    assert "flowtable ft" in actual and "@ft" in actual

def cold_stop_case(lab, scenario):
    admin_off = scenario == "cold-stop-default"
    retry = scenario == "cold-stop-retry"
    bad = ("config policy 'main'\n option enabled '1'\nconfig rule 'bad'\n"
           " option network 'lan'\n option mac 'invalid-mac'\n option up_kbit '2000'\n option down_kbit '0'\n")
    lab.cfg.write_text(bad)
    firewall = lab.conf/"firewall"
    if admin_off:
        firewall.write_text(FW_CONF.replace(" option flow_offloading '1'\n", ""))
    saved_firewall = firewall.read_bytes()
    fw4 = lab.bin/"fw4"
    run([fw4,"start"],env=lab.env)
    ledger, pending = lab.run/"owned.json", lab.run/"reload-after-remove"
    def admission():
        rules = run(["nft","list","table","inet","fw4"]).stdout
        return "flowtable ft {" in rules, "@ft" in rules
    assert admission() == (False,False)
    assert lab.call("status") == {"ok":False,"error":"invalid"} and not ledger.exists()
    run(["nft","add","table","inet","kept"])
    run(["nft","add","chain","inet","kept","admin"])
    run(["tc","qdisc","add","dev","usb0","root","handle","55:","htb"])
    foreign_nft = ["nft","-j","-s","list","table","inet","kept"]
    foreign_tc = ["tc","-d","-j","qdisc","show","dev","usb0"]
    before = [run(cmd).stdout for cmd in (foreign_nft,foreign_tc)]
    reloads, pretend = lab.work/"reloads", lab.work/"pretend-reload"
    reloads.touch()
    native = fw4.rename(lab.bin/"fw4-native")
    script(fw4,'if [ "$1" = reload ]; then\n echo reload >> '+q([reloads])+
           '\n if [ -e '+q([pretend])+' ]; then exit 0; fi\nfi\nexec '+q([native])+' "$@"')
    hook = "prerm"
    if retry:
        start = subprocess.run(lab.uc+[lab.helper,"start"],env=lab.env,text=True,capture_output=True,timeout=15)
        assert start.returncode and json.loads(start.stdout)["error"]=="invalid"
        assert not json.loads(ledger.read_text())["masked"] and not pending.exists()
        pretend.touch()
        assert lab.removal_hook("prerm").returncode and pending.is_file()
        assert (lab.run/"stopped").is_file() and admission()==(False,False)
        lab.helper.rename(lab.work/"removed-helper")
        hook = "postrm"
        assert lab.removal_hook(hook).returncode and pending.is_file()
        pretend.unlink()
    result = lab.removal_hook(hook)
    assert result.returncode==0 and not pending.exists(),(result.stdout,result.stderr)
    assert (lab.run/"stopped").is_file() and admission()==(not admin_off,not admin_off)
    expected = 3 if retry else 0 if admin_off else 1
    assert reloads.read_text().splitlines()==["reload"]*expected
    assert lab.removal_hook(hook).returncode==0
    assert reloads.read_text().splitlines()==["reload"]*expected
    assert [run(cmd).stdout for cmd in (foreign_nft,foreign_tc)]==before
    assert lab.cfg.read_text()==bad and firewall.read_bytes()==saved_firewall
    print(f"{scenario}: native_reloads={expected} repeat_reloads=0 foreign_objects_preserved=true")

def invalid_stop_case(lab):
    qlen=Path("/sys/class/net/br-lan/tx_queue_len").read_text()
    assert lab.save(True,[rule()])["state"]=="active"
    bad=lab.cfg.read_text().replace(CLIENT,"invalid-mac")
    lab.cfg.write_text(bad)
    assert lab.call("status")=={"ok":False,"error":"invalid"}
    stopped=lab.removal_hook("prerm")
    assert stopped.returncode==0,(stopped.stdout,stopped.stderr)
    for dev in ("br-lan","ccmni2"): assert "htb" not in run(["tc","qdisc","show","dev",dev]).stdout
    assert "rg500l_ratelimit" not in run(["nft","list","tables"]).stdout
    assert "flowtable ft" in run(["nft","list","table","inet","fw4"]).stdout
    assert (lab.work/"cron-state").read_text().strip()=="cron rate 0"
    assert lab.cfg.read_text()==bad
    assert Path("/sys/class/net/br-lan/tx_queue_len").read_text()==qlen
    assert json.loads(lab.reconcile().stdout)["state"]=="disabled"

def reconcile_failure_case(lab):
    tc=lab.bin/"tc"
    original=tc.read_text()
    marker=lab.work/"stop-second-port"
    lines="#!/bin/sh\nif [ \"$1\" = -batch ] && [ -e "+q([marker])+" ] && grep -q 'class add dev br-lan' \"$2\"; then\n"
    lines+="rm "+q([marker])+"\nhead -n 1 \"$2\" > "+q([lab.work/"partial"])+ "\n"
    lines+=q([shutil.which("tc"),"-batch",lab.work/"partial"])+"\nexit 1\nfi\n"
    tc.write_text(lines+original)
    qlen={d:Path("/sys/class/net",d,"tx_queue_len").read_text() for d in ("ccmni2","br-lan")}
    # Commit a policy outside RPC. A normal reconcile owns all mutations.
    assert lab.save(False,[rule()])["state"]=="disabled"
    lab.cfg.write_text(lab.cfg.read_text().replace("option enabled '0'","option enabled '1'"))
    desired=lab.cfg.read_bytes()
    marker.touch()
    def fail_tick():
        p=subprocess.run(lab.uc+[lab.helper,"reconcile"],env=lab.env,text=True,capture_output=True,timeout=20)
        assert p.returncode and json.loads(p.stdout)["error"]=="apply",(p.stdout,p.stderr)
        assert not marker.exists()
    fail_tick()
    assert lab.cfg.read_bytes()==desired
    assert json.loads((lab.run/"owned.json").read_text())["links"] == {}
    for d in qlen:
        assert "htb" not in run(["tc","qdisc","show","dev",d]).stdout
        assert Path("/sys/class/net",d,"tx_queue_len").read_text()==qlen[d]
    assert "rg500l_ratelimit" not in run(["nft","list","tables"]).stdout
    assert lab.call("status")["active_count"]==0

    assert lab.save(True,[rule(up=2000,down=0)])["state"]=="active"
    assert json.loads(run(["tc","-j","class","show","dev","ccmni2"]).stdout)[0]["rate"]==250000
    old=lab.cfg.read_text()
    lab.cfg.write_text(old.replace("up_kbit '2000'","up_kbit '3000'").replace("down_kbit '0'","down_kbit '4000'"))
    marker.touch()
    fail_tick()
    assert json.loads(run(["tc","-j","class","show","dev","ccmni2"]).stdout)[0]["rate"]==250000
    assert "htb" not in run(["tc","qdisc","show","dev","br-lan"]).stdout
    assert "7a01:1" in run(["nft","list","table","inet","rg500l_ratelimit"]).stdout
    state=lab.call("status")
    assert state["state"]=="error" and state["active_count"]==1,state
    assert (lab.work/"cron-state").read_text().strip()=="cron rate 1"
    # The kernel may install the root just before the daemon records its
    # first snapshot. Interrupt there, then change the WAN and rename the
    # surviving edge. The next request must release both old generations.
    pidfile=lab.work/"daemon.pid"
    launcher=lab.work/"save-pid"
    script(launcher,'echo "$$" > '+q([pidfile])+'\nexec "$@"')
    tc.write_text('#!/bin/sh\nif [ "$1 $2 $3 $4" = "qdisc add dev br-lan" ]; then\n'+
                  q([shutil.which("tc")])+' "$@" || exit $?\nkill -KILL "$(cat '+q([pidfile])+')"\nexit 0\nfi\n'+original)
    interrupted=subprocess.run([launcher,*lab.uc,lab.helper,"reconcile"],env=lab.env,capture_output=True,timeout=20)
    assert interrupted.returncode==-9,interrupted
    assert "7a02:" in run(["tc","qdisc","show","dev","br-lan"]).stdout
    assert json.loads(run(["tc","-j","class","show","dev","ccmni2"]).stdout)[0]["rate"]==375000
    tc.write_text(original)
    run(["ip","link","set","dev","br-lan","down"])
    run(["ip","link","set","dev","br-lan","name","oldedge"])
    run(["ip","link","set","dev","oldedge","up"])
    (lab.work/"bus.json").write_text(json.dumps({"wan":None,"up":False}))
    res=lab.save(True,[rule()])
    assert res["state"]=="waiting_wan" and res["active_count"]==0,(res,lab.last_stderr)
    for dev in ("oldedge","ccmni2"):
        assert "htb" not in run(["tc","qdisc","show","dev",dev]).stdout
        before="br-lan" if dev=="oldedge" else dev
        assert Path("/sys/class/net",dev,"tx_queue_len").read_text()==qlen[before]
    assert "rg500l_ratelimit" not in run(["nft","list","tables"]).stdout
    run(["ip","link","set","dev","oldedge","down"])
    run(["ip","link","set","dev","oldedge","name","br-lan"])
    run(["ip","link","set","dev","br-lan","up"])
    assert lab.save(False,[])["state"]=="disabled"
    print("external_reconcile second_port_failure new_policy_unwound=true previous_rate_restored=2000kbit interrupted_rebind_clean=true")

def rebind_cases(lab):
    usb_rule=rule(network="usb")
    assert lab.save(True,[usb_rule])["state"]=="active"
    run(["ip","link","add","ccmni3","numtxqueues","2","type","dummy"])
    run(["ip","link","set","ccmni3","up"])
    bus=lab.work/"bus.json"
    bus.write_text(json.dumps({"wan":"ccmni3","up":True}))
    lab.reconcile()
    assert "7a01:" in run(["tc","qdisc","show","dev","ccmni3"]).stdout
    assert "htb" not in run(["tc","qdisc","show","dev","ccmni2"]).stdout
    assert "indev ccmni3" in run(["tc","filter","show","dev","usb0","parent","7a02:"]).stdout
    run(["ip","link","del","usb0"])
    run(["ip","link","add","usb0","type","dummy"])
    run(["ip","link","set","usb0","up"])
    lab.reconcile()
    assert "7a02:" in run(["tc","qdisc","show","dev","usb0"]).stdout
    bus.write_text(json.dumps({"wan":None,"up":False}))
    lab.reconcile()
    assert lab.call("status")["state"]=="waiting_wan"
    assert "htb" not in run(["tc","qdisc","show","dev","usb0"]).stdout
    bus.write_text(json.dumps({"wan":"ccmni2","up":True}))
    assert lab.save(False,[])["state"]=="disabled"

def ns_case(work, scenario):
    isolated_tmp=work/"private-tmp"
    (isolated_tmp/".uci").mkdir(parents=True)
    run(["mount","--bind",isolated_tmp,"/tmp"])
    if (TARGET/"tmp").is_dir():
        run(["mount","--bind",isolated_tmp,TARGET/"tmp"])
    run(["mount","-t","sysfs","sysfs","/sys"])
    run(["ip","link","set","lo","up"])
    run(["ip","link","add","br-lan","type","bridge"])
    run(["ip","link","set","br-lan","up"])
    run(["ip","link","add","usb0","type","dummy"])
    run(["ip","link","set","usb0","up"])
    run(["sysctl","-qw","net.ipv4.ip_forward=1","net.ipv6.conf.all.forwarding=1"])
    lab=Consumer(work)
    with host() as (client,cp), host() as (server,sp), host() as (other,op):
        make_port(client,cp,"r_lan","cl0","192.0.2.2/24","fd23:1::cafe/64",CLIENT,True)
        make_port(other,op,"r_other","ctl0","192.0.2.3/24","fd23:1::3/64",SECOND,True)
        make_port(server,sp,"ccmni2","isp0","198.51.100.2/24","fd23:2::2/64","02:00:00:20:00:02",queues=2)
        addr("br-lan","192.0.2.1/24","fd23:1::1/64")
        addr("ccmni2","198.51.100.1/24","fd23:2::1/64")
        for ns in (client,other):
            run(ns+["ip","route","add","default","via","192.0.2.1"])
            run(ns+["ip","-6","route","add","default","via","fd23:1::1"])
        run(server+["ip","-6","route","add","fd23:1::/64","via","fd23:2::1"])
        if scenario in ("cold-stop","cold-stop-default","cold-stop-retry"):
            cold_stop_case(lab,scenario)
            return
        run([lab.bin/"fw4","start"],env=lab.env)
        review = {"owner-tree":owner_tree_case, "fw4-failure":fw4_failure_case, "invalid-stop":invalid_stop_case,
                  "reconcile-error":reconcile_failure_case}
        if scenario in review:
            review[scenario](lab)
            return
        if scenario == "policy":
            policy_cases(lab)
            return
        if scenario == "rollback":
            failure_cases(lab)
            return
        if scenario == "rebind":
            rebind_cases(lab)
            return
        if scenario == "conflicts":
            conflicts(lab)
            return
        if scenario == "disable":
            assert lab.save(True,[rule()])["state"] == "active"
            (lab.conf/"firewall").write_text(FW_CONF.replace("option flow_offloading '1'", "option flow_offloading '0'"))
            off = lab.save(False,[rule()])
            assert off.get("state") == "disabled", (off,lab.last_stderr)
            return
        assert any("flowtable" in r for r in json.loads(run(["nft","-j","list","flowtables"]).stdout)["nftables"])
        assert lab.call("status")["state"] == "disabled"
        base=(lab.conf/"firewall").read_bytes()
        with endpoint(server,"peer"), endpoint(client,"sender") as traffic:
            families = {socket.AF_INET,socket.AF_INET6}
            for _ in range(4):
                send(traffic,"U",16384)
                send(traffic,"D",16384)
                before = connection_flags(32231)
                if set(before) == families and all(f & (1 << 14) for f in before.values()): break
            assert set(before) == families and all(f & (1 << 14) for f in before.values()), before
            active=lab.save(True,[rule()])
            assert active.get("state")=="active" and active["active_count"]==1, (active,lab.last_stderr)
            assert not any("flowtable" in r for r in json.loads(run(["nft","-j","list","flowtables"]).stdout)["nftables"])
            after = connection_flags(32231)
            assert set(after) == families and all(not(f & (1 << 14)) for f in after.values()), after
            print("existing_conntrack_offload v4=1->0 v6=1->0")
            assert len(list(Path("/sys/class/net/ccmni2/queues").glob("tx-*"))) == 2
            # Select each virtual TX queue explicitly. The same HTB leaf must
            # count both address families while sharing the single aggregate cap.
            run(["tc","qdisc","add","dev","ccmni2","clsact"])
            for family,txq in [("ip",0),("ipv6",1)]:
                run(["tc","filter","add","dev","ccmni2","egress","protocol",family,"pref",10+txq,
                     "matchall","action","skbedit","queue_mapping",txq])
            try:
                byte_count=256*1024
                uplink=send(traffic,"U",byte_count)
                downlink=send(traffic,"D",byte_count)
                expected_up=2*byte_count*8/2000000
                expected_down=2*byte_count*8/4000000
                assert 0.78*expected_up <= uplink < 2.1*expected_up, uplink
                assert 0.75*expected_down <= downlink < 2.2*expected_down, downlink
                counters=run(["tc","-s","filter","show","dev","ccmni2","egress"]).stdout
                import re
                action_packets=[int(v) for v in re.findall(r"Sent \d+ bytes (\d+) pkt",counters)]
                assert len(action_packets)==2 and min(action_packets)>0, counters
                print(f"existing_dual_stack_tcp upload_s={uplink} download_s={downlink} tx_queue_packets={action_packets}")
            finally:
                run(["tc","qdisc","del","dev","ccmni2","clsact"])
            with endpoint(other,"sender") as unlimited:
                free_up = send(unlimited,"U",byte_count)
                free_down = send(unlimited,"D",byte_count)
                assert free_up < uplink * 0.55 and free_down < downlink * 0.65, (free_up,free_down)
            lab.reconcile()
            assert lab.call("status")["active_count"] == 1
            print(f"unmatched_client upload_s={free_up} download_s={free_down}")
            # Administration on another part of the firewall must survive.
            (lab.conf/"firewall").write_text(FW_CONF.replace("option flow_offloading '1'", "option flow_offloading '0'"))
            off=lab.save(False,[rule()])
            assert off.get("state")=="disabled", (off,lab.last_stderr)
            assert not any("flowtable" in r for r in json.loads(run(["nft","-j","list","flowtables"]).stdout)["nftables"])
            assert "flow_offloading '0'" in (lab.conf/"firewall").read_text()
            assert send(traffic,"U",32768) < 1
        (lab.conf/"firewall").write_bytes(base)

class Rate(unittest.TestCase):
    def namespace(self, scenario):
        tmp_root=Path(os.environ.get("RG_RATE_TMP",ROOT/"work"))
        tmp_root.mkdir(exist_ok=True,parents=True)
        with tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            p=subprocess.run(["unshare","--map-root-user","--mount","--net","--propagation","private",
                              sys.executable,"-B",__file__,"namespace",tmp,scenario], text=True,capture_output=True,timeout=115)
            self.assertEqual(p.returncode,0,p.stdout+p.stderr)
            if p.stdout.strip():
                print(p.stdout.strip())

    def test_isolated_forwarding(self): self.namespace("traffic")
    def test_config_and_committed_drafts(self): self.namespace("policy")
    def test_partial_rollback_and_admin_ownership(self): self.namespace("rollback")
    def test_rebind_and_usb_reenumeration(self): self.namespace("rebind")
    def test_disable_after_firewall_change(self): self.namespace("disable")
    def test_quantum_and_class_filters_remain_owned_by_admin(self): self.namespace("owner-tree")
    def test_fw4_exit_and_kernel_admission_readback(self): self.namespace("fw4-failure")
    def test_invalid_policy_still_stops_and_restores(self): self.namespace("invalid-stop")
    def test_cold_stop_uses_committed_native_intent(self):
        for case in ("cold-stop","cold-stop-default"):
            with self.subTest(case=case): self.namespace(case)
    def test_cold_stop_retries_failed_restoration(self): self.namespace("cold-stop-retry")
    def test_reconcile_unwinds_two_port_transition(self): self.namespace("reconcile-error")
    def test_foreign_resources_and_intervening_commit(self): self.namespace("conflicts")

if __name__=="__main__":
    if sys.argv[1:2]==["peer"]: peer_loop()
    elif sys.argv[1:2]==["sender"]: sender_loop()
    elif sys.argv[1:2]==["namespace"]: ns_case(Path(sys.argv[2]),sys.argv[3])
    else: unittest.main()
