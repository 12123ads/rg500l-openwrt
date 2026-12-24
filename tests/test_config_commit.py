"""Deterministic old-inode waits, commit errors and the real rate save/recover consumers."""
import hashlib
import json
import os
from pathlib import Path
import select
import shlex
import subprocess
import sys
import tempfile
import unittest

from test_ratelimit import Consumer, OPENWRT, ROOT, TARGET, UCI_ROOT, QEMU, rule, run

class Pipe:
    def __init__(self,path):
        self.path=path
        os.mkfifo(path,0o600)
        self.fd=os.open(path,os.O_RDWR|os.O_NONBLOCK)
        self.buffer=b""

    def line(self):
        while b"\n" not in self.buffer:
            if not select.select([self.fd],[],[],8)[0]:
                raise TimeoutError(f"missing signal {self.path.name}")
            self.buffer += os.read(self.fd,4096)
        value,self.buffer=self.buffer.split(b"\n",1)
        return value.decode()

    def go(self): os.write(self.fd,b"x")
    def close(self): os.close(self.fd)

class CommitLab:
    def __init__(self,work):
        self.work=work
        self.cfg=work/"named"
        self.store=work/"different-fs"
        self.delta=work/"draft"
        for p in (self.cfg,self.store,self.delta): p.mkdir()
        run(["mount","-t","tmpfs","tmpfs",self.store])
        self.file=self.store/"actual"
        self.file.write_text("config policy 'main'\n option base 'kept'\n")
        for name in ["left","right"]: (self.cfg/name).symlink_to(self.file)
        self.remote_uci=UCI_ROOT/"sbin/uci"
        self.uc=QEMU+[str(TARGET/"usr/bin/ucode"),"-L",str(TARGET/"usr/lib/ucode/*.so"),
                      "-L",str(ROOT/"firmware/packages/rg500l-modem/files/usr/share/ucode/*.uc")]
        self.so=work/"barrier.so"
        cc=next((OPENWRT/"staging_dir").glob("toolchain-*/bin/aarch64-openwrt-linux-musl-gcc"))
        run([cc,"-Wall","-Wextra","-Werror","-O2","-shared","-fPIC",Path(__file__).with_name("uci_commit_barrier.c"),"-o",self.so,"-ldl"])
        bindir=work/"commit-bin"
        bindir.mkdir()
        for app in ("fsync","ln"):
            wrapper=bindir/app
            wrapper.write_text("#!/bin/sh\nexec " + shlex.join(QEMU+[str(TARGET/"bin"/app)])+' "$@"\n')
            wrapper.chmod(0o700)
        self.env=dict(os.environ,PATH=str(bindir)+":"+os.environ["PATH"])
        self.saved=[]

    def pipe(self,name):
        obj=Pipe(self.work/name)
        self.saved.append(obj)
        return obj

    def extra(self,**values):
        opts=[]
        for k,v in {"LD_PRELOAD":self.so,"TEST_UCI_TARGET":self.file,
                    "TEST_UCI_PARENT":self.store,**values}.items():
            opts += ["-E",f"{k}={v}"]
        return opts

    def cli(self,*args, cfg=None, inject=()):
        return QEMU+list(inject)+[str(self.remote_uci),"-c",str(cfg or self.cfg),"-t",str(self.delta),*args]

    def writer(self, cfg, package, key, value, target, prefix):
        wait=self.pipe(prefix+"-opened")
        ready=self.pipe(prefix+"-loaded")
        go=self.pipe(prefix+"-go")
        code="""import {cursor} from 'uci';import * as fs from 'fs';
        let c=cursor(ARGV[0],ARGV[1],'');
        if(!c.load(ARGV[2])||!c.set(ARGV[2],'main',ARGV[3],ARGV[4])) exit(9);
        let f=fs.open(ARGV[5],'w');f.write('loaded\\n');f.close();
        let g=fs.open(ARGV[6],'r');g.read(1);g.close();
        if(!c.commit(ARGV[2])) exit(8);"""
        opts=self.extra(TEST_UCI_WAIT_FD=wait.path,TEST_UCI_TARGET=target)
        args=QEMU+opts+self.uc[len(QEMU):]+["-e",code,str(cfg),str(self.delta),package,key,value,str(ready.path),str(go.path)]
        process=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        self.saved.append(process)
        assert ready.line()=="loaded"
        return process,wait,go

    def revalidated_waiter(self):
        run(self.cli("set","left.main.a=A"))
        b,opened,start=self.writer(self.cfg,"right","b","B",self.file,"b")
        old=self.file.stat().st_ino
        at=self.pipe("a-synced");go=self.pipe("a-go")
        opts=self.extra(TEST_UCI_SYNC_AT=at.path,TEST_UCI_SYNC_GO=go.path)
        a=subprocess.Popen(self.cli("commit","left",inject=opts),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        self.saved.append(a)
        assert at.line()=="ready"
        # Both processes really map the package-extracted target library.
        library=str((UCI_ROOT/"lib/libuci.so.20250120").resolve())
        for p in (a,b): assert library in Path(f"/proc/{p.pid}/maps").read_text()
        start.go()
        assert int(opened.line())==old
        go.go()
        completed(a); completed(b)
        new=int(opened.line())
        assert new!=old
        assert run(self.cli("get","left.main.a")).stdout.strip()=="A"
        assert run(self.cli("get","right.main.b")).stdout.strip()=="B"
        assert run(self.cli("get","left.main.base")).stdout.strip()=="kept"
        assert (self.cfg/"left").is_symlink() and (self.cfg/"right").is_symlink()
        print("ordinary_target_cli_and_ucode named_deltas=2 waiting_old_fd_reopened=true cross_filesystem_aliases=true")

    def failures(self):
        for kind in ("sync","rename"):
            old=self.file.read_bytes()
            run(self.cli("set",f"left.main.failure={kind}"))
            p=subprocess.run(self.cli("commit","left",inject=self.extra(TEST_UCI_FAULT=kind)),capture_output=True,text=True,timeout=8)
            assert p.returncode!=0, (kind,p.stdout,p.stderr)
            assert self.file.read_bytes()==old
            assert list(self.store.iterdir())==[self.file]
            run(self.cli("set",f"right.main.next={kind}"))
            run(self.cli("commit","right"))
            assert run(self.cli("get","left.main.next")).stdout.strip()==kind
        print("prepublication_fsync_and_rename_failures original_preserved=true temp_removed=true next_commit=true")

    def conditional(self):
        path=self.store/"first"
        before="config policy 'main'\n option enabled '0'\n"
        after=before.replace("'0'","'1'")
        code="""import {commitFile} from 'rg500l.configwrite';
        printf('%J',commitFile(ARGV[0],json(ARGV[1]),ARGV[2]));"""
        def write(old,new):
            return json.loads(run(self.uc+["-e",code,str(path),json.dumps(old),new],env=self.env).stdout)
        first=write(None,before)
        assert first=={"ok":True,"published":True},first
        assert write(None,after)=={"ok":False,"error":"stale","published":False}
        assert write(before,after)["ok"]
        assert write(before,before)["error"]=="stale" and path.read_text()==after
        fsync=self.work/"commit-bin/fsync"
        actual=fsync.read_text()
        fsync.write_text("#!/bin/sh\n[ \"$1\" != "+shlex.quote(str(self.store))+" ] || exit 1\n"+actual)
        try:
            assert write(after,before)=={"ok":False,"error":"storage","published":True}
            assert path.read_text()==before
        finally:
            fsync.write_text(actual)
        assert write(before,after)["ok"]
        print("absolute_conditional_create=true stale_save_preserved=true directory_sync_failure=published_unknown")

    def rate(self):
        root=self.work/"rate"
        root.mkdir()
        lab=Consumer(root)
        fsync=lab.bin/"fsync"
        fsync.write_text("#!"+sys.executable+"\n"+r"""
import os,sys
f=sys.argv[1]
if '/.uci-write-' in f and f.endswith('/value') and os.environ.get('RATE_SYNC_AT'):
    with open(os.environ['RATE_SYNC_AT'],'w') as w: w.write('sync\n')
    with open(os.environ['RATE_SYNC_GO'],'rb',buffering=0) as r: r.read(1)
fd=os.open(f,os.O_RDONLY)
try: os.fsync(fd)
finally: os.close(fd)
""")
        fsync.chmod(0o700)
        def admin(key,value):
            run(self.cli("set",f"rg_ratelimit.main.{key}={value}",cfg=lab.conf))
            run(self.cli("commit","rg_ratelimit",cfg=lab.conf))
        stale=lab.call("status")["revision"]
        admin("other","before")
        bad=lab.call("save",dict(enabled=False,rules=[rule()],revision=stale,confirm=True))
        assert bad=={"ok":False,"error":"stale"}
        assert "before" in lab.cfg.read_text()
        # Real global draft, left pending while private named deltas and the
        # conditional writer commit to the same canonical package.
        draft=Path("/tmp/.uci/rg_ratelimit")
        draft.write_text("rg_ratelimit.main.uncommitted='draft'\n")
        original=lab.cfg.read_text()
        sha=lambda text:hashlib.sha256(text.encode()).hexdigest()
        def contend(command, data, label):
            waiting,opened,go=self.writer(lab.conf,"rg_ratelimit","later",label,lab.cfg,label)
            at=self.pipe(label+"-sync"); release=self.pipe(label+"-release")
            env=dict(lab.env,RATE_SYNC_AT=str(at.path),RATE_SYNC_GO=str(release.path))
            p=subprocess.Popen(command,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            self.saved.append(p)
            p.stdin.write(data); p.stdin.close(); p.stdin=None
            assert at.line()=="sync"
            old_inode=lab.cfg.stat().st_ino
            go.go(); assert int(opened.line())==old_inode
            release.go()
            output,_=p.communicate(timeout=12)
            completed(waiting)
            assert int(opened.line())!=old_inode
            return json.loads(output)
        arg=dict(enabled=False,rules=[rule()],revision=lab.call("status")["revision"],confirm=True)
        # Isolate the administrator's own delta path from the deliberately
        # pending global draft for the CLI/ucode which owns that draft.
        # Native commits are permitted to consume their own configured deltas.
        held=draft.read_bytes(); draft.unlink()
        result=contend(lab.uc+[lab.helper,"call","save"],json.dumps(arg),"afterSave")
        assert result.get("ok") or result.get("error")=="stale",result
        assert "afterSave" in lab.cfg.read_text() and CLIENT_MARKER in lab.cfg.read_text()
        current=lab.cfg.read_text()
        journal=lab.run/"save.json"
        journal.write_text(json.dumps({"before":sha(original),"after":sha(current),"raw":original}))
        admin("other","newer")
        before_admin=lab.cfg.read_bytes()
        lab.reconcile()
        assert lab.cfg.read_bytes()==before_admin
        current=lab.cfg.read_text()
        journal.write_text(json.dumps({"before":sha(original),"after":sha(current),"raw":original}))
        done=contend(lab.uc+[lab.helper,"reconcile"],"","afterRecover")
        assert done.get("ok") or done.get("error")=="stale",done
        assert "afterRecover" in lab.cfg.read_text() and CLIENT_MARKER not in lab.cfg.read_text()
        draft.write_bytes(held)
        assert lab.save(False,[rule()])["ok"]
        assert draft.read_bytes()==held and "uncommitted" not in lab.cfg.read_text()
        draft.unlink()
        print("actual_rate_save_and_recover admin_before_after=preserved global_draft=unchanged")

    def close(self):
        for p in reversed(self.saved):
            if isinstance(p,Pipe): p.close()
            elif p.poll() is None:
                p.kill();p.communicate(timeout=3)
            else:
                for f in (p.stdin,p.stdout,p.stderr):
                    if f and not f.closed: f.close()

CLIENT_MARKER="02:00:00:10:00:02"

def completed(p):
    out,err=p.communicate(timeout=10)
    assert p.returncode==0,(p.returncode,out,err)

def scenario(work,name):
    tmp=work/"private_tmp"
    (tmp/".uci").mkdir(parents=True)
    run(["mount","--bind",tmp,"/tmp"])
    if (TARGET/"tmp").is_dir(): run(["mount","--bind",tmp,TARGET/"tmp"])
    lab=CommitLab(work)
    try: getattr(lab,name)()
    finally: lab.close()

class Commit(unittest.TestCase):
    def invoke(self,name):
        parent=Path(os.environ.get("RG_RATE_TMP",ROOT/"work"))
        parent.mkdir(exist_ok=True,parents=True)
        with tempfile.TemporaryDirectory(dir=parent) as tmp:
            p=subprocess.run(["unshare","--map-root-user","--mount","--propagation","private",sys.executable,"-B",
                              __file__,"isolated",tmp,name],capture_output=True,text=True,timeout=40)
            self.assertEqual(p.returncode,0,p.stdout+p.stderr)
            print(p.stdout.strip())
    def test_waiter_reopens_published_inode(self): self.invoke("revalidated_waiter")
    def test_sync_and_rename_failure_cleanup(self): self.invoke("failures")
    def test_conditional_first_creation(self): self.invoke("conditional")
    def test_rate_save_and_recover_with_native_writers(self): self.invoke("rate")

if __name__=="__main__":
    if sys.argv[1:2]==["isolated"]: scenario(Path(sys.argv[2]),sys.argv[3])
    else: unittest.main()
