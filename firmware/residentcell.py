"""One HTTPS fetch on a confirmed resident A boot, over the router's own WAN."""
import json
import re
import time

from kernel.mtk import require
from . import persistusb, residentusb, soak

STATUS = ("modem", "wan")
COMMANDS = {
    "modem": "ubus call rg500l status",
    "wan": "ubus call network.interface.wan status",
    4: "ip -j -4 route show default",
    6: "ip -j -6 route show default",
}
BLOCKED = {
    "RG_SIM_LOCKED": "SIM 已锁定",
    "RG_SIM_MISSING": "无 SIM 卡或 SIM 未就绪",
    "RG_ROAMING": "已禁止数据漫游",
    "RG_NO_APN": "无法自动选择 APN",
    "RG_BAD_APN": "APN 格式错误",
    "RG_BAD_FAMILY": "IP 类型错误",
}
WAITING = {
    "RG_REGISTERING": "等待网络注册",
    "RG_ACTIVATION": "拨号失败",
    "RG_BAD_LINK": "无可用蜂窝地址",
    "RG_LINK_LOST": "连接中断",
}
RAT = {"11": "5G NR", "13": "5G NSA", "7": "4G LTE"}


def _read(run, fields, timeout=persistusb.SSH_TIMEOUT):
    # Separate commands under set -e. A failed ubus or ip must fail the sample.
    body = "\necho ','\n".join(COMMANDS[k] for k in fields)
    result = run("echo '['\n" + body + "\necho ']'", timeout=timeout)
    require(result.returncode == 0, "无法读取蜂窝状态或路由，请核对本次启动")
    try:
        values = json.loads(result.stdout)
    except (ValueError, RecursionError):
        raise ValueError("蜂窝状态或路由响应无效") from None
    require(isinstance(values, list) and len(values) == len(fields)
            and all(isinstance(v, dict if k in STATUS else list)
                    for k, v in zip(fields, values)), "蜂窝状态或路由格式无效")
    return dict(zip(fields, values))


def _pending(sample):
    waiting = {}
    if "modem" in sample:
        m = sample["modem"]
        stage, sim, state = (m.get(k) for k in ("modem", "sim", "state"))
        require(all(isinstance(v, str) for v in (stage, sim, state)), "基带状态无效")
        require(stage != "unavailable", "未安装基带组件")
        require(sim != "locked", "SIM 已锁定")
        require(sim != "absent", "无 SIM 卡")
        if state in BLOCKED:
            raise ValueError(BLOCKED[state])
        if stage != "ready":
            waiting["modem"] = "基带未就绪"
        elif sim != "ready":
            waiting["modem"] = "SIM 未就绪"
        elif state != "online":
            waiting["modem"] = WAITING.get(state, "蜂窝未连接")
    if "wan" in sample:
        wan = sample["wan"]
        require(type(wan.get("up")) is bool, "WAN 状态无效")
        if not wan["up"]:
            errors = wan.get("errors", [])
            require(isinstance(errors, list), "WAN 错误状态无效")
            for error in errors:
                code = error.get("code") if isinstance(error, dict) else None
                if isinstance(code, str) and code in BLOCKED:
                    raise ValueError(BLOCKED[code])
            waiting["wan"] = "WAN 未就绪"
    return waiting


def _online(run):
    deadline = time.monotonic() + 120
    fields = STATUS
    reason = "蜂窝状态"
    while True:
        remaining = deadline - time.monotonic()
        require(remaining > 0, reason + "，等待超时")
        sample = _read(run, fields, min(remaining, persistusb.SSH_TIMEOUT))
        waiting = _pending(sample)
        if not waiting:
            if fields == STATUS:
                require(time.monotonic() <= deadline, reason + "，等待超时")
                return sample
            # A cached ready peer may have gone down. Pair both readings once
            # at the transition to online, never use cached traffic counters.
            fields = STATUS
            continue
        fields = tuple(waiting)
        reason = "、".join(waiting.values())
        time.sleep(min(3, max(0, deadline - time.monotonic())))


