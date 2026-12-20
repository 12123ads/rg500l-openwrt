"""Exercise the installed service stack over SSH and a LuCI session, on loopback only."""
import argparse
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
import time

from kernel.mtk import require
from . import PRIVATE, TOP, WORK
from .identity import trial_secret

_SSH_BASE = ["-F", "/dev/null", "-o", "ConnectTimeout=3", "-o", "BatchMode=yes",
             "-o", "IdentitiesOnly=yes", "-o", "LogLevel=ERROR"]
SSH_OPTIONS = [*_SSH_BASE, "-o", "StrictHostKeyChecking=accept-new", "-i", str(PRIVATE/"admin")]


def ssh_options(hosts, *, host_key_mode=None):
    trust = ["-o", f"UserKnownHostsFile={hosts}"]
    if host_key_mode is None:
        return [*SSH_OPTIONS, *trust]
    require(host_key_mode in ("yes", "accept-new"), "invalid SSH trust mode")
    return [*_SSH_BASE, "-T", "-i", str(PRIVATE / "admin"), "-o", "UpdateHostKeys=no",
            "-o", "VerifyHostKeyDNS=no", "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", f"StrictHostKeyChecking={host_key_mode}", *trust]


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ssh(host, sshport, command, hosts, bind=None, timeout=15, *, stdin=None, host_key_mode=None):
    opts = ssh_options(hosts, host_key_mode=host_key_mode)
    if bind:
        opts.extend(("-B", bind))
    options = {}
    if host_key_mode is not None:
        options["env"] = {**os.environ, "LC_ALL": "C"}
        if stdin is None:
            options["stdin"] = subprocess.DEVNULL
    return subprocess.run(["ssh", *opts, "-p", str(sshport), "root@"+host, command],
                          timeout=timeout, capture_output=True, text=host_key_mode is None or stdin is None,
                          input=stdin, **options)


def login(https_port, *, secret=None, expect_rejection=False, timeout=7):
    """Talk to uhttpd through a local QEMU forward. Check both rpcd and the LuCI UI."""
    import urllib.parse
    client = http.client.HTTPSConnection("127.0.0.1", https_port, timeout=timeout,
                                         context=ssl._create_unverified_context())
    if secret is None:
        secret = trial_secret()
    body = urllib.parse.urlencode({"luci_username":"root", "luci_password":secret})
    client.request("POST", "/cgi-bin/luci/", body,
                   {"Content-Type":"application/x-www-form-urlencoded"})
    res = client.getresponse()
    res.read()
    cookies = [v.split(";")[0] for k,v in res.getheaders() if k.lower()=="set-cookie"
               and v.startswith("sysauth")]
    if expect_rejection:
        client.close()
        require(res.status == 403 and not cookies and
                any(k.lower() == "x-luci-login-required" and v == "yes"
                    for k, v in res.getheaders()), "expected explicit LuCI login rejection")
        print("PASS: LuCI rejected the source credential")
        return
    require(res.status in (200, 302, 303) and cookies, f"LuCI login failed ({res.status})")
    client.request("GET", "/cgi-bin/luci/admin/status/overview", headers={"Cookie":"; ".join(cookies)})
    res = client.getresponse()
    page = res.read()
    require(res.status==200 and b"luci-static" in page and b'luci_password' not in page,
            "missing LuCI status page after login")
    client.close()
    print("PASS: HTTPS LuCI login and authenticated overview")


def service_checks(run, *, lan_ip="192.168.78.1"):
    result = run("ubus call system board")
    board = json.loads(result)
    require(board["kernel"].startswith("6.18.67") and
            board["release"]["target"]=="mediatek/mt6890", "wrong running firmware")
    print("PASS: board", board["board_name"], board["kernel"], board["release"]["target"])
    lan = json.loads(run("ubus call network.interface.lan status"))
    require(lan.get("up") and lan["l3_device"] == "br-lan", "LAN not up")
    require(run("uci get network.lan.ipaddr").strip() == lan_ip, "unexpected LAN address")
    run('set -e; for svc in procd ubusd rpcd uhttpd netifd dnsmasq dropbear; do pidof "$svc" >/dev/null; done; '
        'fw4 check; nft list table inet fw4 >/dev/null; test -d /www/luci-static; '
        'test -s /lib/apk/db/installed; '
        'test "$(uci get network.usb.ipaddr)" = 192.168.77.1; '
        'test "$(uci get dropbear.@dropbear[0].PasswordAuth)" = on; '
        'test "$(uci get dropbear.@dropbear[0].RootPasswordAuth)" = on; '
        'test "$(uci get dropbear.@dropbear[0].RootLogin)" = on; '
        'test -z "$(uci -q get dropbear.@dropbear[0].DirectInterface)"; '
        'test -z "$(uci -q get dropbear.@dropbear[0].Interface)"; '
        'test -z "$(uci -q get firewall.rg_no_lan_web)"; '
        'test "$(uci get firewall.rg_no_wan_management.src)" = wan; '
        'test "$(uci get firewall.rg_no_wan_management.target)" = DROP; '
        'test "$(uci get firewall.rg_no_wan_management.proto)" = tcp; '
        'test "$(uci get firewall.rg_no_wan_management.dest_port)" = "22 80 443"; '
        'test "$(uci get firewall.usb.input)" = ACCEPT; '
        'test -s /etc/dropbear/authorized_keys; '
        'for port in 0016 0050 01BB; do '
        'grep -Eq " 00000000:$port 00000000:0000 0A " /proc/net/tcp; done; '
        'test "$(uci get luci.main.lang)" = zh_cn')
    print("PASS: procd, ubus, LuCI zh_cn, SSH, dnsmasq, LAN, USB profile, firewall4 and APK")


