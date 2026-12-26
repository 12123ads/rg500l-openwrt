"""Model the observed last-attempt LK handoff and exercise real trial phase gates."""
import gzip
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import zlib
from unittest.mock import patch

from firmware import HERE, WORK, abbuild, image
from firmware.experiments import med_peer
from tests.test_dpmaif_tx import definition


class MedPeer(unittest.TestCase):
    def test_disabled_peripheral_visibility_does_not_enable_hardware(self):
        from types import SimpleNamespace

        original = SimpleNamespace(boot=b"base", signature=b"signature")
        options = ["CONFIG_USB_GADGET=y", "CONFIG_THERMAL=y"]
        with patch.object(med_peer, "kernel_record", return_value={}), \
             patch.object(med_peer, "property_value", return_value=med_peer.sha(b"preinit")), \
             patch.object(image, "validated", return_value=b"base"), \
             patch.object(image, "sign", side_effect=RuntimeError("signing reached")) as sign:
            for new in (options + ["# CONFIG_LEDS_REGULATOR is not set"],
                        options + ["# CONFIG_PHY_MTK_HDMI is not set"]):
                with patch.object(image, "image_config", side_effect=[options, new]):
                    with self.assertRaisesRegex(RuntimeError, "signing reached"):
                        med_peer.package_outputs(original, b"", b"", None, None, None,
                                                 b"kernel-ramdisk", b"", b"ramdisk", b"preinit")
            for new in (options + ["CONFIG_LEDS_REGULATOR=y"],
                        options + ["CONFIG_PHY_MTK_HDMI=m"], ["CONFIG_THERMAL=y"]):
                sign.reset_mock()
                with patch.object(image, "image_config", side_effect=[options, new]):
                    with self.assertRaisesRegex(ValueError, "trial changed baseline"):
                        med_peer.package_outputs(original, b"", b"", None, None, None,
                                                 b"kernel-ramdisk", b"", b"ramdisk", b"preinit")
                sign.assert_not_called()

    def test_full_misc_binding_and_private_compression(self):
        raw = bytearray(med_peer.CAPACITY[3])
        for i in range(4):
            p = i * 262144 + 2048
            raw[p:p+16] = b"\0AB0\xff\xff\xff\xff" + bytes.fromhex(med_peer.SETTLED)
        digest = med_peer.control_capture(raw)
        raw[722] ^= 1
        self.assertNotEqual(med_peer.control_capture(raw), digest)
        raw[2*262144+2048+13] = 6
        with self.assertRaises(ValueError):
            med_peer.control_capture(raw)
        with tempfile.TemporaryDirectory(dir=WORK) as td:
            before, gz = Path(td)/"original", Path(td)/"snapshot.gz"
            med_peer.save(before, raw)
            bound = med_peer.packed_file(before, gz)
            self.assertEqual(gzip.decompress(gz.read_bytes()), raw)
            self.assertEqual((bound["wire_sha"],bound["raw_sha"]), (med_peer.file_hash(gz),med_peer.sha(raw)))
            with self.assertRaises(FileExistsError):
                med_peer.packed_file(before, gz)

    def test_trial_dt_rejects_peripheral_changes_and_writable_misc(self):
        def dt(trial, *, led=7, writable_misc=False):
            action="med-peer" if trial else "ab-b"
            chosen=(f'bootargs = "console=ttyS0 panic={0 if trial else 8}"; '
                    f'rg500l,action = "{action}"; rg500l,kernel-sha256 = "k"; '
                    'rg500l,preinit-sha256 = "p";')
            if trial:
                chosen+=" rg500l,med-trial;"
            nodes=[]
            for n,(label,offset,_) in enumerate(med_peer.mtdpolicy.geometry()):
                ro=n!=42 and not (writable_misc and n==3) if trial else not (label.endswith("_a") or n in (3,42))
                nodes.append(f'partition@{offset:x} {{ label = "{label}"; '+("read-only; " if ro else "")+"};")
            text=(f'/dts-v1/; / {{ chosen {{ {chosen} }}; lamp {{ pin = <{led}>; }}; '
                  f'nfi@11005000 {{ nand@0 {{ rg500l,{action}; partitions {{ '+" ".join(nodes)+" }; }; }; };")
            return subprocess.check_output(["dtc","-q","-I","dts","-O","dtb"],input=text.encode(),timeout=3)
        base=dt(False)
        med_peer.trial_tree(base,dt(True))
        with self.assertRaises(ValueError):
            med_peer.trial_tree(base,dt(True,led=8))
        with self.assertRaises(ValueError):
            med_peer.trial_tree(base,dt(True,writable_misc=True))

    def test_inactive_original_requires_the_signed_prefix_and_erased_tail(self):
        with tempfile.TemporaryDirectory(dir=WORK) as td:
            f = Path(td)/"boot"
            med_peer.save(f,b"signed"+b"\xff"*513)
            med_peer.check_padded(f,b"signed",519)
            with f.open("r+b") as out:
                out.seek(-1,os.SEEK_END); out.write(b"x")
            with self.assertRaises(ValueError):
                med_peer.check_padded(f,b"signed",519)
            with self.assertRaises(ValueError):
                med_peer.check_padded(f,b"other",519)

    @unittest.skipUnless(shutil.which("qemu-aarch64") and
                         (image.TREE/"staging_dir"/image.TARGET/"usr/include/mbedtls/sha256.h").exists(),
                         "prepared target toolchain and qemu-aarch64 required")
    def test_target_gzip_rejects_bad_input_and_writes_exact_pages(self):
        source = (HERE/"nand/medpeer.c").read_text()
        common = (HERE/"nand/abio.c").read_text()
        manifest = (HERE/"nand/abmanifest.c").read_text()
        fixture = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <mtd/mtd-user.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <mbedtls/sha256.h>
