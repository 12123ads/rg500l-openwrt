"""Exercise the stock LuCI upload flow in a private QEMU guest."""
from contextlib import ExitStack, contextmanager
import hashlib
import http.client
import json
import os
import select
import subprocess
from urllib.parse import urlencode

from kernel.mtk import require
from firmware import PRIVATE, check

PANEL = "/cgi-bin/luci/admin/rg500l"
OVERVIEW = "/cgi-bin/luci/admin/status/overview"
USER = 'input[name="luci_username"]'
FLASH = "/cgi-bin/luci/admin/system/flash"
UPLOAD = '[data-name="sysupgrade"] button'


def browser(*args, data=None):
    command = os.environ["ORCA_CLI_COMMAND"]
    result = subprocess.run([command, *args, "--json"], input=data, capture_output=True,
                            timeout=100)
    # Never relay page snapshots or the input to a secret-bearing operation.
    require(result.returncode == 0, f"browser {args[0]} failed")
    reply = json.loads(result.stdout)
    require(reply.get("ok", True) and "result" in reply, f"browser {args[0]} rejected")
    return reply["result"]


@contextmanager
def tunnel(ssh, hosts, transport=None):
    # The isolated guest has a private, self-signed HTTPS certificate. Forward its
    # loopback HTTP listener through the SSH key pinned during package transfer.
    port = check.port()
    options = (check.ssh_options(hosts, host_key_mode="yes") if transport is None
               else transport.options())
    command = ["ssh", *options,
               "-o", "ExitOnForwardFailure=yes", "-p", str(ssh),
               "-L", f"127.0.0.1:{port}:127.0.0.1:80", "root@127.0.0.1",
               "grep -qw rgtest=full /proc/cmdline && printf 1 && cat >/dev/null"]
    env = transport.environment() if transport else None
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env) as proc:
        try:
            ready, _, _ = select.select([proc.stdout], [], [], 12)
            require(ready and proc.stdout.read(1) == b"1" and proc.poll() is None,
                    "LuCI tunnel unavailable")
            yield port
        finally:
            if proc.poll() is None:
                proc.terminate()


def rejected_login(port):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        body = urlencode({"luci_username": "root", "luci_password": "invalid-panel-test"})
        client.request("POST", PANEL, body, {"Content-Type": "application/x-www-form-urlencoded"})
        response = client.getresponse()
        response.read()
        require(response.status == 403 and response.getheader("X-LuCI-Login-Required") == "yes"
                and not any(k.lower() == "set-cookie" and v.startswith("sysauth")
                            for k, v in response.getheaders()), "panel login rejection")
    finally:
        client.close()
    print("PASS: panel rejected invalid login without session", flush=True)


def at_url(act, url):
    act("wait", "--fn", "location.href === " + json.dumps(url))


def login(act, url, credential=None):
    at_url(act, url)
    act("wait", "--selector", USER)
    act("fill", "--selector", USER, "--value", "root", "--expect-url", url)
    act("fill", "--selector", 'input[type="password"]', "--value-stdin", "--expect-url", url,
        data=(credential or PRIVATE / "admin.pass").read_bytes())
    act("click", "--selector", ".modal .cbi-button-positive", "--expect-url", url)


def ready(act, url, hostname):
    at_url(act, url)
    act("wait", "--selector", ".wordmark")
    act("wait", "--fn", r"""(() => {
        const host = %s, text = s => document.querySelector(s)?.textContent.trim();
        const title = text('#page-title');
        return text('.wordmark') === host && title === document.title && title.startsWith(host + ' · ')
            && !/39wrt/i.test(text('.app-header'))
            && /^6\.18\./.test(text('[data-resource=kernel] strong'))
            && /^\d+:\d\d:\d\d$/.test(text('[data-resource=uptime] strong'))
            && /此版本未安装基带组件|Modem components are not installed|モデム機能がありません/.test(text('.address-list'))
            && document.querySelectorAll('.link-controls button:disabled').length === 3;
    })()""" % json.dumps(hostname))
    print("PASS: authenticated panel, running hostname, kernel, uptime and unavailable modem", flush=True)


