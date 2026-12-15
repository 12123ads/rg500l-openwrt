"""Take one local snapshot of the verified AB256 fallback and idle trial slot."""
import hashlib
import os
import subprocess

from kernel import trial
from kernel.mtk import require
from . import PRIVATE
from .ubi import original

ORIGINAL = PRIVATE / "original"
SIZES = {3: 1<<20, 49: 512<<10, 27: 32<<20, 28: 1<<20, 29: 256<<20,
         40: 32<<20, 41: 1<<20, 42: 256<<20}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def verify(directory=ORIGINAL):
    entries = (directory/"SHA256SUMS").read_text().splitlines()
    paths = [directory/f"mtd{i}" for i in SIZES] + [directory/"b-config.tar.gz"]
    for path in paths:
        require(not path.is_symlink() and path.is_file(), f"missing {path.name}")
        require(f"{digest(path)}  {path.name}" in entries, f"corrupted {path.name}")
    for n, size in SIZES.items():
        require((directory/f"mtd{n}").stat().st_size == size, f"short mtd{n}")
    require(digest(directory/"mtd49")==trial.PMT, "PMT mismatch")
    state = trial.decode_control((directory/"mtd3").read_bytes())
    require(trial.is_confirmed_b(state), "backup from unconfirmed system")
    boot = (directory/"mtd27").read_bytes()
    require(hashlib.sha256(boot).hexdigest() ==
            "40f94d9159ad991c11f0ad0f17390903e5a744602485cbc58fc2e647751349ea",
            "expected the verified 22-clean boot_a")
    require(hashlib.sha256((directory/"mtd40").read_bytes()[:6407808]).hexdigest()==trial.B_BOOT,
            "bad boot_b")
    require(hashlib.sha256((directory/"mtd41").read_bytes()[:3680]).hexdigest()==trial.B_SIGNATURE,
            "bad rootfs_sig_b")
    for slot in ("a","b"):
        original(slot, directory)
    subprocess.run(["tar","tzf",directory/"b-config.tar.gz"],stdout=subprocess.DEVNULL,check=True)
    print("PASS: original slots, signed root volumes, PMT, boot control and B configuration")


def snapshot():
    os.umask(0o077)
    if ORIGINAL.exists():
        verify()
        return
    dest = PRIVATE / "snapshot.partial"
    dest.mkdir(parents=True, exist_ok=True)
    start = trial.read(trial.BOOT_ID).strip()
    ctrl = trial.control()
    trial.guard(start,ctrl)
    trial.check_running()
    names = []
    for n,size in SIZES.items():
        path = dest/f"mtd{n}"
        trial.guard(start,ctrl)
        require(int(trial.shell(f"cat /sys/class/mtd/mtd{n}/size")) == size, f"size mtd{n}")
        with path.open("wb") as out:
            subprocess.run([trial.DEV,"exec-out",f"cat /dev/mtd{n}ro"],stdout=out,check=True,timeout=190)
        require(path.stat().st_size == size, f"short mtd{n}")
        if n != 42:
            require(trial.shell(f"sha256sum /dev/mtd{n}ro").split()[0]==digest(path), "readback")
        require(trial.shell(f"cat /sys/class/mtd/mtd{n}/ecc_failures")=="0", "ECC")
        names.append(path)
    # Active B overlay can change during a read. Never restore that raw volume.
    # Its signed root is checked separately, with settings backed up via sysupgrade.
    names.append(dest/"b-config.tar.gz")
    with names[-1].open("wb") as out:
        subprocess.run([trial.DEV,"exec-out","sysupgrade -b - 2>/dev/null"],
                       stdout=out,check=True,timeout=120)
    trial.guard(start,ctrl)
    (dest/"SHA256SUMS").write_text("".join(f"{digest(p)}  {p.name}\n" for p in names))
    verify(dest)
    dest.rename(ORIGINAL)


if __name__ == "__main__":
    snapshot()
