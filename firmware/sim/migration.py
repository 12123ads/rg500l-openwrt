"""Rehearse the signed trial install's configuration migration on two nandsim media.

A simulated source machine commits LAN, APN, firewall and a marker file outside
the UCI whitelist, then exports only the whitelisted regular config files into a
private 0700 staging directory. The bundle is verified and repacked with
firmware.migrate, applied to a second, independent simulated machine and checked
after a reboot. A reset bundle must leave a freshly factory-reset target at its
defaults, and the untouched source medium must still hold its configuration.

Only local QEMU loopback forwards and the trial build's management credentials
are used. See firmware/MIGRATE.md and firmware/PERSISTENCE.md.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from kernel.mtk import require
from firmware import TOP, WORK, check, disk, image, install, migrate, ubi
from firmware.sim import persistent

SIM = WORK / "sim"
DEFAULT = persistent.DEFAULT
CHANGED = persistent.CHANGED
GUARD = persistent.GUARD

APN = "migrate.invalid"
RULE = "RG-MIGRATE"
PORT = 65433
MARKER = "vendor-migration"
MIGRATION_MARKER = "/etc/migration-marker"
TOKEN_BYTES = 24

CONFIGURE = f"""
uci set network.lan.ipaddr={CHANGED}
uci set network.wan.apn={APN}
uci set firewall.rgmigrate=rule
uci set firewall.rgmigrate.name={RULE}
uci set firewall.rgmigrate.src=lan
uci set firewall.rgmigrate.proto=tcp
uci set firewall.rgmigrate.dest_port={PORT}
uci set firewall.rgmigrate.target=REJECT
uci commit network
uci commit firewall
fw4 check
"""


def config_name(name):
    """Return the in-guest path for a whitelisted UCI config name."""
    require(name in migrate.CONFIGS, "not a whitelisted UCI config")
    return f"etc/config/{name}"


def probe(name):
    """Guest script reporting whether one config is an ordinary file."""
    config_name(name)
    path = f"/etc/config/{name}"
    return (f'p={path}; if [ -L "$p" ]; then echo link; '
            'elif [ ! -e "$p" ]; then echo absent; '
            'elif [ -f "$p" ]; then echo file; else echo special; fi')


def details(name):
    """Guest script printing the byte size and SHA256 of one config."""
    config_name(name)
    return f'set -e; p=/etc/config/{name}; wc -c < "$p"; sha256sum "$p"'


def dump(name):
    """Guest script printing exact bytes as lowercase hex, never as text."""
    config_name(name)
    return f"hexdump -v -e '16/1 \"%02x\" \"\\n\"' /etc/config/{name}"


def parse_hex(text, size):
    """Decode a hexdump listing and require exactly the announced byte count."""
    require(type(size) is int and 0 < size <= migrate.MAX_FILE, "bad config size")
    require(isinstance(text, str), "bad hex dump")
    # BusyBox hexdump pads the final, partial line with spaces.
    compact = "".join(text.split())
    require(compact and all(char in "0123456789abcdef" for char in compact), "invalid hex dump")
    try:
        data = bytes.fromhex(compact)
    except ValueError as error:
        raise ValueError("invalid hex dump") from error
    require(len(data) == size, "config size changed while reading")
    return data


def stage(directory, name, data):
    """Place validated UCI content in the private staging directory."""
    config = config_name(name)
    migrate.check_config(config, data)
    target = directory / name
    migrate.write_output(target, data)
    return target


def run_migrate(*arguments):
    """Run the existing verify/migrate CLI and return its JSON summary."""
    command = [sys.executable, "-B", "-m", "firmware.migrate", *map(str, arguments)]
    result = subprocess.run(command, cwd=TOP, capture_output=True, text=True, timeout=120)
    require(result.returncode == 0, f"firmware.migrate {arguments[0]} failed")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise ValueError("invalid firmware.migrate summary") from error


def load_bundle(path):
    """Decode a verified bundle and allow only whitelisted UCI config members."""
    _, files = migrate.decode(migrate.read_archive(path), migrate.REVISION)
    for name, data in files.items():
        require(name in migrate.CONFIG_PATHS, f"non-whitelisted bundle member: {name}")
        migrate.check_config(name, data)
    return files


def apply(run, files):
    """Write verified UCI files to the simulated target and read them back."""
    written = []
    for name, data in sorted(files.items()):
        require(name in migrate.CONFIG_PATHS, f"non-whitelisted bundle member: {name}")
        migrate.check_config(name, data)
        require(b"\r" not in data, f"carriage return in migrated config: {name}")
        run(f"cat > /{name}; chmod 600 /{name}", stdin=data.decode("utf-8"), timeout=20)
        digest = run(f"sha256sum /{name}").split()[0]
        require(digest == hashlib.sha256(data).hexdigest(),
                f"migrated config write mismatch: {name}")
        written.append(name)
    run("sync")
    return written


@contextmanager
def boot(folder, label, state, init, address, volume, *, fresh=False):
    """Check the signed reference and every saved snapshot before booting."""
    persistent.check_reference(state, volume, initialized=not fresh)
    log = folder / f"{label}.log"
    command, env, ssh, https = persistent.guest_command(state, init, address)
    with check.guest(command, env, ssh, log) as run:
        yield run, https, log


def ready(run):
    run('for i in $(seq 1 30); do [ "$(readlink /overlay/.fs_state)" = 2 ] && exit 0; '
        'sleep 1; done; exit 1', timeout=40)
    run(GUARD)


def collect(run, directory):
    """Read whitelisted regular files only, byte-for-byte, into the staging directory."""
    names = []
    for name in sorted(migrate.CONFIGS):
        state = run(probe(name)).strip()
        if state == "absent":
            continue
        require(state == "file", f"unsafe /etc/config/{name}: {state}")
        fields = run(details(name)).split()
        require(len(fields) == 3 and fields[2] == f"/etc/config/{name}",
                f"unexpected stat output: {name}")
        require(fields[0].isdigit(), f"unexpected size: {name}")
        size = int(fields[0])
        require(0 < size <= migrate.MAX_FILE, f"config out of range: {name}")
        data = parse_hex(run(dump(name)), size)
        require(hashlib.sha256(data).hexdigest() == fields[1],
                f"config readback mismatch: {name}")
        stage(directory, name, data)
        names.append(name)
    require({"network", "firewall", "system"} <= set(names),
            "simulated source lacks a required UCI config")
    return names


def create_state(folder, name, raw, volume):
    path = folder / name
    with path.open("xb") as stream:
        stream.write(raw)
        erased = b"\xff" * ubi.PEB
        for _ in range((ubi.ROOT_LIMIT - len(raw)) // ubi.PEB):
            stream.write(erased)
        stream.write(volume)
    return path


def main():
    os.umask(0o077)
    signed_initrd = (disk.KERNEL / "usr/initramfs_inc_data").read_bytes()
    parts = install.candidate(disk.OUTPUT)
    kernel = image.validated(parts[27], image.device_tree())
    require(kernel.count(signed_initrd) == 1, "unexpected initramfs")
    raw = parts[29]
    volume = ubi.root_volume(raw, fresh=True)
    require(len(raw) <= ubi.ROOT_LIMIT, "oversize UBI")
    markup = (f"config vendor\n\toption token '{secrets.token_hex(TOKEN_BYTES)}'\n").encode()
    markup_digest = hashlib.sha256(markup).hexdigest()
    source_secret = secrets.token_hex(TOKEN_BYTES)
    target_secret = secrets.token_hex(TOKEN_BYTES)

    with tempfile.TemporaryDirectory(dir=SIM, prefix="migration-") as tmp:
        folder = Path(tmp)
        config = folder / "config"
        config.mkdir(mode=0o700)
        os.chmod(config, 0o700)
        init = persistent.initrd(folder, signed_initrd)
        source = create_state(folder, "source", raw, volume)
        target = create_state(folder, "target", raw, volume)
        bundle = folder / "source.bundle"
        keep_bundle = folder / "keep.bundle"
        reset_bundle = folder / "reset.bundle"

        # Source: commit LAN, APN, firewall and non-whitelisted marker data.
        with boot(folder, "source-1", source, init, DEFAULT, volume, fresh=True) as (run, _, log):
            ready(run)
            check.service_checks(run, lan_ip=DEFAULT)
            run(GUARD + CONFIGURE)
            run(f"cat > /etc/config/{MARKER}; chmod 600 /etc/config/{MARKER}",
                stdin=markup.decode("utf-8"))
            run(f"cat > {MIGRATION_MARKER}; chmod 600 {MIGRATION_MARKER}",
                stdin=markup.decode("utf-8"))
            run("passwd root", stdin=f"{source_secret}\n{source_secret}\n")
            run("sync")
            persistent.snapshot(run, reset=False)
        persistent.check_log(log, 1)
        print("PASS: simulated source committed LAN, APN, firewall and whitelist-external markers",
              flush=True)

        # Source: log in at the changed LAN address and export whitelisted configs.
        with boot(folder, "source-2", source, init, CHANGED, volume) as (run, https, log):
            ready(run)
            check.service_checks(run, lan_ip=CHANGED)
            check.login(https, secret=source_secret)
            run(GUARD + f"""
