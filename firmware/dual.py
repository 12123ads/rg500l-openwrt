"""Offline AB256 resident A boot for the verified cellular 6 release.

The original signed root and its detached signature stay unchanged. The
fixed-A writer rejects the resident selector. There is no device transport.
"""
import argparse
import gzip
import os
from pathlib import Path
import subprocess
import tempfile

from kernel import mtk, pack
from kernel.mtk import require
from . import HERE, PRIVATE, WORK, fullimage, image, mtdpolicy, persistcheck, resident, ubi, ubiprobe, upgrade
from .full import early, inputs, install, model

RELEASE = "3151932d373a8f940358bbd0fa58e1830fcc0b903dac9317069ce6838eed0e4b"
HOOK = "lib/preinit/02_default_set_state"


def policy():
    return mtdpolicy.validate([[*part, i in (3, 29)]
                               for i, part in enumerate(mtdpolicy.geometry())])


def components(package):
    public = HERE / "model.pub"
    args = argparse.Namespace(profile="cellular", version=6, runtime=PRIVATE,
                              hash_file=PRIVATE / "model-root.hash", previous=None)
    profile, _ = model.policy(args, public)
    require(fullimage.verify(package, public, model=profile) == RELEASE, "wrong model package")
    raw = upgrade.read(package, fullimage.LIMIT)
    require(fullimage.sha(raw) == RELEASE, "changed package")
    archive, _ = fullimage.split(fullimage.split(raw, 0)[0], 1)
    layout = fullimage.load_layout()
    boot, signature, squash = fullimage.members(archive, layout)
    require(layout.capacity(len(squash)) == (24, 916), "unsupported resident layout")
    kernel = upgrade.inflate(boot[pack.PAGE:pack.PAGE + mtk.u32(boot, 8)], inputs.LIMIT)
    volume = squash.ljust(24 * ubi.LEB, b"\xff")
    mtk.check_pair(signature, ubi.payload(volume), b"")
    return kernel, squash, volume


def initramfs(tmp, squash, volume):
    source = ubiprobe.SRC / "persistboot.c"
    patched = tmp / "model.c"
    subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "-s", "-o", patched,
                    source, ubiprobe.SRC / "persistboot-model.patch"], cwd=tmp, check=True)
    cc, env = ubiprobe.toolchain()
    usr = image.TREE / "staging_dir" / install.TARGET / "usr"
    digest = fullimage.sha(volume)
    subprocess.run([cc, "-std=gnu11", "-Os", "-s", "-static", "-Wall", "-Wextra", "-Werror",
                    "-DRESIDENT", f"-DRESIDENT_WRITABLE_MASK={mtdpolicy.mask(policy())}",
                    f'-DROOT_DIGEST="{digest}"', f"-DROOT_BYTES={len(volume)}",
                    "-I", usr / "include", "-I", ubiprobe.SRC, patched,
                    "-L", usr / "lib", "-lmbedcrypto", "-o", tmp / "init"], env=env, check=True)
    with upgrade.memory(squash) as fd:
        original = inputs._read(fd, HOOK, 8192)
        require(inputs._read(fd, inputs.MODEL, 128) == b"cellular\ngeneric\n6\n",
                "unexpected model marker")
    # This is the first script loaded after 00_preinit.conf on this pinned root.
    # Preserve its original functions and registration after the resident timer.
    preinit = upgrade.read(ubiprobe.SRC / "01_rg500l_resident", 16384) + b"\n" + original
    (tmp / "preinit").write_bytes(preinit)
    subprocess.run(["sh", "-n", tmp / "preinit"], check=True)
    lines = [f"dir /{p} 755 0 0" for p in ("dev", "proc", "sys", "data", "new", "bin", "lib")]
    lines += ["nod /dev/console 600 0 0 c 5 1", f"file /init {tmp}/init 755 0 0",
              f"file /resident-preinit {tmp}/preinit 444 0 0",
              "slink /lib/ld-musl-aarch64.so.1 libc.so 777 0 0"]
    early._dependencies(squash, tmp, lines)
    listing = tmp / "init.list"
    listing.write_text("\n".join(lines) + "\n")
    gen = image.kernel_dir() / "linux-6.18.67/usr/gen_init_cpio"
    archive = subprocess.check_output([gen, "-t", "0", listing])
    require(archive.count(preinit) == 1 and digest.encode() in archive and
            b"RG-OVERLAY verified resident" in archive, "resident init mismatch")
    return gzip.compress(archive, mtime=0)


def verify_media(path, volume):
    # Compact media ends before the erased PEB tail.
    data = upgrade.read(path, ubi.ROOT_LIMIT)
    require(data and len(data) % ubi.PEB == 0, "incomplete A image")
    with tempfile.TemporaryFile(dir=WORK) as f:
        f.write(data)
        for _ in range(len(data) // ubi.PEB, ubi.ROOT_LIMIT // ubi.PEB):
            f.write(persistcheck.ERASED_PEB)
        f.seek(0)
        persistcheck.verify_stream(f, volume, aonly=True)
    return data


def build(package, media, output):
    require(not os.path.lexists(output), "new private output required")
    parent = mtdpolicy.private_dir(output.parent)
    old, squash, volume = components(package)
    data = verify_media(media, volume)
    with tempfile.TemporaryDirectory(dir=parent) as name:
        tmp = Path(name)
        ramdisk = initramfs(tmp, squash, volume)
        native = ubiprobe.link_kernel(tmp, ramdisk, policy=policy(), model_kernel=old)
        key = fullimage.sha(native)
        dtb = early.resident_tree(key, volume, policy())
        boot = image.sign(native, dtb)
        require(image.validated(boot, dtb) == native, "resident signature mismatch")
        out = tmp / "result"
        out.mkdir(mode=0o700)
        resident.compile_confirm(out)
        mtdpolicy.save(out, policy())
        for filename, content in ((upgrade.BOOT, boot), ("rootfs.ubi", data),
                                  ("kernel.sha256", (key + "\n").encode())):
            install.put(out / filename, content, 0o600)
        sums = "".join(f"{fullimage.sha(p.read_bytes())}  {p.name}\n" for p in sorted(out.iterdir()))
        install.put(out / "SHA256SUMS", sums.encode(), 0o600)
        require(not os.path.lexists(output), "output exists")
        out.rename(output)
        print("PASS: AB256 resident A boot, model 6 root, kernel", key)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("package", "media", "output"):
        parser.add_argument(name, type=lambda path: Path(path).absolute())
    opts = parser.parse_args()
    build(opts.package, opts.media, opts.output)
