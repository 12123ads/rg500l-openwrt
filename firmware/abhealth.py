"""Build the AB256 health and download preflight helper from authenticated inputs."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile

from kernel import trial
from kernel.mtk import require
from . import (abbackup, dual, fullimage, image, install, mtdpolicy, ubi,
               ubiprobe, upgrade)
from .full import early, install as files

KERNEL = "165a7fb89c4b6f8ecfcfbe79014268c76a8a8da544c8181c028ca80313d0d590"
FIXED_KERNEL = "6540a3b598bb95a23a66413120f3b46a89af1822bb4a6f5d9f988cf9ddc21fd7"
BOOT = "2b22b1576f79175f54ac4c7ee5289b064742510e42aef9efc57abe14c31bc98c"
NATIVE_PREINIT = "c2c5cbb3d56e58bd06ed3a17d5e4749960de17858b5bc9c3964ef9f0a097a6de"
PREINIT = "e6918448e4003e7f29bddf7adea38f0a532b1832946e3b799059a38494300a4d"


def verify_resident(boot, root):
    # RSA-PSS signing is randomized. New builds must match the exact fixed
    # kernel, canonical DT and signatures, even when their envelope differs.
    key = KERNEL if fullimage.sha(boot) == BOOT else FIXED_KERNEL
    native = image.validated(boot, early.resident_tree(key, root, dual.policy()))
    require(fullimage.sha(native) == key and len(root) == 24 * ubi.LEB, "wrong active A")
    return key


def references(package, boot_path, backup):
    """Never derive pins from the device being assessed."""
    abbackup.verify_backup(backup)
    mtdpolicy.check_factory()
    _, sig, _, root = fullimage.verify(package)
    boot = upgrade.read(boot_path, 32 << 20)
    key = verify_resident(boot, root)
    sums = upgrade.read(backup / "SHA256SUMS", 2048)
    require(fullimage.sha(sums) == abbackup._MANIFEST, "backup manifest changed")
    table = {int(name[3:]): digest for digest, name in
             (line.split() for line in sums.decode("ascii").splitlines())}
    pins = {i: table[i] for i in (0, 25, 38, 39, 40, 41, 43, 44, 49)}
    pins[26] = table[39]  # Same approved TEE on both slots.
    pins[27] = install.padded_digest(boot, 32 << 20)
    pins[28] = install.padded_digest(sig, 1 << 20)
    return pins, fullimage.sha(root), key


def header(pins, digest, key, *, clean=False):
    preinit = NATIVE_PREINIT if clean else PREINIT
    definitions = [f'#define INITIAL_KEY "{key}"', f'#define ROOT_DIGEST "{digest}"',
                   f'#define PREINIT_DIGEST "{preinit}"', f'#define B_DIGEST "{trial.B_VOLUME}"',
                   "static const struct region {",
                   "    const char *name, *offset, *size, *flags, *sha;",
                   "} regions[] = {"]
    for i, (name, offset, size, writable) in enumerate(dual.policy()):
        flags = "0x400" if writable else "0x0"
        sha = f'"{pins[i]}"' if i in pins else "NULL"
        definitions.append(f'    {{"{name}", "{offset}", "{size}", "{flags}", {sha}}},')
    return "\n".join([*definitions, "};", ""])


def compile_helper(folder, refs, *, name="abhealth", clean=False):
    require(name in ("abhealth", "abvisit"), "unknown helper")
    cc, env = ubiprobe.toolchain()
    usr = image.TREE / "staging_dir" / files.TARGET / "usr"
    (folder / "abrefs.h").write_text(header(*refs, clean=clean))
    flags = ["-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror", "-static", "-s",
             "-I", folder, "-I", ubiprobe.SRC, "-I", usr / "include"]
    source = ubiprobe.SRC / (name + ".c")
    if clean:
        # Keep the installed model 6 binary (including its line diagnostics)
        # exactly reproducible and free of the download reservation verb.
        require(name == "abhealth", "only the native health verifier can reserve download")
        patched = folder / "native-health.c"
        subprocess.run(["patch", "--batch", "--fuzz=0", "-s", "-o", patched,
                        source, ubiprobe.SRC / "abhealth-native.patch"], check=True)
        source = patched
        flags.append("-DRG_NATIVE")
    target = folder / name
    subprocess.run([cc, *flags, source, "-L", usr / "lib",
                    "-lmbedcrypto", "-o", target], env=env, check=True, timeout=60)
    return upgrade.read(target, 1 << 20)


def build(package, boot, backup, output):
    require(not os.path.lexists(output), "new private output required")
    parent = mtdpolicy.private_dir(output.parent)
    refs = references(package, boot, backup)
    with tempfile.TemporaryDirectory(dir=parent) as name:
        tmp = Path(name)
        binary = compile_helper(tmp, refs)
        result = tmp / "result"
        result.mkdir(mode=0o700)
        files.put(result / "abhealth", binary, 0o700)
        service = upgrade.read(ubiprobe.SRC / "abhealth.init", 4096)
        files.put(result / "abhealth.init", service, 0o700)
        sums = "".join(f"{hashlib.sha256(data).hexdigest()}  {path}\n"
                       for path, data in [("abhealth", binary), ("abhealth.init", service)])
        files.put(result / "SHA256SUMS", sums.encode(), 0o600)
        require(not os.path.lexists(output), "destination changed")
        result.rename(output)
    print(sums, end="")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("package", "boot", "backup", "output"):
        parser.add_argument(key, type=lambda path: Path(path).absolute())
    args = parser.parse_args()
    build(args.package, args.boot, args.backup, args.output)
