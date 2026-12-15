"""Run the WAN session offline with fake netifd, modem, time and network devices."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

FILES = Path(__file__).resolve().parents[1] / "firmware/packages/rg500l-modem/files"
SESSION = FILES / "usr/libexec/rg500l/session"
PROTO = FILES / "lib/netifd/proto/rg500l.sh"

# Record the actual netifd calls, including the entire set of routes and DNS
# servers on each update. A down update must have an empty payload.
NETIFD = r"""
export session_pid=$$
log() { echo "$*" >> trace; }
init_proto() { :; }
add_protocol() { :; }
json_init() { :; }
json_add_int() { :; }
json_add_string() { :; }
json_dump() { echo args; }
proto_kill_command() { log kill "$@"; }
proto_notify_error() { log error "$@"; }
proto_block_restart() { log block "$@"; }
proto_init_update() { update="$1 $2"; }
proto_add_ipv4_address() { update="$update v4=$1/$2"; }
proto_add_ipv6_address() { update="$update v6=$1/$2"; }
proto_add_ipv4_route() { update="$update route=$1/$2:$5"; }
proto_add_ipv6_route() { update="$update route=$1/$2:$4"; }
proto_add_dns_server() { update="$update dns=$1"; }
proto_send_update() {
    log notify "$1" "$update"
    case "$fault:$update" in
        up:*' 1 '*|down:*' 0') return 1;;
    esac
}
jsonfilter() {
    case "$4" in
        @.apn) echo internet;;
        @.mtu) echo 1430;;
        @.result) [ "$fault" = rejected ] && echo 1 || echo 0;;
        @.ifname) echo "$2";;
        @.v4_addr) [ "$fault" = address ] || echo "192.0.2.${2#ccmni}";;
        @.v6_addr) [ "$fault" = address ] || echo "2001:db8::${2#ccmni}";;
        @.v4_dns1) echo "198.51.100.${2#ccmni}";;
        @.v6_dns1) echo "2001:db8:1::${2#ccmni}";;
    esac
}
ip() {
    log ip "$@"
    case "$*" in
        'link set dev '*up) [ "$fault" != mtu ];;
        '-4 addr show dev '*)
            [ "$fault" != cycles ] || return 1
            echo "inet 192.0.2.2/32 scope global";;
        '-6 addr show dev '*)
            [ "$fault" != down ] || return 1
            echo "inet6 2001:db8::2/128 scope global";;
    esac
}
"""

# External commands so the real PID handling, wait and signal traps run.
# The stopped child would remain alive without the session's cleanup.
COMMAND = r"""#!/bin/sh
stop_session() {
    echo $$ > interrupted
    kill -TERM "$session_pid"
    exec /bin/sleep 8
}
case "$0" in
    */sleep)
        echo "sleep $1" >> trace
        case "$fault:$1" in
            carrier:12) echo 0 >net/ccmni2/carrier; exit 0;;
            cycles:12|roam:12|down:12) exit 0;;
            cycles:2) [ "$(cat calls)" -lt 11 ] && exit 0;;
            backoff:*) [ "$1" = 32 ] || exit 0;;
        esac
        stop_session;;
esac
case "$7" in
    --show_sim_status) echo "QL_SIM_STATUS_$sim";;
    --check_nw_status)
        if [ "$fault" = roam ] && [ -f calls ]; then
            echo MIPC_NW_REGISTER_STATE_ROAMING
        else
            echo "MIPC_NW_REGISTER_STATE_$network"
        fi;;
    --apn_provision_by_sim) [ "$fault" != apn ] || exit 1; echo auto;;
    --data_call_act)
        n=$(($(cat calls 2>/dev/null) + 1))
        echo "$n" > calls
        echo dial >> trace
        case "$fault" in
            interrupt) stop_session;;
            failed) exit 1;;
            lan) echo br-lan;;
            absent) echo ccmni9;;
            *) echo "ccmni$((3 - n % 2))";;
        esac;;
    --data_call_deact) echo "deactivate $8" >> trace;;
    *) exit 99;;
