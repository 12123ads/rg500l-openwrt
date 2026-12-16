"""Exercise signed model upgrades only on disposable, isolated nandsim guests."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import tempfile

from firmware import MODEL_VERSION, TOP, WORK, check, fullimage, ubi
from firmware.full import install
from firmware.sim import full, fullguest, fullweb, persistent
from kernel.mtk import require


MODEL = {"RG_MODEL_PROFILE": "management", "RG_MODEL_MODE": "generic",
         "RG_MODEL_VERSION": str(MODEL_VERSION)}
NAMES = ("eth0", "eth1", "usb0", "host")
KEYS = Path(os.environ.get("RG_SIM_KEYS", TOP.parent))
PUBLIC = KEYS / "release.pub"
SECRET = KEYS / "release.sec"
DEFAULT = KEYS / "admin.pass"


@dataclass
class Login:
    folder: Path
    credential: Path
    generation: int = 0

    @property
    def hosts(self):
        return self.folder / f"hosts-{self.generation}"

    def options(self):
        trust = "yes" if self.hosts.exists() else "accept-new"
        return ["-F", "/dev/null", "-T", "-o", "HostKeyAlias=rg-simulator",
                "-o", "GlobalKnownHostsFile=/dev/null", "-o", "UpdateHostKeys=no",
                "-o", f"UserKnownHostsFile={self.hosts}", "-o", f"StrictHostKeyChecking={trust}",
                "-o", "PreferredAuthentications=password", "-o", "PubkeyAuthentication=no",
                "-o", "NumberOfPasswordPrompts=1", "-o", "ConnectTimeout=3"]

    def environment(self):
        return dict(os.environ, SSH_ASKPASS=str(self.folder / "askpass"), DISPLAY=":0",
                    SSH_ASKPASS_REQUIRE="force", RG_SIM_PASS=str(self.credential), LC_ALL="C")

    def execute(self, port, script, *, stdin=None, timeout=15):
        require(type(port) is int and 0 < port < 65536, "invalid loopback forward")
        return subprocess.run(["ssh", *self.options(), "-p", str(port), "root@127.0.0.1", script],
                              input=stdin, stdin=subprocess.DEVNULL if stdin is None else None,
                              capture_output=True, timeout=timeout, text=not isinstance(stdin, bytes),
                              env=self.environment())


@contextmanager
def _profile(mode):
    saved = {key: os.environ.pop(key) for key in tuple(os.environ) if key.startswith("RG_MODEL_")}
    try:
        if mode:
            os.environ.update(MODEL, RG_MODEL_MODE=mode, RG_MODEL_VERSION="1")
        yield
    finally:
        for key in MODEL:
            os.environ.pop(key, None)
        os.environ.update(saved)


def _prepare(folder, source, name, mode, macs):
    tree = folder / name
    shutil.copytree(source, tree, symlinks=True)
    identity = tree / "etc/rg500l"
    if mode != "generic":
        for interface, address in zip(NAMES, macs, strict=True):
            (identity / interface).write_text(address + "\n")
    if mode is None:
        (identity / "model").unlink()
        (identity / "simulated").unlink()
        defaults = tree / "etc/uci-defaults/98-rg500l"
        defaults.write_text(defaults.read_text().replace("PasswordAuth='off'", "PasswordAuth='on'"))
        key = folder / "legacy"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], check=True)
        auth = tree / "etc/dropbear/authorized_keys"
        auth.parent.mkdir(exist_ok=True)
        shutil.copyfile(key.with_suffix(".pub"), auth)
        auth.chmod(0o600)
    else:
        (identity / "model").write_text(f"management\n{mode}\n1\n")
    with tempfile.TemporaryDirectory(dir=folder) as tmp, _profile(mode):
        staging = Path(tmp)
        (staging / "staging_dir").symlink_to(fullimage.TREE / "staging_dir")
        for path in install.KEYS:
            shutil.copytree(tree / path, staging / "files" / path)
        install.link(staging, full.LAYOUT, PUBLIC, True)
        shutil.copy(staging / "files/sbin/rgfull", tree / "sbin/rgfull")
    return tree


@dataclass(frozen=True)
class Identity:
    macs: tuple
    host: bytes
    config: str
    boot: str


def _identity(run, login, legacy=False):
    run(fullguest._GUARD + """
