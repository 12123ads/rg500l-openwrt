"""One signed, cold-return MED trial on the A38 unit. Offline unless 'capture' or 'field' is explicit."""
import argparse
from dataclasses import dataclass
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import tempfile
import zlib

from kernel import mtk
from kernel.mtk import require
from firmware import PRIVATE, WORK, abbuild, abmedia, abrelease, image, mtdpolicy, persistcheck, upgrade

PIN = "f211df9cced88ef25fb913623329be3c8183024fcf7f8899bbe63467769ffbd5"
BATCH = "8762b30ebcc98de6a06441bf19a8e275"
SETTLED = "0f0001000e000100"
ORDER = (42, 41, 40)
CAPACITY = {42: 256 << 20, 41: 1 << 20, 40: 32 << 20, 3: 1 << 20}
CHOSEN = "/chosen"
BOOTID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
STEP = {"protect": None, "stage": "protect", "arm": "stage", "restore": "arm",
        "finish": "restore", "resume": "finish"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(data):
    return (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def private(path, *, directory=False):
    st = path.lstat()
    require(path.absolute() == path.resolve(strict=True) and st.st_uid == os.getuid() and
            st.st_mode == ((stat.S_IFDIR | 0o700) if directory else (stat.S_IFREG | 0o600)) and
            (directory or st.st_nlink == 1), "private owner, mode and unaliased path required: " + path.name)
    return path


def save(path, data, mode=0o600):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode), "wb") as f:
        os.fchmod(f.fileno(), mode)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def new_output(path):
    require(path.is_absolute() and path.parent.resolve(strict=True) == path.parent,
            "absolute output without symlinks required")
    path.mkdir(mode=0o700)
    return private(path, directory=True)


def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def metadata(folder, name):
    return json.loads(upgrade.read(private(folder / name), 32768))


def release_inputs(ota, public):
    raw, data, bundles = abrelease.authenticate(ota, public, PIN)
    require(data["serial"] == 38 and data["batch"] == BATCH and sha(raw) == PIN, "wrong baseline")
    b = bundles[1]
    require(b.slot == "b", "B38 release required")
    volume = abmedia.validate(b)
    dt = mtk.boot_tree(b.boot)
    kernel = image.validated(b.boot, dt)
    desc = data["slots"]["b"]
    require(sha(volume) == desc["root_sha256"] and sha(kernel) == desc["kernel"], "B38 bindings differ")
    return data, b, volume, dt


def property_value(tree, path, name, kind="s"):
    with upgrade.memory(tree) as fd:
        return subprocess.check_output(["fdtget", "-t", kind, upgrade.proc(fd), path, name],
                                       pass_fds=(fd,), timeout=5).decode().strip()


def tree_properties(tree):
    """Compare dtc's canonical nodes and properties, including reservations."""
    dts = subprocess.check_output(["dtc", "-q", "-s", "-I", "dtb", "-O", "dts"], input=tree, timeout=5)
    result, stack, prefix = {}, [], []
    for line in dts.decode().splitlines():
        line = line.strip()
        if not line:
            continue
        if line.endswith(" {"):
            name = line[:-2]
            stack.append("" if name == "/" else name)
            result["/".join(stack) or "/", None] = True
        elif line == "};":
            stack.pop()
        elif stack:
            require(line.endswith(";"), "unexpected dtc property")
            name = line.split(" = ", 1)[0].rstrip(";")
            result["/".join(stack) or "/", name] = line
        else:
            prefix.append(line)
    require(not stack, "incomplete DT")
    result["", None] = tuple(prefix)
    return result


def trial_tree(base, tree):
    expected, actual = tree_properties(base), tree_properties(tree)
    before = property_value(base, CHOSEN, "bootargs").split()
    args = property_value(tree, CHOSEN, "bootargs").split()
    require(before.count("panic=8") == 1 and args == ["panic=0" if v == "panic=8" else v for v in before],
            "trial changed unrelated boot arguments")
    for name in ("bootargs", "rg500l,action", "rg500l,kernel-sha256", "rg500l,preinit-sha256"):
        expected[CHOSEN, name] = actual[CHOSEN, name]
    expected[CHOSEN, "rg500l,med-trial"] = "rg500l,med-trial;"
    require(expected.pop((image.NAND_PATH, "rg500l,ab-b")) == "rg500l,ab-b;", "not the signed B DT")
    expected[image.NAND_PATH, "rg500l,med-peer"] = "rg500l,med-peer;"
    for n, (_, offset, _) in enumerate(mtdpolicy.geometry()):
        key = (f"{image.PARTITIONS_PATH}/partition@{offset:x}", "read-only")
        if n != 42:
            expected[key] = "read-only;"
        else:
            expected.pop(key, None)
    require(actual == expected, "trial DT changed hardware beyond the isolated MED profile")


