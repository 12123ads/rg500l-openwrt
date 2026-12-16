"""Build, sign or verify A-only model artifacts. No device transport."""
import argparse
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from kernel import mtk, pack, sourcekit
from kernel.mtk import require
from firmware import MODEL_VERSION, TOP, WORK, fullimage, ubi, upgrade
from . import assemble, build, cache, early, inputs, install, production, runtime


def migration_addresses(previous, public):
    # Only the accepted pre-migration, production A-only protocol is valid here.
    digest = fullimage.verify(previous, public)
    raw = upgrade.read(previous, fullimage.LIMIT)
    require(fullimage.sha(raw) == digest, "previous package changed")
    tar, meta = fullimage.split(fullimage.split(raw, 0)[0], 1)
    _, _, squash = fullimage.members(tar, fullimage.load_layout())
    with upgrade.memory(squash) as fd:
        addresses = {port: inputs._read(fd, "etc/rg500l/" + port, 18).decode("ascii").removesuffix("\n")
                     for port in ("eth0", "eth1", "usb0", "host")}
    identity = "".join(addresses[p] + "\n" for p in ("usb0", "host"))
    require(json.loads(meta)["rg500l"]["unit_sha256"] == fullimage.sha(identity.encode()),
            "old USB identity mismatch")
    return addresses


def policy(args, public):
    hashed = upgrade.read(args.hash_file, 256).removesuffix(b"\n")
    addresses = migration_addresses(args.previous, public) if args.previous else None
    model = fullimage.ModelPolicy(args.profile, "migrate" if addresses else "generic",
                                  args.version, hashed.decode("ascii"), addresses,
                                  runtime_source=args.runtime)
    return model, hashed


def template(path, boot):
    # Match the same immutable certificate structure as the installed verifier.
    data = upgrade.read(path, 4096)
    mtk.certificates(data)
    expected = ("b0e7b734e7c4b62811c9096e1ecb40e2470d4d2e5aca5e7ab7d1c69550882598" if boot else
                "8c997ad352e6295e7f8f7a9b0e419b11cacfc2134637741f78405f6ee7ba81f1")
    fixed = bytearray(data)
    for end in (2221, 3705 if boot else 3674):
        fixed[end-256:end] = bytes(256)
    fixed[3235:3267] = bytes(32)
    if boot:
        fixed[3291:3323] = bytes(32)
    require(fullimage.sha(fixed) == expected, "incompatible certificate template")
    return data


def seal(args, stage, model):
    source = stage / "components"
    native = upgrade.read(source / "Image", inputs.LIMIT)
    squash = upgrade.read(source / fullimage.SQUASH, ubi.ROOT_LIMIT)
    layout = fullimage.load_layout()
    inputs.inspect_root(squash, layout, *fullimage.public_key(args.public), model=model)
    volume = squash.ljust(layout.capacity(len(squash))[0] * ubi.LEB, b"\xff")
    dtb = early.tree(layout, fullimage.sha(native), volume, model=model)
    require(native.count(early.initramfs(volume, squash, layout)) == 1, "mismatched early boot")
    boot_cert = template(args.templates / "boot.cert", True)
    root_cert = template(args.templates / upgrade.SIG, False)
    require(not args.secret.lstat().st_mode & 0o077, "private release key required")
    challenge = os.urandom(32)
    upgrade.check_signature(challenge, upgrade.sign(challenge, args.secret), args.public)
    signer = mtk.TestSigner(upgrade.directory(args.key_dir))
    header, data = pack.unsigned(gzip.compress(native, compresslevel=9, mtime=0), dtb)
    boot = header + data + signer.sign_pair(boot_cert, data, header)
    require(production.kernel_identity(boot) == fullimage.sha(native), "boot mismatch")
    signature = signer.sign_pair(root_cert, ubi.payload(volume), b"")
    release = cache.secure(stage / "result")
    out = cache.secure(release / "aonly")
    for name, blob in ((upgrade.BOOT, boot), (upgrade.SIG, signature), (fullimage.SQUASH, squash)):
        install.put(out / name, blob, 0o600)
    package = release / "sysupgrade.bin"
    digest = fullimage.pack(out, package, args.secret, args.public, model=model)
    require(fullimage.verify(package, args.public, model=model) == digest, "release mismatch")
    install.put(release / "release.pub", args.public.read_bytes())
    print("PASS: signed and independently verified", model.profile, model.mode, digest, flush=True)