fw4 check
nft list table inet fw4 >/dev/null
test "$(uci get network.usb.ipaddr)" = 192.168.77.1
test "$(uci get dropbear.@dropbear[0].PasswordAuth)" = on
test "$(uci get dropbear.@dropbear[0].RootPasswordAuth)" = on
""")
    if legacy:
        run("test -s /etc/dropbear/authorized_keys")
        values = run("cd /rom/etc/rg500l && cat eth0 eth1 usb0 host")
    else:
        run("""set -e
test ! -e /etc/dropbear/authorized_keys
test ! -L /etc/dropbear/authorized_keys
test ! -e /root/.ssh/authorized_keys
test ! -L /root/.ssh/authorized_keys
test "$(uci get dropbear.@dropbear[0].DirectInterface)" = lan
nft list chain inet rg_management input | grep -F 'iifname != "br-lan"' | grep -q drop
""")
        values = run("cat /etc/rg500l/macs")
    macs = tuple(values.lower().split())
    require(len(macs) == len(set(macs)) == 4 and all(
        re.fullmatch(r"[0-9a-f][26ae](:[0-9a-f]{2}){5}", m) for m in macs), "invalid guest MACs")
    for interface, address in zip(NAMES[:2], macs[:2]):
        require(run(f"uci get network.{interface}.macaddr").strip() == address,
                "guest interface address changed")
    host = login.hosts.read_bytes()
    require(len(host.splitlines()) == 1, "missing or ambiguous SSH host identity")
    config = run("set -e; for name in network firewall system; do uci export $name; done")
    return Identity(macs, host, config, run("cat /proc/sys/kernel/random/boot_id"))


def _compare(before, after, reset=False):
    require(before.boot != after.boot, "guest did not reboot")
    if reset:
        require(before.host != after.host and before.config != after.config
                and set(before.macs).isdisjoint(after.macs), "reset retained identity")
    else:
        require(before.host == after.host and before.macs == after.macs and
                before.config == after.config, "lost guest identity or configuration")


def _change(run, login, port, https):
    path = login.folder / "custom.pass"
    path.write_text(secrets.token_hex(14) + "\n")
    path.chmod(0o600)
    run("passwd root", stdin=path.read_text() * 2)
    login.credential = path
    require(login.execute(port, "true").returncode == 0, "changed SSH login failed")
    check.login(https, secret=path.read_text().strip())


def _upgrade(run, port, login, package, digest, *, reset=False, browser=False, reject=False):
    with package.open("rb") as stream:
        subprocess.run(["ssh", *login.options(), "-p", str(port), "root@127.0.0.1",
                        "umask 077; cat >/tmp/firmware.bin"], env=login.environment(),
                       stdin=stream, check=True, timeout=120)
    if reject:
        run("if sysupgrade -T /tmp/firmware.bin; then exit 1; fi; rm /tmp/firmware.bin", timeout=120)
        return
    probe = "set -e; cat /proc/sys/kernel/random/boot_id; sha256sum /dev/ubi0_0 /dev/mtd1ro /dev/mtd2ro"
    before = run(probe, timeout=120)
    preview = run("sysupgrade -T /tmp/firmware.bin", timeout=120)
    require(preview.splitlines() == ["RG-FULL SHA256=" + digest] and
            run(probe, timeout=120) == before, "preview changed media or digest")
    if browser:
        run("rm /tmp/firmware.bin")
        fullweb.exercise(port, package, run, transport=login)
    else:
        flags = "-n " if reset else ""
        run(f"sysupgrade {flags}--rg-sha256={digest} /tmp/firmware.bin </dev/null >/dev/console 2>&1 &")
        require(run.wait_for_exit(timeout=240) == 0, "upgrade reboot failed")

def _scenario(folder, init, start, final, common, bridge, *, migration=False, reset=False,
              browser=False):
    folder.mkdir()
    helper = folder / "askpass"
    helper.write_text('#!/bin/sh\nexec cat "$RG_SIM_PASS"\n')
    helper.chmod(0o700)
    login = Login(folder, DEFAULT)
    sentinel = secrets.token_bytes(ubi.PAGE).ljust(ubi.PEB, b"\xff")
    state = full.create_state(folder, "nand", start, sentinel)
    selected = full.select_kernel(state, start, start.volume, sentinel, PUBLIC, fresh=True)
    address = persistent.DEFAULT
    if migration:
        migrate, package, digest = bridge
        with full.boot(folder, "legacy", state, init, selected, address,
                       upgrading=True, transport=login) as (run, ssh, https):
            run(fullguest._GUARD + persistent.CONFIGURE)
            _change(run, login, ssh, https)
            old = _identity(run, login, legacy=True)
            _upgrade(run, ssh, login, *common, reject=True)
            _upgrade(run, ssh, login, package, digest)
        selected = full.select_kernel(state, migrate, start.volume, sentinel, PUBLIC)
        start = migrate
        login.credential = DEFAULT
        address = persistent.CHANGED
    with full.boot(folder, "source", state, init, selected, address,
                   upgrading=True, transport=login) as (run, ssh, https):
        initial = _identity(run, login)
        check.login(https, secret=DEFAULT.read_text().strip())
        if migration:
            _compare(old, initial)
            check.login(https, secret=(folder / "custom.pass").read_text().strip(), expect_rejection=True)
        else:
            run(fullguest._GUARD + persistent.CONFIGURE)
        _upgrade(run, ssh, login, *bridge[1:], reject=True)
        run("uci set system.@system[0].hostname=rg-full-custom && uci commit system")
        _change(run, login, ssh, https)
        if not migration and not reset:
            run(fullguest._GUARD + """