def kernel_record(kernel, tree, volume, base, signature):
    config = set(image.image_config(kernel))
    trial_tree(base, tree)
    require(image.MED_TRIAL_CONFIG <= config and not
            {"CONFIG_KEXEC=y", "CONFIG_KEXEC_FILE=y", "CONFIG_HIBERNATION=y"} & config and
            image.MED_TRIAL_MARKER in kernel, "wrong MED kernel configuration")
    action = property_value(tree, CHOSEN, "rg500l,action")
    require(action == "med-peer" and property_value(tree, CHOSEN, "rg500l,med-trial", "bx") == "" and
            property_value(tree, CHOSEN, "rg500l,kernel-sha256") == sha(kernel) and
            property_value(tree, CHOSEN, "rg500l,root-sha256") == sha(volume) and
            property_value(tree, CHOSEN, "rg500l,release") == property_value(base, CHOSEN, "rg500l,release"),
            "trial DT does not bind this kernel and B38 root")
    args = property_value(tree, CHOSEN, "bootargs").split()
    require([arg for arg in args if arg.startswith("panic=")] == ["panic=0"], "automatic panic restart")
    pre = property_value(tree, CHOSEN, "rg500l,preinit-sha256")
    require(re.fullmatch("[0-9a-f]{64}", pre), "missing trial preinit binding")
    return dict(profile="med-peer", release_manifest=PIN, batch=BATCH, slot="b",
                base_dtb_sha256=sha(base), root_sha256=sha(volume), kernel_sha256=sha(kernel),
                preinit_sha256=pre, dtb_sha256=sha(tree),
                retained_B38_root_signature_sha256=sha(signature), retained_B38_root_signature_bytes=len(signature),
                stage_mtd=[40], restore_mtd=[42,40], b41_read_only=True)


def signed_boot_record(boot, volume, base, signature):
    tree = mtk.boot_tree(boot)
    kernel = image.validated(boot, tree)
    return dict(kernel_record(kernel, tree, volume, base, signature), boot_sha256=sha(boot), boot_bytes=len(boot))


def package_outputs(original, volume, base, public, secret, output, kernel, tree, rd, preinit):
    require(kernel.count(rd) == 1 and property_value(tree, CHOSEN, "rg500l,preinit-sha256") == sha(preinit),
            "trial initramfs or preinit binding differs")
    expected = kernel_record(kernel, tree, volume, base, original.signature)
    base_kernel = image.validated(original.boot, base)
    # Newly visible disabled symbols do not change a peripheral's configuration.
    peripheral = re.compile(r"^CONFIG_(?:USB|LEDS|PCI|PHY_MTK|NET_MEDIATEK_SOC|THERMAL)")
    old = {v for v in image.image_config(base_kernel) if peripheral.match(v)}
    new = {v for v in image.image_config(kernel) if peripheral.match(v)}
    require(old == new, "trial changed baseline USB, LED, PCI, PHY or thermal configuration")
    boot = image.sign(kernel, tree)
    record = signed_boot_record(boot, volume, base, original.signature)
    require(record == dict(expected, boot_sha256=sha(boot), boot_bytes=len(boot)), "signed candidate differs")
    message = encode(record)
    sig = upgrade.sign(message, secret)
    upgrade.check_signature(message, sig, public)
    dest = new_output(output)
    save(dest / upgrade.BOOT, boot)
    save(dest / "candidate.sig", sig)
    save(dest / "candidate.json", message)
    return record


def build_candidate(ota, public, secret, linux, output):
    from . import med_peer_kernel
    _, original, volume, base = release_inputs(ota, public)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        artifacts = med_peer_kernel.build(linux, volume, base, Path(tmp))
        return package_outputs(original, volume, base, public, secret, output, *artifacts)


def package_candidate(ota, public, secret, artifacts, output):
    _, original, volume, base = release_inputs(ota, public)
    items = (("Image", image.DT_ADDR-image.LOAD_ADDR), ("med-peer.dtb", 1<<20),
             ("initramfs.cpio.gz", 32<<20), ("01_rg500l_peer", 32768))
    return package_outputs(original, volume, base, public, secret, output,
                           *(upgrade.read(artifacts/name, limit) for name, limit in items))


def verify_candidate(folder, public, volume, base, signature):
    private(folder, directory=True)
    boot = upgrade.read(private(folder / upgrade.BOOT), CAPACITY[40])
    raw = upgrade.read(private(folder / "candidate.json"), 8192)
    upgrade.check_signature(raw, upgrade.read(private(folder / "candidate.sig"), 256), public)
    record = signed_boot_record(boot, volume, base, signature)
    require(raw == encode(record), "candidate transcript differs from verified image")
    return record


