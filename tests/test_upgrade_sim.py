"""Exercise the in-memory upgrade model. No device, network or real installer."""
import dataclasses
import unittest

from firmware import upgrade_sim as sim


def snapshots(device):
    return {slot: sim.slot_snapshot(device, slot) for slot in sim.SLOTS}


class ControlCopies(unittest.TestCase):
    def test_initial_four_copies_agree(self):
        device = sim.new_device("a")
        control = sim.read_control(device)
        records = sim.control_records(device)
        self.assertEqual(control, sim.Control("a", None, 0))
        self.assertEqual(len(records), sim.CONTROL_COPIES)
        self.assertEqual(len(set(records)), 1)
        self.assertEqual(records[0], sim.encode_control(control))
        self.assertEqual(sim.decode_control(records[0]), control)
        for index, record in enumerate(records):
            offset = sim.CONTROL_OFFSET + index * sim.CONTROL_STRIDE
            self.assertEqual(bytes(device.misc[offset:offset + sim.CONTROL_SIZE]), record)
        self.assertTrue(sim.slot_valid(device, "a"))
        self.assertTrue(sim.slot_valid(device, "b"))

    def test_one_bad_copy_refuses_automatic_write(self):
        device = sim.new_device("a")
        before_slots = snapshots(device)
        offset = sim.CONTROL_OFFSET + 2 * sim.CONTROL_STRIDE
        device.misc[offset + sim.CONTROL_SIZE - 1] ^= 0x01
        before_misc = bytes(device.misc)
        with self.assertRaises(sim.ControlInconsistent):
            sim.read_control(device)

        outcome = sim.upgrade(device, sim.make_package("b"))
        self.assertEqual(outcome.status, "control-inconsistent")
        self.assertEqual(outcome.writes, ())
        self.assertEqual(snapshots(device), before_slots)
        self.assertEqual(bytes(device.misc), before_misc)

        # No boot or direct control call may silently repair the split.
        self.assertEqual(sim.trial_boot(device).status, "control-inconsistent")
        self.assertEqual(bytes(device.misc), before_misc)
        with self.assertRaises(sim.ControlInconsistent):
            sim.write_control(device, sim.Control("a"))
        self.assertEqual(bytes(device.misc), before_misc)

    def test_all_copies_invalid_is_not_a_repair_path(self):
        device = sim.new_device("a")
        record = bytearray(sim.control_records(device)[0])
        record[-1] ^= 0x01
        for index in range(sim.CONTROL_COPIES):
            offset = sim.CONTROL_OFFSET + index * sim.CONTROL_STRIDE
            device.misc[offset:offset + sim.CONTROL_SIZE] = record
        with self.assertRaises(sim.ControlInvalid):
            sim.read_control(device)
        outcome = sim.upgrade(device, sim.make_package("b"))
        self.assertEqual(outcome.status, "control-invalid")
        self.assertEqual(outcome.writes, ())


