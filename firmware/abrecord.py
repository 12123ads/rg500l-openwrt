"""Canonical AB256 manifest, geometry and slot receipts."""
from dataclasses import dataclass
from fnmatch import fnmatchcase
import json
import re

from kernel.mtk import require
from . import abbackup, abmedia, fullimage, mtdpolicy, root, ubi, upgrade

FORMAT_V2 = "rg500l-ab256-release-v2"
OTA_SERIAL = 10
OTA_LIMIT = 704 << 20
VENDOR_LIMIT = 4096
ENDC = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}"
# 013424 lib/upgrade/platform.sh and do_upgrade_ab, restricted to the
# thirteen non-system pairs on the verified AB256 NAND map.
OTA_NAMES = {
    "mcf1": "MCF_OTA_1.img", "mcf2": "MCF_OTA_2.img", "md1img": "modem*.img",
    "md1dsp": "dsp*.bin", "spmfw": "spmfw*.img", "pi_img": "pi_img*.img",
    "dpm": "dpm*.img", "medmcu": "medmcu*.img", "sspm": "sspm*.img",
    "mcupm": "mcupm*.img", "lk": "lk*.img", "tee": "tee*.img", "loader_ext": "loader_ext*.img",
}
MODEL = b"cellular\ngeneric\n8\n"
ORDER = ("mcf1", "mcf2", "md1img", "md1dsp", "spmfw", "pi_img", "dpm", "medmcu",
         "sspm", "mcupm", "lk", "tee", "boot", "rootfs_sig", "rootfs", "loader_ext")
SYSTEM = dict(zip(("rootfs", "rootfs_sig", "boot"), abmedia.NAMES, strict=True))
LIMIT = 16384


def slot_pairs():
    parts = mtdpolicy.geometry()
    table = {label: i for i, (label, _, _) in enumerate(parts)}
    require({name[:-2] for name in table if name.endswith(("_a", "_b"))} == set(ORDER),
            "unexpected AB partition set")
    pairs = {}
    for name, a, b in zip(ORDER, (10, 11, *range(17, 30), 43),
                          (12, 13, *range(30, 43), 44), strict=True):
        require((table.get(name+"_a"), table.get(name+"_b")) == (a, b)
                and parts[a][2] == parts[b][2], f"wrong AB mapping for {name}")
        pairs[name] = (a, b)
    return pairs


def pins_from_backup(path):
    mtdpolicy.check_factory()
    abbackup.verify_backup(path)
    raw = upgrade.read(path / "SHA256SUMS", 2048)
    require(fullimage.sha(raw) == abbackup._MANIFEST, "changed backup manifest")
    hashes = {int(key[3:]): digest for digest, key in
              (line.split() for line in raw.decode("ascii").splitlines())}
    return {name: hashes[b] for name, (_, b) in slot_pairs().items() if name not in SYSTEM}


def sizes(a, b):
    count = max(24, (max(a, b) + ubi.LEB - 1) // ubi.LEB)
    require(min(a, b) > 0 and count <= 32, "root outside release geometry")
    return count, root.check_space(count * ubi.LEB)


def marker(serial, batch, slot):
    require(type(serial) is int and OTA_SERIAL <= serial <= 2147483647 and slot in ("a", "b")
            and isinstance(batch, str) and re.fullmatch("[0-9a-f]{32}", batch),
            "invalid release identity")
    return f"{serial}\n{batch}\n{slot}\n".encode("ascii")


def _payload_region(name):
    require(isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,92}", name),
            "invalid OTA filename")
    require(not fnmatchcase(name, "preloader_*.bin"),
            "Preloader requires a shared mtd0+0x40000 write and an S99 block copy to mtd1+0x40000. "
            "Both partitions are read-only for the AB256 inactive-slot writer.")
    for base, pattern in OTA_NAMES.items():
        if fnmatchcase(name, pattern):
            return base
    raise ValueError(f"unknown AB256 partition payload: {name}")


def _payload_rows(serial, files):
    require(serial >= OTA_SERIAL, "v2 release required")
    if not files:
        return {}
    pairs = slot_pairs()
    parts = mtdpolicy.geometry()
    extra = {}
    for name, data in files.items():
        base = _payload_region(name)
        require(base not in extra, f"duplicate payload for {base}")
        require(type(data) is bytes and 0 < len(data) <= parts[pairs[base][0]][2],
                f"invalid AB256 payload length: {name}")
        extra[base] = dict(name=name, length=len(data), sha256=fullimage.sha(data))
    return extra