def control_capture(raw):
    require(len(raw) == CAPACITY[3], "short misc")
    slots = [raw[i * 262144 + 2048:i * 262144 + 2080] for i in range(4)]
    require(all(s == slots[0] for s in slots[1:]) and slots[0][:16] ==
            b"\0AB0\xff\xff\xff\xff" + bytes.fromhex(SETTLED),
            "source is not settled, confirmed A38 and B38")
    return sha(raw)


def check_padded(path, expected, capacity):
    require(private(path).stat().st_size == capacity and len(expected) <= capacity, "wrong raw size")
    erased = b"\xff" * (256 << 10)
    with path.open("rb") as src:
        require(src.read(len(expected)) == expected, "saved bytes differ from signed B38")
        while block := src.read(len(erased)):
            require(block == erased[:len(block)], "unexpected programmed B38 tail")


def packed_file(src, dest):
    raw = hashlib.sha256()
    with src.open("rb") as data, dest.open("xb") as out:
        os.fchmod(out.fileno(), 0o600)
        with gzip.GzipFile(filename="", fileobj=out, mode="wb", compresslevel=1, mtime=0) as z:
            while block := data.read(256 << 10):
                z.write(block)
                raw.update(block)
        out.flush()
        os.fsync(out.fileno())
    return dict(name=dest.name, raw_sha=raw.hexdigest(), raw_bytes=src.stat().st_size,
                wire_bytes=dest.stat().st_size, wire_sha=file_hash(dest))


def write_header(directory, profile):
    def named(name, value):
        return "#define " + name + " " + json.dumps(value)
    def array(name, keys):
        rows = []
        for key in keys:
            x = profile["inputs"][key]
            rows.append("    {" + ",".join(json.dumps(x[k]) for k in
                        ("name", "wire_sha", "raw_sha", "wire_bytes", "raw_bytes")) + "}")
        return "static const struct peer_input " + name + "[]={\n" + ",\n".join(rows) + "\n};"
    text = [named("PEER_SOURCE_BOOT", profile["source_boot"]), named("PEER_BATCH", BATCH),
            named("PEER_REARM_BOOT", profile.get("rearm_boot", "")),
            named("PEER_RELEASE_SHA", PIN), named("PEER_MISC_SHA", profile["misc_sha256"]),
            named("PEER_RUN_SHA", profile["run_sha256"]), named("PEER_DIRECTORY", profile["remote"]),
            "static const unsigned long peer_misc_crc[]={" +
            ",".join(hex(n)+"UL" for n in profile["misc_crc32"]) + "};",
            "static const char *const peer_original_sha[]={" +
            ",".join(json.dumps(profile["original_sha256"][str(n)]) for n in ORDER) + "};",
            array("peer_stage", ("candidate",)), array("peer_restore", ("root","original"))]
    (directory / "medpeer-pins.h").write_text("\n".join(text) + "\n")


def compile_helper(directory, profile, release, unit_source):
    # ab_expected's clone digests must describe this signed registry. For a
    # supplied payload only its path pattern and geometry are used when parsing.
    pins = {base: row["sha256"] for base, row in zip(abrelease.ORDER, release["slots"]["a"]["regions"], strict=True)
            if base not in abrelease.SYSTEM}
    abbuild.headers(directory, pins, unit_source)
    write_header(directory, profile)
    sources = tuple(x for x in abbuild.RUNTIME if x != "abio.c")
    return abbuild.manager(directory, "medpeer.c", sources=sources)