@contextmanager
def panel_tab(port, hostname, credential=None):
    origin = f"http://127.0.0.1:{port}"
    page = browser("tab", "create", "--url", origin + "/")["browserPageId"]

    def act(op, *args, data=None):
        return browser(op, "--page", page, *args, data=data)

    try:
        url = origin + PANEL
        login(act, url, credential)
        ready(act, url, hostname)
        yield act, url
    finally:
        browser("tab", "close", "--page", page)


def check_panel(ssh, hosts, hostname):
    with tunnel(ssh, hosts) as port, panel_tab(port, hostname):
        pass


def viewports(act, url, hostname):
    def click(selector):
        act("click", "--selector", selector, "--expect-url", url)

    def choose(picker, option):
        base = f".header-actions .popover:nth-child({picker})"
        click(base + " .popover-trigger")
        click(base + f" [role=group] button:nth-child({option})")

    for width, height, mobile in ((1366, 900, False), (390, 844, True)):
        act("viewport", "--width", str(width), "--height", str(height), *(["--mobile"] if mobile else []))
        if mobile:
            act("wait", "--selector", ".mobile-menu-button")
            click(".mobile-menu-button")
            act("wait", "--selector", ".mobile-dialog[open] .mobile-nav__link")
            act("wait", "--fn", "document.activeElement.closest('.mobile-dialog') !== null && "
                "document.querySelector('.mobile-drawer__footer').textContent === " + json.dumps(hostname))
            act("keypress", "--key", "Escape", "--expect-url", url)
            act("wait", "--fn", "document.activeElement.matches('.mobile-menu-button') && "
                "!document.querySelector('.mobile-dialog[open]')")
        else:
            act("wait", "--selector", ".primary-nav .nav-link")
            act("wait", "--fn", "getComputedStyle(document.querySelector('.app-header')).position === 'fixed'"
                " && document.querySelector('.app-header').getBoundingClientRect().right <= "
                "document.querySelector('.resource-grid').getBoundingClientRect().left")
        for option, language in ((4, "en"), (3, "ja"), (2, "zh-CN")):
            choose(1, option)
            act("wait", "--fn", f"document.documentElement.lang === '{language}'")
        for option, theme in ((1, "light"), (2, "dark")) if mobile else ((2, "dark"), (1, "light")):
            choose(2, option)
            act("wait", "--fn", f"document.documentElement.dataset.theme === '{theme}' && "
                "!document.documentElement.hasAttribute('data-appearance-transition')")
        act("wait", "--fn", f"innerWidth === {width} && document.documentElement.scrollWidth <= innerWidth && "
            "document.querySelectorAll('.resource-card').length === 4 && "
            "[...document.querySelectorAll('.resource-card,.network-card')].every(e => {"
            "const r=e.getBoundingClientRect(); return r.left>=0 && r.right<=innerWidth && "
            "(r.top>=innerHeight || e.contains(document.elementFromPoint(r.left+r.width/2,r.top+5))) })")
        ready(act, url, hostname)
        capture = act("screenshot")
        print("Panel screenshot", width, capture["path"], flush=True)
    act("viewport", "--width", "1366", "--height", "900")
    act("wait", "--selector", ".primary-nav .nav-link")
    print("PASS: desktop sidebar, mobile focus, languages, appearance and layout", flush=True)


