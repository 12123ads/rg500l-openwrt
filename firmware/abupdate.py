"""Offline, slot-bound AB256 packages for the isolated NAND drill.

No device transport and no generic sysupgrade entry. An authenticated outer
manifest cannot override the board, target, layout or inner image checks.
"""
from dataclasses import dataclass
import io
import json
from pathlib import Path
import subprocess
import tempfile

from kernel import trial
from kernel.mtk import require
from . import WORK, abbackup, abhealth, dual, fullimage, mtdpolicy, root, ubi, upgrade
from .sim import expanded

NAMES = (upgrade.ROOT, upgrade.SIG, upgrade.BOOT)
SLOTS = {"a": (29, 28, 27), "b": (42, 41, 40)}
B_MEDIA = "a49b1c891dd9a7f4a5bcb720e16a2571cc19eff7096c590edd54eb8a7bd5d4fa"
A_VOLUME = "3aa5e85575e4393aa1de0d1b2a6fca5788c37f7d4c2901d4b8955d696015b79c"


@dataclass(frozen=True)
class Bundle:
    slot: str
    media: bytes
    signature: bytes
    boot: bytes

    def parts(self):
        return self.media, self.signature, self.boot

    def manifest(self):
        require(self.slot in SLOTS, "invalid slot")
        geo = mtdpolicy.geometry()
        pieces = []
        for name, n, data in zip(NAMES, SLOTS[self.slot], self.parts(), strict=True):
            label, offset, size = geo[n]
            require(label.endswith("_" + self.slot) and type(data) is bytes and 0 < len(data) <= size,
                    "wrong partition or size")
            pieces.append(dict(name=name, mtd=n, label=label, offset=offset, capacity=size,
                               length=len(data), sha256=fullimage.sha(data)))
        record = dict(format="rg500l-ab256-lab-v1", board=upgrade.BOARD, target=upgrade.TARGET,
                      layout=mtdpolicy.AB256_SHA256, slot=self.slot, images=pieces)
        return json.dumps(record, sort_keys=True, separators=(",", ":")).encode("ascii")

    def validate(self):
        require(self.slot in SLOTS and len(self.signature) == 3680, "invalid AB inputs")
        if self.slot == "a":
            volume = ubi.root_volume(self.media)
            ubi.verify_original(volume, self.signature, A_VOLUME)
            with tempfile.TemporaryDirectory(dir=WORK) as name:
                path = Path(name) / "candidate"
                path.write_bytes(self.media)
                dual.verify_media(path, volume)
            abhealth.verify_resident(self.boot, volume)
        else:
            require(fullimage.sha(self.media) == B_MEDIA and
                    fullimage.sha(self.signature) == trial.B_SIGNATURE and
                    fullimage.sha(self.boot) == trial.B_BOOT, "not original B")
            volume = ubi.root_volume(self.media, fresh=True)
            ubi.verify_original(volume, self.signature, trial.B_VOLUME)
            abbackup._verify_boot_b(self.boot.ljust(32 << 20, b"\xff"))
        return volume

    def sign(self, secret):
        self.validate()
        message = self.manifest()
        with io.BytesIO() as stream:
            upgrade.write_member(stream, "manifest.json", message)
            upgrade.write_member(stream, "manifest.sig", upgrade.sign(message, secret))
            for name, data in zip(NAMES, self.parts(), strict=True):
                upgrade.write_member(stream, name, data)
            stream.write(bytes(1024))
            return stream.getvalue()


def verify(raw, public, active):
    """The caller supplies the independently observed active slot."""
    require(active in SLOTS and type(raw) is bytes and len(raw) <= upgrade.MAX_PACKAGE,
            "invalid active slot or package size")
    target = "a" if active == "b" else "b"
    with io.BytesIO(raw) as stream:
        message = upgrade.read_member(stream, "manifest.json")
        signature = upgrade.read_member(stream, "manifest.sig")
        upgrade.check_signature(message, signature, public)
        candidate = Bundle(target, *(upgrade.read_member(stream, name) for name in NAMES))
        require(stream.read(1025) == bytes(1024), "bad package trailer")
    require(candidate.manifest() == message, "wrong inactive slot, layout or image digest")
    candidate.validate()
    return candidate


def clean_media(squash, volume):
    """Format empty UBIFS, then have Linux create both atomic table records."""
    require(fullimage.sha(volume) == A_VOLUME and root.aligned_squash(squash) == squash,
            "unexpected A input")
    return _format_media(squash, volume)


def _format_media(squash, volume):
    require(root.aligned_squash(squash) == squash and len(volume) == 24 * ubi.LEB
            and volume == squash.ljust(len(volume), b"\xff"), "wrong signed root layout")
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        tmp = Path(name)
        (tmp / "root").write_bytes(squash)
        (tmp / "empty").mkdir(mode=0o700)
        subprocess.run([upgrade.HOST / "mkfs.ubifs", "-m", str(ubi.PAGE), "-e", str(ubi.LEB),
                        "-c", "916", "-r", "empty", "-o", "data"], cwd=tmp, check=True, timeout=60)
        (tmp / "volumes").write_text(
            "[rootfs]\nmode=ubi\nvol_id=0\nvol_type=dynamic\nvol_name=rootfs\n"
            f"image=root\nvol_size={len(volume)}\n\n"
            "[rootfs_data]\nmode=ubi\nvol_id=1\nvol_type=dynamic\nvol_name=rootfs_data\n"
            f"image=data\nvol_size={916 * ubi.LEB}\n")
        subprocess.run([upgrade.HOST / "ubinize", "-p", str(ubi.PEB), "-m", str(ubi.PAGE),
                        "-O", str(ubi.PAGE), "-Q", str(int(fullimage.sha(volume)[:8], 16)), "-o", "media",
                        "volumes"], cwd=tmp, check=True, timeout=60)
        return expanded.prepare((tmp / "media").read_bytes(), volume)


def bundles(package, boot, b_folder):
    _, sig, squash, volume = fullimage.verify(package)
    native = upgrade.read(boot, 32 << 20)
    require(abhealth.verify_resident(native, volume) == abhealth.FIXED_KERNEL,
            "stale A kernel without DPMAIF MMIO fix")
    legacy = Bundle("b", upgrade.read(b_folder / "root.squashfs", ubi.ROOT_LIMIT),
                    upgrade.read(b_folder / "root_ro.sig", 3680),
                    upgrade.read(b_folder / upgrade.BOOT, 32 << 20))
    legacy.validate()
    return Bundle("a", clean_media(squash, volume), sig, native), legacy
