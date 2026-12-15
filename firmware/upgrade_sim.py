"""In-memory RG500L-EU AB256 upgrade interruption drill.

This module is a model, not an installer. It never opens a device, a socket or
a file, never imports firmware upgrade code, and cannot write NAND. Both slots
and the four boot-control copies live in ordinary Python objects.

The four records mirror the misc layout visible in kernel/trial.py: 16 bytes
at offset 2048 inside four 256 KiB erase blocks. The record payload and the
control semantics are simulator stand-ins; see firmware/UPGRADE_SIM.md.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import math
import zlib

SLOTS = ("a", "b")
BOARD = "cyber,rg500l-eu-aa"
LAYOUT = "AB256"
ARTIFACTS = ("root", "sig", "boot")
WRITE_ORDER = ARTIFACTS
CAPACITY = {"boot": 32 << 20, "sig": 1 << 20, "root": 256 << 20}
TRIAL_TIMEOUT = 300.0
MAX_TRIES = 5

CONTROL_COPIES = 4
CONTROL_OFFSET = 2048
CONTROL_STRIDE = 262144
CONTROL_SIZE = 16
MISC_SIZE = CONTROL_STRIDE * CONTROL_COPIES
CONTROL_PREFIX = bytes.fromhex("00414230ffffffff")

# Test-only keys. These are not MTK keys and are not a signature format.
ROOT_KEY = b"rg500l-upgrade-sim/root"
BOOT_KEY = b"rg500l-upgrade-sim/boot"
BOOT_MAGIC = b"RG500L-SIM-BOOT\x02"
BOOT_TAG = hashlib.sha256().digest_size
BOOT_DIGEST = BOOT_TAG
FACTORY_VERSION = "factory"


class SimError(Exception):
    """Base class for model failures."""


class ControlError(SimError):
    """The boot-control area cannot be trusted."""


class ControlInconsistent(ControlError):
    """The four mirror copies disagree."""


class ControlInvalid(ControlError):
    """All copies agree, but the record is malformed or corrupted."""


class ControlWriteError(SimError):
    """The model stopped during a control update, before all copies matched."""


class WriteVerificationError(SimError):
    """A partition readback did not match the intended artifact."""


@dataclass(frozen=True)
class Control:
    confirmed: str
    pending: str | None = None
    tries: int = 0


@dataclass
class Slot:
    root: bytes = b""
    sig: bytes = b""
    boot: bytes = b""


@dataclass
class Device:
    slots: dict[str, Slot]
    misc: bytearray


@dataclass(frozen=True)
class SlotData:
    root: bytes
    sig: bytes
    boot: bytes


@dataclass(frozen=True)
class Package:
    target: str
    version: str
    root: bytes
    root_sig: bytes
    boot: bytes
    board: str = BOARD
    layout: str = LAYOUT


@dataclass(frozen=True)
class BootBinding:
    target: str
    version: str
    root_digest: bytes


@dataclass(frozen=True)
class WriteFault:
    part: str
    stop_after: int | None = None
    corrupt: bool = False

    def __post_init__(self):
        if self.part not in ARTIFACTS:
            raise ValueError("unknown artifact")
        if self.stop_after is not None and self.stop_after < 0:
            raise ValueError("negative write length")


@dataclass(frozen=True)
class ControlFault:
    write_copies: int | None = None
    corrupt_copy: int | None = None

    def __post_init__(self):
        if self.write_copies is not None and not 0 <= self.write_copies <= CONTROL_COPIES:
            raise ValueError("bad copy count")
        if self.corrupt_copy is not None and not 0 <= self.corrupt_copy < CONTROL_COPIES:
            raise ValueError("bad copy index")


@dataclass(frozen=True)
class Outcome:
    status: str
    detail: str = ""
    writes: tuple[str, ...] = ()


def sign_root(root):
    return hmac.new(ROOT_KEY, root, hashlib.sha256).digest()


def root_digest(root):
    return hashlib.sha256(root).digest()


def seal_boot(payload, *, target, version, root):
    """Seal a boot payload bound to its target slot, version and root digest."""
    if target not in SLOTS:
        raise ValueError("boot target must be a or b")
    if not isinstance(version, str):
        raise ValueError("boot version must be text")
    text = version.encode("utf-8")
    if len(text) >= 1 << 16:
        raise ValueError("boot version too large")
    header = len(BOOT_MAGIC) + 1 + 2 + BOOT_DIGEST + 4
    if header + len(text) + len(payload) + BOOT_TAG > CAPACITY["boot"]:
        raise ValueError("boot payload too large")
    body = (BOOT_MAGIC
            + bytes((SLOTS.index(target),))
            + len(text).to_bytes(2, "big")
            + root_digest(root)
            + len(payload).to_bytes(4, "big")
            + text + payload)
    return body + hmac.new(BOOT_KEY, body, hashlib.sha256).digest()


def boot_binding(blob):
    """Return the authenticated boot binding, or None if the blob is invalid."""
    header = len(BOOT_MAGIC) + 1 + 2 + BOOT_DIGEST + 4
    if len(blob) < header + BOOT_TAG or not blob.startswith(BOOT_MAGIC):
        return None
    offset = len(BOOT_MAGIC)
    slot = blob[offset]
    offset += 1
    version_size = int.from_bytes(blob[offset:offset + 2], "big")
    offset += 2
    digest = blob[offset:offset + BOOT_DIGEST]
    offset += BOOT_DIGEST
    payload_size = int.from_bytes(blob[offset:offset + 4], "big")
    offset += 4
    if len(blob) != offset + version_size + payload_size + BOOT_TAG:
        return None
    version = blob[offset:offset + version_size]
    offset += version_size + payload_size
    tag = hmac.new(BOOT_KEY, blob[:offset], hashlib.sha256).digest()
    if not hmac.compare_digest(blob[offset:], tag) or slot >= len(SLOTS):
        return None
    try:
        text = version.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return BootBinding(SLOTS[slot], text, digest)


def verify_boot(blob):
    return boot_binding(blob) is not None


def make_package(target, version="sim-1.0", tag=None):
    if target not in SLOTS:
        raise ValueError("package target must be a or b")
    token = f"{target}:{version}" if tag is None else tag
    root = f"RG500L simulated rootfs {token}".encode()
    boot = seal_boot(f"RG500L simulated boot {token}".encode(),
                     target=target, version=version, root=root)
    return Package(target=target, version=version, root=root,
                   root_sig=sign_root(root), boot=boot)


def _factory_slot(slot):
    root = f"RG500L simulated factory rootfs {slot}".encode()
    return Slot(root=root, sig=sign_root(root),
                boot=seal_boot(f"RG500L simulated factory boot {slot}".encode(),
                               target=slot, version=FACTORY_VERSION, root=root))


def new_device(confirmed="a"):
    """Return a provisioned two-slot model with four agreeing records."""
    if confirmed not in SLOTS:
        raise ValueError("confirmed slot must be a or b")
    device = Device({slot: _factory_slot(slot) for slot in SLOTS},
                    bytearray(b"\xff" * MISC_SIZE))
    _store_control(device, Control(confirmed), None)
    return device


def slot_snapshot(device, slot):
    data = device.slots[slot]
    return SlotData(data.root, data.sig, data.boot)


def slot_valid(device, slot):
    data = device.slots[slot]
    binding = boot_binding(data.boot)
    return (bool(data.root and data.sig and data.boot)
            and hmac.compare_digest(sign_root(data.root), data.sig)
            and binding is not None
            and binding.target == slot
            and bool(binding.version)
            and hmac.compare_digest(binding.root_digest, root_digest(data.root)))


def _validate_control(control):
    if control.confirmed not in SLOTS:
        raise ControlInvalid("bad confirmed slot")
    if control.pending is not None and control.pending not in SLOTS:
        raise ControlInvalid("bad pending slot")
    if control.pending == control.confirmed:
        raise ControlInvalid("pending slot is already confirmed")
    if not 0 <= control.tries <= MAX_TRIES:
        raise ControlInvalid("bad attempt count")
    if control.pending is None and control.tries:
        raise ControlInvalid("confirmed state has attempts")
    if control.pending is not None and not control.tries:
        raise ControlInvalid("trial state has no attempts")


def encode_control(control):
    _validate_control(control)
    body = bytes((1, SLOTS.index(control.confirmed),
                  0xff if control.pending is None else SLOTS.index(control.pending),
                  control.tries))
    return CONTROL_PREFIX + body + zlib.crc32(body).to_bytes(4, "big")


def decode_control(record):
    if len(record) != CONTROL_SIZE or not record.startswith(CONTROL_PREFIX):
        raise ControlInvalid("bad control record header")
    body = record[len(CONTROL_PREFIX):len(CONTROL_PREFIX) + 4]
    crc = record[len(CONTROL_PREFIX) + 4:]
    if int.from_bytes(crc, "big") != zlib.crc32(body):
        raise ControlInvalid("bad control record CRC")
    version, confirmed, pending, tries = body
    if version != 1:
        raise ControlInvalid("unknown control record version")
    if confirmed not in (0, 1) or pending not in (0, 1, 0xff):
        raise ControlInvalid("bad slot encoding")
    control = Control(SLOTS[confirmed],
                      None if pending == 0xff else SLOTS[pending], tries)
    _validate_control(control)
    return control


def control_records(device):
    return tuple(bytes(device.misc[CONTROL_OFFSET + i * CONTROL_STRIDE:
                                  CONTROL_OFFSET + i * CONTROL_STRIDE + CONTROL_SIZE])
                 for i in range(CONTROL_COPIES))


def read_control(device):
    records = control_records(device)
    if len(set(records)) != 1:
        raise ControlInconsistent("four boot-control copies disagree")
    return decode_control(records[0])


def _flip_record(record):
    return record[:-1] + bytes((record[-1] ^ 0x01,))


def _store_control(device, control, fault):
    record = encode_control(control)
    limit = CONTROL_COPIES if fault is None or fault.write_copies is None else fault.write_copies
    corrupt = None if fault is None else fault.corrupt_copy
    if corrupt is not None and corrupt >= limit:
        raise ValueError("corrupt copy is not written")
    for index in range(limit):
        offset = CONTROL_OFFSET + index * CONTROL_STRIDE
        value = _flip_record(record) if index == corrupt else record
        device.misc[offset:offset + CONTROL_SIZE] = value
    if limit != CONTROL_COPIES or corrupt is not None:
        raise ControlWriteError("control update stopped before all copies matched")


def write_control(device, control, fault=None):
    read_control(device)
    _store_control(device, control, fault)


def _control_failure(device, action, writes):
    try:
        read_control(device)
    except ControlInconsistent as error:
        return Outcome("control-inconsistent", f"{action}: {error}", writes)
    except ControlInvalid as error:
        return Outcome("control-invalid", f"{action}: {error}", writes)
    return Outcome("switch-failed", f"{action}: control was not changed", writes)


def validate_package(package, control):
    if package.board != BOARD:
        return "wrong board"
    if package.layout != LAYOUT:
        return "wrong layout"
    if package.target not in SLOTS:
        return "invalid target slot"
    if package.target == control.confirmed:
        return "target is the confirmed slot"
    if control.pending is not None:
        return "a trial is already pending"
    if not package.version:
        return "missing version"
    if not package.root or not package.root_sig or not package.boot:
        return "empty artifact"
    if len(package.root) > CAPACITY["root"]:
        return "root volume exceeds partition"
    if len(package.root_sig) > CAPACITY["sig"]:
        return "root signature exceeds partition"
    if len(package.boot) > CAPACITY["boot"]:
        return "boot image exceeds partition"
    if not hmac.compare_digest(package.root_sig, sign_root(package.root)):
        return "root signature mismatch"
    binding = boot_binding(package.boot)
    if binding is None:
        return "boot signature mismatch"
    if binding.target != package.target:
        return "boot target mismatch"
    if binding.version != package.version:
        return "boot version mismatch"
    if not hmac.compare_digest(binding.root_digest, root_digest(package.root)):
        return "boot root digest mismatch"
    return None


def _corrupt(data):
    if not data:
        return b"\x00"
    value = bytearray(data)
    value[-1] ^= 0x01
    return bytes(value)


def _time_argument(name, value, *, positive):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    if value < 0 or (positive and value == 0):
        raise ValueError(f"{name} must be positive" if positive
                         else f"{name} must not be negative")
    return value


def _write_partition(device, slot, part, data, fault):
    if len(data) > CAPACITY[part]:
        raise WriteVerificationError(f"{part} exceeds partition")
    stored = data
    if fault is not None and fault.part == part:
        if fault.stop_after is not None:
            if fault.stop_after > len(data):
                raise ValueError("write fault exceeds artifact")
            stored = data[:fault.stop_after]
        if fault.corrupt:
            stored = _corrupt(stored)
    setattr(device.slots[slot], part, stored)
    if getattr(device.slots[slot], part) != data:
        raise WriteVerificationError(f"{part} readback mismatch")


def upgrade(device, package, *, write_fault=None, control_fault=None):
    """Write the inactive slot, then switch to one unconfirmed trial.

    The confirmed slot is never a write target. Any write or control failure
    leaves the previous control state, or a split record set, for inspection.
    An inconsistent control area is never repaired here.
    """
    try:
        control = read_control(device)
    except ControlError as error:
        status = ("control-inconsistent" if isinstance(error, ControlInconsistent)
                  else "control-invalid")
        return Outcome(status, f"refusing automatic write: {error}")

    if not slot_valid(device, control.confirmed):
        return Outcome("rejected", "confirmed slot failed verification")
    problem = validate_package(package, control)
    if problem:
        return Outcome("rejected", problem)

    target = package.target
    expected = {"root": package.root, "sig": package.root_sig, "boot": package.boot}
    writes = []
    for part in WRITE_ORDER:
        try:
            _write_partition(device, target, part, expected[part], write_fault)
        except WriteVerificationError as error:
            return Outcome("write-failed", f"{part}: {error}", tuple(writes))
        writes.append(part)

    for part in WRITE_ORDER:
        if getattr(device.slots[target], part) != expected[part]:
            return Outcome("write-failed", f"{part}: final readback mismatch", tuple(writes))

    try:
        _store_control(device, Control(control.confirmed, target, MAX_TRIES), control_fault)
    except ControlWriteError as error:
        return _control_failure(device, f"switch to {target}", tuple(writes))
    return Outcome("upgraded", f"{control.confirmed} -> {target}", tuple(writes))


def trial_boot(device, *, healthy=True, elapsed=0.0, timeout=TRIAL_TIMEOUT,
               interrupted=False, control_fault=None):
    """Model one power-on: confirm a healthy trial or consume a failed attempt.

    A healthy trial is confirmed only before the timeout. A failed attempt
    consumes one try and rolls back to the previously confirmed slot after
    MAX_TRIES is exhausted. If the fallback slot itself fails verification,
    the rollback is refused and the control record stays untouched. Neither
    slot is written and split control copies are never repaired. An invalid
    elapsed or timeout raises ValueError before the device is read.
    """
    elapsed = _time_argument("elapsed", elapsed, positive=False)
    timeout = _time_argument("timeout", timeout, positive=True)
    try:
        control = read_control(device)
    except ControlError as error:
        status = ("control-inconsistent" if isinstance(error, ControlInconsistent)
                  else "control-invalid")
        return Outcome(status, f"refusing automatic write: {error}")

    if control.pending is None:
        if not slot_valid(device, control.confirmed):
            return Outcome("boot-failed", "confirmed slot failed verification")
        return Outcome("booted-confirmed", control.confirmed)

    pending = control.pending
    failed = (interrupted or not healthy or elapsed >= timeout
              or not slot_valid(device, pending))
    if not failed:
        try:
            _store_control(device, Control(pending), control_fault)
        except ControlWriteError as error:
            return _control_failure(device, f"confirm {pending}", ())
        return Outcome("confirmed", pending)

    if not slot_valid(device, control.confirmed):
        return Outcome("rollback-refused",
                       f"fallback {control.confirmed} failed verification")

    if control.tries > 1:
        try:
            _store_control(
                device, Control(control.confirmed, pending, control.tries - 1), control_fault)
        except ControlWriteError as error:
            return _control_failure(device, f"retry {pending}", ())
        return Outcome("trial-pending", f"attempts left: {control.tries - 1}")

    try:
        _store_control(device, Control(control.confirmed), control_fault)
    except ControlWriteError as error:
        return _control_failure(device, f"roll back to {control.confirmed}", ())
    return Outcome("rolled-back", control.confirmed)
