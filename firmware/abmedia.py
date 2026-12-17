"""Slot-bound release media with Linux atomic tables and a canonical empty UBIFS."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from kernel import mtk
from kernel.mtk import require
from . import WORK, abupdate, persistcheck as pc, root, ubi, upgrade
from .sim import expanded


def _capacity(blocks):
    require(type(blocks) is int and 24 <= blocks <= 32, "invalid release root reservation")
    data = root.check_space(blocks * ubi.LEB)
    require(data == 940 - blocks, "unexpected AB256 reserve")
    return data


def _sequence(volume):
    return int.from_bytes(hashlib.sha256(volume).digest()[:4], "big") or 1


def _format(volume, seed=None):
    blocks = len(volume) // ubi.LEB
    data = _capacity(blocks)
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        tmp = Path(name)
        env = dict(os.environ, TMPDIR=name)
        args = [upgrade.HOST / "mkfs.ubifs", "-U", "-m", str(ubi.PAGE), "-e", str(ubi.LEB),
                "-c", str(data)]
        if seed is None:
            # Reproduce every byte, including the UUID, inode timestamps and unused space.
            seed = tmp / "empty"
            seed.mkdir(mode=0o700)
            seed.chmod(0o700)
            env["SOURCE_DATE_EPOCH"] = "1600000000"
            args.append("--uuid-node=000000000001")
        else:
            env.pop("SOURCE_DATE_EPOCH", None)
        subprocess.run([*args, "-r", seed, "-o", "data"], cwd=tmp, env=env, check=True, timeout=60)
        (tmp / "root").write_bytes(volume)
        (tmp / "volumes").write_text(
            "[rootfs]\nmode=ubi\nvol_id=0\nvol_type=dynamic\nvol_name=rootfs\n"
            f"image=root\nvol_size={len(volume)}\n\n"
            "[rootfs_data]\nmode=ubi\nvol_id=1\nvol_type=dynamic\nvol_name=rootfs_data\n"
            f"image=data\nvol_size={data * ubi.LEB}\n")
        subprocess.run([upgrade.HOST / "ubinize", "-p", str(ubi.PEB), "-m", str(ubi.PAGE),
                        "-O", str(ubi.PAGE), "-Q", str(_sequence(volume)), "-o", "media",
                        "volumes"], cwd=tmp, env=env, check=True, timeout=60)
        return (tmp / "media").read_bytes()


class _Snapshot:
    """Supply the erased NAND tail without allocating a partition-sized buffer."""
    def __init__(self, media):
        self.media = media
        self.offset = 0

    def read(self, size):
        require(size == ubi.PEB, "unexpected snapshot read")
        start = self.offset
        self.offset += size
        return self.media[start:self.offset] if start < len(self.media) else pc.ERASED_PEB


def _verify(media, volume, signature):
    require(len(signature) == 3680, "invalid detached signature length")
    mtk.check_pair(signature, ubi.payload(volume), b"")
    info = pc.verify_stream(_Snapshot(media), volume, expanded=True)
    require(info["image_seq"] == _sequence(volume), "wrong release image sequence")
    previous = 0
    for n in range(2):
        start = n * ubi.PEB + ubi.PAGE
        vid = media[start:start + 64]
        seq = int.from_bytes(vid[40:48], "big")
        require(int.from_bytes(vid[8:12], "big") == ubi.LAYOUT
                and int.from_bytes(vid[12:16], "big") == n and seq > previous,
                "out-of-order atomic tables")
        previous = seq


def template(squash, slot, root_lebs):
    require(slot in abupdate.SLOTS, "invalid release slot")
    _capacity(root_lebs)
    packed = root.aligned_squash(squash)
    require(len(packed) <= root_lebs * ubi.LEB, "release root overflow")
    raw, signature, _ = root.signed(packed, peer=slot == "b")
    volume = packed.ljust(root_lebs * ubi.LEB, b"\xff")
    require(ubi.payload(volume) == ubi.payload(ubi.root_volume(raw, fresh=True)),
            "signature coverage changed")
    media = expanded.prepare_release(_format(volume), volume)
    _verify(media, volume, signature)
    return abupdate.Bundle(slot, media, signature, b""), volume


def validate(bundle):
    require(bundle.slot in abupdate.SLOTS, "invalid release slot")
    volume = ubi.root_volume(bundle.media)
    _capacity(len(volume) // ubi.LEB)
    packed = root.aligned_squash(ubi.payload(volume))
    require(volume == packed.ljust(len(volume), b"\xff"), "invalid release padding")
    _verify(bundle.media, volume, bundle.signature)
    start = 2 * ubi.PEB
    require(memoryview(bundle.media)[start:] == memoryview(_format(volume))[start:],
            "noncanonical root mapping or nonempty configuration")
    return volume


def materialize(bundle, seed, output):
    volume = validate(bundle)
    seed = Path(seed)
    require(seed.is_dir() and not seed.is_symlink(), "expected local seed directory")
    blocks = len(volume) // ubi.LEB
    source = _format(volume, seed.resolve())
    expanded._source(source, volume, blocks)
    start = (2 + blocks) * ubi.PEB
    media = bundle.media[:start] + memoryview(source)[start:]
    _verify(media, volume, bundle.signature)
    digest = hashlib.sha256(media).hexdigest()
    output = Path(output)
    with tempfile.TemporaryDirectory(dir=output.parent) as name:
        staged = Path(name) / "media"
        with staged.open("x+b") as stream:
            stream.write(media)
            stream.flush()
            os.fsync(stream.fileno())
            stream.seek(0)
            require(hashlib.file_digest(stream, "sha256").hexdigest() == digest,
                    "materialized media digest changed")
        os.link(staged, output)
    return digest