def bind(ota, public, candidate, capture, dest, unit_source):
    release, b, volume, base = release_inputs(ota, public)
    record = verify_candidate(candidate, public, volume, base, b.signature)
    src = private(capture, directory=True)
    c = metadata(src, "capture.json")
    require(c["release_pin"] == PIN and c["control"] == SETTLED and BOOTID.fullmatch(c["boot_id"]) and
            type(c["s99_enabled"]) is bool and
            c["s99_target"] == ("../init.d/rg-ab" if c["s99_enabled"] else None), "wrong source capture")
    for n in (3, *ORDER):
        path = private(src / f"mtd{n}")
        require(path.stat().st_size == CAPACITY[n] and file_hash(path) == c["sha256"][str(n)],
                f"changed mtd{n} backup")
    raw_misc = (src / "mtd3").read_bytes()
    misc = control_capture(raw_misc)
    crc = [zlib.crc32(memoryview(raw_misc)[i:i+262144]) for i in range(0,len(raw_misc),262144)]
    require(misc == c["sha256"]["3"], "misc changed during binding")
    require(file_hash(private(src / "config.tgz")) == c["config_sha256"], "wrong A configuration backup")
    check_padded(src / "mtd40", b.boot, CAPACITY[40])
    check_padded(src / "mtd41", b.signature, CAPACITY[41])
    with (src / "mtd42").open("rb") as f:
        persistcheck.verify_stream(f, volume, expanded=True, interrupted=True)
    dest = new_output(dest)
    files = {"root": (src / "mtd42", "root.gz"), "original": (src / "mtd40", "original.gz"),
             "candidate": (candidate / upgrade.BOOT, "trial.gz")}
    inputs = {k: packed_file(path, dest / name) for k, (path,name) in files.items()}
    for key, n in (("root", 42), ("original", 40)):
        require(inputs[key]["raw_sha"] == c["sha256"][str(n)], "source changed during compression")
    require(inputs["candidate"]["raw_sha"] == record["boot_sha256"], "candidate changed during compression")
    profile = dict(source_boot=c["boot_id"], release_pin=PIN, usb=c["usb"], serial=c["serial"],
                   observation=dict(unit_sha256=abbuild._unit(unit_source),
                       **{k: record[k] for k in ("kernel_sha256", "root_sha256", "preinit_sha256")}),
                   misc_sha256=misc, misc_crc32=crc, original_s99_enabled=c["s99_enabled"],
                   config_sha256=c["config_sha256"], inputs=inputs,
                   original_sha256={str(n): c["sha256"][str(n)] for n in ORDER})
    profile["run_sha256"] = sha(encode(profile))
    profile["remote"] = "/tmp/rg500l/med-peer-" + profile["run_sha256"][:16]
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        helper = compile_helper(Path(tmp), profile, release, unit_source)
        save(dest / "medpeer", helper, 0o700)
        profile["helper_sha256"] = sha(helper)
    save(dest / "field.json", encode(profile))
    return {"run_sha256": profile["run_sha256"], "field_pin": sha(encode(profile))}


@dataclass(frozen=True)
class Device:
    serial: str
    usb: str

    def present(self):
        require(re.fullmatch("[A-Za-z0-9_.:-]{1,128}", self.serial) and
                re.fullmatch(r"usb:[0-9]+-[0-9]+(?:\.[0-9]+)*", self.usb), "invalid USB transport")
        rows = subprocess.check_output(["adb","devices","-l"], timeout=5).decode().splitlines()[1:]
        rows = [s.split() for s in rows if s.strip()]
        require(len(rows) == 1 and rows[0][:2] == [self.serial, "device"] and self.usb in rows[0][2:],
                "unique approved USB ADB transport is unavailable")

    def shell(self, cmd, timeout=12, *, evidence=None):
        self.present()
        end = "RG_MED_PEER_COMMAND_COMPLETE"
        # Legacy adbd can exit zero after a remote shell error. Require an
        # explicit final line reached only after the shell succeeded.
        argv = ["adb", "-s", self.serial, "shell", "set -eu; set -o pipefail; " + cmd + "; echo " + end]
        try:
            result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            if evidence is not None:
                save(evidence, exc.stdout or b"")
            raise
        if evidence is not None:
            save(evidence, result.stdout)
        lines = result.stdout.decode().replace("\r", "").splitlines()
        require(result.returncode == 0 and lines and lines[-1] == end, "device command did not complete")
        return "\n".join(lines[:-1])

    def status(self, *, recovering=False):
        obj = json.loads(self.shell("/rom/usr/sbin/rg-ab status"))
        require(obj.get("result") == "ok" and obj.get("active") == "a" and obj.get("serial") == 38 and
                obj.get("batch") == BATCH and obj.get("trust") == "verified" and
                (not obj.get("reason") or (recovering and obj.get("state") == "recovery" and
                 obj.get("phase") == "complete" and obj.get("reason") == "incomplete")),
                "verified same-unit A38 required")
        return obj

    def startup_enabled(self):
        state = self.shell(
            "cmp /etc/init.d/rg-ab /rom/etc/init.d/rg-ab; cmp /etc/rc.common /rom/etc/rc.common; "
            "active=disabled; for entry in /etc/rc.d/[SK][0-9][0-9]rg-ab; do "
            "if test ! -e \"$entry\" && test ! -L \"$entry\"; then continue; fi; "
            "test \"$entry\" = /etc/rc.d/S99rg-ab; test -L \"$entry\"; test -e \"$entry\"; "
            "test \"$(readlink \"$entry\")\" = ../init.d/rg-ab; active=enabled; done; echo \"$active\"")
        require(state in ("enabled","disabled"), "unexpected A38 boot service layout")
        return state == "enabled"

    def healthy(self, number):
        require(number in CAPACITY, "outside the approved backup set")
        fields = ("ecc_failures", "corrected_bits", "bad_blocks")
        values = self.shell("cat " + " ".join(f"/sys/class/mtd/mtd{number}/{v}" for v in fields))
        require(values.splitlines() == ["0"] * len(fields), f"unhealthy mtd{number}")
        return dict.fromkeys(fields, 0)

    def read_file(self, remote, path, timeout):
        self.present()
        with path.open("xb") as dst:
            os.fchmod(dst.fileno(), 0o600)
            subprocess.run(["adb","-s",self.serial,"exec-out","cat",remote], stdout=dst,
                           check=True, timeout=timeout)
            dst.flush()
            os.fsync(dst.fileno())

    def push(self, path, remote, mode, digest):
        self.present()
        subprocess.run(["adb","-s",self.serial,"push",str(path),remote],
                       stdout=subprocess.DEVNULL, check=True, timeout=180)
        self.shell(f"chmod {mode:o} {remote}; test \"$(sha256sum {remote} | cut -d' ' -f1)\" = {digest}", 60)


