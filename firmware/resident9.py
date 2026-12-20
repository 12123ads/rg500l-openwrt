"""Install a signed resident PPE A from the pinned serial-nine B recovery.

offline constructs and authenticates the exact reset media and writer without USB.
preflight reads B and prints its boot ID. install needs that ID and only selects a
last-attempt A after all three A writes sync. confirm needs the independently
observed A boot ID and release pin. It confirms only A and checks a fresh restart.
status observes the selected field trial or its fallback. verify checks a normal
restart using the durable confirmation intent, even if the host lost its reply.
"""
import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from cryptography.exceptions import InvalidSignature
from kernel import trial
from kernel.mtk import require
from . import (WORK, abbuild, abentry, abfield, abhealth, abrelease as ar, abseed,
               downloadreturn, mtdpolicy, ppe, probetrial9 as field, resident, soak, ubi,
               ubiprobe, upgrade)
from .full import inputs, install as files

FIELD_BOOT_A = "ebf3499e7c9e9a820699a5950b31c029d93dc832a55f371bad960c0c31fd77d7"
RESET = field.SHA(b"reset\n")
GOOD_A = "0f0001000e000100"
HELPER = "rg-resident9"
PPE = "/sys/class/net/eth0/device/rg_ppe"
JOURNAL = WORK / "log/resident9"


def transaction(data, pin, boot):
    require(re.fullmatch(abentry.ID, boot) and re.fullmatch(abentry.SHA, pin), "bad source binding")
    return dict(batch=data["batch"], boot_id=boot, config_sha256=RESET, control=trial.TRY_A,
                manifest_sha256=pin, phase="pending", purpose="resident-a",
                serial=data["serial"], source="b", target="a")


def policy(data, recovery):
    require(data["format"] == ar.FORMAT_V2 and data["serial"] >= ubiprobe.PPE_SERIAL and
            data["batch"] != field.BATCH, "expected a signed resident PPE release")
    for slot in "ab":
        for row, old in zip(data["slots"][slot]["regions"], recovery.slot["regions"], strict=True):
            if old["kind"] == "pinned":
                require(row["kind"] == "clone" and row["sha256"] == old["sha256"],
                        f"release needs a raw-bank change at {row['label']}")


@dataclass
class Stage:
    uploads: list
    raw: bytes
    signature: bytes
    manager: str
    media: str

    def metadata(self):
        return dict(manifest=self.raw.decode("ascii"), signature=self.signature.decode("ascii"),
                    manager=self.manager, media=self.media, helper=self.uploads[0][2])


def prepare(opts, recovery, boot, folder):
    """Consume only the authenticated release, never a caller-supplied UBI or writer."""
    require(field.SHA(recovery.public) == field.KEY, "different field release key")
    with ar._release_tree(opts.release, field.PUBLIC, opts.pin) as (tree, meta):
        raw, signature, data, _ = meta
        policy(data, recovery)
        release = ar.verify(tree, field.PUBLIC, opts.pin, opts.backup,
                            previous=(field.ARCHIVE / "release", field.RELEASE))
        _, pair = release
        # Bind S10/S99 to the implementation which knows this seed. A signed
        # legacy manager would automatically mirror B on this first pending A.
        pins = {r["name"]: r["sha256"] for r in recovery.slot["regions"] if r["kind"] == "pinned"}
        refs = abhealth.references(opts.package, opts.accepted, opts.backup)
        abbuild.headers(folder, pins, refs, opts.backup)
        binary = abbuild.manager(folder, "abmanager.c", sources=abbuild.RUNTIME)
        with upgrade.memory(ubi.payload(pair[0].volume)) as fd:
            require(inputs._read(fd, "usr/sbin/rg-ab", 4 << 20) == binary,
                    "signed A does not contain the protected resident manager")
        manager = field.SHA(binary)
        (folder / "rg-ab").unlink()
        seed = folder / "seed"
        state = abseed.reset_seed(seed, transaction(data, opts.pin, boot))
        abseed._cache_tree(tree, state / "current", raw, release)
        media = ar.materialize(release, "a", seed, folder / upgrade.ROOT)
        # Retain the SHA of the complete boot-bound UBIFS as well as the
        # signed logical root. Never accept a digest supplied over USB.
        (folder / "abresident-input.h").write_text(
            f'#define AB_RESIDENT_SOURCE "{boot}"\n#define AB_RESIDENT_PIN "{opts.pin}"\n'
            f'#define AB_RESIDENT_MEDIA "{media}"\n', encoding="ascii")
        helper = abbuild.manager(folder, "abresident9.c",
                                 sources=("abboard.c", "abtxn.c", "abcache.c", "abinput.c"))
        uploads = [(folder / "rg-ab", HELPER, field.SHA(helper), "700")]
        target = folder / "target"
        target.mkdir(mode=0o700)
        for name, blob in (("manifest.json", raw), ("manifest.sig", signature)):
            path = target / name
            files.put(path, blob, 0o600)
            uploads.append((path, "target/" + name, field.SHA(blob), "600"))
        for name, blob in ((upgrade.SIG, pair[0].bundle.signature), (upgrade.BOOT, pair[0].bundle.boot)):
            path = folder / name
            files.put(path, blob, 0o600)
            uploads.append((path, name, field.SHA(blob), "600"))
        uploads.append((folder / upgrade.ROOT, upgrade.ROOT, media, "600"))
        return Stage(uploads, raw, signature, manager, media)


