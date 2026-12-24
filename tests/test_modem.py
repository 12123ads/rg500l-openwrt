"""Run the WAN session offline with fake netifd, modem, time and network devices."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

FILES = Path(__file__).resolve().parents[1] / "firmware/packages/rg500l-modem/files"
SESSION = FILES / "usr/libexec/rg500l/session"
PROTO = FILES / "lib/netifd/proto/rg500l.sh"
# Fixed vendor protocol token. Its bytes were compared with ql_datacall rodata
# 0x8892 in this change's evidence; the test needs no vendor binary.
ABSENT_TOKEN = bytes.fromhex(
    "514c5f53494d5f5354415455535f4e4f545f494e53455254").decode("ascii")

# Record the actual netifd calls, including the entire set of routes and DNS
# servers on each update. A down update must have an empty payload.
NETIFD = r"""
export session_pid=$$
log() { echo "$*" >> trace; }
init_proto() { :; }
add_protocol() { :; }
json_init() { json="{"; }
json_add_int() { json="$json\"$1\":$2,"; }
json_add_string() { json="$json\"$1\":\"$2\","; }
json_dump() { echo "${json%,}}"; }
proto_kill_command() { log kill "$@"; }
proto_notify_error() { log error "$@"; }
proto_block_restart() { log block "$@"; }
proto_init_update() { update="$1 $2"; }
proto_add_ipv4_address() { update="$update v4=$1/$2"; }
proto_add_ipv6_address() { update="$update v6=$1/$2"; }
proto_add_ipv6_prefix() { update="$update prefix=$1"; }
proto_add_ipv4_route() { update="$update route=$1/$2:$5"; }
proto_add_ipv6_route() { update="$update route=$1/$2:$4${3:+ via=$3}"; }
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
        @.v6_addr)
            case "$fault" in
                address|kernel_iid|ambiguous_iid) ;;
                linklocal) echo "fe80::1";;
                *) echo "2001:db8::${2#ccmni}";;
            esac;;
        @.v6_prefix) case "$fault" in prefix*) echo "2001:db8:1234::";; esac;;
        @.v6_prefix_len) case "$fault" in prefix) echo 56;; prefix_invalid) echo 129;; esac;;
        @.v6_gw) [ "$fault" != gateway ] || echo "fe80::42";;
        @.v4_dns1) echo "198.51.100.${2#ccmni}";;
        @.v6_dns1) echo "2001:db8:1::${2#ccmni}";;
    esac
}
ip() {
    log ip "$@"
    case "$*" in
        'link set dev '*up) [ "$fault" != mtu ];;
        '-4 addr show dev '*)
            case "$fault" in cycles|quota_after_drop) return 1;; esac
            echo "inet 192.0.2.2/32 scope global";;
        '-6 -o addr show dev ccmni2 scope link')
            echo '4: ccmni2 inet6 fe80::abcd/64 scope link proto kernel_ll'
            echo '4: ccmni2 inet6 fe80::1/128 scope link'
            [ "$fault" != ambiguous_iid ] || echo '4: ccmni2 inet6 fe80::2/128 scope link';;
        '-6 addr show dev ccmni2 to fe80::1/128 scope link')
            echo "inet6 fe80::1/128 scope link";;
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
            cycles:12|roam:12|down:12|quota_after_drop:12) exit 0;;
            quota_after_drop:2) echo hold > work/rgquota; exit 0;;
            quota_resume:32|first_meter:32) echo open > work/rgquota; exit 0;;
            cycles:2) [ "$(cat calls)" -lt 11 ] && exit 0;;
            backoff:*) [ "$1" = 32 ] || exit 0;;
            recover:2) exit 0;;
            recover:4) echo gen-2 >work/modem.generation; echo ready >work/modem; exit 0;;
            recover:12)
                n=$(($(cat restarts 2>/dev/null) + 1))
                echo "$n" >restarts
                if [ "$n" = 1 ]; then
                    echo handshake >work/modem
                elif [ "$n" = 2 ]; then
                    echo gen-3 >work/modem.generation
                else
                    stop_session
                fi
                exit 0;;
        esac
        stop_session;;
