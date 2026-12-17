"""One signed AB256 release. Only locally derived geometry and hashes are trusted."""
import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import tempfile

from kernel.mtk import require
from . import abbackup, abhealth, abupdate, dual, fullimage, identity, mtdpolicy, root, ubi, upgrade
from .full import install

FORMAT = "rg500l-ab256-release-v1"
MODEL = b"cellular\ngeneric\n8\n"
ORDER = ("mcf1", "mcf2", "md1img", "md1dsp", "spmfw", "pi_img", "dpm", "medmcu",
         "sspm", "mcupm", "lk", "tee", "boot", "rootfs_sig", "rootfs", "loader_ext")
SYSTEM = dict(zip(("rootfs", "rootfs_sig", "boot"), abupdate.NAMES, strict=True))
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
    require(type(serial) is int and 8 <= serial <= 2147483647 and slot in ("a", "b")
            and isinstance(batch, str) and re.fullmatch("[0-9a-f]{32}", batch),
            "invalid release identity")
    return f"{serial}\n{batch}\n{slot}\n".encode("ascii")


def regions(slot, pins, bundle=None):
    require(slot in ("a", "b") and pins.keys() == set(ORDER) - SYSTEM.keys(), "bad baseline")
    parts = mtdpolicy.geometry()
    actual = {}
    if bundle is not None:
        require(bundle.slot == slot and len(bundle.signature) == 3680, "wrong slot or signature length")
        actual = {v["name"]: v for v in json.loads(bundle.manifest())["images"]}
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
        elif not system:
            require(re.fullmatch("[0-9a-f]{64}", item["sha256"]), "invalid baseline digest")
        rows.append(dict(item, kind="system" if system else "pinned"))
    require(not actual, "extra slot files")
    return rows


def header(pins):
    lines = ["static const struct ab_region ab_expected[2][16] = {"]
    for slot in "ab":
        lines.append("{")
        for row in regions(slot, pins):
            lines.append('    {{ {mtd}, {offset}, {capacity}, {length}, "{name}", "{label}", '
                         '"{sha256}" }},'.format(**row))
        lines.append("},")
    return "\n".join([*lines, "};", ""]).encode("ascii")


@dataclass(frozen=True)
class Candidate:
    bundle: abupdate.Bundle
    kernel: str
    preinit: str
    volume: bytes

    def description(self, pins):
        n, extra = divmod(len(self.volume), ubi.LEB)
        require(not extra and 24 <= n <= 32 and all(re.fullmatch("[0-9a-f]{64}", h)
                for h in (self.kernel, self.preinit)), "invalid slot evidence")
        return dict(kernel=self.kernel, preinit=self.preinit, root_sha256=fullimage.sha(self.volume),
                    root_lebs=n, data_lebs=root.check_space(len(self.volume)),
                    regions=regions(self.bundle.slot, pins, self.bundle))