def _device():
    return field.Device(field._link(field._transport()))


def _source(dev, recovery):
    return field.inspect_b(dev, recovery, FIELD_BOOT_A)


def _save(name, value):
    abfield._save(JOURNAL / (name + ".json"), value)


def _read(name):
    return abfield._read(JOURNAL / (name + ".json"))


def _journal():
    parent = mtdpolicy.private_dir(JOURNAL.parent)
    JOURNAL.mkdir(mode=0o700, exist_ok=True)
    mtdpolicy.private_dir(JOURNAL)
    fd = os.open(parent, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _receipt(action, boot, pin):
    ctrl = trial.TRY_A if action == "commit" else field.RECOVERY
    return f"RG-RESIDENT9 {action} {boot} {pin} {ctrl}\n"


def _selected(pin, recovery):
    mtdpolicy.private_dir(JOURNAL)
    start = _read("started")
    raw, sig = start["manifest"].encode("ascii"), start["signature"].encode("ascii")
    data = ar._metadata(raw, sig, field.PUBLIC, pin)
    policy(data, recovery)
    before = start["before"]
    require(start["pin"] == pin and start["source"] == field.RELEASE and start["port"] == field.PORT and
            before["boot_a"] == FIELD_BOOT_A and before["root_b"] == recovery.slot["root_sha256"] and
            re.fullmatch(abentry.ID, before["boot_id"]) and before["rom_key"] == field.KEY and
            re.fullmatch(abentry.SHA, start["manager"]) and
            _read("selected") == {"receipt": _receipt("commit", before["boot_id"], pin)},
            "missing or inconsistent field install receipt")
    return start, data


def _waiting_ready(dev, deadline):
    while time.monotonic() < deadline:
        marker = dev.read("if test -f /tmp/rg500l/management-ready; then echo ready; else echo waiting; fi")
        if marker == b"ready\n":
            return
        require(marker == b"waiting\n", "invalid management readiness")
        time.sleep(1)
    raise TimeoutError("resident management did not become ready")


def observe(dev, start, data, *, pending):
    before, pin = start["before"], start["pin"]
    require(dev.boot != before["boot_id"], "source B has not left")
    phase = "pending" if pending else "confirmed"
    ctrl = "0f0[56]00000e000100" if pending else "0f0[0-6]01000e000100"
    head = field._heads(dev.read(field.COPIES), ctrl)
    require(head[:16] + head[32:] == before["header"][:16] + before["header"][32:],
            "unrelated control bytes changed")
    abentry._unit(field.BOARD, dev.read)
    require(dev.read("cat /rom/etc/rg500l/release") == ar.marker(data["serial"], data["batch"], "a") and
            field.SHA(dev.read("cat " + field.ROM_KEY)) == field.KEY, "wrong resident ROM")
    require(dev.read("cat /overlay/rg-ab/transaction.json") ==
            abseed._json(transaction(data, pin, before["boot_id"])), "wrong first-boot seed")
    require(dev.read("cat /overlay/rg-ab/applied") == f"{data['batch']} {RESET}\n".encode(),
            "S10 did not apply the clean configuration")
    slot = data["slots"]["a"]
    for prop, key in (("kernel-sha256", "kernel"), ("preinit-sha256", "preinit"),
                      ("root-sha256", "root_sha256")):
        require(dev.read("cat /proc/device-tree/chosen/rg500l," + prop) == slot[key].encode() + b"\0",
                "different boot binding: " + prop)
    status = json.loads(dev.read("/rom/usr/sbin/rg-ab status"), object_pairs_hook=ar._unique)
    expected = dict(result="ok", model=8, active="a", state=phase, phase=phase, serial=data["serial"],
                    batch=data["batch"], control=head[16:32], trust="verified", reason="", evidence="seed")
    require(all(status.get(k) == v for k, v in expected.items()), "wrong resident A state")
    field._hashes(dev, {"/rom/usr/sbin/rg-ab": start["manager"], "/overlay/rg-ab/current/manifest.json": pin})
    dev.read('test "$(cat /sys/class/ubi/ubi0/mtd_num)" = 29\n'
             'test "$(cat /sys/class/ubi/ubi0_0/name)" = rootfs\n'
             'test "$(cat /sys/class/ubi/ubi0_1/name)" = rootfs_data\n'
             'test -f /tmp/rg500l/management-ready\n'
             "test -e /proc/device-tree/ethernet@15100000/rg500l,ppe-forward\n"
             'test ! -e /sys/class/net/eth0/device/rg_ppe_probe\n'
             'test "$(uci -q get firewall.@defaults[0].flow_offloading)" = 1\n'
             'test "$(uci -q get firewall.@defaults[0].flow_offloading_hw)" = 1\n' + field.returnb._ECC)
    sample = ppe.snapshot(dev.read("cat " + PPE).decode("ascii"))
    require(sample["running"] == 1, "resident PPE is not running")
    logs = field._logs(dev, before["logs"])
    up = field._uptime(dev)
    require(not pending or up < 240, "A confirmation window expired")
    require(field._heads(dev.read(field.COPIES), ctrl) == head, "controller changed during observation")
    return dict(boot_id=dev.boot, header=head, uptime=up, logs=logs, phase=phase)


def _wait_network(dev, deadline):
    # S10 initializes management before netifd finishes the first dial.
    # Poll only ubus observations. Never repeat confirmation or a reboot.
    ready = """if wan=$(ubus -t 3 call network.interface.wan status 2>/dev/null) &&
        radio=$(ubus -t 3 call rg500l status 2>/dev/null) &&
        [ "$(jsonfilter -s "$wan" -e '@.up')" = true ] &&
        [ "$(jsonfilter -s "$radio" -e '@.state')" = online ] &&
        [ -s /etc/dropbear/dropbear_ed25519_host_key ] && [ -s /etc/uhttpd.crt ] &&
        [ -s /etc/uhttpd.key ] && pidof dropbear >/dev/null && pidof uhttpd >/dev/null; then
        echo ready
    else
        echo waiting
    fi"""
    while time.monotonic() < deadline:
        state = dev.read(ready)
        if state == b"ready\n":
            return
        require(state == b"waiting\n", "unexpected cellular readiness")
        time.sleep(1)
    raise TimeoutError("cellular session did not become ready")


def _network(dev, data):
    raw = dev.read('id=$(cat /proc/sys/kernel/random/boot_id)\n' + downloadreturn.NETWORK +
                   'printf "%s %s %s %s\\n" "$kernel" "${digest%% *}" "$dev" "$rat"')
    match = re.fullmatch(rf"({abentry.SHA}) ({abentry.SHA}) ({soak.CELL}) (11|13)\n", raw.decode("ascii"))
    require(match and match[1] == data["slots"]["a"]["kernel"], "unverified resident cellular link")
    return dict(config=match[2], interface=match[3], rat=match[4])


def _install(dev, before, pin, prepared):
    require(not any(JOURNAL.iterdir()), "prior field attempt exists; preserve its evidence")
    start = dict(pin=pin, source=field.RELEASE, port=field.PORT, before=before, **prepared.metadata())
    intent = JOURNAL / "started.json"
    with field.stage_files(dev, "rg-resident9", prepared.uploads, intent) as checked:
        # Device check and commit each independently authenticate the physical
        # B, signed target, fixed A destinations, protected banks and all fds.
        command = checked + f"./{HELPER} "
        reply = dev.read(command + "check " + dev.boot, timeout=360)
        require(reply == _receipt("check", dev.boot, pin).encode(), "missing device preflight receipt")
        field._logs(dev, before["logs"])
        reply = dev.read(command + "commit " + dev.boot, timeout=420,
                         before_dispatch=lambda: _save("started", start))
        require(reply == _receipt("commit", dev.boot, pin).encode(), "ambiguous A install; do not resend")
    _save("selected", dict(receipt=reply.decode("ascii")))
    field._reboot(dev, before["header"])
    deadline = time.monotonic() + 195
    active = field._new_boot(dev, deadline)
    _waiting_ready(active, deadline)
    data = ar._metadata(prepared.raw, prepared.signature, field.PUBLIC, pin)
    current = observe(active, start, data, pending=True)
    _save("pending", current)
    return dict(phase="pending", boot_id=active.boot, pin=pin, control=current["header"][16:32])


def confirm(opts, recovery):
    start, data = _selected(opts.pin, recovery)
    dev = _device()
    require(dev.boot == opts.boot_id and dev.boot != start["before"]["boot_id"], "different A boot")
    if (JOURNAL / "pending.json").exists():
        require(_read("pending")["boot_id"] == dev.boot, "not the first observed A boot")
    pending = observe(dev, start, data, pending=True)
    _wait_network(dev, time.monotonic() + 235 - pending["uptime"])
    network = _network(dev, data)
    command = f"/rom/usr/sbin/rg-ab confirm-resident {opts.pin} {dev.boot}"
    require(dev.read(command, before_dispatch=lambda: _save("confirm-started", dict(
        boot_id=dev.boot, header=pending["header"], pin=opts.pin, **network))) == b"",
        "ambiguous A confirmation; do not resend")
    good = observe(dev, start, data, pending=False)
    require(good["header"][16:32] == GOOD_A, "A-only success was not recorded")
    _save("confirmed", good)
    field.reboot_checked(dev, good["header"])
    deadline = time.monotonic() + 200
    returned = field._new_boot(dev, deadline)
    require(returned.boot != start["before"]["boot_id"], "fallback B returned")
    _waiting_ready(returned, deadline)
    return verify(opts.pin, recovery, returned)


def status(pin, recovery):
    start, data = _selected(pin, recovery)
    dev = _device()
    if dev.read("cat /rom/etc/rg500l/release") == ar.marker(9, field.BATCH, "b"):
        before = start["before"]
        require(dev.boot != before["boot_id"], "source B has not restarted")
        fallback = field.inspect_b(dev, recovery, None, before["logs"])
        require(fallback["seed_config"] == before["seed_config"], "different fallback configuration")
        return dict(phase="recovery", boot_id=dev.boot, pin=field.RELEASE, control=field.RECOVERY)
    state = dev.read("cat /tmp/rg500l-resident-state")
    require(state in (b"pending\n", b"confirmed\n"), "unexpected resident state")
    current = observe(dev, start, data, pending=state == b"pending\n")
    return dict(phase=current["phase"], boot_id=dev.boot, pin=pin, control=current["header"][16:32],
                uptime=current["uptime"])


def verify(pin, recovery, dev=None):
    start, data = _selected(pin, recovery)
    intent = _read("confirm-started")
    require(intent["pin"] == pin and re.fullmatch(abentry.ID, intent["boot_id"]),
            "invalid A confirmation intent")
    dev = dev or _device()
    require(dev.boot not in (intent["boot_id"], start["before"]["boot_id"]),
            "an independent normal restart is required")
    result = observe(dev, start, data, pending=False)
    _wait_network(dev, time.monotonic() + 90)
    network = _network(dev, data)
    require(network["config"] == intent["config"], "configuration changed across restart")
    # LK can expose 01 while S99 is clearing this boot's A counter. Require
    # its actual four-copy result with every B and unrelated byte preserved.
    expected = result["header"][:16] + GOOD_A + result["header"][32:]
    deadline = time.monotonic() + 30
    while True:
        head = field._heads(dev.read(field.COPIES), "0f0[01]01000e000100")
        require(head[:16] + head[32:] == expected[:16] + expected[32:], "unrelated control bytes changed")
        if head == expected:
            result["header"] = head
            break
        require(time.monotonic() < deadline, "S99 did not clear the confirmed A retry counter")
        time.sleep(1)
    if not (JOURNAL / "verified.json").exists():
        _save("verified", dict(pin=pin, **result, **network))
    return dict(phase="verified", pin=pin, boot_id=dev.boot, control=result["header"][16:32], **network)


def execute(opts):
    recovery = field.recovery_assets()
    if opts.action == "offline":
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            plan = prepare(opts, recovery, opts.boot_id, Path(tmp))
            data = json.loads(plan.raw)
            a = data["slots"]["a"]
            return dict(phase="offline", pin=opts.pin, source_boot=opts.boot_id, serial=data["serial"],
                        root_lebs=a["root_lebs"], data_lebs=a["data_lebs"], writes=[29, 28, 27, 3],
                        seed=RESET, media=plan.media, manager=plan.manager, helper=plan.uploads[0][2])
    with resident.exclusive():
        if opts.action == "confirm":
            return confirm(opts, recovery)
        if opts.action == "verify":
            return verify(opts.pin, recovery)
        if opts.action == "status":
            return status(opts.pin, recovery)
        dev = _device()
        before = _source(dev, recovery)
        if opts.action == "preflight":
            return dict(phase="preflight", source=field.RELEASE, boot_id=dev.boot, control=field.RECOVERY)
        require(opts.action == "install" and opts.boot_id == dev.boot, "source B changed since preflight")
        _journal()
        require(not any(JOURNAL.iterdir()), "prior install evidence exists; do not resubmit")
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            plan = prepare(opts, recovery, dev.boot, Path(tmp))
            return _install(dev, before, opts.pin, plan)


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("preflight", help="read-only serial-nine recovery identity")
    for action in ("offline", "install", "confirm", "verify", "status"):
        sub = commands.add_parser(action, allow_abbrev=False)
        if action in ("offline", "install"):
            sub.add_argument("release", type=lambda p: Path(p).absolute(), help="signed v2 OTA or directory")
            for name, var in (("backup", "RG_AB_BACKUP"), ("package", "RG_CELLULAR_PACKAGE"),
                              ("accepted", "RG_RESIDENT_BOOT")):
                value = os.environ.get(var)
                sub.add_argument("--" + name, type=lambda p: Path(p).absolute(), required=not value,
                                 default=value, help="build input, defaults to $" + var)
        sub.add_argument("pin", help="independent SHA256 of the signed release manifest")
        if action in ("offline", "install", "confirm"):
            sub.add_argument("--boot-id", required=True, help="source B UUID, or current A UUID for confirm")
    opts = parser.parse_args(argv)
    try:
        if hasattr(opts, "pin"):
            require(re.fullmatch(abentry.SHA, opts.pin), "invalid release pin")
        if hasattr(opts, "boot_id"):
            require(re.fullmatch(abentry.ID, opts.boot_id), "invalid boot ID")
        print(json.dumps(execute(opts), sort_keys=True))
    except (OSError, RuntimeError, KeyError, TypeError, ValueError, InvalidSignature,
            subprocess.SubprocessError) as error:
        # adb commands contain guards, but subprocess errors can also contain
        # private host paths. Only validation diagnostics are suitable for output.
        reason = str(error) if isinstance(error, (ValueError, TimeoutError)) else type(error).__name__
        raise SystemExit("STOP: " + reason) from None


if __name__ == "__main__":
    main()