test "$(uci get network.wan.apn)" = {APN}
test "$(uci get firewall.rgmigrate.dest_port)" = {PORT}
nft list table inet fw4 | grep -Fq {RULE}
test -s /etc/config/{MARKER}
test -s {MIGRATION_MARKER}
""")
            names = collect(run, config)
            persistent.snapshot(run, reset=False)
        persistent.check_log(log, 2)
        print(f"PASS: read {len(names)} whitelisted configs into a private 0700 staging directory",
              flush=True)

        staged = {f"etc/config/{name}": (config / name).read_bytes() for name in names}
        packed = run_migrate("backup", config, bundle)
        require(packed["configs"] == len(names) and packed["files"] == len(names),
                "backup did not see every whitelisted config")
        require(load_bundle(bundle) == staged, "backup bundle differs from staged configs")
        checked = run_migrate("verify", bundle)
        require(checked["archive_sha256"] == packed["archive_sha256"],
                "verify checked a different bundle")
        require(checked["configs"] == len(names) and checked["files"] == len(names),
                "verify did not see every whitelisted config")
        require(checked["board"] == migrate.BOARD and checked["target"] == migrate.TARGET,
                "verify accepted the wrong identity")
        kept = run_migrate("migrate", bundle, keep_bundle, "--mode", "keep")
        reset = run_migrate("migrate", bundle, reset_bundle, "--mode", "reset")
        require(kept["mode"] == "keep" and kept["selected"] == len(names)
                and kept["skipped"] == 0, "keep selection is wrong")
        require(reset["mode"] == "reset" and reset["selected"] == 0
                and reset["skipped"] == len(names), "reset selection is wrong")
        kept_files = load_bundle(keep_bundle)
        reset_files = load_bundle(reset_bundle)
        require(kept_files == staged, "keep bundle differs from what was read")
        require(reset_files == {}, "reset bundle is not empty")
        print(f"PASS: backup command, verify, keep ({kept['selected']}) and reset (0)",
              flush=True)

        # Target: apply the kept config on a clean install and reboot.
        with boot(folder, "target-1", target, init, DEFAULT, volume, fresh=True) as (run, _, log):
            ready(run)
            check.service_checks(run, lan_ip=DEFAULT)
            require(len(apply(run, kept_files)) == len(kept_files), "target apply incomplete")
            run("passwd root", stdin=f"{target_secret}\n{target_secret}\n")
            run("sync")
            persistent.snapshot(run, reset=False)
        persistent.check_log(log, 1)

        with boot(folder, "target-2", target, init, CHANGED, volume) as (run, https, log):
            ready(run)
            check.service_checks(run, lan_ip=CHANGED)
            run(GUARD + f"""