class BothDirections(unittest.TestCase):
    def test_upgrade_and_confirm_in_each_direction(self):
        for confirmed, target in (("a", "b"), ("b", "a")):
            with self.subTest(confirmed=confirmed, target=target):
                device = sim.new_device(confirmed)
                old = sim.slot_snapshot(device, confirmed)
                package = sim.make_package(target, version=f"1.0-{target}")
                outcome = sim.upgrade(device, package)
                self.assertEqual(outcome.status, "upgraded")
                self.assertEqual(outcome.writes, sim.WRITE_ORDER)
                self.assertEqual(sim.slot_snapshot(device, target),
                                 sim.SlotData(package.root, package.root_sig, package.boot))
                self.assertEqual(sim.slot_snapshot(device, confirmed), old)

                trial = sim.read_control(device)
                self.assertEqual(trial, sim.Control(confirmed, target, sim.MAX_TRIES))
                records = sim.control_records(device)
                self.assertEqual(len(set(records)), 1)
                self.assertEqual(sim.decode_control(records[0]), trial)

                boot = sim.trial_boot(device, healthy=True,
                                      elapsed=sim.TRIAL_TIMEOUT - 0.1)
                self.assertEqual(boot.status, "confirmed")
                self.assertEqual(sim.read_control(device), sim.Control(target, None, 0))
                self.assertEqual(sim.slot_snapshot(device, confirmed), old)
                self.assertEqual(sim.slot_snapshot(device, target),
                                 sim.SlotData(package.root, package.root_sig, package.boot))
                before_misc = bytes(device.misc)
                self.assertEqual(sim.trial_boot(device).status, "booted-confirmed")
                self.assertEqual(bytes(device.misc), before_misc)

    def test_confirmed_slot_is_never_a_target(self):
        device = sim.new_device("a")
        before = snapshots(device)
        before_misc = bytes(device.misc)
        outcome = sim.upgrade(device, sim.make_package("a"))
        self.assertEqual(outcome.status, "rejected")
        self.assertEqual(outcome.writes, ())
        self.assertEqual(snapshots(device), before)
        self.assertEqual(bytes(device.misc), before_misc)


class CrossSlotArtifacts(unittest.TestCase):
    def test_mixed_boot_and_root_rejected_in_both_directions(self):
        for confirmed, target in (("a", "b"), ("b", "a")):
            other = sim.make_package(confirmed, version="2.0")
            version_1 = sim.make_package(target, version="1.0")
            version_2 = sim.make_package(target, version="2.0")
            cases = (
                ("root from another version",
                 dataclasses.replace(version_1, root=version_2.root,
                                     root_sig=version_2.root_sig)),
                ("root from another target",
                 dataclasses.replace(version_1, root=other.root,
                                     root_sig=other.root_sig)),
                ("boot from another version",
                 dataclasses.replace(version_1, boot=version_2.boot)),
                ("boot from another target",
                 dataclasses.replace(version_1, boot=other.boot)),
            )
            for name, package in cases:
                with self.subTest(direction=f"{confirmed}->{target}", case=name):
                    device = sim.new_device(confirmed)
                    before = snapshots(device)
                    before_misc = bytes(device.misc)
                    outcome = sim.upgrade(device, package)
                    self.assertEqual(outcome.status, "rejected")
                    self.assertEqual(outcome.writes, ())
                    self.assertEqual(snapshots(device), before)
                    self.assertEqual(bytes(device.misc), before_misc)

    def test_boot_version_binding_rejects_shared_root(self):
        for confirmed, target in (("a", "b"), ("b", "a")):
            with self.subTest(direction=f"{confirmed}->{target}"):
                package = sim.make_package(target, version="1.0", tag="shared")
                other = sim.make_package(target, version="2.0", tag="shared")
                self.assertEqual(package.root, other.root)
                mixed = dataclasses.replace(package, boot=other.boot)
                device = sim.new_device(confirmed)
                before = snapshots(device)
                outcome = sim.upgrade(device, mixed)
                self.assertEqual(outcome.status, "rejected")
                self.assertIn("boot version", outcome.detail)
                self.assertEqual(snapshots(device), before)

    def test_boot_target_binding_rejects_shared_root(self):
        for confirmed, target in (("a", "b"), ("b", "a")):
            with self.subTest(direction=f"{confirmed}->{target}"):
                package = sim.make_package(target, tag="shared")
                other = sim.make_package(confirmed, tag="shared")
                self.assertEqual(package.root, other.root)
                mixed = dataclasses.replace(package, boot=other.boot)
                device = sim.new_device(confirmed)
                before = snapshots(device)
                outcome = sim.upgrade(device, mixed)
                self.assertEqual(outcome.status, "rejected")
                self.assertIn("boot target", outcome.detail)
                self.assertEqual(snapshots(device), before)


