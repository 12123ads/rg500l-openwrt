"""One bounded boot of the signed native RAM firmware. Default: read-only."""
import argparse
import hashlib
from . import backup, image
from kernel import trial, mtk


def preflight(raw):
    image.verify(raw)
    expected = (image.OUT/"SHA256SUMS").read_text()
    mtk.require(expected==f"{hashlib.sha256(raw).hexdigest()}  {image.BOOT.name}\n",
                "image did not pass QEMU")
    backup.verify()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-boot-a-and-reboot", action="store_true")
    trial.trial_image(image.BOOT, preflight, write=parser.parse_args().write_boot_a_and_reboot)