def record(serial, batch, candidates, pins):
    slots = {}
    for slot, candidate in zip("ab", candidates, strict=True):
        marker(serial, batch, slot)
        require(candidate.bundle.slot == slot, "wrong slot order")
        slots[slot] = candidate.description(pins)
    a, b = candidates
    require(len(a.volume) == len(b.volume) and a.volume != b.volume and
            all(x != y for x, y in zip(a.bundle.parts(), b.bundle.parts(), strict=True)),
            "slot-specific release required")
    data = dict(format=FORMAT, board=upgrade.BOARD, target=upgrade.TARGET,
                layout=mtdpolicy.AB256_SHA256, serial=serial, batch=batch, slots=slots)
    raw = (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    require(len(raw) <= LIMIT, "manifest overflow")
    return raw


def _read(path, limit):
    with upgrade.regular(path, limit) as stream:
        before = os.fstat(stream.fileno())
        require(before.st_uid == os.getuid() and stat.S_IMODE(before.st_mode) == 0o600,
                f"wrong release file permissions: {path.name}")
        data = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        require(len(data) == before.st_size and before.st_ctime_ns == after.st_ctime_ns
                and os.path.samestat(after, path.lstat()), "changed release file")
        return data


def _members(directory, names):
    mtdpolicy.private_dir(directory)
    require({p.name for p in directory.iterdir()} == set(names), "unexpected release contents")


def _unique(pairs):
    values = dict(pairs)
    require(len(values) == len(pairs), "duplicate manifest field")
    return values


def authenticate(directory, public, pin):
    names = ("a", "b", "manifest.json", "manifest.sig")
    _members(directory, names)
    raw = _read(directory / "manifest.json", LIMIT)
    require(fullimage.sha(raw) == pin, "invalid independent release pin")
    signature = _read(directory / "manifest.sig", 256)
    upgrade.check_signature(raw, signature, public)
    data = json.loads(raw.decode("ascii"), object_pairs_hook=_unique)
    require(isinstance(data, dict) and data.get("format") == FORMAT, "wrong release format")
    marker(data.get("serial"), data.get("batch"), "a")
    bundles = []
    for slot in "ab":
        folder = directory / slot
        _members(folder, abupdate.NAMES)
        bundles.append(abupdate.Bundle(slot, *(_read(folder / name, size) for name, size in
                       zip(abupdate.NAMES, (ubi.ROOT_LIMIT, 3680, 32 << 20), strict=True))))
        _members(folder, abupdate.NAMES)
    _members(directory, names)
    require(raw == _read(directory / "manifest.json", LIMIT) and
            signature == _read(directory / "manifest.sig", 256), "changed release")
    require(data.keys() == {"format", "board", "target", "layout", "serial", "batch", "slots"}
            and data["board"] == upgrade.BOARD and data["target"] == upgrade.TARGET
            and data["layout"] == mtdpolicy.AB256_SHA256 and type(data["slots"]) is dict
            and data["slots"].keys() == {"a", "b"}, "wrong board, layout or release fields")
    for bundle in bundles:
        desc = data["slots"][bundle.slot]
        require(type(desc) is dict and desc.keys() == {"kernel", "preinit", "root_sha256",
                "root_lebs", "data_lebs", "regions"}, "wrong slot fields")
        require(all(isinstance(desc[key], str) and re.fullmatch("[a-f0-9]{64}", desc[key])
                    for key in ("kernel", "preinit", "root_sha256")), "bad slot pin")
        count = desc["root_lebs"]
        require(type(count) is int and 24 <= count <= 32 and type(desc["data_lebs"]) is int
                and desc["data_lebs"] == 940 - count and count == data["slots"]["a"]["root_lebs"],
                "bad slot size")
        rows = desc["regions"]
        require(type(rows) is list and len(rows) == 16 and all(type(row) is dict for row in rows),
                "bad region list")
        for piece, row in zip(bundle.parts(), rows[14:11:-1], strict=True):
            require(len(piece) == row.get("length") and fullimage.sha(piece) == row.get("sha256"),
                    "changed slot payload")
    return raw, data, bundles


def checked_pair(directory, public, pin, pins, inspect):
    """Bind both authenticated roots to the same recipe and to their own slot."""
    raw, data, bundles = authenticate(directory, public, pin)
    return _check_contents(raw, data, bundles, public, pins, inspect)


def _check_contents(raw, data, bundles, public, pins, inspect):
    serial, batch = data["serial"], data["batch"]
    pair = []
    accounts = []
    for bundle in bundles:
        item, shadow = inspect(bundle, public, marker(serial, batch, bundle.slot))
        require(item.bundle == bundle and shadow, "unbound slot inspection")
        pair.append(item)
        accounts.append(shadow)
    require(accounts[0] == accounts[1], "different factory accounts")
    require(raw == record(serial, batch, pair, pins), "wrong release pair, layout or contents")
    return data, pair


def publish(directory, public, secret, serial, batch, candidates, pins):
    parent = mtdpolicy.private_dir(directory.parent)
    receipt = directory.with_name(directory.name + ".pin")
    require(not os.path.lexists(directory) and not os.path.lexists(receipt), "release exists")
    raw = record(serial, batch, candidates, pins)
    sig = upgrade.sign(raw, secret)
    upgrade.check_signature(raw, sig, public)
    with tempfile.TemporaryDirectory(dir=parent) as name:
        temp = Path(name)
        stage = temp / "out"
        stage.mkdir(mode=0o700)
        for item in candidates:
            sub = stage / item.bundle.slot
            sub.mkdir(mode=0o700)
            for dest, blob in zip(abupdate.NAMES, item.bundle.parts(), strict=True):
                install.put(sub / dest, blob, 0o600)
        install.put(stage / "manifest.json", raw, 0o600)
        install.put(stage / "manifest.sig", sig, 0o600)
        pin = fullimage.sha(raw)
        with receipt.open("x") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(pin + "\n")
            f.flush()
            os.fsync(f.fileno())
        require(not os.path.lexists(directory), "release destination changed")
        stage.rename(directory)
    return pin


def release_password():
    # Resolve and remove this input before any child process runs.
    value = os.environ.get("RG500L_TRIAL_SECRET")
    require(value and not value.startswith("{{") and value != identity.DEFAULT_LOGIN,
            "explicit private release login required")
    require(identity.trial_secret() == value, "stale release login")


def _profile():
    require(not any(k.startswith("RG_TRIAL_") for k in os.environ)
            and os.environ.get("FW_PROFILE", "cellular") == "cellular",
            "release requires the plain cellular profile")


def verify(directory, public, pin, backup):
    _profile()
    raw, data, bundles = authenticate(directory, public, pin)
    pins = pins_from_backup(backup)
    for bundle in bundles:
        require(data["slots"][bundle.slot]["regions"] == regions(bundle.slot, pins, bundle),
                "wrong partition mapping")
    from . import abbuild
    def inspect(bundle, public, expected):
        return abbuild.inspect(bundle, public, expected, data["slots"][bundle.slot], pins)
    release = _check_contents(raw, data, bundles, public, pins, inspect)
    abbuild.cross_check(directory, public, pin, pins, data)
    return release


def build(package, accepted, backup, public, secret, directory, serial=8):
    _profile()
    batch = secrets.token_hex(16)
    marker(serial, batch, "a")
    release_password()
    parent = mtdpolicy.private_dir(directory.parent)
    require(not os.path.lexists(directory) and not os.path.lexists(directory.with_name(directory.name + ".pin")),
            "release exists")
    require(secret != public and secret.parent != directory, "unsafe key path")
    _read(secret, 4096)
    upgrade.check_signature(b"AB256\n", upgrade.sign(b"AB256\n", secret), public)
    refs = abhealth.references(package, accepted, backup)
    require(refs[1:] == (abupdate.A_VOLUME, abhealth.KERNEL), "wrong approved baseline")
    pins = pins_from_backup(backup)
    old, squash, _ = dual.components(package)
    from . import abbuild, native
    shadow = native.candidate_shadow(squash)
    with tempfile.TemporaryDirectory(dir=parent) as name:
        tmp = Path(name)
        pair = abbuild.assemble(tmp, old, squash, public, serial, batch, shadow, pins, refs, backup)
        stage = tmp / "release"
        pin = publish(stage, public, secret, serial, batch, pair, pins)
        release = verify(stage, public, pin, backup)
        bootstrap = parent / "bootstrap"
        if serial == 8:
            require(not os.path.lexists(bootstrap), "bootstrap output exists")
            abbuild.bootstrap(tmp, old, pair, refs, public, secret, pin, pins, backup, batch)
            from . import abseed
            abseed.verify_bootstrap(tmp, release, public, pin, backup, refs)
        with directory.with_name(directory.name + ".pin").open("x") as receipt:
            os.fchmod(receipt.fileno(), 0o600)
            receipt.write(pin + "\n")
            receipt.flush()
            os.fsync(receipt.fileno())
        if serial == 8:
            (tmp / "bootstrap").rename(bootstrap)
        require(not os.path.lexists(directory), "release destination changed")
        stage.rename(directory)
    return pin


def materialize(release, slot, seed, output):
    """Use only a preverified pair and a non-recursive local cache."""
    from . import abmedia
    from .full import inputs
    data, pair = release
    require(slot in ("a", "b") and len(pair) == 2, "unknown release target")
    candidate = pair[slot == "b"]
    require(candidate.bundle.slot == slot and
            fullimage.sha(candidate.volume) == data["slots"][slot]["root_sha256"],
            "wrong target slot")
    cache = seed / "rg-ab/current"
    mtdpolicy.private_dir(seed)
    mtdpolicy.private_dir(seed / "rg-ab")
    require((seed / ".fs_state").is_symlink() and os.readlink(seed / ".fs_state") == "2",
            "configuration volume not initialized")
    msg = (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    with upgrade.memory(ubi.payload(candidate.volume)) as fd:
        key = inputs._read(fd, "etc/rg500l/maintenance.pub", 4096)
    with tempfile.TemporaryDirectory(dir=seed.parent) as name:
        pub = Path(name) / "key"
        install.put(pub, key, 0o600)
        raw, _, contents = authenticate(cache, pub, fullimage.sha(msg))
        require(raw == msg and all(c.bundle == b for c, b in zip(pair, contents, strict=True)),
                "wrong repair cache")
    return abmedia.materialize(candidate.bundle, seed, output)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("build", allow_abbrev=False)
    for key in ("package", "accepted", "backup", "public", "secret", "output"):
        create.add_argument(key, type=Path)
    create.add_argument("--serial", type=int, default=8)
    check = sub.add_parser("verify", allow_abbrev=False)
    check.add_argument("directory", type=Path)
    check.add_argument("public", type=Path)
    check.add_argument("pin")
    args = parser.parse_args()
    try:
        if args.command == "build":
            pin = build(args.package.absolute(), args.accepted.absolute(), args.backup.absolute(),
                        args.public.absolute(), args.secret.absolute(), args.output.absolute(), args.serial)
            print("RELEASE_PIN=" + pin)
        else:
            require(re.fullmatch("[0-9a-f]{64}", args.pin), "bad independent pin")
            require(os.environ.get("RG_AB_BACKUP"), "RG_AB_BACKUP required")
            data, _ = verify(args.directory.absolute(), args.public.absolute(), args.pin,
                             Path(os.environ["RG_AB_BACKUP"]).absolute())
            print("PASS AB256 release", data["serial"], data["batch"], args.pin)
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        raise SystemExit(f"STOP: {err}") from None


if __name__ == "__main__":
    main()