class BootBindingChecks(unittest.TestCase):
    def test_boot_binds_target_version_and_root_digest(self):
        for target in sim.SLOTS:
            with self.subTest(target=target):
                package = sim.make_package(target, version="9.9")
                binding = sim.boot_binding(package.boot)
                self.assertIsNotNone(binding)
                self.assertEqual(binding.target, target)
                self.assertEqual(binding.version, "9.9")
                self.assertEqual(binding.root_digest,
                                 sim.root_digest(package.root))
                self.assertTrue(sim.verify_boot(package.boot))
                self.assertIsNone(sim.boot_binding(package.boot[:-1]))

    def test_slot_rejects_boot_from_another_target(self):
        for slot, other in (("a", "b"), ("b", "a")):
            with self.subTest(slot=slot):
                device = sim.new_device(slot)
                self.assertTrue(sim.slot_valid(device, slot))
                device.slots[slot].boot = sim.make_package(other).boot
                self.assertFalse(sim.slot_valid(device, slot))

    def test_slot_rejects_boot_bound_to_another_root(self):
        device = sim.new_device("a")
        device.slots["a"].boot = sim.make_package("a", version="other").boot
        self.assertFalse(sim.slot_valid(device, "a"))


class CorruptWrites(unittest.TestCase):
    def test_partial_and_corrupt_readback_never_switch(self):
        cases = (
            ("partial root", sim.WriteFault("root", stop_after=4), ()),
            ("corrupt root", sim.WriteFault("root", corrupt=True), ()),
            ("corrupt signature", sim.WriteFault("sig", corrupt=True), ("root",)),
            ("empty boot", sim.WriteFault("boot", stop_after=0), ("root", "sig")),
        )
        for name, fault, expected_writes in cases:
            with self.subTest(case=name):
                device = sim.new_device("a")
                old = sim.slot_snapshot(device, "a")
                before_misc = bytes(device.misc)
                outcome = sim.upgrade(device, sim.make_package("b"), write_fault=fault)
                self.assertEqual(outcome.status, "write-failed")
                self.assertEqual(outcome.writes, expected_writes)
                self.assertEqual(sim.read_control(device), sim.Control("a", None, 0))
                self.assertEqual(bytes(device.misc), before_misc)
                self.assertEqual(sim.slot_snapshot(device, "a"), old)
                self.assertFalse(sim.slot_valid(device, "b"))

    def test_corrupt_pending_slot_rolls_back(self):
        device = sim.new_device("a")
        old = sim.slot_snapshot(device, "a")
        self.assertEqual(sim.upgrade(device, sim.make_package("b")).status, "upgraded")
        sim.write_control(device, sim.Control("a", "b", 1))
        device.slots["b"].root = b"tampered after readback"
        outcome = sim.trial_boot(device, healthy=True, elapsed=0)
        self.assertEqual(outcome.status, "rolled-back")
        self.assertEqual(sim.read_control(device), sim.Control("a", None, 0))
        self.assertEqual(sim.slot_snapshot(device, "a"), old)


class FallbackChecks(unittest.TestCase):
    def test_corrupted_fallback_refuses_rollback_in_both_directions(self):
        for confirmed, target in (("a", "b"), ("b", "a")):
            with self.subTest(direction=f"{confirmed}->{target}"):
                device = sim.new_device(confirmed)
                package = sim.make_package(target)
                self.assertEqual(sim.upgrade(device, package).status, "upgraded")
                pending = sim.slot_snapshot(device, target)
                device.slots[confirmed].root += b"damaged"
                before_misc = bytes(device.misc)
                outcome = sim.trial_boot(device, healthy=False)
                self.assertEqual(outcome.status, "rollback-refused")
                self.assertEqual(sim.read_control(device),
                                 sim.Control(confirmed, target, sim.MAX_TRIES))
                self.assertEqual(bytes(device.misc), before_misc)
                self.assertEqual(sim.slot_snapshot(device, target), pending)

    def test_healthy_trial_confirms_despite_corrupted_fallback(self):
        for confirmed, target in (("a", "b"), ("b", "a")):
            with self.subTest(direction=f"{confirmed}->{target}"):
                device = sim.new_device(confirmed)
                package = sim.make_package(target)
                self.assertEqual(sim.upgrade(device, package).status, "upgraded")
                device.slots[confirmed].root += b"damaged"
                outcome = sim.trial_boot(device, healthy=True, elapsed=0)
                self.assertEqual(outcome.status, "confirmed")
                self.assertEqual(sim.read_control(device),
                                 sim.Control(target, None, 0))
                self.assertEqual(sim.slot_snapshot(device, target),
                                 sim.SlotData(package.root, package.root_sig,
                                              package.boot))