esac
case "$7" in
    --show_sim_status)
        [ "$sim_rc" = 0 ] || exit "$sim_rc"
        if [ -n "$sim_raw" ]; then printf '%s\n' "$sim_raw"
        elif [ "$sim_empty" != 1 ]; then echo "QL_SIM_STATUS_$sim"; fi;;
    --check_nw_status)
        if [ "$fault" = roam ] && [ -f calls ]; then
            echo MIPC_NW_REGISTER_STATE_ROAMING
        else
            echo "MIPC_NW_REGISTER_STATE_$network"
        fi;;
    --apn_provision_by_sim) [ "$fault" != apn ] || exit 1; echo auto;;
    --data_call_deact_apn)
        [ "$fault" != cleanup ] || exit 1
        echo "$8" > cleared_apn;;
    --data_call_act)
        echo "$8" > dial-args
        # Activation must follow successful cleanup of this APN.
        [ "$(cat cleared_apn 2>/dev/null)" = internet ] || exit 1
        rm cleared_apn
        n=$(($(cat calls 2>/dev/null) + 1))
        echo "$n" > calls
        echo dial >> trace
        if [ "$fault" = early_ra ]; then
            echo "before activation: $(cat net/ccmni3/accept_ra) $(cat net/ccmni3/accept_ra_defrtr) active=$(cat net/ccmni2/accept_ra) lan=$(cat net/br-lan/accept_ra)" >>trace
        fi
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
                 sim="READY", sim_rc=0, sim_empty=False, sim_raw="", network="HOME", code=0,
                 teardown=None, generation=None, auth="0", username="", password=""):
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
                (device / "flags").write_text("0x80\n" if fault == "pdn_down" else "0x81\n")
                (device / "accept_ra").write_text("2")
                (device / "accept_ra_defrtr").write_text("1" if routes == "0" else "0")
            if fault == "early_ra":
                (root / "net/ccmni3/flags").write_text("0x80\n")
                for name in ("ccmni2", "ccmni3", "br-lan"):
                    (root / "net" / name / "accept_ra").write_text("1")
            (root / "work").mkdir()
            (root / "work/modem").write_text("ready")
            (root / "quota").write_text('#!/bin/sh\n[ ! -f work/rgquota ] && exit 0\n'
                                       'case "$(cat work/rgquota)" in hold) echo RG_QUOTA_HOLD; exit 1;; '
                                       'wait) echo RG_QUOTA_WAIT; exit 1;; '
                                       'flight) echo RG_FLIGHT_HOLD; exit 2;; esac\n')
            (root / "quota").chmod(0o700)
            if fault in ("quota_hold", "quota_resume"):
                (root / "work/rgquota").write_text("hold")
            if fault == "flight":
                (root / "work/rgquota").write_text("flight")
            if fault == "first_meter":
                (root / "work/rgquota").write_text("wait")
            if generation:
                (root / "work/modem.generation").write_text(generation)
            source = SESSION.read_text()
            if teardown is not None:
                (root / "work/wan").write_text("online")
                source = PROTO.read_text() + "\nproto_rg500l_teardown wan\n"
            source = source.replace(". /lib/functions.sh", NETIFD).replace(". /lib/netifd/netifd-proto.sh", "")
            source = source.replace("/tmp/rg500l", "work").replace("/sys/class/net", "net")
            source = source.replace("/etc/rgquota", "work/rgquota").replace("/usr/libexec/rg500l/quota", "./quota")
            source = source.replace("/proc/sys/net/ipv6/conf", "net")
            env = dict(PATH=tmp, TMPDIR=tmp, fault=fault, sim=sim, sim_rc=str(sim_rc),
                       sim_empty="1" if sim_empty else "", sim_raw=sim_raw, network=network, ERROR=teardown or "",
                       RG_AUTH=auth, RG_USERNAME=username, RG_PASSWORD=password)
            proc = subprocess.run(["/bin/sh", "-c", source, "session", "wan", apn, family, roaming,
                                   "0", routes, dns, "23"], env=env,
                                  cwd=root, text=True, capture_output=True, timeout=6)
            dial = root / "dial-args"
            self.dial_args = json.loads(dial.read_text()) if dial.exists() else None
            trace = (root / "trace").read_text().splitlines()
            self.assertEqual(proc.returncode, code, (trace, proc.stderr))
            self.assertFalse(list(root.glob("tmp.*")))
            if "sleep 12" in trace:
                ra = "0" if family == "1" else "2"
                if family != "1":
                    self.assertEqual((root / "net/ccmni2/accept_ra_defrtr").read_text().strip(), routes)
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
                             f" v6=2001:db8::{n}/128 dns=198.51.100.{n} dns=2001:db8:1::{n}"])
            for _ in range(3):
                expected.extend(["sleep 12", f"ip -4 addr show dev ccmni{n} to 192.0.2.{n}/32 scope global"])
            expected.extend([f"notify wan ccmni{n} 0", f"ip link set dev ccmni{n} down",
                             "deactivate 1", "error wan RG_LINK_LOST", "sleep 2"])
        self.assertEqual(trace, expected)
        self.assertEqual(state, "offline")

    def test_partial_activation_and_lost_notification(self):
        for fault in ("failed", "rejected", "lan", "absent", "pdn_down", "address", "mtu", "up"):
            with self.subTest(fault=fault):
                trace, state = self.simulate(fault)
                reason = "RG_ACTIVATION" if fault in ("failed", "rejected") else "RG_BAD_LINK"
                self.assertEqual(trace[-3:], ["deactivate 1", "error wan " + reason, "sleep 2"])
                if fault in ("address", "mtu", "up"):
                    self.assertEqual(trace[-5:-3], ["notify wan ccmni2 0", "ip link set dev ccmni2 down"])
                else:
                    self.assertEqual(trace[:-3], ["dial"])
                self.assertEqual(state, "offline")

    def test_failed_apn_cleanup_never_activates(self):
        trace, state = self.simulate("cleanup")
        self.assertEqual(trace, ["error wan RG_ACTIVATION", "sleep 2"])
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
        trace, state = self.simulate("backoff", sim="NOT_INSERT")
        self.assertEqual(trace, [event for n in (2, 4, 8, 16, 32)
                                 for event in ("error wan RG_SIM_MISSING", f"sleep {n}")])
        self.assertEqual(state, "offline")

    def test_quota_blocks_initial_and_automatic_dials_until_released(self):
        held, _ = self.simulate("quota_hold")
        self.assertEqual(held, ["error wan RG_QUOTA_HOLD", "sleep 32"])
        flight, _ = self.simulate("flight")
        self.assertEqual(flight, ["error wan RG_FLIGHT_HOLD", "sleep 32"])
        first, _ = self.simulate("first_meter")
        self.assertEqual(first[:3], ["error wan RG_QUOTA_WAIT", "sleep 32", "dial"])
        resumed, _ = self.simulate("quota_resume")
        self.assertEqual(resumed[:3], ["error wan RG_QUOTA_HOLD", "sleep 32", "dial"])
        dropped, _ = self.simulate("quota_after_drop")
        self.assertEqual(dropped.count("dial"), 1)
        self.assertEqual(dropped[-2:], ["error wan RG_QUOTA_HOLD", "sleep 32"])

    def test_auth_defaults_pap_chap_and_rejection(self):
        trace, _ = self.simulate()
        self.assertEqual(self.dial_args["auth_type"], 0)
        self.assertEqual((self.dial_args["username"], self.dial_args["password"]), ("", ""))
        self.simulate(auth="0", username="ignored", password="secret")
        self.assertEqual((self.dial_args["username"], self.dial_args["password"]), ("", ""))
        trace, _ = self.simulate(auth="3", username="user name", password="p@ss word")
        self.assertEqual(self.dial_args["auth_type"], 3)
        self.assertEqual((self.dial_args["username"], self.dial_args["password"]),
                         ("user name", "p@ss word"))
        self.assertNotIn("p@ss", "\n".join(trace))
        self.simulate(auth="1", username="", password="secret")
        self.assertEqual(self.dial_args["auth_type"], 1)
        self.assertEqual(self.dial_args["username"], "")
        trace, _ = self.simulate(auth="4", username="user", password="secret", code=1)
        self.assertEqual(trace, ["error wan RG_BAD_AUTH", "block wan"])
        self.assertNotIn("dial", trace)
        self.assertNotIn("secret", "\n".join(trace))

    def test_proto_passes_auth_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vendor = root / "ql_datacall"
            vendor.write_text("#!/bin/sh\nexit 0\n")
            vendor.chmod(0o700)
            stubs = r"""
init_proto() { :; }
add_protocol() { :; }
proto_config_add_string() { :; }
proto_config_add_int() { :; }
proto_config_add_boolean() { :; }
proto_config_add_defaults() { :; }
json_get_vars() {
    apn="internet"; iptype=3; roaming=0; mtu=1400; auth=3
    username="user name"; password="p a s s"
    defaultroute=1; peerdns=1; metric=0
}
log() { for arg in "$@"; do printf '%s\n' "$arg"; done >> trace; }
proto_export() { log export "$@"; }
proto_run_command() { log "$@"; }
proto_notify_error() { :; }
proto_block_restart() { :; }
"""
            source = PROTO.read_text().replace(
                "/opt/rg500l/vendor/usr/bin/ql_datacall", str(vendor))
            source = source.replace(". /lib/functions.sh", stubs)
            source = source.replace("/usr/libexec/rg500l/quota dial", "/bin/true")
            source = source.replace(". /lib/netifd/netifd-proto.sh", "")
            subprocess.run(["/bin/sh", "-c", source + "\nproto_rg500l_setup wan\n"],
                           cwd=root, check=True, text=True)
            args = (root / "trace").read_text().splitlines()
            self.assertIn("RG_AUTH=3", args)
            self.assertIn("RG_USERNAME=user name", args)
            self.assertIn("RG_PASSWORD=p a s s", args)
            run = args.index("/usr/libexec/rg500l/session")
            self.assertEqual(args[run - 1], "wan")
            self.assertNotIn("user name", args[run:])
            self.assertNotIn("p a s s", args[run:])
            self.assertEqual(args[-1], "0")

    def test_no_dial_before_registration_and_apn(self):
        for kwargs, reason in ((dict(sim="SIM_PIN"), "RG_SIM_LOCKED"),
                               (dict(network="ROAMING"), "RG_ROAMING"),
                               (dict(fault="apn"), "RG_NO_APN")):
            self.assertEqual(self.simulate(**kwargs)[0], ["error wan " + reason, "sleep 2"])
        self.assertEqual(self.simulate(apn="bad apn", code=1),
                         (["error wan RG_BAD_APN", "block wan"], "RG_BAD_APN"))
    def test_sim_query_failure_is_never_missing(self):
        # The vendor returns one status token. Only its explicit absence token
        # may claim the card is gone; a dead, silent or unknown query is a
        # separate state so the WAN log and UI do not misreport the SIM.
        absent = ABSENT_TOKEN
        self.assertTrue(absent)
        cases = (
            (dict(sim_raw=absent), "RG_SIM_MISSING"),
            (dict(sim_raw=absent[:-1]), "RG_SIM_QUERY"),
            (dict(sim_raw=absent + "X"), "RG_SIM_QUERY"),
            (dict(sim="SIM_PIN"), "RG_SIM_LOCKED"),
            (dict(sim="SIM_PUK"), "RG_SIM_LOCKED"),
            (dict(sim_rc=1), "RG_SIM_QUERY"),
            (dict(sim_rc=137), "RG_SIM_QUERY"),
            (dict(sim_empty=True), "RG_SIM_QUERY"),
            (dict(sim="BUSY"), "RG_SIM_QUERY"),
            (dict(sim="EMPT_EUICC"), "RG_SIM_QUERY"),
            (dict(sim="CARD_RESTRICTED"), "RG_SIM_QUERY"),
        )
        for kwargs, reason in cases:
            with self.subTest(**kwargs):
                trace, state = self.simulate("backoff", **kwargs)
                self.assertEqual(trace[0], "error wan " + reason)
                self.assertEqual(trace[1], "sleep 2")
                self.assertNotIn("dial", trace)
                self.assertEqual(state, "offline")
        for sim in ("READY", "COMPLETE_READY"):
            with self.subTest(sim=sim):
                trace, _ = self.simulate(sim=sim)
                self.assertEqual(trace[0], "dial")
                self.assertFalse(any(line.startswith("error wan RG_SIM") for line in trace))

    def test_carrier_prefix_publication(self):
        for family, fault, expected in (("3", "prefix", True), ("2", "prefix", True),
                                        ("1", "prefix", False), ("3", "prefix_invalid", False),
                                        ("3", "prefix_missing_length", False)):
            with self.subTest(family=family, fault=fault):
                trace, _ = self.simulate(fault, family=family, routes="0")
                online = next(line for line in trace if line.startswith("notify wan ccmni2 1"))
                prefixes = [word for word in online.split() if word.startswith("prefix=")]
                self.assertEqual(prefixes, ["prefix=2001:db8:1234::/56"] if expected else [])

    def test_ipv6_gateway_from_activation(self):
        for routes in ("0", "1"):
            trace, _ = self.simulate("gateway", family="2", routes=routes)
            online = next(line for line in trace if line.startswith("notify wan ccmni2 1"))
            self.assertEqual("route=::/0:23 via=fe80::42" in online, routes == "1")

    def test_link_local_reply_in_dual_stack_and_ipv6_only(self):
        trace, _ = self.simulate("linklocal")
        self.assertIn("notify wan ccmni2 1 v4=192.0.2.2/32 route=0.0.0.0/0:23 v6=fe80::1/128 dns=198.51.100.2", trace)
        trace, _ = self.simulate("linklocal", family="2")
        self.assertIn("error wan RG_BAD_LINK", trace)
        self.assertFalse(any(line.startswith("notify wan ccmni2 1") for line in trace))

    def test_missing_reply_uses_only_an_unambiguous_kernel_iid(self):
        for fault in ("kernel_iid", "ambiguous_iid"):
            trace, _ = self.simulate(fault)
            online = next(line for line in trace if line.startswith("notify wan ccmni2 1"))
            self.assertEqual("v6=fe80::1/128" in online, fault == "kernel_iid")
            self.assertNotIn("route=::/0", online)

    def test_router_discovery_before_interface_selection(self):
        for family, routes, expected in (("3", "1", "2 1"), ("2", "0", "2 0"), ("1", "1", "0 0")):
            trace, _ = self.simulate("early_ra", family=family, routes=routes)
            self.assertIn(f"before activation: {expected} active=1 lan=1", trace)

    def test_roaming_while_online_disconnects_immediately(self):
        trace, _ = self.simulate("roam")
        self.assertEqual(trace[-6:], ["sleep 12", "notify wan ccmni2 0", "ip link set dev ccmni2 down",
                                      "deactivate 1", "error wan RG_ROAMING", "sleep 2"])

    def test_termination_online_respects_family_and_opt_out(self):
        for family, address in (("1", "v4=192.0.2.2/32"), ("2", "v6=2001:db8::2/128")):
            trace, state = self.simulate(apn="internet", network="ROAMING", roaming="1",
                                         family=family, routes="0", dns="0")
            offset = 2
            if family != "1":
                self.assertEqual(trace[1], "ip -6 route flush exact ::/0 proto ra dev ccmni2")
                offset += 1
            self.assertEqual(trace[offset:], ["notify wan ccmni2 1 " + address, "sleep 12",
                                         "notify wan ccmni2 0", "ip link set dev ccmni2 down", "deactivate 1"])
            self.assertEqual(state, "offline")

    def test_modem_restart_withdraws_wan_and_redials(self):
        # The modem stops after the first dial, stays down across a backoff,
        # then returns ready as a new instance. A second restart hides fully
        # inside one 12 s poll gap and still changes the generation.
        trace, state = self.simulate("recover", generation="gen-1")
        ccmni2 = ("notify wan ccmni2 1 v4=192.0.2.2/32 route=0.0.0.0/0:23"
                  " v6=2001:db8::2/128 dns=198.51.100.2 dns=2001:db8:1::2")
        ccmni3 = ("notify wan ccmni3 1 v4=192.0.2.3/32 route=0.0.0.0/0:23"
                  " v6=2001:db8::3/128 dns=198.51.100.3 dns=2001:db8:1::3")
        self.assertEqual(trace, [
            "dial", "ip link set dev ccmni2 mtu 1430 up", ccmni2, "sleep 12",
            # Leaving ready withdraws at once, without a blind deactivation.
            "notify wan ccmni2 0", "ip link set dev ccmni2 down",
            "error wan RG_STARTING", "sleep 2",
            # Still starting: stay off the modem until it is ready again.
            "error wan RG_STARTING", "sleep 4",
            "dial", "ip link set dev ccmni3 mtu 1430 up", ccmni3, "sleep 12",
            # A restart inside the poll gap is still a different modem.
            "notify wan ccmni3 0", "ip link set dev ccmni3 down",
            "error wan RG_STARTING", "sleep 2",
            "dial", "ip link set dev ccmni2 mtu 1430 up", ccmni2, "sleep 12",
            # A manual stop on a live context still deactivates exactly once.
            "notify wan ccmni2 0", "ip link set dev ccmni2 down", "deactivate 1"])
        self.assertEqual(state, "offline")

    def test_teardown_only_falls_back_if_session_already_died(self):
        self.assertEqual(self.simulate(teardown=""), (["kill wan"], "online"))
        self.assertEqual(self.simulate(teardown="0"), (["kill wan", "deactivate 1"], "offline"))