def capture(device, dest):
    """Collect a completed INSTALL.md checkpoint plus detached B. Never reboot."""
    status = device.status()
    require(status["state"] == "confirmed" and status["control"] == SETTLED and
            status["phase"] in ("complete", "standby"),
            "source must be confirmed with a completed copy or verified standby seed")
    boot = device.shell("cat /proc/sys/kernel/random/boot_id")
    require(BOOTID.fullmatch(boot), "invalid source boot")
    private_backup = "/tmp/rg-ab-slot.tgz"
    digest = device.shell(f"sha256sum {private_backup} | cut -d' ' -f1")
    require(re.fullmatch("[0-9a-f]{64}", digest), "fresh standard A configuration checkpoint required")
    device.shell(f"/rom/usr/sbin/rg-ab check-slot b {boot} {PIN} {digest}", 180)
    enabled = device.startup_enabled()
    dest = new_output(dest)
    device.read_file(private_backup, dest / "config.tgz", 60)
    require(file_hash(dest / "config.tgz") == digest, "configuration transfer mismatch")
    hashes, health = {}, {}
    for n in (3, *ORDER):
        path = dest / f"mtd{n}"
        device.healthy(n)
        device.read_file(f"/dev/mtd{n}ro", path, 240)
        require(path.stat().st_size == CAPACITY[n], f"incomplete raw mtd{n} capture")
        health[str(n)] = device.healthy(n)
        hashes[str(n)] = file_hash(path)
    control_capture((dest / "mtd3").read_bytes())
    require(device.shell("cat /proc/sys/kernel/random/boot_id") == boot and device.status() == status,
            "source changed during capture")
    save(dest / "capture.json", encode(dict(serial=device.serial, usb=device.usb, release_pin=PIN,
         s99_enabled=enabled, s99_target="../init.d/rg-ab" if enabled else None, boot_id=boot, config_sha256=digest,
         sha256=hashes, media_health=health, control=SETTLED)))


def bound_field(folder, field_pin):
    private(folder, directory=True)
    raw = upgrade.read(private(folder / "field.json"), 32768)
    require(re.fullmatch("[0-9a-f]{64}", field_pin) and sha(raw) == field_pin, "wrong independent field pin")
    p = json.loads(raw)
    release = p["run_sha256"]
    body = {k: v for k, v in p.items() if k not in ("run_sha256", "remote", "helper_sha256")}
    require(sha(encode(body)) == release, "altered run binding")
    require(re.fullmatch("[0-9a-f]{64}", release) and p["release_pin"] == PIN and
            p["remote"] == "/tmp/rg500l/med-peer-" + release[:16], "invalid bound field directory")
    return p


