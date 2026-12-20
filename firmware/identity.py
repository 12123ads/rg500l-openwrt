"""Initial root login for new trial and model 7 images. Never modify a live account."""
from functools import cache
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile

from . import TOP, PRIVATE, WORK
from .full.install import put

# Initial root login for new images. Upgrades inherit the active account.
DEFAULT_LOGIN = "password"


@cache
def trial_secret():
    """Share one login across checks without passing overrides to child processes."""
    secret = os.environ.pop("RG500L_TRIAL_SECRET", DEFAULT_LOGIN)
    if (not secret or "{{" in secret or "$$SEC" in secret or
            any(ch in secret for ch in "\r\n\0") or len(secret.encode()) > 256):
        raise ValueError("invalid trial login")
    return secret


def root_shadow(template):
    """Replace only the root hash, using an independent salt for each build."""
    hashed = subprocess.check_output(["openssl", "passwd", "-6", "-stdin"],
                                     input=trial_secret().encode() + b"\n").strip()
    if not re.fullmatch(rb"\$6\$[./a-zA-Z0-9]{1,16}\$[./a-zA-Z0-9]{86}", hashed):
        raise ValueError("invalid root hash")
    data, count = re.subn(rb"^root:[^:\n]*:", b"root:" + hashed + b":", template, flags=re.MULTILINE)
    if count != 1:
        raise ValueError("expected one root account")
    return data


def provision():
    os.umask(0o077)
    shadow = WORK / "openwrt/package/base-files/files/etc/shadow"
    data = root_shadow(shadow.read_bytes())
    PRIVATE.mkdir(parents=True, exist_ok=True)
    key = PRIVATE / "admin"
    if not key.exists():
        with tempfile.TemporaryDirectory(dir=PRIVATE) as tmp:
            generated = Path(tmp) / "admin"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-f", generated,
                            "-N", "", "-C", "RG500L admin"], check=True)
            os.link(generated, key)
    pub = subprocess.check_output(["ssh-keygen", "-y", "-f", key])
    files = WORK / "openwrt/files/etc"
    for name in ("dropbear","rg500l"):
        (files / name).mkdir(exist_ok=True, parents=True)
        (files / name).chmod(0o755 if name=="rg500l" else 0o700)
    (files / "dropbear/authorized_keys").write_bytes(pub)
    put(files / "shadow", data, 0o600)
    chip = TOP / "private/phy13/chip-id"
    seed = chip.read_bytes().strip() if chip.exists() else pub
    for port in ("eth0","eth1","usb0","host"):
        mac = b"\x02"+hashlib.sha256(seed + b"/" + port.encode()).digest()[:5]
        (files / "rg500l" / port).write_text(mac.hex(":") + "\n")
    print("PASS: trial SSH identity and LuCI account installed in build overlay")


if __name__ == "__main__":
    provision()
