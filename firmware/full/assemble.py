"""Assemble a fresh model root from a neutral, verified OpenWrt package build."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from kernel import sourcekit
from kernel.mtk import require
from firmware import HERE, TOP, WORK, feed, fullimage, image, panel, root, ubi, ubiprobe, upgrade
from firmware.stage import install_model
from . import cache, early, inputs, install, production


def cached_layer(name, key, create):
    folder = TOP.parent / name
    stamp = folder / "stamp"
    if stamp.exists():
        state = json.loads(upgrade.read(stamp, 4096))
        if key == state["key"]:
            require(cache.snapshot(folder / "files") == state["digest"], "invalid " + name)
            print("PASS: cached", name, flush=True)
            return folder / "files"
    with tempfile.TemporaryDirectory(dir=TOP.parent) as tmp:
        new = Path(tmp) / name
        files = new / "files"
        files.mkdir(parents=True)
        create(files)
        data = dict(key=key, digest=cache.snapshot(files))
        install.put(new / "stamp", json.dumps(data).encode())
        if folder.exists():
            upgrade.directory(folder).rename(Path(tmp) / "old")
        new.rename(folder)
    return folder / "files"


def frontend():
    sources = {name: sourcekit.digest(TOP / name) for name in sourcekit.TOP
               if name.startswith("firmware/webui/") or name in ("firmware/panel.py", "firmware/config")}
    key = cache.fingerprint(sources)

    def compile_panel(files):
        for target, src in install.HOOKS.items():
            install.put(files / target, (install.FULL / src).read_bytes())
        shutil.copyfile(HERE / "config", files.parent / ".config")
        panel.build(files.parent, "aonly")
        for target in install.HOOKS:
            (files / target).unlink()
    files = cached_layer("model-panel", key, compile_panel)
    panel.installed(files, True)
    return files


def diagnostic_feed():
    apk, = (image.TREE / "bin/packages/aarch64_cortex-a53/base").glob("ethtool-[0-9]*.apk")
    key = cache.fingerprint([sourcekit.digest(path) for path in
                             (apk, image.TREE / "public-key.pem", HERE / "feed.py")])
    return cached_layer("model-feed", key, feed.provision)


def substitute(path, before, after):
    data = upgrade.read(path, 1 << 20)
    require(data.count(before) == 1, f"unexpected service hook: {path.name}")
    install.put(path, data.replace(before, after), path.stat().st_mode & 0o777)


def management(system):
    # A damaged archive must not expose a shared default account. S10 decides
    # readiness only after validating all restored data and installing the input rule.
    ready = (b'\t[ ! -e /rom/etc/rg500l/model ] || '
             b'[ -f /tmp/rg500l/management-ready ] || return 1\n')
    for service, anchor in (("dropbear", b"start_service()\n{\n"), ("uhttpd", b"start_service() {\n")):
        substitute(system / "etc/init.d" / service, anchor, anchor + ready)
    anchor = b"\tboot_run_hook preinit_mount_root\n"
    substitute(system / "lib/preinit/80_mount_root", anchor,
               anchor + b"\t[ ! -e /rom/etc/rg500l/model ] || return 0\n")
    anchor = b"\trm -f /sysupgrade.tgz && sync\n"
    substitute(system / "etc/init.d/done", anchor,
               b"\t[ -e /rom/etc/rg500l/model ] || { rm -f /sysupgrade.tgz && sync; }\n")
    for name in ("etc/init.d/dropbear", "etc/init.d/uhttpd", "etc/init.d/done",
                 "lib/preinit/80_mount_root", "lib/rg500l/config.sh"):
        subprocess.run(["sh", "-n", system / name], check=True)


def copy_files(src, system):
    # Never follow a symlink from an overlay into the build host.
    for p in src.rglob("*"):
        dest = system / p.relative_to(src)
        require(not p.is_symlink() and dest.resolve() == dest, "unsafe model overlay path")
        if p.is_file():
            install.put(dest, p.read_bytes(), p.stat().st_mode & 0o777)


def make_root(stage, model, public, hashed, simulated):
    tree = stage / "tree"
    system = tree / "build_dir" / install.TARGET / "root-mediatek"
    overlay = tree / "files"
    source = image.TREE / "build_dir" / install.TARGET / "root-mediatek"
    layout = fullimage.simulation_layout() if simulated else fullimage.load_layout()
    name, key = fullimage.public_key(public)
    shutil.copytree(source, system, symlinks=True)
    shutil.copytree(HERE / "files", overlay)
    shutil.copyfile(image.TREE / ".config", tree / ".config")
    (tree / "staging_dir").symlink_to(image.TREE / "staging_dir")
    for path in install.BASE_HASHES:
        install.put(tree / install.BASE / path, (image.TREE / install.BASE / path).read_bytes())
    for path in install.TRIAL:
        (overlay / path).unlink()
    for path in install.OLD:
        (system / path).unlink(missing_ok=True)
    menu = json.loads(upgrade.read(system / install.MENU, 65536))
    menu.pop("admin/system/rg500l-upgrade", None)
    install.put(system / install.MENU, json.dumps(menu, ensure_ascii=False).encode())
    for path, data in install.overlays(tree, layout, simulated).items():
        install.put(overlay / path, data, 0o755)
    for folder in install.KEYS:
        install.put(overlay / folder / name, key)
    dropbear = system / "etc/dropbear"
    dropbear.mkdir(exist_ok=True)
    upgrade.directory(dropbear).chmod(0o700)
    shadow = upgrade.read(system / "etc/shadow", 65536)
    admin, = [line for line in shadow.splitlines() if line.startswith(b"root:")]
    fields = admin.split(b":")
    require(len(fields) == 9 and fields[1] in (b"", b"!", b"x", b"*"), "non-default root")
    fields[1] = hashed
    install.put(overlay / "etc/shadow", shadow.replace(admin + b"\n", b":".join(fields) + b"\n"), 0o600)
    marker = f"{model.profile}\n{model.mode}\n{model.version}\n".encode()
    install.put(overlay / inputs.MODEL, marker)
    if simulated:
        install.put(overlay / "etc/rg500l/simulated", b"1\n")
    if model.addresses:
        for port, addr in model.addresses.items():
            install.put(overlay / "etc/rg500l" / port, (addr + "\n").encode())
    install.link(tree, layout, public, simulated)
    for layer in (frontend(), diagnostic_feed()):
        copy_files(layer, overlay)
    copy_files(overlay, system)
    install_model(model.profile, model.runtime_source, system)
    require((system / "etc/rc.d/S25rg-modem").readlink() == Path("../init.d/rg-modem"),
            "missing modem service startup")
    for link in ("S10rg-full-restore", "S13rg-usb", "S96rg-usb-at", "S99rg-status"):
        (system / "etc/rc.d" / link).symlink_to("../init.d/" + link[3:])
    menu_path = system / "usr/share/luci/menu.d/luci-mod-system.json"
    admin_menu = json.loads(upgrade.read(menu_path, 65536))
    del admin_menu["admin/system/admin/sshkeys"]
    install.put(menu_path, json.dumps(admin_menu, ensure_ascii=False).encode())
    (system / "www/luci-static/resources/view/system/sshkeys.js").unlink()
    flash = system / "www" / install.FLASH
    substitute(flash, b"SSH host keys and authorized keys.",
               b"SSH host keys and local MAC addresses. User SSH keys are not imported.")
    substitute(flash, b"USB 192.168.77.1 or LAN 192.168.78.1. Verify the SSH host key again.",
               b"USB 192.168.77.1. Check the SSH host key after reset. HTTPS certificates rotate on upgrade.")
    management(system)
    panel.check(tree)
    install.check(tree, layout, public, simulated)
    return system


def squashfs(stage, system, jobs):
    raw = stage / "model.squashfs"
    subprocess.run([upgrade.HOST / "mksquashfs4", system, raw,
                    "-nopad", "-noappend", "-root-owned", "-no-xattrs", "-comp", "xz",
                    "-Xpreset", "9", "-Xe", "-Xlc", "0", "-Xlp", "2", "-Xpb", "2",
                    "-b", "256k", "-p", "/dev/console c 600 0 0 5 1", "-no-progress",
                    "-processors", str(jobs)], check=True, stdout=subprocess.DEVNULL)
    return root.aligned_squash(upgrade.read(raw, ubi.ROOT_LIMIT))


def kernel_inputs():
    record = json.loads(upgrade.read(TOP.parent / "base.json", 8 << 20))
    kernel = {k: v for k, v in record["inputs"].items()
              if not k.startswith(("firmware/packages/", "firmware/full/"))}
    kernel["config"] = sourcekit.digest(image.kernel_dir() / "linux-6.18.67/.config.set")
    for name in ("pio", "ubi", "resident", "aonly"):
        kernel[name] = sourcekit.digest(HERE / "nand" / f"mt6880-{name}.patch")
    for name in ("production.py", "early.py"):
        kernel[name] = sourcekit.digest(install.FULL / name)
    return cache.fingerprint(kernel)


def native_kernel(squash, jobs, stage, private=False):
    layout = fullimage.load_layout()
    count, _ = layout.capacity(len(squash))
    volume = squash.ljust(count * ubi.LEB, b"\xff")
    init = early.initramfs(volume, squash, layout)
    # No per-device intermediate image survives a private migration build.
    directory = stage if private else TOP.parent
    linux = directory / "model-linux"
    stamp = directory / "kernel-inputs"
    key = kernel_inputs().encode()
    if not stamp.exists() or upgrade.read(stamp, 64) != key or not linux.is_dir():
        if linux.exists():
            shutil.rmtree(upgrade.directory(linux))
        stamp.unlink(missing_ok=True)
        production.prepare_kernel(linux, layout, init)
        install.put(stamp, key)
    elif upgrade.read(linux / production.INITRD, inputs.LIMIT) != init:
        install.put(linux / production.INITRD, init)
    _, env = ubiprobe.toolchain()
    env.pop("SOURCE_DATE_EPOCH", None)
    subprocess.run(["make", "-s", f"-j{jobs}", "Image"], cwd=linux, env=env, check=True)
    native = upgrade.read(linux / "arch/arm64/boot/Image", inputs.LIMIT)
    image.check_kernel(native)
    require(native.count(init) == 1, "kernel does not bind the new logical root")
    return native