def field(folder, op, expected_boot, field_pin, *, cold_return=False):
    require((op == "restore") == cold_return,
            "restore needs the operator's actual full power/USB cut and normal A return")
    p = bound_field(folder, field_pin)
    release, remote = p["run_sha256"], p["remote"]
    prior = STEP[op]
    if prior:
        prev = metadata(folder, prior + ".complete.json")
        require(prev["run"] == release and prev["op"] == prior and
                (op in ("restore","resume") or prev["boot"] == expected_boot),
                "previous phase not authenticated for this boot")
    device = Device(p["serial"], p["usb"])
    returning = op in ("restore", "finish", "resume")
    status = device.status(recovering=returning)
    boot = device.shell("cat /proc/sys/kernel/random/boot_id")
    require(BOOTID.fullmatch(boot) and boot == expected_boot, "wrong requested boot")
    require(returning == (boot != p["source_boot"]), "wrong source/return boot")
    if op in ("protect","stage","arm"):
        require(status["control"] == SETTLED and status["state"] == "confirmed", "source changed")
    elif op == "resume":
        # On a subsequent confirmed A boot the resident peer receipt normalizes
        # only the active slot's retry nibble (ab_factory_slots: 0 through 6).
        # On the boot that finished the write the exact requested word is required.
        control = status["control"]
        if prev["boot"] != boot:
            require(status["state"] == "confirmed" and re.fullmatch(r"0f0[0-6]01000e000100",control),
                    "later A boot does not match the original confirmed pair")
            control = control[:3] + "0" + control[4:]
        require(control == SETTLED and status["phase"] in ("complete", "standby") and status["trust"] == "verified" and
                not status["reason"] and prev.get("expected_control_after") == SETTLED and
                prev.get("misc_copies_written_synced") == [3,2,1,0], "original A38 control not restored")
    else:
        require(status["state"] == "recovery" and re.fullmatch("0f0[0-5]01000e060000",status["control"]),
                "not the expected LK cold return to A")
    request = dict(run=release, boot=boot, op=op)
    if cold_return:
        request["operator_confirmed_full_power_return"] = True
    requested = folder / (op+".requested.json")
    if op == "resume" and requested.exists():
        initial = metadata(folder,requested.name)
        require(initial["run"] == release and initial["op"] == "resume", "wrong original resume request")
    else:
        save(requested, encode(request))
    if op == "protect":
        service = json.loads(device.shell("""ubus call service list '{"name":"rg-ab"}'"""))
        require(not any(v.get("running") for v in service.get("rg-ab",{}).get("instances",{}).values()),
                "A38 boot reconciliation is still running")
        require(device.startup_enabled() == p["original_s99_enabled"], "A38 boot service changed since capture")
        if p["original_s99_enabled"]:
            device.shell("/etc/init.d/rg-ab disable; sync")
            require(not device.startup_enabled(), "A38 boot service is still enabled")
    elif op == "resume":
        active = device.startup_enabled()
        complete = folder / "resume.complete.json"
        if complete.exists():
            previous = metadata(folder,complete.name)
            require(previous["run"] == release and previous["op"] == "resume" and
                    active == p["original_s99_enabled"], "completed service restoration changed")
            return previous
        require(p["original_s99_enabled"] or not active, "originally disabled boot service was enabled")
        names = ("medpeer","root.gz","original.gz","restore.started","restore.complete","finish.started")
        device.shell(f"test ! -L {remote}; if test -e {remote}; then test -d {remote}; rm -f " +
                     " ".join(remote+"/"+n for n in names) + f"; rmdir {remote}; fi")
        if p["original_s99_enabled"] and not active:
            device.shell("/etc/init.d/rg-ab enable; sync")
        require(device.startup_enabled() == p["original_s99_enabled"], "A38 boot service restoration failed")
        request["s99_enabled"] = p["original_s99_enabled"]
    else:
        if op in ("stage", "restore"):
            keys = ("candidate",) if op == "stage" else ("root","original")
            selected = [p["inputs"][k] for k in keys]
            for x in selected:
                require(x["name"] in ("root.gz","trial.gz","original.gz") and
                        file_hash(private(folder / x["name"])) == x["wire_sha"], "staged input changed")
            helper = folder / "medpeer"
            require(helper.lstat().st_mode == (stat.S_IFREG|0o700) and
                    file_hash(helper) == p["helper_sha256"], "helper changed")
            required = sum(x["wire_bytes"] for x in selected) + helper.stat().st_size
            free = device.shell("df -Pk /tmp | tail -1 | awk '{print $4}'; "
                                "awk '/^MemAvailable:/ {print $2}' /proc/meminfo").splitlines()
            require(len(free)==2 and min(map(int,free))*1024 >= required+(8<<20), "insufficient private RAM staging")
            device.shell(f"umask 077; test -d /tmp/rg500l; mkdir {remote}")
            device.push(helper, remote+"/medpeer", 0o700, p["helper_sha256"])
            for x in selected:
                device.push(folder/x["name"], remote+"/"+x["name"], 0o600, x["wire_sha"])
        output = device.shell(" ".join(map(shlex.quote,[remote+"/medpeer", op, boot])), 600,
                              evidence=folder/(op+".device.txt"))
        written = {"stage": (40,), "restore": (42,40)}.get(op, ())
        expected = [f"{state} mtd{n}" for n in written for state in ("writing","synced")]
        if written:
            request["firmware_regions_written_synced"] = list(written)
        if op in ("arm","finish"):
            end = "0e0001000f050000" if op == "arm" else SETTLED
            expected = [f"{state} misc copy {i}" for i in (3,2,1,0) for state in ("writing","synced")]
            expected.append(f"expected misc control {status['control']} -> {end}")
            request["control_before"] = status["control"]
            request["expected_control_after"] = end
            request["misc_copies_written_synced"] = [3,2,1,0]
        require(output.splitlines() == [*expected, f"med-peer {op} complete"], "missing field phase receipt")
        request["output"] = output
    save(folder / (op+".complete.json"), encode(request))
    return request