class Timeout(unittest.TestCase):
    def test_illegal_timing_parameters_are_rejected(self):
        device = sim.new_device("a")
        self.assertEqual(sim.upgrade(device, sim.make_package("b")).status,
                         "upgraded")
        before_slots = snapshots(device)
        before_misc = bytes(device.misc)
        for timeout in (0, -1, -0.5, float("nan"), float("inf"),
                        float("-inf"), True, "300", None):
            with self.subTest(timeout=timeout):
                with self.assertRaises(ValueError):
                    sim.trial_boot(device, timeout=timeout)
        for elapsed in (-0.1, float("nan"), float("inf"), float("-inf"),
                        False, "0", None):
            with self.subTest(elapsed=elapsed):
                with self.assertRaises(ValueError):
                    sim.trial_boot(device, elapsed=elapsed)
        self.assertEqual(bytes(device.misc), before_misc)
        self.assertEqual(snapshots(device), before_slots)
        self.assertEqual(sim.read_control(device),
                         sim.Control("a", "b", sim.MAX_TRIES))

    def test_timeout_exhausts_attempts_and_rolls_back(self):
        device = sim.new_device("a")
        old = sim.slot_snapshot(device, "a")
        self.assertEqual(sim.upgrade(device, sim.make_package("b")).status, "upgraded")
        statuses = []
        for attempt in range(sim.MAX_TRIES):
            outcome = sim.trial_boot(device, healthy=True, elapsed=sim.TRIAL_TIMEOUT)
            statuses.append(outcome.status)
            control = sim.read_control(device)
            self.assertEqual(control.confirmed, "a")
            if attempt < sim.MAX_TRIES - 1:
                self.assertEqual(outcome.status, "trial-pending")
                self.assertEqual(control.pending, "b")
                self.assertEqual(control.tries, sim.MAX_TRIES - 1 - attempt)
            else:
                self.assertEqual(outcome.status, "rolled-back")
                self.assertEqual(control, sim.Control("a", None, 0))
        self.assertEqual(statuses.count("trial-pending"), sim.MAX_TRIES - 1)
        self.assertEqual(statuses[-1], "rolled-back")
        self.assertEqual(len(set(sim.control_records(device))), 1)
        self.assertEqual(sim.slot_snapshot(device, "a"), old)
        self.assertEqual(sim.trial_boot(device).status, "booted-confirmed")

    def test_interrupted_single_attempt_rolls_back(self):
        device = sim.new_device("b")
        old = sim.slot_snapshot(device, "b")
        self.assertEqual(sim.upgrade(device, sim.make_package("a")).status, "upgraded")
        sim.write_control(device, sim.Control("b", "a", 1))
        outcome = sim.trial_boot(device, interrupted=True, elapsed=0)
        self.assertEqual(outcome.status, "rolled-back")
        self.assertEqual(sim.read_control(device), sim.Control("b", None, 0))
        self.assertEqual(sim.slot_snapshot(device, "b"), old)