def qemu_command(image, *, lan_ip="192.168.78.1", append=""):
    """Only expose SSH and HTTPS on host loopback, with external routing disabled."""
    local = TOP/"work/qemu/usr"
    cmd = ["qemu-system-aarch64"]
    env = os.environ.copy()
    if (local/"bin/qemu-system-aarch64").exists():
        cmd = [local/"bin/qemu-system-aarch64", "-L", local/"share/qemu"]
        env["LD_LIBRARY_PATH"] = str(local/"lib")
    sshport, https_port = port(), port()
    while sshport == https_port:
        https_port = port()
    network = (f"user,id=lan,net=192.168.78.0/24,host=192.168.78.2,restrict=on,"
               f"hostfwd=tcp:127.0.0.1:{sshport}-{lan_ip}:22,"
               f"hostfwd=tcp:127.0.0.1:{https_port}-{lan_ip}:443")
    cmd += ["-machine","virt,gic-version=3","-cpu","cortex-a55","-smp","4","-m","768",
            "-nodefaults","-nographic","-no-reboot","-monitor","none","-serial","stdio",
            "-netdev",network,"-device","virtio-net-device,netdev=lan",
            "-kernel", image, "-append", "console=ttyAMA0 earlycon panic=2 rgtest=qemu" + append]
    return cmd, env, sshport, https_port


@contextmanager
def guest(cmd, env, sshport, log, seconds=135, *, transport=None):
    """Keep one QEMU process and its transient SSH host keys scoped to a test."""
    with log.open("wb") as output, tempfile.TemporaryDirectory(dir=WORK) as tmp:
        hosts = Path(tmp)/"known_hosts"
        proc = subprocess.Popen(cmd, stdout=output, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, env=env)
        try:
            def run(script, *, stdin=None, timeout=15):
                if transport is None:
                    p = ssh("127.0.0.1",sshport,script,hosts,stdin=stdin,timeout=timeout)
                else:
                    p = transport.execute(sshport, script, stdin=stdin, timeout=timeout)
                error = p.stderr[-300:] if stdin is None else "stdin redacted"
                require(p.returncode == 0, f"guest command failed ({p.returncode}): {error}")
                return p.stdout
            deadline = time.monotonic() + seconds
            while time.monotonic()<deadline:
                require(proc.poll() is None, f"QEMU exited early, see {log}")
                try:
                    if run("pidof rpcd && pidof uhttpd && pidof dnsmasq && test -s /etc/uhttpd.crt"):
                        break
                except (ValueError,subprocess.TimeoutExpired):
                    pass
                time.sleep(1)
            else:
                raise TimeoutError(f"guest SSH or services unavailable, see {log}")
            run.wait_for_exit = proc.wait
            yield run
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def qemu(image, seconds=135, *, volume=None, reject=None):
    cmd, env, sshport, https_port = qemu_command(image)
    if volume is not None:
        cmd += ["-drive",f"if=none,id=root,readonly=on,format=raw,file={volume}",
                "-device","virtio-blk-device,drive=root"]
    logdir = WORK/"log"
    logdir.mkdir(parents=True, exist_ok=True)
    if reject is not None:
        reasons = {"missing": b"/dev/vda", "corrupt": b"!strcmp(hex,ROOT_DIGEST)",
                   "short": b"bytes==ROOT_BYTES"}
        require(reject in reasons and (volume is None)==(reject=="missing"), "invalid rejection test")
        result = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, timeout=seconds, env=env, check=True)
        (logdir/f"qemu-reject-{reject}.log").write_bytes(result.stdout)
        require(b"RG500L-ROOT rejected "+reasons[reject]+b" (errno " in result.stdout
                and b"RG500L-ROOT verified" not in result.stdout and b"Kernel panic" not in result.stdout,
                f"expected early root rejection: {reject}")
        print("PASS: QEMU rejected",reject,"root before switch_root")
        return
    log = logdir / ("qemu.log" if volume is None else "qemu-installed.log")
    with guest(cmd, env, sshport, log, seconds) as run:
        if volume is not None:
            run("grep -q ' /rom squashfs ro,' /proc/mounts && "
                "grep -q ' / overlay rw,' /proc/mounts && grep -q ' /overlay tmpfs ' /proc/mounts")
            print("PASS: verified SquashFS mounted with temporary overlay")
        service_checks(run)
        login(https_port)
        run("set -e; uci set network.lan.ipaddr=192.168.78.9; "
            "test $(uci get network.lan.ipaddr) = 192.168.78.9; "
            "uci revert network.lan.ipaddr; test $(uci get network.lan.ipaddr) = 192.168.78.1; "
            "test -f /etc/rg500l-trial; ! sysupgrade -T /etc/banner >/dev/null 2>&1")
        print("PASS: UCI edit/revert and invalid upgrade rejection")
        print("PASS: QEMU smoke tests",hashlib.sha256(Path(image).read_bytes()).hexdigest())


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    qemu(parser.parse_args().image)