. /lib/rg500l/config.sh
archive=/tmp/model-check.tgz
rg_save_config "$archive"
rg_check_config "$archive"
before=$(sha256sum /etc/shadow)
printf damaged >"$archive"
if rg_check_config "$archive"; then exit 1; fi
rm "$archive"
test "$before" = "$(sha256sum /etc/shadow)"
""", timeout=90)
        custom = _identity(run, login)
        _upgrade(run, ssh, login, *common, reset=reset, browser=browser)
    if reset:
        login.generation += 1
        login.credential = DEFAULT
    address = persistent.DEFAULT if reset else persistent.CHANGED
    expected = custom
    for again in (False, True):
        selected = full.select_kernel(state, final, final.volume if again else start.volume,
                                      sentinel, PUBLIC)
        with full.boot(folder, "again" if again else "target", state, init, selected, address,
                       transport=login) as (run, ssh, https):
            current = _identity(run, login)
            if reset:
                run("test ! -e /etc/rg500l-restore.done")
            else:
                run("test \"$(cat /etc/rg500l-restore.done)\" = 'RG-FULL restore ok'")
            _compare(expected, current, reset and not again)
            run(fullguest._GUARD + (fullguest._CLEAN if reset else fullguest._CUSTOM) + f"""
test "$(uci get network.lan.ipaddr)" = {address}
test "$(cat /proc/sys/kernel/hostname)" = {'RG500L' if reset else 'rg-full-custom'}
test "$(cat /rom/etc/rg500l/model)" = 'management
generic
{MODEL["RG_MODEL_VERSION"]}'
case "$(uname -r)" in *-rg-new*) ;; *) exit 1;; esac
""")
            check.login(https, secret=login.credential.read_text().strip())
            if not again:
                run("""set -e
ports=$(/usr/sbin/rg-ports)
printf '%s\\n' "$ports" | grep -q '^OFFLOAD scope=global .*ppe_hits=unverified$'
printf '%s\\n' "$ports" | grep -q '^ADB .*rg_exposure=unknown '
printf '%s\\n' "$ports" | grep -q '^OTG mode=unknown .*policy=unverified '
test "$(printf '%s\\n' "$ports" | grep -c 'pair=unknown .*policy=unverified ')" = 4
power=/usr/libexec/rg500l/power
frame=$("$power" raw)
test "$(printf '%s\\n' "$frame" | tail -n 1)" = end
printf '%s\\n' 'zone nrpa_ntc 90000 90000 2000' 'cooler nrpa_ntc tx-pwr-pa2 2 3' end |
    "$power" replay | grep -q 'nrpa_ntc tx-pwr-pa2 state=2'