def simulator(stage, args):
    linux = WORK / "sim/linux"
    stamp = WORK / "sim/model-inputs"
    key = cache.fingerprint([assemble.kernel_inputs(), sourcekit.digest(TOP / "firmware/sim/prepare.sh")])
    if not stamp.exists() or upgrade.read(stamp, 64) != key.encode() or not linux.is_dir():
        if linux.exists():
            shutil.rmtree(upgrade.directory(linux))
        stamp.unlink(missing_ok=True)
        subprocess.run(["bash", "firmware/sim/prepare.sh"], check=True)
        install.put(stamp, key.encode())
    public = stage / "release.pub"
    subprocess.run([upgrade.USIGN, "-G", "-s", stage / "release.sec", "-p", public],
                   check=True, umask=0o077)
    supplied = sys.stdin.buffer.readline(258).removesuffix(b"\n")
    require(supplied and len(supplied) <= 256 and b"\0" not in supplied,
            "provide simulation login on stdin")
    model, hashed = policy(args, public)
    calculated = subprocess.check_output(["openssl", "passwd", "-6", "-salt",
                                          hashed.split(b"$")[2], "-stdin"], input=supplied + b"\n")
    require(calculated.rstrip(b"\n") == hashed, "simulation login does not match model hash")
    install.put(stage / "admin.pass", supplied + b"\n", 0o600)
    system = assemble.make_root(stage, model, public, hashed, True)
    env = dict(os.environ, RG_MODEL_ROOT=str(system), RG_SIM_KEYS=str(stage),
               RELEASE_PUBLIC=str(public))
    subprocess.run([sys.executable, "-Bu", "-m", "firmware.sim.model",
                    *(["--browser"] if args.browser else [])], env=env, check=True)


def worker(stage, args):
    build.guard()
    require((TOP.parent / "model-cache").is_file(), "not a model workspace")
    if args.target == "firmware-model-webui":
        assemble.frontend()
        return
    if args.target == "firmware-model-qemu":
        simulator(stage, args)
        return
    model, hashed = policy(args, args.public)
    if args.target == "firmware-model-verify":
        digest = fullimage.verify(args.output, args.public, model=model)
        print("PASS: model package", model.profile, model.mode, model.version, digest)
        return
    if args.seal:
        seal(args, stage, model)
        return
    system = assemble.make_root(stage, model, args.public, hashed, False)
    squash = assemble.squashfs(stage, system, args.jobs)
    layout = fullimage.load_layout()
    inputs.inspect_root(squash, layout, *fullimage.public_key(args.public), model=model)
    print("PASS: verified model root", model.profile, model.mode, layout.capacity(len(squash)),
          fullimage.sha(squash), flush=True)
    native = assemble.native_kernel(squash, args.jobs, stage, private=bool(model.addresses))
    out = cache.secure(stage / "components")
    install.put(out / "Image", native, 0o600)
    install.put(out / fullimage.SQUASH, squash, 0o600)
    print("PASS: matching A-only Image", fullimage.sha(native), flush=True)


