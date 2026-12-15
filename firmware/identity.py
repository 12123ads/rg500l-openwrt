"""Provision this unit's local admin access. No secret is printed or checked in."""
import hashlib
import os
import re
import secrets
import subprocess
from . import TOP, PRIVATE, WORK


def provision():
    os.umask(0o077)
    PRIVATE.mkdir(parents=True, exist_ok=True)
    key = PRIVATE / "admin"
    if not key.exists():
        subprocess.run(["ssh-keygen","-q","-t","ed25519","-f",key,"-N","","-C","RG500L admin"],check=True)
    pub = subprocess.check_output(["ssh-keygen","-y","-f",key])
    secret = PRIVATE / "admin.pass"
    if not secret.exists():
        with secret.open("x") as f:
            f.write(secrets.token_urlsafe(20) + "\n")
    password = secret.read_bytes().strip()
    if not re.fullmatch(rb"[A-Za-z0-9_-]{20,64}", password):
        raise ValueError("invalid local admin secret")
    files = WORK / "openwrt/files/etc"
    for name in ("dropbear","rg500l"):
        (files / name).mkdir(exist_ok=True, parents=True)
        (files / name).chmod(0o755 if name=="rg500l" else 0o700)
    (files / "dropbear/authorized_keys").write_bytes(pub)
    shadow = WORK / "openwrt/package/base-files/files/etc/shadow"
    hashed = subprocess.check_output(["openssl","passwd","-6","-salt",
                    hashlib.sha256(password).hexdigest()[:16],"-stdin"],input=password+b"\n").decode().strip()
    data, count = re.subn(r"^root:[^:]*:", "root:"+hashed+":", shadow.read_text(), flags=re.MULTILINE)
    if count != 1:
        raise ValueError("missing root account")
    (files / "shadow").write_text(data)
    chip = TOP / "private/phy13/chip-id"
    seed = chip.read_bytes().strip() if chip.exists() else pub
    for port in ("eth0","eth1","usb0","host"):
        mac = b"\x02"+hashlib.sha256(seed + b"/" + port.encode()).digest()[:5]
        (files / "rg500l" / port).write_text(mac.hex(":") + "\n")
    print("PASS: local admin credentials provisioned in private/firmware")


if __name__ == "__main__":
    provision()