@contextmanager
def tab(port, hostname, credential=None):
    origin = f"http://127.0.0.1:{port}"
    with panel_tab(port, hostname, credential) as (act, url):
        viewports(act, url, hostname)
        act("click", "--selector", f'.primary-nav a[href="{OVERVIEW}"]', "--expect-url", url)
        at_url(act, origin + OVERVIEW)
        act("wait", "--selector", "header .brand")
        act("wait", "--selector", "#view .cbi-section")
        act("wait", "--selector", ".rg500l-summary a")
        act("click", "--selector", ".rg500l-summary a", "--expect-url", origin + OVERVIEW)
        at_url(act, origin + "/cgi-bin/luci/admin/network/rg500l")
        act("wait", "--selector", ".rg-sensors p")
        act("wait", "--selector", ".rg-history p")
        act("wait", "--fn", "document.querySelectorAll('.cbi-page-actions button:disabled').length >= 3")
        cellular = origin + "/cgi-bin/luci/admin/network/rg500l"
        act("goto", "--url", cellular + "-mobile")
        at_url(act, cellular + "-mobile")
        act("wait", "--selector", ".rg-mobile input[disabled]")
        act("click", "--selector", ".rg-mobile section:first-of-type button", "--expect-url", cellular + "-mobile")
        act("wait", "--fn", "document.querySelector('.rg-mobile [role=status]').textContent.includes('不可用')")
        act("goto", "--url", cellular + "-sms")
        at_url(act, cellular + "-sms")
        act("wait", "--selector", ".rg-sms textarea:disabled")
        act("wait", "--selector", ".rg-sms button.cbi-button-positive:disabled")
        act("wait", "--fn", "document.querySelector('.rg-sms-state').textContent.includes('未检测')")
        print("PASS: LuCI status card, measurements, unavailable radio and disabled SMS", flush=True)
        act("click", "--selector", "header .brand", "--expect-url", cellular + "-sms")
        ready(act, url, hostname)
        other = browser("tab", "create", "--url", origin + "/cgi-bin/luci/admin/logout")["browserPageId"]
        try:
            browser("wait", "--page", other, "--selector", USER)
            act("wait", "--selector", "#modal_overlay .modal .btn.primary")
            act("wait", "--fn", "!L.Poll.active()")
        finally:
            browser("tab", "close", "--page", other)
        act("click", "--selector", "#modal_overlay .modal .btn.primary", "--expect-url", url)
        login(act, url, credential)
        ready(act, url, hostname)
        act("viewport", "--width", "1366", "--height", "900")
        act("click", "--selector", f'.primary-nav a[href="{FLASH}"]', "--expect-url", url)
        at_url(act, origin + FLASH)
        act("wait", "--selector", UPLOAD)
        print("PASS: advanced management, logout, polling stopped, reauthentication and flash", flush=True)
        yield act, origin + FLASH


def exercise(ssh, package, run, *, transport=None):
    damaged = package.with_name("damaged.bin")
    data = bytearray(package.read_bytes())
    data[-17] ^= 1
    damaged.write_bytes(data)
    del data
    hostname = json.loads(run("ubus call system board"))["hostname"]
    with ExitStack() as stack:
        port = stack.enter_context(tunnel(ssh, package.parent / "transfer-hosts", transport))
        rejected_login(port)
        credential = transport.credential if transport else None
        act, url = stack.enter_context(tab(port, hostname, credential))
        for path, accept in ((package, False), (damaged, False), (package, True)):
            act("click", "--selector", UPLOAD, "--expect-url", url)
            act("wait", "--selector", ".modal .left button")
            act("upload", "--selector", '.modal input[type="file"]', "--files", str(path),
                "--expect-url", url)
            act("click", "--selector", ".modal .cbi-button-action.important:enabled",
                "--expect-url", url)
            act("wait", "--selector", "#rg-full-continue", "--timeout", "90000")
            # Read the actual confirmation dialog without changing page state.
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            selector = "#rg-full-continue:" + ("disabled" if path == damaged else "enabled")
            act("wait", "--selector", selector)
            act("wait", "--selector", "#rg-full-keep:checked")
            act("wait", "--text", digest)
            act("wait", "--fn", "document.querySelectorAll('.modal input').length === 1")
            if accept:
                act("click", "--selector", selector, "--expect-url", url)
                # The click queues an asynchronous file.exec RPC. Closing the
                # page or tunnel before dispatch can cancel it entirely.
                require(run.wait_for_exit(timeout=240) == 0, "LuCI upgrade did not reboot cleanly")
            else:
                act("click", "--selector", "#rg-full-cancel", "--expect-url", url)
                act("wait", "--selector", "#rg-full-continue", "--state", "hidden")
                run("test ! -e /tmp/firmware.bin && test ! -e /tmp/rg500l-full")
                print("PASS: LuCI", "bad signature blocked" if path == damaged else "cancel",
                      flush=True)