#include <zlib.h>
enum { PAGE=4096,BLOCK=262144,BOOT=12,ROOT=14 };
enum action { CHECK_STAGE,STAGE,ARM,CHECK_RESTORE,RESTORE,FINISH,REARM,RESTAGE };
static const unsigned char blank[PAGE]={[0 ... PAGE-1]=255};
static unsigned char buf[BLOCK];
struct source { int fd,clone; unsigned length; struct timespec ctime; };
struct peer_input { const char *name,*wire_sha,*raw_sha; unsigned wire_bytes,raw_bytes; };
#define CHECK(x) do { if (!(x)) exit(70); } while (0)
#define SAFE (O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK)
#define PEER_RUN_SHA "bound-by-host"
static const char digits[]="0123456789abcdef";
static struct peer_input peer_stage[1],peer_restore[2];
struct ab_live {const char *id;};
static const unsigned restore_order[]={ROOT,BOOT};
static const struct {unsigned mtd,capacity;} ab_expected[2][16]={[1]={[BOOT]={40,3*BLOCK}}};
static const char *fault;
static int target=-1;
static unsigned erases;
static void check_ecc(int fd){assert(target>=0&&fd==target);}
static void check_original(const struct ab_live *l,unsigned i){(void)l;(void)i;abort();}
static void fresh(const struct ab_live *l){assert(l->id);}
static void interlocked(void){}
static void detached(unsigned slot){assert(slot==1);}
static int nand_open(const struct ab_live *l,unsigned slot,unsigned index,int mode){
    assert(l->id&&slot==1&&index==BOOT&&mode==O_RDWR&&target==-1);
    target=open("b40",O_WRONLY);assert(target>=0);return target;
}
static int device_fstat(int fd,struct stat *st){
    int rc=fstat(fd,st);if(!rc)st->st_uid=0;return rc;
}
#define fstat device_fstat
@HASH@
@UNCHANGED@
static int flash_ioctl(int fd,unsigned long op,void *arg) {
    assert(fd==target);
    if(op==MEMGETBADBLOCK) return 0;
    assert(op==MEMERASE);
    struct erase_info_user *e=arg;
    assert(e->start==erases*BLOCK && e->length==BLOCK);
    erases++;
    if(!strcmp(fault,"erase")&&e->start==BLOCK)return -1;
    for(unsigned off=0;off<BLOCK;off+=PAGE)
        assert(pwrite(fd,blank,PAGE,e->start+off)==PAGE);
    return 0;
}
static ssize_t flash_write(int fd,const void *data,size_t n,off_t off){
    assert(fd==target&&n==PAGE);
    if(!strcmp(fault,"write")&&off==BLOCK)return -1;
    return pwrite(fd,data,n,off);
}
static int flash_sync(long op){assert(op==SYS_sync);return !strcmp(fault,"sync")?-1:0;}
static int marker_sync(int fd){return erases&&!strcmp(fault,"completion")?-1:fsync(fd);}
#define ioctl flash_ioctl
#define pwrite flash_write
#define syscall flash_sync
#define fsync marker_sync
@FUNCTIONS@
int main(int argc,char **argv) {
    assert(argc==6);fault=argv[5];
    peer_stage[0]=(struct peer_input){"candidate.gz",argv[1],argv[2],strtoul(argv[3],NULL,10),strtoul(argv[4],NULL,10)};
    struct ab_live live={.id="cold-return"};
    program_images(RESTAGE,AT_FDCWD,&live);
    assert(erases==3);
    return 0;
}
'''
        fixture = (fixture.replace("@UNCHANGED@", definition(common,"unchanged"))
                   .replace("@HASH@", "\n".join(definition(manifest,n) for n in ("hex","ab_sha256_fd")))
                   .replace("@FUNCTIONS@", "\n".join(definition(source,n) for n in
                            ("marker","marker_present","source","digest_hex","consume","program_images"))))
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            d=Path(tmp)
            c=d/"pages.c"
            c.write_text(fixture)
            abbuild.program(d,"pages",[c],libs=("-lz",))
            block=262144
            raw=b"x"*4096 + b"\xff"*(block-4096) + b"partial final page"
            wire=gzip.compress(raw,mtime=0)
            initial=b"Z"*(3*block)
            full=raw.ljust(len(initial),b"\xff")
            wire_hash,raw_hash=med_peer.sha(wire),med_peer.sha(raw)
            def invoke(field,fault,digest):
                return subprocess.run(["qemu-aarch64",d/"pages",wire_hash,digest,str(len(wire)),str(len(raw)),fault],
                                      cwd=field,capture_output=True,text=True,timeout=5)
            for case,expected in (("missing",initial),("wrong-candidate",initial),("raw-hash",initial),
                                  ("erase",raw[:block]+initial[block:]),
                                  ("write",raw[:block]+b"\xff"*block+initial[2*block:]),
                                  ("sync",full),("completion",full),("success",full)):
                with self.subTest(case=case):
                    field=d/case
                    field.mkdir()
                    if case!="missing":
                        data=wire[:-1]+bytes([wire[-1]^1]) if case=="wrong-candidate" else wire
                        med_peer.save(field/"candidate.gz",data)
                    dst=field/"b40"
                    dst.write_bytes(initial)
                    result=invoke(field,case,"0"*64 if case=="raw-hash" else raw_hash)
                    self.assertEqual(result.returncode,0 if case=="success" else 70,result.stderr)
                    self.assertEqual(dst.read_bytes(),expected)
                    self.assertTrue((field/"restage.started").is_file())
                    self.assertEqual((field/"restage.complete").exists(),case=="success")
                    if case=="sync":
                        self.assertNotIn("synced mtd40",result.stdout)
                    if case in ("raw-hash","write"):
                        retry=invoke(field,"success",raw_hash)
                        self.assertEqual(retry.returncode,70,retry.stderr)
                        self.assertEqual(dst.read_bytes(),expected)
                        self.assertFalse((field/"restage.complete").exists())

    @unittest.skipUnless(shutil.which("qemu-aarch64") and
                         (image.TREE/"staging_dir"/image.TARGET/"usr/include/mbedtls/sha256.h").exists(),
                         "prepared target toolchain and qemu-aarch64 required")
    def test_misc_writes_use_only_the_verified_snapshot_and_stop_on_each_failure(self):
        source=(HERE/"nand/medpeer.c").read_text()
        functions="\n".join(definition(source,n) for n in
                             ("digest_hex","read_misc","marker_present","write_misc_copies","select_next","shield_terminal"))
        blocks=[]
        for i in range(4):
            data=bytearray([0x41+i])*256
            data[64:96]=b"\0AB0\xff\xff\xff\xff"+bytes.fromhex(med_peer.SETTLED)+bytes(range(16))
            blocks.append(data)
        original=b"".join(blocks)
        fixture=r'''
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <mtd/mtd-user.h>
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <mbedtls/sha256.h>
#include <zlib.h>
enum { COPIES=4,BLOCK=256,PAGE=64,HEAD=64 };
enum action { ARM,FINISH,REARM };
struct ab_live { char control[17]; };
static unsigned char misc[COPIES][BLOCK],replacement[8];
static const unsigned char blank[PAGE]={[0 ... PAGE-1]=255};
static const unsigned long peer_misc_crc[]={@CRC@};
static const char original[]="0f0001000e000100",pending[]="0e0001000f050000";
#define PEER_MISC_SHA "@HASH@"
#define MUTATE_SLOT(b) memcpy((b)+HEAD+8,replacement,8)
static jmp_buf halt;
#define CHECK(x) do {if(!(x))longjmp(halt,1);} while(0)
static const char *path,*fault;
static int at,writer=-1,reads,late_reads,erases,pages,closes,syncs,synced,started,complete;
static int open_misc(int mode){int fd=open(path,mode);assert(fd>=0);if(mode==O_RDWR)writer=fd;return fd;}
static void check_ecc(int fd){assert(fd>=0);}
static void fresh(const struct ab_live *l){(void)l;}
static void interlocked(void){}
static void marker(int dir,const char *name,int create,const struct ab_live *l)
{(void)dir;(void)name;(void)l;if(create){assert(!started);started=1;}}
static ssize_t traced_read(int fd,void *b,size_t n,off_t off)
{reads++;if(erases||pages)late_reads++;return pread(fd,b,n,off);}
static ssize_t traced_write(int fd,const void *b,size_t n,off_t off)
{assert(fd==writer && n==PAGE);int i=pages++;if(!strcmp(fault,"write")&&at==i)return -1;
 return pwrite(fd,b,n,off);}