def regions(slot, pins, bundle=None, extra=None):
    require(slot in ("a", "b") and pins.keys() == set(ORDER) - SYSTEM.keys(), "bad baseline")
    parts = mtdpolicy.geometry()
    actual = {}
    if bundle is not None:
        require(bundle.slot == slot and len(bundle.signature) == 3680, "wrong slot or signature length")
        actual = {v["name"]: v for v in bundle.images()}
    rows = []
    for name, pair in slot_pairs().items():
        n = pair[slot == "b"]
        label, offset, size = parts[n]
        system = name in SYSTEM
        item = dict(name=SYSTEM.get(name, name), label=label, mtd=n, offset=offset, capacity=size,
                    length=0 if system else size, sha256="" if system else pins[name])
        if system and bundle is not None:
            file = actual.pop(item["name"])
            item.update(length=file["length"], sha256=file["sha256"])
            require(file == item, "slot file geometry mismatch")
        kind = "system"
        if not system:
            require(re.fullmatch("[0-9a-f]{64}", item["sha256"]), "invalid baseline digest")
            kind = "clone"
            if extra is not None and name in extra:
                item.update(extra[name])
                kind = "payload"
        rows.append(dict(item, kind=kind))
    require(not actual, "extra slot files")
    return rows


def header(pins):
    lines = ["static const struct ab_region ab_expected[2][16] = {"]
    for slot in "ab":
        lines.append("{")
        for base, row in zip(ORDER, regions(slot, pins), strict=True):
            pattern = json.dumps(OTA_NAMES[base]) if base in OTA_NAMES else "NULL"
            lines.append('    {{ {mtd}, {offset}, {capacity}, {length}, "{name}", "{label}", '
                         '"{sha256}", AB_{kind}, {pattern} }},'.format(
                             **dict(row, kind=row["kind"].upper()), pattern=pattern))
        lines.append("},")
    return "\n".join([*lines, "};", ""]).encode("ascii")


@dataclass(frozen=True)
class Candidate:
    bundle: abmedia.Bundle
    kernel: str
    preinit: str
    volume: bytes
    med: bool | None = None

    def description(self, pins, extra=None):
        n, remainder = divmod(len(self.volume), ubi.LEB)
        require(not remainder and 24 <= n <= 32 and all(re.fullmatch("[0-9a-f]{64}", h)
                for h in (self.kernel, self.preinit)), "invalid slot evidence")
        return dict(kernel=self.kernel, preinit=self.preinit, root_sha256=fullimage.sha(self.volume),
                    root_lebs=n, data_lebs=root.check_space(len(self.volume)),
                    regions=regions(self.bundle.slot, pins, self.bundle, extra))


def vendor_metadata(raw):
    require(type(raw) is bytes and 0 < len(raw) <= VENDOR_LIMIT, "invalid vendor_info size")
    text = raw.replace(b"\r\n", b"\n")
    require(re.fullmatch(rb"[\t\n -~]+", text), "invalid vendor_info text")
    lines = [line for line in text.split(b"\n") if b"ENDC" in line]
    require(len(lines) == 1, "missing or ambiguous vendor_info ENDC")
    mode = re.fullmatch(r"(?:QL_)?ENDC=(" + ENDC + ")", lines[0].decode("ascii"))
    require(mode, "invalid vendor_info ENDC")
    return {"ENDC": mode[1], "length": len(raw), "sha256": fullimage.sha(raw)}


def record(serial, batch, candidates, pins, payloads=None, *, vendor_info=None):
    marker(serial, batch, "a")
    vendor = vendor_metadata(vendor_info)
    return _record(serial, batch, candidates, pins, _payload_rows(serial, payloads or {}), vendor)


