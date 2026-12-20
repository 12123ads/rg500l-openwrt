"""Host checks for a bounded visit between *already confirmed* AB256 slots.

No supplied slot vector is ever replayed. The caller owns transport, durable
one-shot evidence and the decision to reboot; this module never requests one.
"""
import hashlib
import io
from pathlib import Path
import re
import tempfile

from kernel import trial
from kernel.mtk import require
from . import (WORK, abhealth, dual, fullimage, install, mtdpolicy, persistcheck,
               resident, returnb, ubi)

HELPER = "d01a9667c522eaae99ca7bc4b696947d0926990643fd74bf0e49992f6359f813"
A = "0f0001000e000100"
B = ("0e0001000f000100", "0e0001000f010100")


def transition(data, source):
    ctrl = trial.decode_control(data)
    require(source in ("a", "b") and (ctrl == A if source == "a" else ctrl in B),
            "expected two healthy slots, no pending trial or exhausted counters")
    require(len({bytes(data[i:i+32]) for i in range(2048, len(data), ubi.PEB)}) == 1,
            "disagreeing 32-byte control records")
    expected = bytearray(data)
    for off in range(2056, len(data), ubi.PEB):
        expected[off:off+8] = bytes.fromhex(B[0] if source == "a" else A)
    return bytes(expected)


def helper(refs):
    require(refs[2] == abhealth.KERNEL, "not the accepted baseline")
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        raw = abhealth.compile_helper(Path(tmp), refs, name="abvisit")
    require(fullimage.sha(raw) == HELPER, "visit helper has not passed nandsim")
    return raw


def check_chain(read, pins):
    """Read only immutable partitions. Active roots are verified separately."""
    indices = sorted(set(pins) | {3, 29, 42})
    # Keep the full chain within the legacy B adbd command length limit.
    ecc = f"""for i in {' '.join(map(str, indices))}; do
    for attr in bad_blocks ecc_failures corrected_bits; do
        test "$(cat /sys/class/mtd/mtd$i/$attr)" = 0 || exit 1
    done
done"""
    read(ecc)
    for i, digest in pins.items():
        dev = f"/dev/mtd{i}ro"
        require(read(f"sha256sum {dev}").split() == [digest.encode(), dev.encode()],
                f"boot chain mismatch on mtd{i}")
    read(ecc)


def inspect_a(read, refs):
    pins, root, key = refs
    require(key == abhealth.KERNEL, "unknown A kernel")
    mtdpolicy.compare(dual.policy(), resident.parse_policy(read(resident.PROBE).decode()))
    returnb._mounts(read("cat /proc/self/mountinfo").decode())
    read(returnb._STORAGE + returnb._TMP + returnb._ABSENT + returnb._ECC)
    require(read("cat /proc/device-tree/chosen/rg500l,kernel-sha256") == key.encode()+b"\0"
            and read("cat /tmp/rg500l-resident-state") == b"confirmed\n", "not confirmed A")
    require(read("sha256sum /rom/lib/preinit/02_default_set_state").split()[0].decode()
            == abhealth.PREINIT, "not the verified A preinit")
    require(read("sha256sum /dev/ubiblock0_0").split()[0] == root.encode(), "wrong A root")
    check_chain(read, pins)
    data = read("cat /dev/mtd42ro")
    require(len(data) == ubi.ROOT_LIMIT and fullimage.sha(ubi.root_volume(data)) == trial.B_VOLUME,
            "B root changed")
    read(returnb._ECC)


def inspect_b(read, refs, package, boot_id, ctrl):
    require(ctrl in B and refs[2] == abhealth.KERNEL, "unexpected B selection")
    install.guard(boot_id, ctrl)
    trial.check_running()
    check_chain(read, refs[0])
    _, _, _, volume = fullimage.verify(package)
    require(fullimage.sha(volume) == refs[1], "A root input changed")
    data = read("cat /dev/mtd29ro")
    require(len(data) == ubi.ROOT_LIMIT, "short A NAND read")
    persistcheck.verify_stream(io.BytesIO(data), volume, expanded=True)
    read(returnb._ECC)
    install.guard(boot_id, ctrl)


def authorize(read, refs, source, boot_id, package):
    trial.check_host()
    require(re.fullmatch(rb"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", boot_id)
            and read(trial.BOOT_ID).strip() == boot_id, "wrong boot ID")
    before = read("cat /dev/mtd3ro")
    expected = transition(before, source)
    if source == "a":
        inspect_a(read, refs)
    else:
        inspect_b(read, refs, package, boot_id, trial.decode_control(before))
    require(read(trial.BOOT_ID).strip() == boot_id and read("cat /dev/mtd3ro") == before,
            "unexpected concurrent change")
    read(returnb._ECC)
    return hashlib.sha256(before).hexdigest(), expected
