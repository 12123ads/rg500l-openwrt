"""Run two signed factory OTAs through OpenWrt sysupgrade and S99 on shared QEMU NAND."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
from types import SimpleNamespace
import uuid

from kernel.mtk import require
from firmware import WORK, abrelease, abseed, mtdpolicy, persistcheck, ubi
from firmware.sim import abcycle, abpreloader


def control(slot, active, peer):
    return bytes.fromhex(active + peer if slot == "a" else peer + active)


def check_extent(medium, row, length, expected):
    """Authenticate the data bytes and erased tail at the physical PMT offset."""
    label, size = row["label"], row["capacity"]
    require(0 < length <= size, "invalid image length for " + label)
    data, whole = hashlib.sha256(), hashlib.sha256()
    for pos in range(0, size, 1 << 20):
        chunk = medium.read(row["offset"] + pos, min(1 << 20, size - pos))
        whole.update(chunk)
        used = min(len(chunk), max(0, length - pos))
        data.update(memoryview(chunk)[:used])
        require(chunk.count(255, used) == len(chunk) - used, "dirty erased tail in " + label)
    require(data.hexdigest() == expected, "unexpected NAND content in " + label)
    return whole.hexdigest()


def check_unpaired(medium):
    paired = {i for pair in abrelease.slot_pairs().values() for i in pair}
    for i, (name, start, size) in enumerate(mtdpolicy.geometry()):
        page = start // abcycle.PAGE
        bits = medium.bitmap[page//8:(page + size//abcycle.PAGE)//8]
        if i == 3:
            require(bits == (b"\x01" + bytes(7))*4, "unexpected write outside the four misc records")
        elif i not in paired:
            require(not any(bits), "unexpected programmed page in " + name)
    require(not any(medium.bitmap[(start+size)//abcycle.PAGE//8:]), "NAND spare tail was written")


def inspect_slot(medium, release, slot, staged_root=None):
    manifest, candidates = release
    desc = manifest["slots"][slot]
    rows = desc["regions"]
    report = {}
    for base, row in zip(abrelease.ORDER, rows, strict=True):
        if base != "rootfs":
            whole = check_extent(medium, row, row["length"], row["sha256"])
            report[base] = dict(mtd=row["mtd"], sha256=whole, kind=row["kind"])
        else:
            # rootfs_data changes when mounted. Check its volume table and
            # the exact signed logical root on both slots. For a fresh write
            # also authenticate every physical byte of the materialized UBI.
            evidence = persistcheck.verify_stream(abcycle.Partition(medium, slot),
                candidates["ab".index(slot)].volume, expanded=True, interrupted=staged_root is None)
            require(evidence["root_sha256"] == desc["root_sha256"], "wrong logical " + row["label"])
            item = dict(mtd=row["mtd"], ubi=evidence)
            if staged_root is not None:
                length, digest = staged_root
                require(length % ubi.PEB == 0, "unrounded materialized UBI")
                item.update(length=length, media_sha256=digest,
                            sha256=check_extent(medium, row, length, digest))
            report[base] = item
    return report


def check_trace(output, slot, submitting, selected, release, desired):
    peer = "b" if slot == "a" else "a"
    lines = output.decode(errors="replace").splitlines()
    require(not any("ABFACTORY STOP" in s or "RG-AB STOP" in s or "Kernel panic" in s for s in lines),
            "factory guest stopped")
    require(lines.count("ABCYCLE BOOT " + slot) == 1, "missing selected-slot boot")
    boot, = [s.split() for s in lines if s.startswith("ABFACTORY BOOT ")]
    require(len(boot) == 9 and boot[2:5] == [slot, str(release["serial"]), release["batch"]]
            and str(uuid.UUID(boot[5])) == boot[5] and boot[7] == selected.hex()
            and boot[6] == ("confirmed" if submitting else "pending")
            and re.fullmatch("[0-9a-f]{64}", boot[8]), "wrong mounted generation or boot state")
    rows = desired["slots"][peer]["regions"]
    order = (14, 13, 12, *range(12), 15)
    supplied = [i for i in order if rows[i]["kind"] == "system" or
                (submitting and rows[i]["kind"] == "payload")]
    labels = [rows[i]["label"] for i in [*supplied, *(j for j in order if j not in supplied)]]
    media, = [s.split() for s in lines if s.startswith("ABCYCLE MEDIA ")]
    seed, = [s.removeprefix("ABCYCLE SEED ") for s in lines if s.startswith("ABCYCLE SEED ")]
    require(re.fullmatch("[0-9a-f]{64}", seed), "missing programmed configuration digest")
    require(len(media) == 4 and media[2].isdigit() and re.fullmatch("[0-9a-f]{64}", media[3]),
            "missing successful UBI write digest")
    # Check the interleaving, not just each list. No write may precede the
    # source operation, follow selection, or follow a successful S99 return.
    observed = [s for s in lines if s.startswith(("ABCYCLE WRITE ", "ABCYCLE CONTROL ",
        "ABCYCLE MEDIA ", "ABCYCLE SEED ", "ABCYCLE RESTART", "ABFACTORY S99 ", "ABFACTORY TEST ",
        "ABFACTORY APPLY ", "ABFACTORY DONE"))]
    good = control(slot, "0f000100", "0e000100").hex()
    result = dict(slot=slot, serial=release["serial"], batch=release["batch"],
                  boot_id=boot[5], state=boot[6], applied=boot[8], selected=selected.hex())
    writes = ["ABCYCLE WRITE " + label for label in labels]
    if submitting:
        test, = [s.split() for s in lines if s.startswith("ABFACTORY TEST ")]
        require(test == ["ABFACTORY", "TEST", good], "wrong source control at preflight")
        tagged = control(slot, "0f000102", "0e000000").hex()
        finish = control(peer, "0f030000", "0e000100").hex()
        expected = ["ABFACTORY S99 BEGIN", "ABCYCLE CONTROL " + good, "ABFACTORY S99 END 0",
                    " ".join(test), "ABFACTORY APPLY " + good, "ABCYCLE CONTROL " + tagged,
                    *writes, " ".join(media), "ABCYCLE SEED " + seed, "ABCYCLE CONTROL " + finish, "ABCYCLE RESTART"]
        require("Restarting system" in output.decode(errors="replace"), "missing upgrade reboot")
        result["exported"] = seed
    else:
        cleared = control(slot, "0f000000", "0e000100").hex()
        finish = good
        expected = ["ABFACTORY S99 BEGIN", "ABCYCLE CONTROL " + cleared, *writes,
                    " ".join(media), "ABCYCLE SEED " + seed, "ABCYCLE CONTROL " + good, "ABFACTORY S99 END 0",
                    "ABFACTORY DONE"]
        require(b"Restarting system" not in output, "S99 restarted the confirmed slot")
        status, = [json.loads(s.removeprefix("ABFACTORY STATUS "), object_pairs_hook=abrelease._unique)
                   for s in lines if s.startswith("ABFACTORY STATUS ")]
        require(status["active"] == slot and status["state"] == "confirmed" and
                status["serial"] == release["serial"] and status["batch"] == release["batch"] and
                status["phase"] == "complete" and status["control"] == good and not status["reason"] and
                status["trust"] == "verified" and status["evidence"] == "receipt", "incomplete S99 receipt")
        result["status"] = status
    require(observed == expected, "wrong write, selection or S99 order: " + repr(observed))
    result.update(writes=labels, controls=[s.rsplit(" ", 1)[1] for s in observed
                                          if s.startswith("ABCYCLE CONTROL ")])
    return result, bytes.fromhex(finish), (int(media[2]), media[3])


def direction(opts, loader, dest, old, new, seeded, source):
    dest.mkdir(mode=0o700)
    peer = "b" if source == "a" else "a"
    before = control(source, "0f000100", "0e000100")
    pair = list(seeded)
    result = []
    with tempfile.TemporaryDirectory(dir=dest) as raw:
        disk = Path(raw)
        abcycle.prepare_simulator(disk, opts.linux, opts.token)
        for step, slot in enumerate((source, peer)):
            submitting = step == 0
            active = "ab".index(slot)
            chosen, selected = abcycle.decide(loader, before)
            require(chosen == slot and selected == control(slot,
                    "0f010100" if submitting else "0f040000", "0e000100"),
                    "unexpected original preloader decision")
            action = "factory-submit" if submitting else "factory-confirm"
            cmd = (f"console=ttyAMA0 panic=1 usbcore.nousb loglevel=5 rgtest={opts.token} "
                   f"bootslot={slot} rgstage={action}")
            folder = dest / action
            folder.mkdir(mode=0o700)
            with tempfile.TemporaryDirectory(dir=folder) as name:
                tmp = Path(name)
                abcycle.ramdisk(opts, disk, tmp, pair, submitting, active, before, selected,
                                cmd, action, (old if submitting else new)[0]["serial"])
                print(source, action, slot, before.hex(), selected.hex(), flush=True)
                output, elapsed = abcycle.execute(opts, disk, tmp, folder, cmd,
                                                     mtdpolicy.release_action(slot))
            try:
                event, finish, staged = check_trace(output, slot, submitting, selected,
                                                   (old if submitting else new)[0], new[0])
                medium = abcycle.Medium(disk / "flash", opts.token)
                copies = abcycle.records(medium)
                require(copies == [finish]*4 and medium.control() == finish, "wrong committed AB0 copies")
                check_unpaired(medium)
                # Check both generations and all 32 slot-specific destinations
                # independently on the host, including each clone's full extent.
                slots = {s: inspect_slot(medium, old if submitting and s == source else new, s,
                                         None if s == slot else staged) for s in "ab"}
                if submitting:
                    changed = [k for k in abrelease.ORDER if k not in abrelease.SYSTEM and
                               slots[source][k]["sha256"] != slots[peer][k]["sha256"]]
                    require(all(slots[peer][k]["kind"] == "payload" for k in changed),
                            "upgrade changed the wrong raw components")
                    event["changed_raw"] = changed
                else:
                    require(event["boot_id"] != result[0]["boot_id"] and
                            event["applied"] == result[0]["exported"], "new boot or config import missing")
                    require(all(slots["a"][key]["sha256"] == slots["b"][key]["sha256"]
                                for key in abrelease.ORDER if key not in abrelease.SYSTEM),
                            "raw bank contents differ after S99")
                event.update(before=before.hex(), after=finish.hex(), copies=[v.hex() for v in copies],
                             elapsed=elapsed, console_sha256=abcycle.digest(folder / "serial"), slots=slots)
                abcycle.publish(folder / "boot.json", event)
                result.append(event)
                before = finish
                pair[1-active] = new[1][1-active]
                print("PASS", source, action, finish.hex(), flush=True)
            except Exception as exc:
                raise ValueError(f"{action} failed; see {folder / 'serial'}: {exc}") from exc
    return result


def rehearse(lab, linux, program, backup, pins, old, new, seeded, archive):
    require(old[0]["format"] == new[0]["format"] == abrelease.FORMAT_V2 and
            abrelease.OTA_SERIAL <= old[0]["serial"] < new[0]["serial"] and
            old[0]["batch"] != new[0]["batch"], "wrong v2 rehearsal generations")
    with tempfile.TemporaryDirectory(dir=lab) as path:
        loader = Path(path)
        abpreloader.preloader(loader, program)
        def exercise(source):
            opts = SimpleNamespace(linux=linux, backup=backup, pins=pins, archive=archive,
                                   endc=old[0]["vendor_info"]["ENDC"],
                                   token="ab-" + secrets.token_hex(12))
            return direction(opts, loader, lab / ("from-" + source), old, new, seeded, source)
        with ThreadPoolExecutor(max_workers=2) as pool:
            scenarios = dict(zip("ab", pool.map(exercise, "ab"), strict=True))
    report = dict(format="rg500l-ab256-factory-qemu-v1",
                  source_manifest=hashlib.sha256(abseed._json(old[0])).hexdigest(),
                  target_manifest=hashlib.sha256(abseed._json(new[0])).hexdigest(),
                  archive=abcycle.digest(archive), directions=scenarios)
    abcycle.publish(lab / "result.json", report)
    return report


def main():
    from firmware.sim import abfactory_inputs
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("old", type=Path)
    parser.add_argument("old_pin")
    parser.add_argument("new", type=Path)
    parser.add_argument("new_pin")
    for path in ("public", "backup", "program", "linux", "lab"):
        parser.add_argument(path, type=lambda p: Path(p).absolute())
    args = parser.parse_args()
    require(args.lab == args.lab.resolve() and args.lab.is_relative_to(WORK)
            and not re.search(r"[\s,]", str(args.lab)), "unsafe QEMU output path")
    args.lab.mkdir(mode=0o700)
    mtdpolicy.private_dir(args.lab)
    with tempfile.TemporaryDirectory(dir=args.lab) as name:
        fixtures = abfactory_inputs.load(Path(name), args.old.absolute(), args.old_pin, args.new.absolute(),
                                         args.new_pin, args.public, args.backup)
        rehearse(args.lab, args.linux, args.program, args.backup, **fixtures)
    print("PASS", args.lab / "result.json")


if __name__ == "__main__":
    main()
