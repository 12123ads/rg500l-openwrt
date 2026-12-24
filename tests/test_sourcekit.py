import hashlib
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from kernel import sourcekit


class SourceArchive(unittest.TestCase):
    def setUp(self):
        work = sourcekit.ROOT / "work"
        work.mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=work)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(patch.object(sourcekit, "ROOT", self.root))
        self.expected = {
            name: b"source\n" for name in (
                ".gitignore", "COPYING", "Makefile", "AGENTS.md", "README.md", "ROADMAP.md", "DESIGN.md",
                "firmware/COMPARISON.md", "firmware/EL2_FAILURE.md", "firmware/INSTALL.md",
                "firmware/RECOVERY.md",
                "LICENSES/GPL-2.0", "LICENSES/Apache-2.0", "tests/test_board.py", "kernel/ab256.dtsi",
                "kernel/src/drivers/board/Kconfig", "kernel/src/drivers/board/clock.c",
                "kernel/patches/985-mt6880-pcie.patch",
                "kernel/src/drivers/phy/mediatek/phy-mtk-pcie-mt6880.h",
                "kernel/ports-pcie1.dtsi",
                "firmware/files/lib/upgrade/platform.sh", "firmware/nand/01_rg500l_ab",
                "firmware/target/config-6.18", "firmware/sim/prepare.sh", "firmware/sim/abfactory-check", "firmware/sim/cycle-cache.patch",
                "firmware/files/etc/init.d/rg-ab", "firmware/files/lib/rg500l/download-check",
                "firmware/files/usr/libexec/rpcd/rgusb", "firmware/target/fw4-usb-sharing.patch",
                "firmware/packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/usb.js",
                "firmware/packages/rg500l-modem/files/usr/libexec/rpcd/rg500l.mobile",
                "firmware/packages/rg500l-modem/files/etc/uci-defaults/99-rg500l-stats",
                "firmware/packages/rg500l-modem/files/etc/uci-defaults/99-rg500l-pio",
                "firmware/packages/rg500l-modem/files/etc/uci-defaults/99-rg500l-lan-slaac",
                "firmware/target/luci-release-resources.patch",
                "firmware/packages/rg500l-webui/frontend/package-lock.json",
                "firmware/packages/rg500l-webui/frontend/LICENSE",
                "firmware/packages/rg500l-webui/frontend/NOTICE",
                "firmware/packages/rg500l-webui/frontend/licenses/39WRT-FWA-LICENSE.txt",
                "firmware/packages/rg500l-webui/frontend/src/components/AppIcon.vue",
                "firmware/packages/rg500l-webui/frontend/src/assets/wifi-hanzi.txt",
                "tests/carrier-detail.json", "tests/mobile_view.mjs",
            )
        }
        for name, data in self.expected.items():
            self.put(name, data)

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_reproducible_archive_contains_only_public_sources(self):
        for name in ("private/inputs.py", "work/boot.img", "dist/old.tar.gz",
                     "firmware/.env", "firmware/files/etc/shadow",
                     "firmware/packages/rg500l-modem/files/usr/libexec/rg500l/admin.pass",
                     "firmware/packages/rg500l-webui/frontend/src/assets/symbols.json",
                     "firmware/packages/rg500l-webui/frontend/dist/assets/index.js",
                     "firmware/packages/rg500l-webui/frontend/node_modules/vue/package.json",
                     "out/kernel",
                     "kernel/src/private/device.c", "tests/__pycache__/board.pyc"):
            self.put(name, b"local input\n")
        script = self.root / "firmware/files/lib/upgrade/platform.sh"
        script.chmod(0o755)

        output = self.root / "dist"
        sourcekit.pack(output)
        archive = output / (sourcekit.NAME + "-source.tar.gz")
        with tarfile.open(archive) as packed:
            payload = {}
            for member in packed:
                self.assertTrue(member.isfile())
                with packed.extractfile(member) as stream:
                    payload[member.name] = stream.read()
            self.assertEqual(payload, {f"{sourcekit.NAME}/{name}": data
                                       for name, data in self.expected.items()})
            self.assertEqual(packed.getmember(
                f"{sourcekit.NAME}/firmware/files/lib/upgrade/platform.sh").mode, 0o755)
        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.assertEqual(archive.with_name(archive.name + ".sha256").read_text(),
                         f"{checksum}  {archive.name}\n")
        os.utime(script, (1, 1))
        with self.assertRaises(FileExistsError):
            sourcekit.pack(output)
        second = self.root / "second"
        sourcekit.pack(second)
        self.assertEqual(sourcekit.digest(second / archive.name), checksum)
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), checksum)

    def test_rejects_disguised_input_and_link_to_private_file(self):
        name = "firmware/build.py"
        for data in (b"\x7fELFfake", b"-----BEGIN PRIVATE KEY-----\n"):
            with self.subTest(data=data):
                self.put(name, data)
                with self.assertRaises(ValueError):
                    sourcekit.manifest()

        target = self.put("private/material", b"local input\n")
        link = self.root / name
        link.unlink()
        link.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "unsafe"):
            sourcekit.manifest()