""")
                expected = current
                wrong = folder / "custom.pass" if reset else DEFAULT
                check.login(https, secret=wrong.read_text().strip(), expect_rejection=True)
                saved = run("set -e; sync; mount -o remount,ro /; "
                            "mount -o remount,ro /overlay; /sbin/rg-save", timeout=150)
                require("RG-FULL media saved" in saved, "normal reboot snapshot failed")
                run("reboot")
                require(run.wait_for_exit(timeout=90) == 0, "normal reboot failed")
    print("PASS: model", folder.name, common[1], flush=True)
    return current


def _publish(folder, release, policy):
    path = folder / (policy.mode + ".bin")
    digest = fullimage.publish(path, SECRET, PUBLIC, full.LAYOUT, release.boot,
                               release.signature, release.squash, model=policy)
    return path, digest


def _exercise(folder, source, browser):
    init = full.initrd(folder, source)
    root_hash, = [line.split(":")[1] for line in (source / "etc/shadow").read_text().splitlines()
                  if line.startswith("root:")]
    macs = tuple("02:" + secrets.token_bytes(5).hex(":") for _ in NAMES)
    policy = fullimage.ModelPolicy("management", "migrate", 1, root_hash, dict(zip(NAMES, macs)))
    target = fullimage.ModelPolicy("management", "generic", int(MODEL["RG_MODEL_VERSION"]),
                                   root_hash, installed_version=1)
    releases = []
    for name, mode in (("old", None), ("migrate", "migrate"), ("generic", "generic")):
        tree = _prepare(folder, source, name, mode, macs)
        (tree / "etc/rg500l-test-version").write_text("old\n")
        shutil.copy(folder / "rg-save", tree / "sbin/rg-save")
        if mode == "generic":
            shutil.rmtree(tree / "lib/modules")
            shutil.copytree(folder / "old/lib/modules", tree / "lib/modules", symlinks=True)
            boot = releases[0].boot
        else:
            boot = full.kernel(tree, name)
        releases.append(full._pack(folder, tree, name, boot, SECRET))
    legacy, migrate, generic = releases
    final = full.release(folder, source, "new", SECRET)
    bridge = (migrate, *_publish(folder, migrate, policy))
    common = _publish(folder, final, target)
    first = _scenario(folder / "migration", init, legacy, final, common, bridge, migration=True)
    second = _scenario(folder / "keep", init, generic, final, common, bridge, browser=browser)
    require(first.host != second.host and set(first.macs).isdisjoint(second.macs),
            "shared SSH identity or MACs across model guests")
    _scenario(folder / "reset", init, generic, final, common, bridge, reset=True)


def _source():
    require(os.environ.get("RG_FULL_PROFILE") == "sim" and
            all(os.environ.get(k) == v for k, v in MODEL.items()), "model simulation only")
    require(TOP.name == "src" and TOP.parent.stat().st_mode & 0o077 == 0 and
            TOP == TOP.resolve() and WORK == WORK.resolve(), "isolated simulation required")
    require(KEYS == KEYS.resolve() and KEYS.is_relative_to(TOP.parent) and
            KEYS.stat().st_mode & 0o077 == 0, "private guest key directory required")
    require(stat.S_ISREG(DEFAULT.lstat().st_mode) and stat.S_IMODE(DEFAULT.stat().st_mode) == 0o600
            and DEFAULT.stat().st_uid == os.getuid(), "private simulated login required")
    source = Path(os.environ["RG_MODEL_ROOT"])
    require(source.is_absolute() and source.is_dir() and source == source.resolve() and
            (source / "etc/rg500l/model").read_text() == f'management\ngeneric\n{MODEL["RG_MODEL_VERSION"]}\n' and
            (source / "etc/rg500l/simulated").read_bytes() == b"1\n", "wrong simulated root")
    return source


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--browser", action="store_true", help="exercise LuCI with Orca")
    args = parser.parse_args(argv)
    require(not args.browser or os.environ.get("ORCA_CLI_COMMAND"), "Orca CLI required")
    source = _source()
    os.environ.setdefault("JOBS", "8")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        _exercise(Path(tmp), source, args.browser)


if __name__ == "__main__":
    main()