class ControlInterruption(unittest.TestCase):
    def test_switch_interruption_refuses_further_writes(self):
        for fault in (sim.ControlFault(write_copies=2),
                      sim.ControlFault(write_copies=4, corrupt_copy=1)):
            with self.subTest(fault=fault):
                device = sim.new_device("a")
                old = sim.slot_snapshot(device, "a")
                package = sim.make_package("b")
                outcome = sim.upgrade(device, package, control_fault=fault)
                self.assertEqual(outcome.status, "control-inconsistent")
                self.assertEqual(outcome.writes, sim.WRITE_ORDER)
                self.assertEqual(sim.slot_snapshot(device, "a"), old)
                self.assertEqual(sim.slot_snapshot(device, "b"),
                                 sim.SlotData(package.root, package.root_sig, package.boot))
                records = sim.control_records(device)
                self.assertGreater(len(set(records)), 1)
                before_misc = bytes(device.misc)
                before_slots = snapshots(device)

                with self.assertRaises(sim.ControlInconsistent):
                    sim.read_control(device)
                self.assertEqual(sim.trial_boot(device).status, "control-inconsistent")
                self.assertEqual(sim.upgrade(device, sim.make_package("a")).status,
                                 "control-inconsistent")
                with self.assertRaises(sim.ControlInconsistent):
                    sim.write_control(device, sim.Control("a"))
                self.assertEqual(bytes(device.misc), before_misc)
                self.assertEqual(snapshots(device), before_slots)

    def test_confirmation_interruption_preserves_old_confirmed_slot(self):
        device = sim.new_device("a")
        old = sim.slot_snapshot(device, "a")
        package = sim.make_package("b")
        self.assertEqual(sim.upgrade(device, package).status, "upgraded")
        outcome = sim.trial_boot(device, healthy=True, elapsed=0,
                                 control_fault=sim.ControlFault(write_copies=2))
        self.assertEqual(outcome.status, "control-inconsistent")
        self.assertEqual(sim.slot_snapshot(device, "a"), old)
        self.assertEqual(sim.slot_snapshot(device, "b"),
                         sim.SlotData(package.root, package.root_sig, package.boot))
        records = sim.control_records(device)
        self.assertGreater(len(set(records)), 1)
        with self.assertRaises(sim.ControlInconsistent):
            sim.read_control(device)

        before_misc = bytes(device.misc)
        before_slots = snapshots(device)
        self.assertEqual(sim.trial_boot(device, healthy=True).status,
                         "control-inconsistent")
        self.assertEqual(sim.upgrade(device, sim.make_package("a")).status,
                         "control-inconsistent")
        self.assertEqual(bytes(device.misc), before_misc)
        self.assertEqual(snapshots(device), before_slots)


class PackageChecks(unittest.TestCase):
    def test_corrupted_confirmed_slot_refuses_upgrade(self):
        device = sim.new_device("a")
        device.slots["a"].root += b"damaged"
        before = snapshots(device)
        before_misc = bytes(device.misc)
        outcome = sim.upgrade(device, sim.make_package("b"))
        self.assertEqual(outcome.status, "rejected")
        self.assertEqual(outcome.writes, ())
        self.assertEqual(snapshots(device), before)
        self.assertEqual(bytes(device.misc), before_misc)

    def test_bad_packages_are_rejected_before_writes(self):
        package = sim.make_package("b")
        tampered_boot = package.boot[:-1]
        cases = (
            ("wrong board", dataclasses.replace(package, board="other")),
            ("wrong layout", dataclasses.replace(package, layout="AB128")),
            ("bad root signature", dataclasses.replace(package, root_sig=b"\x00" * 32)),
            ("bad boot signature", dataclasses.replace(package, boot=tampered_boot)),
            ("bad target", dataclasses.replace(package, target="c")),
            ("missing version", dataclasses.replace(package, version="")),
            ("confirmed target", sim.make_package("a")),
        )
        for name, bad in cases:
            with self.subTest(case=name):
                device = sim.new_device("a")
                before = snapshots(device)
                before_misc = bytes(device.misc)
                outcome = sim.upgrade(device, bad)
                self.assertEqual(outcome.status, "rejected")
                self.assertEqual(outcome.writes, ())
                self.assertEqual(snapshots(device), before)
                self.assertEqual(bytes(device.misc), before_misc)
                self.assertEqual(sim.read_control(device), sim.Control("a", None, 0))


if __name__ == "__main__":
    unittest.main()
