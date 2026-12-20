"""Offline AB256 resident A boot for the verified cellular 6 release.

The approved package supplies the kernel configuration and signed root.
The resident boot is built separately. There is no device transport.
"""
import argparse
import gzip
import json
import os
from pathlib import Path
import subprocess
import tempfile

from kernel.mtk import require
from . import WORK, fullimage, image, mtdpolicy, persistcheck, resident, ubi, ubiprobe, upgrade
from .full import early, inputs, install

HOOK = "lib/preinit/02_default_set_state"


def policy():
    return mtdpolicy.validate([[*part, i in (3, 29)]
                               for i, part in enumerate(mtdpolicy.geometry())])


def components(package):
    native, _, squash, volume = fullimage.verify(package)
    require(len(volume) == 24 * ubi.LEB and len(squash) <= len(volume),
            "unexpected resident root size")
    return native, squash, volume


def initramfs(tmp, squash, volume, *, clean=False, peer=False):
    patched = _model(tmp)
    marker = b"cellular\ngeneric\n6\n"
    mask = mtdpolicy.mask(policy())
    preinit_source = "01_rg500l_resident"
    if peer:
        require(clean, "B requires a clean model")
        mask = "0x0000040000000000ULL"
        preinit_source = "01_rg500l_peer"
        subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "-s", patched,
                        ubiprobe.SRC / "persistboot-peer.patch"], cwd=tmp, check=True)
    if clean:
        code = patched.read_bytes()
        old = rb"cellular\ngeneric\n6\n"
        require(code.count(old) == 1, "unexpected early model check")
        patched.write_bytes(code.replace(old, rb"cellular\ngeneric\n7\n"))
        marker = b"cellular\ngeneric\n7\n"
    digest = _compile(tmp, patched, mask, volume)
    with upgrade.memory(squash) as fd:
        original = inputs._read(fd, HOOK, 8192)
        if peer:
            require(inputs._read(fd, "etc/rg500l/peer", 16) == b"trial-b\n", "wrong slot marker")
        else:
            require("etc/rg500l/peer" not in inputs._entries(fd, ("etc/rg500l/peer",)),
                    "B root rejected on A")
        require(inputs._read(fd, inputs.MODEL, 128) == marker,
                "unexpected model marker")
    # This is the first script loaded after 00_preinit.conf on this pinned root.
    # Preserve its original functions and registration after the resident timer.
    pre = ubiprobe.SRC / preinit_source
    if clean and not peer:
        pre = tmp / "native-preinit"
        subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "-s", "-o", pre,
                        ubiprobe.SRC / preinit_source, ubiprobe.SRC / "preinit-native.patch"],
                       cwd=tmp, check=True)
    return _archive(tmp, squash, digest, upgrade.read(pre, 16384) + b"\n" + original, clean)


def _model(tmp):
    patched = tmp / "model.c"
    subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "-s", "-o", patched,
                    ubiprobe.SRC / "persistboot.c", ubiprobe.SRC / "persistboot-model.patch"],
                   cwd=tmp, check=True)
    return patched


def release_initramfs(tmp, squash, volume, slot, *, rollback=False):
    from . import abrelease

    action = mtdpolicy.release_action(slot, rollback)
    require(24 * ubi.LEB <= len(volume) <= 32 * ubi.LEB and not len(volume) % ubi.LEB
            and volume.startswith(squash) and len(ubi.payload(volume)) <= len(squash),
            "invalid release root")
    with upgrade.memory(squash) as fd:
        original = inputs._read(fd, HOOK, 8192)
        require("etc/rg500l/peer" not in inputs._entries(fd, ("etc/rg500l/peer",))
                and inputs._read(fd, inputs.MODEL, 128) == abrelease.MODEL,
                "unexpected release model")
        release = inputs._read(fd, "etc/rg500l/release", 128)
        serial, batch, _ = release.decode("ascii").splitlines()
        require(release == abrelease.marker(int(serial), batch, slot), "wrong release marker")
    parts = mtdpolicy.boot_policy(action, serial=int(serial))
    mask = mtdpolicy.mask(parts)

    tmp = tmp.resolve()
    patched = _model(tmp)
    subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "-s", patched,
                    ubiprobe.SRC / "persistboot-ab.patch"], cwd=tmp, check=True)
    # Keep the scanner source self-contained for independent simulation builds.
    table = ",".join(f'{{"{name}",{start},{size}}}' for name, start, size, _ in parts)
    defines = (f'#define RG_SLOT "{slot}"\n#define RG_SLOT_B {int(slot == "b")}\n'
               f'#define RG_ACTION "{action}"\n#define RG_ROLLBACK {int(rollback)}\n'
               f'#define RG_FACTORY_CONTROL {int(int(serial) >= 10 and not rollback)}\n'
               f'#define RG_EXPECTED_MASK {mask}\n#define RG_PARTS {{{table}}}\n'
               f'#define RG_RELEASE {json.dumps(release.decode("ascii"))}\n')
    patched.write_bytes(defines.encode() + patched.read_bytes())
    digest = _compile(tmp, patched, mask, volume, release=True)
    source = ubiprobe.SRC / "01_rg500l_ab"
    if slot == "a" and int(serial) >= 13:
        subprocess.run(["patch", "--batch", "--forward", "--fuzz=0", "-s", "-o", tmp / "field-preinit",
                        source, ubiprobe.SRC / "preinit-resident9.patch"], cwd=tmp, check=True)
        source = tmp / "field-preinit"
    hook = upgrade.read(source, 16384)
    hook = hook.replace(b"@SLOT@", slot.encode()).replace(b"@ACTION@", action.encode())
    return _archive(tmp, squash, digest, hook + b"\n" + original, True)


def _compile(tmp, patched, mask, volume, *, release=False):
    cc, env = ubiprobe.toolchain()
    usr = image.TREE / "staging_dir" / install.TARGET / "usr"
    digest = fullimage.sha(volume)
    subprocess.run([cc, "-std=gnu11", "-Os", "-s", "-static", "-Wall", "-Wextra", "-Werror",
                    *(["-DRG_AB_PID1"] if release else []),
                    "-DRESIDENT", f"-DRESIDENT_WRITABLE_MASK={mask}",
                    f'-DROOT_DIGEST="{digest}"', f"-DROOT_BYTES={len(volume)}",
                    "-I", usr / "include", "-I", ubiprobe.SRC, patched,
                    *([] if release else ["-L", usr / "lib", "-lmbedcrypto"]),
                    "-o", tmp / "init"], env=env, check=True)
    return digest


def _archive(tmp, squash, digest, preinit, clean):
    (tmp / "preinit").write_bytes(preinit)
    subprocess.run(["sh", "-n", tmp / "preinit"], check=True)
    lines = [f"dir /{p} 755 0 0" for p in ("dev", "proc", "sys", "data", "new", "bin", "lib")]
    lines += ["nod /dev/console 600 0 0 c 5 1", f"file /init {tmp}/init 755 0 0",
              f"file /resident-preinit {tmp}/preinit 444 0 0",
              "slink /lib/ld-musl-aarch64.so.1 libc.so 777 0 0"]
    early._dependencies(squash, tmp, lines, clean=clean)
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
        persistcheck.verify_stream(f, volume, expanded=True)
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