def trial_device(profile, boot):
    """RAM upper may change iSerial. Bind read-only discovery to the pinned unit."""
    rows = subprocess.check_output(["adb", "devices", "-l"], timeout=5).decode().splitlines()[1:]
    rows = [row.split() for row in rows if row.strip()]
    require(len(rows) == 1 and len(rows[0]) > 2 and rows[0][1] == "device" and
            profile["usb"] in rows[0][2:], "unique trial USB transport is unavailable")
    device = Device(rows[0][0], profile["usb"])
    data = device.shell(
        "cat /proc/sys/kernel/random/boot_id; "
        "tr -d '\\000' </proc/device-tree/chosen/rg500l,action; echo; "
        "test -e /proc/device-tree/chosen/rg500l,med-trial; "
        "cat /sys/class/ubi/ubi0/mtd_num /tmp/rg500l-med-peer; "
        "dd if=/proc/device-tree/chosen/atag,devinfo bs=4 skip=13 count=4 2>/dev/null | "
        "hexdump -v -e '4/4 \"%08x\"'; echo; "
        "for b in 0 1 2 3; do hexdump -v -s \"$((b * 262144 + 2056))\" -n 8 "
        "-e '8/1 \"%02x\"' /dev/mtd3ro; echo; done; "
        "for prop in kernel-sha256 root-sha256 preinit-sha256; do "
        "tr -d '\\000' <\"/proc/device-tree/chosen/rg500l,$prop\"; echo; done").splitlines()
    pins = profile["observation"]
    require(len(data) == 12 and data[:4] == [boot, "med-peer", "42", "final-pending"] and
            re.fullmatch("[0-9a-f]{32}", data[4]) and sha(data[4].encode()) == pins["unit_sha256"] and
            data[5:9] == ["0e0001000f060000"] * 4 and
            data[9:] == [pins[k] for k in ("kernel_sha256", "root_sha256", "preinit_sha256")],
            "USB transport is not the bound unit and final-attempt MED candidate")
    return device