static int traced_erase(int fd,unsigned long op,struct erase_info_user *e)
{int i=erases++;assert(started&&fd==writer&&op==MEMERASE&&e->start==(unsigned)(3-i)*BLOCK&&e->length==BLOCK);
 if(!strcmp(fault,"erase")&&at==i)return -1;
 for(unsigned j=0;j<BLOCK;j+=PAGE)assert(pwrite(fd,blank,PAGE,e->start+j)==PAGE);
 return 0;}
static int traced_close(int fd)
{int rc=close(fd);if(fd!=writer)return rc;writer=-1;
 int i=closes++;return !strcmp(fault,"close")&&at==i?-1:rc;}
static int traced_sync(long n)
{assert(n==SYS_sync&&writer==-1);int i=syncs++;if(!strcmp(fault,"sync")&&at==i)return -1;synced++;return 0;}
#define pread traced_read
#define pwrite traced_write
#define ioctl traced_erase
#define close traced_close
#define syscall traced_sync
@FUNCTIONS@
int main(int argc,char **argv)
{
 assert(argc==6);path=argv[1];fault=argv[2];at=atoi(argv[3]);struct ab_live l;
 assert(strlen(argv[4])==16);strcpy(l.control,argv[4]);
 int report=dup(STDOUT_FILENO);assert(report>=0);
 shield_terminal();
 if(!strcmp(fault,"pipe")){
    int ends[2];assert(!pipe(ends)&&!close(ends[0])&&dup2(ends[1],STDOUT_FILENO)==STDOUT_FILENO&&!close(ends[1]));
 }
 if(!setjmp(halt)){
    enum action action=ARM;
    if(!strcmp(argv[5],"finish"))action=FINISH;
    else if(!strcmp(argv[5],"rearm"))action=REARM;
    else assert(!strcmp(argv[5],"arm"));
    select_next(AT_FDCWD,action,&l);complete=1;
 }
 dprintf(report,"io %d %d %d %d %d %d %d %d\n",reads,late_reads,erases,pages,closes,syncs,synced,complete);
 return 0;
}
'''
        fixture=(fixture.replace("@CRC@",",".join(hex(zlib.crc32(b))+"UL" for b in blocks))
                 .replace("@HASH@",med_peer.sha(original)).replace("@FUNCTIONS@",functions))
        with tempfile.TemporaryDirectory(dir=WORK) as td:
            d=Path(td); c=d/"copies.c"; c.write_text(fixture)
            abbuild.program(d,"copies",[c],libs=("-lz",))
            media=d/"misc"
            def run(raw,fault,at,control,action):
                media.write_bytes(raw)
                out=subprocess.check_output(["qemu-aarch64",d/"copies",media,fault,str(at),control,action],
                                            cwd=d,text=True,timeout=4)
                counts=tuple(map(int,out.splitlines()[-1].split()[1:]))
                self.assertEqual(counts[:2],(1,0))  # exactly one full snapshot, zero late pread
                return counts,out
            for action,before,after in (("arm",med_peer.SETTLED,"0e0001000f050000"),
                                        ("finish","0f0001000e060000",med_peer.SETTLED),
                                        ("rearm","0f0001000e060000","0e0001000f050000")):
                start=bytearray(original);end=bytearray(original)
                for i in range(4):
                    pos=i*256+72
                    start[pos:pos+8]=bytes.fromhex(before);end[pos:pos+8]=bytes.fromhex(after)
                counts,out=run(start,"none",-1,before,action)
                self.assertEqual(counts[2:],(4,16,4,4,4,1))
                self.assertEqual(media.read_bytes(),end)
                self.assertIn("expected misc control "+before+" -> "+after,out)
                counts,out=run(start,"pipe",-1,before,action)
                self.assertEqual(counts[2:],(4,16,4,4,4,1))
                self.assertEqual(media.read_bytes(),end)
                self.assertNotIn("synced misc copy",out)
                for fault,total in (("erase",4),("write",16),("close",4),("sync",4)):
                    for at in range(total):
                        counts,out=run(start,fault,at,before,action)
                        copy=at//4 if fault=="write" else at
                        self.assertEqual((counts[2],counts[6],counts[7]),(copy+1,copy,0))
                        self.assertEqual(out.count("synced misc copy "),copy)
                        self.assertNotIn("expected misc control",out)
                start[2*256+11]^=1
                counts,_=run(start,"none",-1,before,action)
                self.assertEqual(counts[2:],(0,0,0,0,0,0))

    def test_trial_observation_accepts_new_serial_only_for_the_bound_unit(self):
        boot = "00000000-0000-0000-0000-000000000002"
        chip = "0123456789abcdef" * 2
        pins = dict(unit_sha256=med_peer.sha(chip.encode()), kernel_sha256="k"*64,
                    root_sha256="r"*64, preinit_sha256="p"*64)
        profile = dict(serial="daily-serial", usb="usb:1-11", observation=pins)
        data = [boot, "med-peer", "42", "final-pending", chip] + ["0e0001000f060000"]*4
        data += [pins[k] for k in ("kernel_sha256", "root_sha256", "preinit_sha256")]
        listing = b"List of devices attached\ntrial-serial device usb:1-11 transport_id:32\n"
        with patch.object(med_peer.subprocess, "check_output", return_value=listing), \
             patch.object(med_peer.Device, "shell", return_value="\n".join(data)):
            device = med_peer.trial_device(profile, boot)
            self.assertEqual((device.serial, device.usb), ("trial-serial", "usb:1-11"))
            # The discovered serial must not change the restoration binding.
            self.assertEqual(profile["serial"], "daily-serial")
        bad = [(0, "00000000-0000-0000-0000-000000000003"), (1,"ab-b"), (2,"29"),
               (3,"confirmed"), (4,"f"*32), (7,"0e0001000f050000"), (9,"x"*64),
               (10,"x"*64), (11,"x"*64)]
        for index, value in bad:
            other = data.copy(); other[index] = value
            with self.subTest(index=index), \
                 patch.object(med_peer.subprocess, "check_output", return_value=listing), \
                 patch.object(med_peer.Device, "shell", return_value="\n".join(other)):
                with self.assertRaises(ValueError):
                    med_peer.trial_device(profile, boot)
        for other in (listing.replace(b"usb:1-11", b"usb:1-12"),
                      listing.replace(b" device ", b" offline "),
                      listing + b"second device usb:1-11 transport_id:33\n"):
            with self.subTest(listing=other), \
                 patch.object(med_peer.subprocess, "check_output", return_value=other), \
                 patch.object(med_peer.Device, "shell") as shell:
                with self.assertRaises(ValueError):
                    med_peer.trial_device(profile, boot)
                shell.assert_not_called()

    def test_recovery_does_not_require_a_false_mirrored_peer_receipt(self):
        device = med_peer.Device("not-connected", "usb:1-1")
        state = dict(result="ok",active="a",serial=38,batch=med_peer.BATCH,trust="verified",
                     state="recovery",phase="complete",reason="incomplete")
        with patch.object(med_peer.Device, "shell", return_value=json.dumps(state)):
            with self.assertRaises(ValueError):
                device.status()
            self.assertEqual(device.status(recovering=True)["state"], "recovery")
        state["trust"] = "unknown"
        with patch.object(med_peer.Device, "shell", return_value=json.dumps(state)):
            with self.assertRaises(ValueError):
                device.status(recovering=True)
        with self.assertRaises(ValueError):
            med_peer.field(None,"restore","unobserved","",cold_return=False)

    @unittest.skipUnless((image.TREE/"build_dir/target-aarch64_cortex-a53_musl/root-mediatek/etc/rc.common").exists(),
                         "prepared OpenWrt rc.common required")
    def test_service_state_is_restored_on_a_later_confirmed_a_boot(self):
        tree=image.TREE/"build_dir/target-aarch64_cortex-a53_musl/root-mediatek"
        ids=[f"00000000-0000-0000-0000-{n:012d}" for n in (1,2,3)]
        for initially_enabled, source_phase in itertools.product((False,True), ("complete","standby")):
            with self.subTest(enabled=initially_enabled,phase=source_phase), tempfile.TemporaryDirectory(dir=WORK) as tmp:
                base=Path(tmp)
                root=base/"device"; etc=root/"etc"; rom=root/"rom/etc"
                for d in (etc/"init.d",etc/"rc.d",rom/"init.d",root/"tmp/rg500l",root/"var/lock"):
                    d.mkdir(parents=True,exist_ok=True)
                for dest in (etc,rom):
                    shutil.copyfile(tree/"etc/rc.common",dest/"rc.common")
                    shutil.copyfile(HERE/"files/etc/init.d/rg-ab",dest/"init.d/rg-ab")
                (root/"lib").symlink_to(tree/"lib",target_is_directory=True)
                (root/"usr").symlink_to(tree/"usr",target_is_directory=True)
                link=etc/"rc.d/S99rg-ab"
                if initially_enabled: link.symlink_to("../init.d/rg-ab")
                class Wire:
                    startup_enabled=med_peer.Device.startup_enabled
                    boot=ids[0]
                    control=med_peer.SETTLED
                    phase=source_phase
                    service_calls=[]
                    def status(self,**kw):
                        return dict(control=self.control,state="confirmed",phase=self.phase,trust="verified",reason="")
                    def shell(self,cmd,*args,**kwargs):
                        if cmd=="cat /proc/sys/kernel/random/boot_id": return self.boot
                        if cmd.startswith("ubus call service list"): return "{}"
                        for action in ("enable","disable"):
                            key="/etc/init.d/rg-ab "+action
                            if key in cmd:
                                self.service_calls.append(action)
                                cmd=cmd.replace(key,"/bin/bash /etc/rc.common /etc/init.d/rg-ab "+action)
                        cmd=re.sub(r"/(?:rom/etc|etc|tmp)(?=/|;| )",lambda m:str(root)+m.group(),cmd)
                        # The service changes are real OpenWrt rc.common operations in a private root.
                        # No global host sync is required for a temporary fixture.
                        cmd=cmd.replace("; sync", "; :")
                        return subprocess.check_output(["/bin/bash","-eu","-c",cmd],text=True,
                              env={**os.environ,"IPKG_INSTROOT":str(root)},timeout=4).strip()
                wire=Wire()
                run=base/"run"; run.mkdir(mode=0o700)
                p=dict(source_boot=ids[0],release_pin=med_peer.PIN,usb="usb:1-1",serial="fixture",
                       original_s99_enabled=initially_enabled)
                tag=med_peer.sha(med_peer.encode(p));p.update(run_sha256=tag,remote="/tmp/rg500l/med-peer-"+tag[:16])
                raw=med_peer.encode(p);pin=med_peer.sha(raw);med_peer.save(run/"field.json",raw)
                with patch.object(med_peer,"Device",return_value=wire):
                    med_peer.field(run,"protect",ids[0],pin)
                    self.assertFalse(link.is_symlink())
                    self.assertEqual(wire.service_calls,["disable"] if initially_enabled else [])
                    med_peer.save(run/"finish.complete.json",med_peer.encode(dict(
                        run=tag,op="finish",boot=ids[1],expected_control_after=med_peer.SETTLED,
                        misc_copies_written_synced=[3,2,1,0])))
                    wire.boot=ids[1]; wire.control="0f0101000e000100"
                    with self.assertRaises(ValueError):
                        med_peer.field(run,"resume",ids[1],pin)
                    wire.boot=ids[2]  # New confirmed A boot, old /tmp gone.
                    for wrong in ("0f0701000e000100","0f0100000e000100",
                                  "0f0101000e010100","0f0101000e000000","0f0101000f000100"):
                        wire.control=wrong
                        with self.assertRaises(ValueError):
                            med_peer.field(run,"resume",ids[2],pin)
                        self.assertFalse(link.is_symlink())
                    wire.control="0f0101000e000100" if initially_enabled else "0f0601000e000100"
                    wire.phase="pending"
                    with self.assertRaises(ValueError):
                        med_peer.field(run,"resume",ids[2],pin)
                    self.assertFalse(link.is_symlink())
                    wire.phase=source_phase
                    result=med_peer.field(run,"resume",ids[2],pin)
                    self.assertEqual(result["s99_enabled"],initially_enabled)
                    self.assertEqual(link.is_symlink(),initially_enabled)
                    self.assertEqual(med_peer.field(run,"resume",ids[2],pin),result)
                    self.assertEqual(wire.service_calls,["disable","enable"] if initially_enabled else [])
                    (etc/"rc.d/S98rg-ab").symlink_to("../init.d/rg-ab")
                    with self.assertRaises(subprocess.CalledProcessError):
                        wire.startup_enabled()

    def test_original_a38_arm_and_cold_return_with_early_stop(self):
        source = (HERE/"nand/medpeer.c").read_text()
        funcs = "\n".join(definition(source,n) for n in
                          ("restored_boot","interlocked","authenticate","marker","marker_present","check_original","program_images",
                           "write_misc_copies","select_next","run_action"))
        fixture = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <mtd/mtd-user.h>
#include <sys/ioctl.h>
#include <setjmp.h>
#include <signal.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>
#define AB_STATE "state"
#define AB_KEY "public"
#define AB_CURRENT "current"
#define SAFE (O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK)
enum { ROOT=14,SIG=13,BOOT=12,COPIES=4,HEAD=32,BLOCK=128,PAGE=32 };
enum action { CHECK_STAGE,STAGE,ARM,CHECK_RESTORE,RESTORE,FINISH,REARM,RESTAGE };
struct ab_live {unsigned active,serial; char control[17],id[64],batch[64],state[16];};
struct ab_txn {char source,target,phase[20],config_sha256[65],control[17];};
struct ab_release { char manifest_sha256[65]; };
struct ab_region {unsigned capacity,mtd;};
struct peer_input {const char *name,*wire_sha,*raw_sha; unsigned wire_bytes,raw_bytes;};
struct source {int fd,clone; unsigned length; struct timespec ctime;};
#include "medpeer-pins.h"
static struct ab_live live={.serial=38,.id=PEER_SOURCE_BOOT,.batch=PEER_BATCH,.state="confirmed",.control="0f0001000e000100"};
static struct ab_release release;
static const unsigned original_order[]={ROOT,SIG,BOOT},restore_order[]={ROOT,BOOT};
static const char original[]="0f0001000e000100",pending[]="0e0001000f050000";
static const struct ab_region ab_expected[2][16]={[1]={[ROOT]={256,42},[SIG]={1,41},[BOOT]={32,40}}};
static unsigned char misc[COPIES][BLOCK],replacement[8];
static const unsigned char blank[PAGE]={[0 ... PAGE-1]=255};
#define MUTATE_SLOT(b) memcpy((b)+HEAD+8,replacement,8)
static int targets[2],writes_expected,opens,checked_media,last_original,checks,writes,syncs,commits;
static int failcheck=-1,failwrite=-1,failsync=-1,badmedia=-1;
static int invalidsig,noseed,nomatch,service_enabled,badreadback;
static int badseedmode,attached,control_io,erases;
static const char *cold_boot;
static struct ab_txn transaction={.source='a',.target='b',.phase="complete",.control="0f0001000e000100"};
static const char *busy_marker;
static unsigned orderlog[2];
static jmp_buf denied;
#define CHECK(x) do { if (!(x)) longjmp(denied,1); } while(0)
static int ab_live_read(struct ab_live *l) { *l=live; return 0; }
static int ab_verify_cached_manifest(const char *a,const char *b,struct ab_release *r)
{(void)a;(void)b;strcpy(r->manifest_sha256,PEER_RELEASE_SHA);return invalidsig;}
static int ab_check_seed(const struct ab_live *l,const struct ab_release *r){(void)l;(void)r;return noseed;}
static int ab_txn_read(const char *a,struct ab_txn *t)
{(void)a;*t=transaction;return 0;}
static int ab_txn_matches(const struct ab_txn *t,const struct ab_release *r){(void)t;(void)r;return !nomatch;}
static int ab_peer_receipt(const struct ab_live *l,const struct ab_release *r,const char *h)
{(void)l;(void)r;(void)h;return 0;}
static const char *ab_seed_mode(const struct ab_txn *t,const struct ab_release *r,char active,
                                const char *id,const char *control)
{(void)t;(void)r;assert(active=='a'&&!strcmp(id,live.id)&&!strcmp(control,original));return badseedmode?NULL:"keep";}
static DIR *local_rc_dir(const char *p){assert(!strcmp(p,"/etc/rc.d"));return opendir(service_enabled?"enabled":".");}
static int marker_lstat(const char *p,struct stat *st)
{(void)st;if(busy_marker && !strcmp(busy_marker,p))return 0;errno=ENOENT;return -1;}
#define opendir local_rc_dir
#define lstat marker_lstat
static void detached(unsigned i){assert(i==1);CHECK(!attached);}
static void read_misc(const struct ab_live *l){(void)l;CHECK(!badreadback);}
static void fresh(const struct ab_live *l){assert(!strcmp(l->id,live.id));}
static void check_ecc(int fd){assert(fd>=0);}
static int nand_open(const struct ab_live *l,unsigned slot,int index,int mode)
{assert(!control_io&&l->active==0&&slot==1&&(index==ROOT||index==SIG||index==BOOT));
 int f=open("/dev/null",mode);assert(f>=0);
 if(mode==O_RDONLY)last_original=index;
 if(mode==O_RDWR){assert(index!=SIG && opens<writes_expected);targets[opens]=f;orderlog[opens++]=ab_expected[1][index].mtd;}
 return f;}
static int ab_sha256_fd(int fd,size_t len,char *hex)
{(void)fd;(void)len;strcpy(hex,checked_media++==badmedia?"bad":"orig");return 0;}
static int source(int d,const struct peer_input *i,unsigned cap)
{(void)i;assert(!control_io&&cap);int fd=openat(d,"input",O_RDONLY);CHECK(fd>=0);return fd;}
static void consume(const struct source *src,const struct peer_input *in,int target,unsigned cap)
{assert(src->fd>=0 && cap && in);if(target<0){int i=checks++;CHECK(i!=failcheck);}
 else{int i=writes++;assert(checks==writes_expected && opens==writes_expected && target==targets[i]);CHECK(i!=failwrite);}}
static void unchanged(const struct source *s){assert(s->fd>=0);}
/* Files and evidence are real temporary files; the field tool itself runs
   as device root, while this fixture must work under an unprivileged uid. */
static int device_fstat(int fd,struct stat *st)
{int rc=fstat(fd,st);if(!rc)st->st_uid=0;return rc;}
#define fstat device_fstat
static int open_misc(int mode){assert(control_io&&mode==O_RDWR);return open("/dev/null",mode);}
static int erase_copy(int fd,unsigned long op,struct erase_info_user *e)
{assert(control_io&&fd>=0&&op==MEMERASE&&e->start==(unsigned)(3-commits)*BLOCK&&e->length==BLOCK);erases++;return 0;}
#define ioctl erase_copy
static int sync_call(long n)
{assert(n==SYS_sync);if(control_io){commits++;return 0;}return syncs++==failsync?-1:0;}
#define syscall sync_call
@FUNCTIONS@
static void reset_io(void)
{checks=writes=syncs=commits=opens=checked_media=0;badmedia=failcheck=failwrite=failsync=-1;}
static void auth(enum action a,const char *id,int success)
{struct ab_live l;if(!setjmp(denied)){authenticate(&l,a,id);assert(success);}else assert(!success);}
static void flash(int d,enum action a,int success)
{writes_expected=a==RESTORE?2:1;if(!setjmp(denied)){run_action(d,a,live.id);assert(success);}else assert(!success);}
static void choose(int d,enum action a,int success)
{
 int before=erases;
 control_io=1;
 if(!setjmp(denied)){run_action(d,a,live.id);assert(success);}else assert(!success);
 control_io=0;
 assert(erases-before==(success?COPIES:0));
}
static int exists(int d,const char *p){return faccessat(d,p,F_OK,0)==0;}
static void set_return(const char *control)
{strcpy(live.id,cold_boot);strcpy(live.state,"recovery");strcpy(live.control,control);live.active=0;}
int main(int argc,char **argv)
{
 assert(argc==3);cold_boot=argv[1];int rearm_enabled=atoi(argv[2]);
 int d=open(".",O_DIRECTORY|O_RDONLY);assert(d>=0);int f=openat(d,"input",O_CREAT|O_EXCL|O_WRONLY,0600);
 assert(f>=0&&write(f,"x",1)==1&&!close(f));
 assert(!mkdir("enabled",0700)&&!symlink("../init.d/rg-ab","enabled/S99rg-ab"));
 auth(STAGE,PEER_SOURCE_BOOT,1);auth(RESTORE,PEER_SOURCE_BOOT,0);
 transaction.source='b';transaction.target='a';strcpy(transaction.phase,"standby");
 strcpy(transaction.control,"0e0001000f000100");
 auth(STAGE,PEER_SOURCE_BOOT,1);auth(ARM,PEER_SOURCE_BOOT,1);
 badseedmode=1;auth(STAGE,PEER_SOURCE_BOOT,0);badseedmode=0;
 transaction.source='a';auth(STAGE,PEER_SOURCE_BOOT,0);transaction.source='b';
 transaction.target='b';auth(STAGE,PEER_SOURCE_BOOT,0);transaction.target='a';
 strcpy(transaction.control,original);auth(STAGE,PEER_SOURCE_BOOT,0);
 strcpy(transaction.control,"0e0001000f000100");
 strcpy(transaction.phase,"pending");auth(STAGE,PEER_SOURCE_BOOT,0);
 transaction.source='a';transaction.target='b';strcpy(transaction.phase,"complete");
 strcpy(transaction.control,original);
 busy_marker="/etc/rg500l-restore.failed";auth(STAGE,PEER_SOURCE_BOOT,0);
 busy_marker="/tmp/rg500l-returnb-started";auth(STAGE,PEER_SOURCE_BOOT,0);busy_marker=NULL;
 invalidsig=1;auth(STAGE,PEER_SOURCE_BOOT,0);invalidsig=0;
 noseed=1;auth(STAGE,PEER_SOURCE_BOOT,0);noseed=0;
 nomatch=1;auth(STAGE,PEER_SOURCE_BOOT,0);nomatch=0;
 service_enabled=1;auth(STAGE,PEER_SOURCE_BOOT,0);service_enabled=0;
 badreadback=1;auth(STAGE,PEER_SOURCE_BOOT,0);badreadback=0;
 auth(STAGE,"stale-boot",0);
 strcpy(live.control,"0f0001000e060000");auth(STAGE,PEER_SOURCE_BOOT,0);
 strcpy(live.control,original);
 choose(d,ARM,0);assert(commits==0);
 reset_io();failcheck=0;flash(d,STAGE,0);assert(!writes&&!exists(d,"stage.started"));
 for(int i=0;i<3;i++){reset_io();badmedia=i;flash(d,STAGE,0);
   assert(checked_media==i+1&&!opens&&!writes&&!exists(d,"stage.started"));}
 reset_io();failwrite=0;flash(d,STAGE,0);
 assert(writes==1&&syncs==0&&exists(d,"stage.started")&&!exists(d,"stage.complete"));
 choose(d,ARM,0);assert(!commits);reset_io();flash(d,STAGE,0);assert(writes==0);
 assert(!unlinkat(d,"stage.started",0)); /* independent fixture resets, never a field action */
 reset_io();failsync=0;flash(d,STAGE,0);assert(writes==1&&syncs==1&&!exists(d,"stage.complete"));
 assert(!unlinkat(d,"stage.started",0));
 reset_io();flash(d,STAGE,1);assert(checked_media==3&&opens==1&&writes==1&&syncs==1&&orderlog[0]==40);
 choose(d,ARM,1);assert(commits==4);
 const unsigned char armed[]={14,0,1,0,15,5,0,0},settled[]={15,0,1,0,14,0,1,0};
 for(int i=0;i<COPIES;i++)assert(!memcmp(misc[i]+HEAD+8,armed,8));
 choose(d,ARM,0);assert(commits==4);
 /* Actual LK-observed final B attempt and A cold fallback. The field writer
    must reject B even with a valid release key and never confirm that B. */
 live.active=1;strcpy(live.id,"trial-b");strcpy(live.state,"pending");strcpy(live.control,"0e0001000f060000");
 auth(RESTORE,"trial-b",0);auth(ARM,"trial-b",0);choose(d,REARM,0);flash(d,RESTAGE,0);
 set_return("0f0001000e050000");auth(RESTORE,cold_boot,0);
 set_return("0f0001000e060000");auth(RESTORE,cold_boot,1);auth(FINISH,"wrong-boot",0);
 /* A separate cold tmpfs has no stage marker or firmware inputs. */
 assert(!mkdirat(d,"cold",0700));int cold=openat(d,"cold",O_RDONLY|O_DIRECTORY);assert(cold>=0);
 reset_io();
 auth(REARM,"wrong-boot",0);
 strcpy(live.id,"other-cold-return");choose(cold,REARM,0);flash(cold,RESTAGE,0);
 set_return(original);choose(cold,REARM,0);flash(cold,RESTAGE,0);
 set_return("0f0001000e050000");choose(cold,REARM,0);
 set_return("0f0001000e060000");
 live.active=1;choose(cold,REARM,0);live.active=0;
 strcpy(live.state,"confirmed");choose(cold,REARM,0);strcpy(live.state,"recovery");
 invalidsig=1;choose(cold,REARM,0);invalidsig=0;
 noseed=1;choose(cold,REARM,0);noseed=0;
 service_enabled=1;choose(cold,REARM,0);service_enabled=0;
 busy_marker="/tmp/sysupgrade";choose(cold,REARM,0);busy_marker=NULL;
 attached=1;choose(cold,REARM,0);attached=0;
 badreadback=1;choose(cold,REARM,0);badreadback=0;
 assert(!exists(cold,"rearm.started")&&!exists(cold,"restage.started"));
 choose(cold,REARM,rearm_enabled);
 assert(exists(cold,"rearm.started")==rearm_enabled);
 if(rearm_enabled)for(int i=0;i<COPIES;i++)assert(!memcmp(misc[i]+HEAD+8,armed,8));
 choose(cold,REARM,0);flash(cold,RESTAGE,0);
 assert(!exists(cold,"restage.started")&&!close(cold));
 /* A failed replacement consumes the attempt and blocks both commands. */
 assert(!mkdirat(d,"failed",0700));int failed=openat(d,"failed",O_RDONLY|O_DIRECTORY);assert(failed>=0);
 reset_io();flash(failed,RESTAGE,0);assert(exists(failed,"restage.started")==rearm_enabled);
 assert(!exists(failed,"restage.complete")&&!opens&&!writes);
 choose(failed,REARM,0);flash(failed,RESTAGE,0);assert(!opens&&!writes&&!close(failed));
 if(rearm_enabled){
   assert(!mkdirat(d,"orphan",0700));int orphan=openat(d,"orphan",O_RDONLY|O_DIRECTORY);assert(orphan>=0);
   marker(orphan,"restage.complete",1,&live);
   choose(orphan,REARM,0);flash(orphan,RESTAGE,0);
   assert(!exists(orphan,"restage.started")&&!opens&&!writes&&!close(orphan));
 }
 reset_io();flash(d,RESTAGE,rearm_enabled);
 assert(exists(d,"restage.complete")==rearm_enabled);
 if(rearm_enabled){
   assert(!checked_media&&checks==1&&opens==1&&writes==1&&syncs==1&&orderlog[0]==40);
   reset_io();flash(d,RESTAGE,0);assert(!checks&&!opens&&!writes);
   choose(d,REARM,1);choose(d,REARM,0);
 }
 reset_io();choose(d,FINISH,0);assert(!commits);
 for(int i=0;i<2;i++){
   reset_io();failcheck=i;flash(d,RESTORE,0);assert(!writes&&!exists(d,"restore.started"));
   reset_io();failwrite=i;flash(d,RESTORE,0);assert(writes==i+1&&syncs==i&&!exists(d,"restore.complete"));
   choose(d,FINISH,0);assert(!commits);assert(!unlinkat(d,"restore.started",0));
   reset_io();failsync=i;flash(d,RESTORE,0);assert(writes==i+1&&syncs==i+1&&!exists(d,"restore.complete"));
   choose(d,FINISH,0);assert(!commits);assert(!unlinkat(d,"restore.started",0));
 }
 reset_io();badmedia=0;flash(d,RESTORE,0);assert(checked_media==1&&last_original==SIG&&!opens&&!writes);
 reset_io();flash(d,RESTORE,1);assert(checked_media==1&&last_original==SIG&&checks==2&&opens==2&&writes==2&&syncs==2);
 assert(orderlog[0]==42&&orderlog[1]==40);
 choose(d,FINISH,1);
 for(int i=0;i<COPIES;i++)assert(!memcmp(misc[i]+HEAD+8,settled,8));
 choose(d,FINISH,0);assert(commits==4);
 return 0;
}
'''
        cold_boot="00000000-0000-0000-0000-000000000002"
        profile=dict(source_boot="00000000-0000-0000-0000-000000000001", remote=".", run_sha256="bound-by-host",
                     misc_sha256="misc", misc_crc32=[0]*4, original_sha256={str(n):"orig" for n in med_peer.ORDER},
                     inputs={k:dict(name=k,wire_sha="wire",raw_sha="raw",wire_bytes=1,raw_bytes=1)
                             for k in ("candidate","root","original")})
        for binding in ({},{"rearm_boot":cold_boot}):
            with self.subTest(binding=binding), tempfile.TemporaryDirectory(dir=WORK) as td:
                d=Path(td);exe=d/"trial"
                med_peer.write_header(d,profile|binding)
                subprocess.run(["cc","-std=gnu11","-Wall","-Wextra","-Werror","-O1","-x","c","-","-o",exe],
                               cwd=d,input=fixture.replace("@FUNCTIONS@",funcs),text=True,check=True,timeout=12)
                subprocess.run([exe,cold_boot,str(int(bool(binding)))],cwd=d,check=True,stdout=subprocess.PIPE,timeout=5)