test "$(uci get network.lan.ipaddr)" = {CHANGED}
test "$(uci get network.wan.apn)" = {APN}
test "$(uci get firewall.rgmigrate.dest_port)" = {PORT}
fw4 check
nft list table inet fw4 | grep -Fq {RULE}
test ! -e /etc/config/{MARKER}
test ! -e {MIGRATION_MARKER}
""")
            check.login(https, secret=target_secret)
            check.login(https, secret=source_secret, expect_rejection=True)
            persistent.snapshot(run, reset=True)
        persistent.check_log(log, 2)
        print("PASS: target applied kept config: UCI, fw4, LuCI login, no non-whitelisted data",
              flush=True)

        # Target: after factory reset the reset bundle must leave defaults intact.
        with boot(folder, "target-3", target, init, DEFAULT, volume) as (run, https, log):
            ready(run)
            check.service_checks(run, lan_ip=DEFAULT)
            run(GUARD + f"""
test "$(uci get network.lan.ipaddr)" = {DEFAULT}
if uci -q get network.wan.apn || uci -q get firewall.rgmigrate; then exit 1; fi
if nft list table inet fw4 | grep -Fq {RULE}; then exit 1; fi
test ! -e /etc/config/{MARKER}
test ! -e {MIGRATION_MARKER}
""")
            require(not apply(run, reset_files), "reset bundle wrote a config")
            check.login(https)
            run(GUARD + f'test "$(uci get network.lan.ipaddr)" = {DEFAULT}')
        persistent.check_log(log, 3)
        print("PASS: reset bundle on a clean target keeps default configuration", flush=True)

        # Rollback: the original medium must still carry the source configuration.
        with boot(folder, "source-3", source, init, CHANGED, volume) as (run, https, log):
            ready(run)
            check.service_checks(run, lan_ip=CHANGED)
            run(GUARD + f"""
test "$(uci get network.lan.ipaddr)" = {CHANGED}
test "$(uci get network.wan.apn)" = {APN}
test "$(uci get firewall.rgmigrate.dest_port)" = {PORT}
nft list table inet fw4 | grep -Fq {RULE}
test -s /etc/config/{MARKER}
test -s {MIGRATION_MARKER}
""")
            require(run(f"sha256sum /etc/config/{MARKER}").split()[0] == markup_digest,
                    "source marker changed")
            check.login(https, secret=source_secret)
        persistent.check_log(log, 2)
        print("PASS: rollback reboot of the source medium retains its configuration", flush=True)

    print("PASS: simulated configuration migration keep, reset and rollback", flush=True)


if __name__ == "__main__":
    main()