def _link(sample):
    m, wan = sample["modem"], sample["wan"]
    device = m.get("device")
    require(isinstance(device, str) and re.fullmatch(soak.CELL, device)
            and device == wan.get("l3_device") == wan.get("device", device),
            "蜂窝与 WAN 接口不匹配")
    rx, tx = m.get("rx"), m.get("tx")
    require(all(isinstance(x, str) and re.fullmatch("[0-9]{1,20}", x) for x in (rx, tx)),
            "蜂窝计数无效")
    return device, int(rx), int(tx), RAT.get(str(m.get("rat")), "制式未确认")


def _unique(routes, device):
    if len(routes) != 1 or not isinstance(routes[0], dict):
        return False
    route = routes[0]
    flags = route.get("flags", [])
    return (route.get("dst") in ("default", "0.0.0.0/0", "::/0") and route.get("dev") == device
            and route.get("type", "unicast") == "unicast" and "nexthops" not in route
            and isinstance(flags, list) and "linkdown" not in flags and "dead" not in flags)


def _failure(run, family, result):
    # uclient-fetch logs endpoint addresses and TLS details. Return fixed labels only.
    error = result.stderr.lower()
    if "http error " in error or result.returncode == 8:
        return "HTTP 响应错误"
    if "timed out" in error:
        return "连接超时"
    if "ssl certificate" in error or "ssl verify error" in error or result.returncode == 5:
        clock = run("date +%s")
        if clock.returncode == 0 and re.fullmatch(r"[0-9]{1,12}\n", clock.stdout):
            if abs(int(clock.stdout) - time.time()) > 300:
                return "证书验证失败，设备时间与主机偏差超过五分钟"
        return "TLS 证书验证失败"
    if "ssl error" in error or "ssl support not available" in error:
        return "TLS 握手失败或缺少 TLS 支持"
    if "failed to send request:" in error:
        # This build passes the same connect error to strerror for DNS and
        # socket failures. Diagnose the selected family without another fetch.
        query = "A" if family == 4 else "AAAA"
        dns = run(f"timeout 6 nslookup -type={query} example.com")
        if dns.returncode or not re.search(r"(?m)^Name:\s*\S+\nAddress: \S+", dns.stdout):
            return "DNS 解析失败"
    if "connection failed" in error or result.returncode == 4:
        return "蜂窝连接失败或中断"
    return "网页请求失败，请核对本次启动和下载工具"


def check_cellular(dev, hosts, boot_id):
    require(isinstance(boot_id, str) and persistusb.BOOT_ID.fullmatch(boot_id), "启动标识无效")
    head = persistusb._head(boot_id)

    def run(command, *, timeout=persistusb.SSH_TIMEOUT):
        return residentusb.remote(dev, hosts, head + command + "\n" + head, timeout=timeout)

    device, rx, tx, radio = _link(_online(run))
    routes = _read(run, (4, 6))
    family = next((f for f in (4, 6) if _unique(routes[f], device)), None)
    require(family, "没有唯一可用的蜂窝默认路由")
    result = run(f"uclient-fetch -{family} --no-proxy -T 15 -O - https://example.com/")
    if result.returncode:
        raise ValueError(_failure(run, family, result))
    require("Redirected to " not in result.stderr and "Example Domain" in result.stdout,
            "网页重定向或内容不匹配")
    after = _read(run, (*STATUS, family))
    require(not _pending(after), "网页请求期间蜂窝连接中断")
    current, new_rx, new_tx, new_radio = _link(after)
    require(device == current and _unique(after[family], device), "蜂窝接口或默认路由已改变")
    require(new_rx > rx and new_tx > tx, "蜂窝收发计数未同时增加")
    if radio != new_radio and not (radio.startswith("5G") and new_radio.startswith("5G")):
        new_radio = "制式未确认"
    message = f"{new_radio}，IPv{family} 网页访问通过"
    require(new_radio.startswith("5G"), message + "，未能确认 5G 上网")
    print(message, flush=True)
    return new_radio