def _record(serial, batch, candidates, pins, extra, vendor):
    slots = {}
    for slot, candidate in zip("ab", candidates, strict=True):
        marker(serial, batch, slot)
        require(candidate.bundle.slot == slot, "wrong slot order")
        slots[slot] = candidate.description(pins, extra)
    a, b = candidates
    require(len(a.volume) == len(b.volume) and a.volume != b.volume and
            all(x != y for x, y in zip(a.bundle.parts(), b.bundle.parts(), strict=True)),
            "slot-specific release required")
    data = dict(format=FORMAT_V2,
                board=upgrade.BOARD, target=upgrade.TARGET,
                layout=mtdpolicy.AB256_SHA256, serial=serial, batch=batch, slots=slots)
    data["vendor_info"] = vendor
    raw = (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    require(len(raw) <= LIMIT, "manifest overflow")
    return raw


def _unique(pairs):
    values = dict(pairs)
    require(len(values) == len(pairs), "duplicate manifest field")
    return values


def _metadata(raw, signature, public, pin):
    require(fullimage.sha(raw) == pin, "invalid independent release pin")
    upgrade.check_signature(raw, signature, public)
    data = json.loads(raw.decode("ascii"), object_pairs_hook=_unique)
    require(type(data) is dict, "bad release manifest")
    marker(data.get("serial"), data.get("batch"), "a")
    fields = {"format", "board", "target", "layout", "serial", "batch", "slots"}
    fields.add("vendor_info")
    vendor = data.get("vendor_info")
    require(type(vendor) is dict and vendor.keys() == {"ENDC", "length", "sha256"}
            and type(vendor["length"]) is int and 0 < vendor["length"] <= VENDOR_LIMIT
            and type(vendor["ENDC"]) is str and re.fullmatch(ENDC, vendor["ENDC"])
            and type(vendor["sha256"]) is str and re.fullmatch("[0-9a-f]{64}", vendor["sha256"]),
            "bad signed vendor_info")
    require(data.keys() == fields and data["board"] == upgrade.BOARD and data["target"] == upgrade.TARGET
            and data["layout"] == mtdpolicy.AB256_SHA256 and type(data["slots"]) is dict
            and data["slots"].keys() == {"a", "b"}, "wrong board, layout or release fields")
    require(data["format"] == FORMAT_V2, "wrong release format")
    require(raw == (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii"),
            "noncanonical release manifest")
    pairs = slot_pairs()
    parts = mtdpolicy.geometry()
    for slot in "ab":
        desc = data["slots"][slot]
        require(type(desc) is dict and desc.keys() == {"kernel", "preinit", "root_sha256",
                "root_lebs", "data_lebs", "regions"}, "wrong slot fields")
        require(all(isinstance(desc[key], str) and re.fullmatch("[a-f0-9]{64}", desc[key])
                    for key in ("kernel", "preinit", "root_sha256")), "bad slot pin")
        count = desc["root_lebs"]
        require(type(count) is int and 24 <= count <= 32 and type(desc["data_lebs"]) is int
                and desc["data_lebs"] == 940 - count and count == data["slots"]["a"]["root_lebs"],
                "bad slot size")
        rows = desc["regions"]
        require(type(rows) is list and len(rows) == 16, "bad region list")
        for (base, pair), row in zip(pairs.items(), rows, strict=True):
            n = pair[slot == "b"]
            label, offset, size = parts[n]
            require(type(row) is dict and row.keys() ==
                    {"name", "label", "mtd", "offset", "capacity", "length", "sha256", "kind"}
                    and all(type(row[k]) is int for k in ("mtd", "offset", "capacity", "length"))
                    and (row["mtd"], row["label"], row["offset"], row["capacity"]) ==
                    (n, label, offset, size) and 0 < row["length"] <= size and
                    isinstance(row["sha256"], str) and re.fullmatch("[0-9a-f]{64}", row["sha256"]),
                    "bad AB256 region: " + label)
            if base in SYSTEM:
                require(row["kind"] == "system" and row["name"] == SYSTEM[base] and
                        (base != "rootfs_sig" or row["length"] == 3680), "bad system row")
            elif row["kind"] == "payload":
                require(_payload_region(row["name"]) == base, "payload mapped to wrong partition")
            else:
                require(row["kind"] == "clone" and row["name"] == base
                        and row["length"] == size, "bad whole-partition source")
    a, b = data["slots"]["a"], data["slots"]["b"]
    require(a["root_sha256"] != b["root_sha256"], "slot-specific logical roots required")
    for x, y in zip(a["regions"], b["regions"], strict=True):
        if x["kind"] == "system":
            require(x["sha256"] != y["sha256"], "identical slot payloads")
        else:
            require(all(x[k] == y[k] for k in ("kind", "name", "length", "sha256")),
                    "inconsistent shared partition source")
    return data


def _extra(data):
    return {base: {k: r[k] for k in ("name", "length", "sha256")}
            for base, r in zip(ORDER, data["slots"]["a"]["regions"], strict=True)
            if r["kind"] == "payload"}


def _files(data):
    for slot in "ab":
        for row in data["slots"][slot]["regions"][14:11:-1]:
            yield slot + "/" + row["name"], row
    for row in data["slots"]["a"]["regions"]:
        if row["kind"] == "payload":
            yield "payload/" + row["name"], row