def observe(folder, field_pin, boot, *, traffic=False):
    """One explicit sample on a running B. No wait, dialing, reset or device file writes."""
    p = bound_field(folder, field_pin)
    require(BOOTID.fullmatch(boot) and boot != p["source_boot"] and
            metadata(folder,"arm.complete.json")["run"] == p["run_sha256"] and
            not (folder/"restore.requested.json").exists(), "outside the armed B trial")
    device = trial_device(p, boot)
    label = "traffic" if traffic else "first"
    attrs = ("state","fault","counters","last_error","logger_reply","unknown_status","rx_snapshot")
    identity = ("test \"$(cat /proc/sys/kernel/random/boot_id)\" = " + boot +
                "; test \"$(tr -d '\\000' </proc/device-tree/chosen/rg500l,action)\" = med-peer"
                "; test -e /proc/device-tree/chosen/rg500l,med-trial"
                "; test \"$(cat /sys/class/ubi/ubi0/mtd_num)\" = 42"
                "; test \"$(cat /tmp/rg500l-med-peer)\" = final-pending")
    find_owner = ("owner=''; for d in /sys/bus/platform/drivers/rg500l-med-trial/*; do "
                  "if test -r \"$d/state\"; then test -z \"$owner\"; owner=$d; fi; done")
    def sample():
        command = (identity + "; " + find_owner +
                   "; if test -n \"$owner\"; then for a in " + " ".join(attrs) +
                   "; do echo \"[$a]\"; cat \"$owner/$a\" || echo unavailable; done; "
                   "else echo '[state]'; echo unbound; fi")
        return device.shell(command)
    snap = sample()
    result = dict(run=p["run_sha256"],boot=boot,serial=device.serial,usb=device.usb,
                  label=label,before=snap)
    save(folder/(label+".requested.json"),encode(result))

    def command_or_capture(cmd, timeout=12):
        try:
            return device.shell(cmd, timeout)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            result["stopped"] = type(exc).__name__
            try:
                result["after"] = sample()
            except (ValueError, OSError, subprocess.SubprocessError):
                result["after"] = "same B no longer observable"
            save(folder/(label+".stopped.json"),encode(result))
            raise

    if traffic:
        first = metadata(folder,"first.complete.json")
        require(first["boot"] == boot and first["run"] == p["run_sha256"], "first sample from another boot")
        ready = re.search(r"(?m)^\[state\]\n(?:ready|logger-done)$",snap)
        healthy = re.search(r"(?m)^\[fault\]\nnone$",snap)
        wan = json.loads(command_or_capture(identity+"; ubus call network.interface.wan status"))
        iface = wan.get("l3_device","")
        if ready and healthy and wan.get("up") and re.fullmatch(r"ccmni[0-9]+",iface):
            # Recheck the owner before each request. HEAD bounds transferred
            # application data; a failed GET/transfer is never retried.
            command = (identity + "; " + find_owner +
                       "; test -n \"$owner\"; test \"$(cat \"$owner/fault\")\" = none; "
                       "case \"$(cat \"$owner/state\")\" in ready|logger-done) ;; *) exit 1;; esac; ")
            result["wan"] = iface
            result["dns"] = command_or_capture(command + "if command -v nslookup >/dev/null && command -v timeout >/dev/null; then "
                                         "timeout 5 nslookup www.baidu.com 127.0.0.1 || echo DNS_FAILED; "
                                         "else echo unavailable; fi",8)
            for family in (4,6):
                result[f"https{family}"] = command_or_capture(command +
                    "if command -v curl >/dev/null; then "
                    f"if curl -sS --noproxy '*' --interface {iface} -{family} -I --connect-timeout 2 "
                    "--max-time 4 -o /dev/null -w 'http=%{http_code} tls=%{ssl_verify_result} remote=%{remote_ip}' "
                    "https://www.baidu.com/; then echo ' exit=0'; else echo \" exit=$?\"; fi; "
                    "elif test -x /bin/uclient-fetch && command -v timeout >/dev/null; then "
                    f"routes=$(ip -{family} route show default | awk '{{for(i=1;i<NF;i++) if($i==\"dev\") print $(i+1)}}' | sort -u); "
                    f"if test \"$routes\" = {iface}; then echo 'client=uclient-fetch unique-default={iface}'; "
                    f"if timeout 5 /bin/uclient-fetch -{family} -T 3 --no-proxy --spider https://www.baidu.com/ 2>&1; "
                    "then echo 'exit=0'; else echo \"exit=$?\"; fi; "
                    "else echo 'not probed: no unique cellular default'; fi; else echo unavailable; fi",8)
            result["after"] = sample()
        else:
            result["network_skipped"] = "MED owner or WAN is not ready"
    command_or_capture(identity)
    save(folder/(label+".complete.json"),encode(result))
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="op",required=True)
    for name in ("build","package","verify","bind"):
        q = sub.add_parser(name)
        q.add_argument("--ota",type=Path,required=True)
        q.add_argument("--public",type=Path,required=True)
        if name in ("build","package"):
            q.add_argument("--secret",type=Path,required=True)
            q.add_argument("--linux" if name == "build" else "--artifacts",type=Path,required=True)
        else: q.add_argument("--candidate",type=Path,required=True)
        if name != "verify": q.add_argument("--output",type=Path,required=True)
        if name == "bind":
            q.add_argument("--capture",type=Path,required=True)
            q.add_argument("--unit-source",type=Path,default=PRIVATE/"original")
    q=sub.add_parser("capture")
    q.add_argument("--serial",required=True)
    q.add_argument("--usb",required=True)
    q.add_argument("--output",type=Path,required=True)
    q=sub.add_parser("observe")
    q.add_argument("--bundle",type=Path,required=True)
    q.add_argument("--boot-id",required=True)
    q.add_argument("--field-pin",required=True)
    q.add_argument("--traffic",action="store_true")
    q=sub.add_parser("field")
    q.add_argument("phase",choices=list(STEP))
    q.add_argument("--bundle",type=Path,required=True)
    q.add_argument("--boot-id",required=True)
    q.add_argument("--field-pin",required=True)
    q.add_argument("--cold-return",action="store_true",
                   help="For restore only: operator has completed the full power cut and A has returned")
    a=cli.parse_args()
    for k,v in vars(a).items():
        if isinstance(v,Path): setattr(a,k,v.absolute())
    os.umask(0o077)
    if a.op=="build": result=build_candidate(a.ota,a.public,a.secret,a.linux,a.output)
    elif a.op=="package": result=package_candidate(a.ota,a.public,a.secret,a.artifacts,a.output)
    elif a.op=="verify":
        _,b,v,t=release_inputs(a.ota,a.public)
        result=verify_candidate(a.candidate,a.public,v,t,b.signature)
    elif a.op=="bind": result=bind(a.ota,a.public,a.candidate,a.capture,a.output,a.unit_source)
    elif a.op=="capture": result=capture(Device(a.serial,a.usb),a.output)
    elif a.op=="observe": result=observe(a.bundle,a.field_pin,a.boot_id,traffic=a.traffic)
    else: result=field(a.bundle,a.phase,a.boot_id,a.field_pin,cold_return=a.cold_return)
    if result is not None: print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