esac
"""


class Modem(unittest.TestCase):
    def simulate(self, fault="", *, apn="-", family="3", roaming="0", routes="1", dns="1",
                 sim="READY", network="HOME", code=0, teardown=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # No real ip, chroot, ubus, timeout or other network tools on PATH.
            for name in ("cat", "mkdir", "mv", "mktemp", "rm", "awk", "grep"):
                (root / name).symlink_to(shutil.which(name))
            for name in ("sleep", "timeout"):
                (root / name).write_text(COMMAND)
                (root / name).chmod(0o700)
            for name in ("ccmni2", "ccmni3", "br-lan"):
                device = root / "net" / name
                device.mkdir(parents=True)
                (device / "carrier").write_text("1")
                (device / "accept_ra").write_text("2")
            (root / "work").mkdir()
            (root / "work/modem").write_text("ready")
            source = SESSION.read_text()
            if teardown is not None:
                (root / "work/wan").write_text("online")
                source = PROTO.read_text() + "\nproto_rg500l_teardown wan\n"
            source = source.replace(". /lib/functions.sh", NETIFD).replace(". /lib/netifd/netifd-proto.sh", "")
            source = source.replace("/tmp/rg500l", "work").replace("/sys/class/net", "net")
            source = source.replace("/proc/sys/net/ipv6/conf", "net")
            env = dict(PATH=tmp, TMPDIR=tmp, fault=fault, sim=sim, network=network, ERROR=teardown or "")
            proc = subprocess.run(["/bin/sh", "-c", source, "session", "wan", apn, family, roaming,
                                   "0", routes, dns, "23"], env=env, cwd=root, text=True,
                                  capture_output=True, timeout=6)
            trace = (root / "trace").read_text().splitlines()
            self.assertEqual(proc.returncode, code, (trace, proc.stderr))
            self.assertFalse(list(root.glob("tmp.*")))
            if "sleep 12" in trace:
                ra = "0" if routes == "0" or family == "1" else "2"
                self.assertEqual((root / "net/ccmni2/accept_ra").read_text().strip(), ra)
            if (root / "interrupted").exists():
                pid = (root / "interrupted").read_text().strip()
                self.assertFalse(Path("/proc", pid).exists(), "interrupted child was not reaped")
            return trace, (root / "work/wan").read_text().strip()

    def test_ten_redials_change_link_and_replace_routes_and_dns(self):
        trace, state = self.simulate("cycles")
        expected = []
        for index in range(11):
            n = 2 + index % 2
            expected.extend(["dial", f"ip link set dev ccmni{n} mtu 1430 up",
                             f"notify wan ccmni{n} 1 v4=192.0.2.{n}/32 route=0.0.0.0/0:23"
                             f" v6=2001:db8::{n}/128 route=::/0:23 dns=198.51.100.{n} dns=2001:db8:1::{n}"])
            for _ in range(3):
                expected.extend(["sleep 12", f"ip -4 addr show dev ccmni{n} to 192.0.2.{n}/32 scope global"])
            expected.extend([f"notify wan ccmni{n} 0", f"ip link set dev ccmni{n} down",
                             "deactivate 1", "error wan RG_LINK_LOST", "sleep 2"])
        self.assertEqual(trace, expected)
        self.assertEqual(state, "offline")

    def test_partial_activation_and_lost_notification(self):
        for fault in ("failed", "rejected", "lan", "absent", "address", "mtu", "up"):
            with self.subTest(fault=fault):
                trace, state = self.simulate(fault)
                reason = "RG_ACTIVATION" if fault in ("failed", "rejected") else "RG_BAD_LINK"
                self.assertEqual(trace[-3:], ["deactivate 1", "error wan " + reason, "sleep 2"])
                if fault in ("address", "mtu", "up"):
                    self.assertEqual(trace[-5:-3], ["notify wan ccmni2 0", "ip link set dev ccmni2 down"])
                else:
                    self.assertEqual(trace[:-3], ["dial"])
                self.assertEqual(state, "offline")

    def test_carrier_loss_with_addresses_still_present(self):
        trace, _ = self.simulate("carrier")
        self.assertEqual(trace[3:], ["sleep 12"] * 3 + ["notify wan ccmni2 0", "ip link set dev ccmni2 down",
                                                       "deactivate 1", "error wan RG_LINK_LOST", "sleep 2"])

    def test_failed_withdrawal_stops_before_redial(self):
        trace, state = self.simulate("down", code=1)
        self.assertEqual(trace[-3:], ["notify wan ccmni2 0", "ip link set dev ccmni2 down", "deactivate 1"])
        self.assertEqual(trace.count("dial"), 1)
        self.assertEqual(trace.count("ip -6 addr show dev ccmni2 to 2001:db8::2/128 scope global"), 3)
        self.assertEqual(state, "offline")

    def test_termination_while_dialing_and_in_backoff(self):
        self.assertEqual(self.simulate("interrupt"), (["dial", "deactivate 1"], "offline"))
        trace, state = self.simulate("backoff", sim="ABSENT")
        self.assertEqual(trace, [event for n in (2, 4, 8, 16, 32)
                                 for event in ("error wan RG_SIM_MISSING", f"sleep {n}")])
        self.assertEqual(state, "offline")

    def test_no_dial_before_registration_and_apn(self):
        for kwargs, reason in ((dict(sim="PIN_REQUIRED"), "RG_SIM_LOCKED"),
                               (dict(network="ROAMING"), "RG_ROAMING"),
                               (dict(fault="apn"), "RG_NO_APN")):
            self.assertEqual(self.simulate(**kwargs)[0], ["error wan " + reason, "sleep 2"])
        self.assertEqual(self.simulate(apn="bad apn", code=1),
                         (["error wan RG_BAD_APN", "block wan"], "RG_BAD_APN"))

    def test_roaming_while_online_disconnects_immediately(self):
        trace, _ = self.simulate("roam")
        self.assertEqual(trace[-6:], ["sleep 12", "notify wan ccmni2 0", "ip link set dev ccmni2 down",
                                      "deactivate 1", "error wan RG_ROAMING", "sleep 2"])

    def test_termination_online_respects_family_and_opt_out(self):
        for family, address in (("1", "v4=192.0.2.2/32"), ("2", "v6=2001:db8::2/128")):
            trace, state = self.simulate(apn="internet", network="ROAMING", roaming="1",
                                         family=family, routes="0", dns="0")
            self.assertEqual(trace[2:], ["notify wan ccmni2 1 " + address, "sleep 12",
                                         "notify wan ccmni2 0", "ip link set dev ccmni2 down", "deactivate 1"])
            self.assertEqual(state, "offline")

    def test_teardown_only_falls_back_if_session_already_died(self):
        self.assertEqual(self.simulate(teardown=""), (["kill wan"], "online"))
        self.assertEqual(self.simulate(teardown="0"), (["kill wan", "deactivate 1"], "offline"))
