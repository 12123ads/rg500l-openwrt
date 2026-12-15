"""Offline checks for the isolated probe, with no access to MTD or ADB."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import TOP, nandprobe as probe, nfitrial, ubi


class Probe(unittest.TestCase):
    def test_legacy_dmesg_only_accepts_exact_older_bytes(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        old = base/"old"
        new = base/"new"
        old.mkdir()
        new.mkdir()
        raw = b"Oops: historic\n"
        log = old/"dmesg.log"
        log.write_bytes(raw)
        os.utime(log,(1,1))
        (new/"kernel.sha256").touch()
        with patch.object(nfitrial.bench,"pstore_record",return_value=raw):
            self.assertEqual(nfitrial.prior_dmesg(new,"old"),hashlib.sha256(raw).digest())
            with self.assertRaises(ValueError):
                nfitrial.prior_dmesg(new,"../old")
            os.utime(log,(2000000000,2000000000))
            with self.assertRaises(ValueError):
                nfitrial.prior_dmesg(new,"old")
        os.utime(log,(1,1))
        with patch.object(nfitrial.bench,"pstore_record",return_value=raw+b"new fault"):
            with self.assertRaises(ValueError):
                nfitrial.prior_dmesg(new,"old")

    def test_tail_is_only_change(self):
        with patch.object(ubi,"ROOT_LIMIT",4*ubi.PEB):
            raw=b"x"*ubi.PEB
            prefix=raw+b"\xff"*(2*ubi.PEB)
            for active,tail in ((True,probe.pattern()),(False,b"\xff"*ubi.PEB)):
                self.assertEqual(nfitrial.expected_root(raw,active),hashlib.sha256(prefix+tail).hexdigest())
            for invalid in (b"",raw+b"x",4*raw):
                with self.assertRaises(ValueError):
                    nfitrial.expected_root(invalid,False)

    def test_missing_evidence(self):
        log = ("RG-NFI program verified all 64 pages, zero ECC errors\nRG-NFI PASS\n"
               "Bad block table found at page 262080, version 0x01\n"
               "Bad block table found at page 262016, version 0x01\n")
        nfitrial.check_result(log,"program")
        for bad in (log.replace("program","erase"),log+"RG-NFI FAIL",log.replace("262080","0"),
                    log.replace("0x01","0x02"),log.replace("PASS",""),""):
            with self.assertRaises(ValueError):
                nfitrial.check_result(bad,"program")

    def test_read_only_default(self):
        original={29:b"x"*ubi.PEB,28:b"sig",27:b"boot"}
        with (patch.object(nfitrial.trial,"check_host"),
              patch.object(nfitrial,"load_pair",return_value={}),
              patch.object(nfitrial.install,"candidate",return_value=original),
              patch.object(nfitrial.install,"recovery_manifest",return_value={40:"ok",41:"ok"}),
              patch.object(nfitrial.install,"device_digest",return_value="ok"),
              patch.object(nfitrial,"inspect",return_value=(b"boot","ctrl","neighbor")),
              patch.object(nfitrial,"replace_boot") as write,
              patch.object(nfitrial.trial,"choose_a") as select,
              patch.object(nfitrial.subprocess,"run") as launch):
            nfitrial.run("a"*64,"lab")
            write.assert_not_called()
            select.assert_not_called()
            launch.assert_not_called()

    def test_interrupted_pairs_never_reprogram(self):
        expected = {27:"original",29:"blank"}
        probes = {"program":"write-boot","erase":"erase-boot"}
        allowed = {("original","blank"):"restored",
                   ("write-boot","blank"):"restore-boot",
                   ("erase-boot","blank"):"restore-boot",
                   ("write-boot","pattern"):"erase-then-restore"}
        for boot in (*probes.values(),"other","original"):
            for root in ("blank","pattern","partial"):
                with self.subTest(boot=boot,root=root):
                    args = (boot,root,expected,probes,"pattern")
                    if (boot,root) in allowed:
                        self.assertEqual(nfitrial.recovery_action(*args),allowed[boot,root])
                    else:
                        with self.assertRaises(ValueError):
                            nfitrial.recovery_action(*args)

    def test_recovery_gates_and_inspection(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        neighbor = "a"*64
        (temp/"neighbor.sha256").write_text(neighbor+"\n")
        original = {27:b"normal",28:b"signature",29:b"x"*ubi.PEB}
        pair = {"program":b"program","erase":b"erase"}
        sizes = {27:64,28:64,29:2*ubi.PEB}
        def digest(i, raw):
            return nfitrial.install.padded_digest(raw, sizes[i])
        saved = {40:"boot-b",41:"sig-b"}
        state = {**saved,27:digest(27,pair["program"]),28:digest(28,original[28]),
                 29:hashlib.sha256(original[29]+probe.pattern()).hexdigest()}
        console = (b"RG-NFI program verified all 64 pages, zero ECC errors\nRG-NFI PASS\n"
                   b"Bad block table found at page 262080, version 0x01\n"
                   b"Bad block table found at page 262016, version 0x01\n")
        def mock(obj, name, *args, **kwargs):
            return self.enterContext(patch.object(obj,name,*args,**kwargs))
        self.enterContext(patch("builtins.print"))
        mock(ubi,"ROOT_LIMIT",sizes[29])
        mock(nfitrial.backup,"SIZES",sizes)
        mock(nfitrial.trial,"check_host")
        mock(nfitrial.trial,"read",return_value=b"a"*36)
        mock(nfitrial.trial,"control",return_value="ctrl")
        mock(nfitrial.trial,"check_running")
        mock(nfitrial.install,"guard")
        mock(nfitrial.install,"device_digest",side_effect=state.__getitem__)
        adjacent = mock(nfitrial,"check_neighbor")
        record = mock(nfitrial.bench,"pstore_record",return_value=console)
        finish = mock(nfitrial,"finish")
        args = temp,pair,original,saved
        nfitrial.recover(*args,False)
        finish.assert_not_called()
        adjacent.assert_called_once_with(neighbor)
        for bad in (b"",console+b"Oops: fault",console.replace(b"262016",b"999999")):
            record.return_value=bad
            with self.assertRaises(ValueError):
                nfitrial.recover(*args,True)
            finish.assert_not_called()
        record.return_value=console
        for i in state:
            with patch.dict(state,{i:"unexpected"}), self.assertRaises(ValueError):
                nfitrial.recover(*args,True)
            finish.assert_not_called()
        nfitrial.recover(*args,True)
        self.assertEqual(finish.call_args.args[1],("erase",))
        state[29]=digest(29,original[29])
        nfitrial.recover(*args,True)
        self.assertEqual(finish.call_args.args[1],())
        finish.reset_mock()
        rejected = b"scratch checks failed, keeping NAND read-only\nRG-NFI FAIL\n"
        with patch.object(nfitrial, "prior_dmesg", return_value=b"baseline"):
            for bad in (b"",console,rejected+b"erasing one block",rejected+b"writes enabled",
                        rejected+b"Oops: current"):
                record.return_value = bad
                with self.assertRaises(ValueError):
                    nfitrial.recover(*args, True, baseline="old")
                finish.assert_not_called()
            record.return_value = rejected
            with patch.dict(state, {29:hashlib.sha256(original[29]+probe.pattern()).hexdigest()}):
                with self.assertRaises(ValueError):
                    nfitrial.recover(*args, True, baseline="old")
                finish.assert_not_called()
            nfitrial.recover(*args, True, baseline="old")
            self.assertEqual(finish.call_args.args[1],())
        state[27]=digest(27,original[27])
        finish.reset_mock()
        nfitrial.recover(*args,True)
        finish.assert_not_called()

    def test_pattern(self):
        data = probe.pattern()
        self.assertEqual(len(data), ubi.PEB)
        self.assertEqual(len(set(data[i:i+ubi.PAGE] for i in range(0,len(data),ubi.PAGE))), 64)
        self.assertEqual(hashlib.sha256(data).hexdigest(),
                         "dac2b29614eac6e68d6644a97eba25d08ee2789e47dca026d18cc7c749335848")

    def test_readonly_rejection_does_not_start_erase(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        console = ("RG-NFI rejected line 154 errno 0\nRG-NFI FAIL\n"
                   "Bad block table found at page 262080, version 0x01\n"
                   "Bad block table found at page 262016, version 0x01\n")
        def mock(obj, name, **kwargs):
            return self.enterContext(patch.object(obj,name,**kwargs))
        def capture(log, previous):
            (log/"console.log").write_text(console)
            return []
        mock(nfitrial.trial,"check_host")
        mock(nfitrial.bench,"pstore_record",side_effect=[b"old",b"old",b"new"])
        mock(nfitrial.bench,"capture",side_effect=capture)
        mock(nfitrial.install,"guard")
        mock(nfitrial.trial,"read",return_value=b"before")
        select=mock(nfitrial.trial,"choose_a")
        mock(nfitrial.subprocess,"run")
        mock(nfitrial,"wait_b",return_value=b"after")
        checks=[]
        def inspect(want, neighbor):
            checks.append((dict(want),neighbor))
            return b"after","ctrl2",neighbor
        mock(nfitrial,"inspect",side_effect=inspect)
        write=mock(nfitrial,"replace_boot",side_effect=["lab","normal"])
        with self.assertRaisesRegex(ValueError,"rejected before erase"):
            nfitrial.finish(tmp,probe.PHASES,{"program":b"lab","erase":b"erase"},
                            {27:b"normal"},{27:"normal",29:"blank"},"pattern",
                            b"before","ctrl","adjacent")
        self.assertEqual([call.args[3] for call in write.call_args_list],[b"lab",b"normal"])
        self.assertEqual(checks,[({27:"lab",29:"blank"},"adjacent")])
        select.assert_called_once_with("ctrl")
        self.assertFalse((tmp/"erase").exists())

    def test_layout_and_phase(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for path in (TOP/"kernel").glob("*.dtsi"):
            shutil.copy(path,tmp)
        board = tmp/"rg500l.dts"
        shutil.copy(TOP/"kernel/rg500l.dts",board)
        self.enterContext(patch.object(probe.image,"BOARD",board))
        self.enterContext(patch.object(probe,"WORK",tmp))
        original = (tmp/"ab256.dtsi").read_bytes()
        with self.assertRaises(ValueError):
            probe.tree("write")
        root = "/nfi@11005000/nand@0/partitions/"
        dtb=tmp/"test.dtb"
        def get(*args):
            return subprocess.check_output(["fdtget",*args],text=True).strip()
        for phase in probe.PHASES:
            dtb.write_bytes(probe.tree(phase))
            self.assertEqual(get(dtb,"/chosen","rg500l,action"),phase)
            self.assertEqual(get(dtb,root+"partition@235c0000","label"),"rg_scratch")
            self.assertEqual(get("-t","x",dtb,root+"partition@13600000","reg"),"13600000 ffc0000")
            names=get("-l",dtb,root.rstrip("/")).splitlines()
            self.assertEqual([n for n in names if "read-only" not in get("-p",dtb,root+n).split()],
                             ["partition@235c0000"])
        self.assertEqual((tmp/"ab256.dtsi").read_bytes(),original)
        (tmp/"ab256.dtsi").write_bytes(original.replace(b"read-only;",b"",1))
        with self.assertRaisesRegex(ValueError,"layout"):
            probe.tree("program")