def arguments():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("target", choices=["firmware-model" + extra for extra in
                        ("", "-base", "-webui", "-release", "-migrate", "-verify", "-qemu")])
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--version", type=int, default=MODEL_VERSION)
    parser.add_argument("--profile", choices=("management", "cellular"), default="management")
    for option in ("hash-file", "public", "output", "previous", "runtime", "templates", "key-dir", "secret"):
        parser.add_argument("--" + option, type=lambda v: Path(v).absolute() if v else None)
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--stage", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--seal", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    require(0 < args.jobs <= 128 and 0 < args.version <= 2147483647, "invalid jobs or version")
    if args.target in ("firmware-model-base", "firmware-model-webui"):
        return args
    require(args.hash_file and args.public, "model hash and public key required")
    require(bool(args.runtime) == (args.profile == "cellular"), "explicit cellular runtime required")
    require(not args.previous or args.target in ("firmware-model-migrate", "firmware-model-verify"),
            "previous package only for migration")
    if args.target == "firmware-model-migrate":
        require(args.previous and args.profile == "cellular" and args.version == 1,
                "migration requires the old signed cellular package and version 1")
    if args.target == "firmware-model-qemu":
        require(args.version == MODEL_VERSION and args.profile == "management",
                f"management release {MODEL_VERSION} simulation only")
    else:
        require(args.output, "specify a new OUTPUT directory or a package to verify")
    if args.seal:
        require(args.stage and args.target in ("firmware-model-release", "firmware-model-migrate"),
                "signing stage only")
    return args


def launch(folder, stage, args, seal_only=False):
    env = cache.environment(folder, args.jobs)
    env.pop("RG_MODEL_BASE")
    env.update(RG_MODEL_PROFILE=args.profile, RG_MODEL_VERSION=str(args.version),
               RG_MODEL_MODE="migrate" if args.previous else "generic", TMPDIR=str(stage))
    if args.target == "firmware-model-qemu":
        env["RG_FULL_PROFILE"] = "sim"
        if args.browser:
            for key in ("ORCA_CLI_COMMAND", "XDG_RUNTIME_DIR", "XDG_CACHE_HOME", "XDG_DATA_HOME",
                        "XDG_CONFIG_HOME", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "DISPLAY"):
                if key in os.environ:
                    env[key] = os.environ[key]
    cmd = [sys.executable, "-Bu", "-m", "firmware.full.model", args.target,
           "--jobs", str(args.jobs), "--stage", stage, "--version", str(args.version),
           "--profile", args.profile]
    options = ["hash_file", "public", "runtime", "previous", "output"]
    if seal_only:
        options.extend(["secret", "templates", "key_dir"])
        cmd.append("--seal")
    if args.browser:
        cmd.append("--browser")
    for key in options:
        if value := getattr(args, key):
            cmd.extend(["--" + key.replace("_", "-"), value])
    subprocess.run(cmd, cwd=folder / "src", env=env, check=True,
                   umask=0o077 if seal_only else 0o022)


def main():
    args = arguments()
    if args.stage:
        worker(upgrade.directory(args.stage), args)
        return
    os.umask(0o077)
    signing = args.target in ("firmware-model-release", "firmware-model-migrate")
    publishing = signing or args.target == "firmware-model"
    if signing:
        require(args.secret and args.templates and args.key_dir, "missing signing inputs")
    if publishing:
        upgrade.directory(args.output.parent)
        require(not os.path.lexists(args.output), "output exists")
    if args.runtime:
        runtime.verify(args.runtime)
    started = time.monotonic()
    with cache.locked() as folder:
        previous_mask = os.umask(0o022)
        try:
            manifest = cache.sync_sources(folder)
        finally:
            os.umask(previous_mask)
        if args.target not in ("firmware-model-webui", "firmware-model-verify"):
            cache.compile_base(folder, manifest, args.jobs)
        if args.target == "firmware-model-base":
            return
        if publishing:
            require(not args.output.is_relative_to(folder), "output overlaps compiler cache")
        with tempfile.TemporaryDirectory(dir=args.output.parent if publishing else folder) as temp:
            stage = Path(temp)
            launch(folder, stage, args)
            if not publishing:
                return
            require(manifest == sourcekit.manifest(), "source inputs changed during build")
            if signing:
                launch(folder, stage, args, True)
            result = stage / ("result" if signing else "components")
            sums = "".join(f"{sourcekit.digest(p)}  {p.relative_to(result)}\n"
                           for p in sorted(result.rglob("*")) if p.is_file())
            install.put(result / "SHA256SUMS", sums.encode(), 0o600)
            require(not os.path.lexists(args.output), "output exists")
            result.rename(args.output)
            print(f"PASS: {args.target} {args.output.name} {time.monotonic() - started:.1f}s")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"STOP: {exc}")
