"""Wrap a signed AB256 v2 OTA as the standard OpenWrt sysupgrade container.

The container is what the stock /sbin/sysupgrade and the LuCI flash page hand
to platform.sh: one ``sysupgrade-<DEVICE_NAME>/`` tar directory holding
``CONTROL`` and the signed OTA, followed by the fwtool metadata trailer that
validate_firmware_image (fwtool.sh) checks for the device match. Signatures stay
inside the OTA (usign manifest, MTK boot and root pairs); no second trust chain
is introduced, so CONFIG_SIGN_FIRMWARE/ucert is deliberately not used.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

from kernel.mtk import require
from . import WORK, abrelease, fullimage, upgrade

BOARD = "quectel_rg500l-eu"           # DEVICE_NAME in target/mt6890.mk
DEVICE = "cyber,rg500l-eu-aa"         # SUPPORTED_DEVICES / /tmp/sysinfo/board_name
PREFIX = f"sysupgrade-{BOARD}"
CONTROL = f"BOARD={BOARD}\n".encode()
MEMBER = "ab256.ota"
MEMBERS = (PREFIX, PREFIX + "/CONTROL", PREFIX + "/" + MEMBER)
METADATA_LIMIT = 30 * 1024            # fwtool METADATA_MAXLEN
CONTAINER_LIMIT = abrelease.OTA_LIMIT + METADATA_LIMIT + 4096


def metadata(revision):
    """The metadata_json object of include/image-commands.mk, compat_version 1.0."""
    require(isinstance(revision, str) and revision, "missing revision")
    return dict(metadata_version="1.1", compat_version="1.0",
                supported_devices=[DEVICE],
                version=dict(dist="OpenWrt", version="SNAPSHOT", revision=revision,
                             target=upgrade.TARGET, board=BOARD))


def revision():
    """The OpenWrt revision written by firmware/board.sh for this tree."""
    value = (WORK / "openwrt/version").read_text().strip()
    require(value == upgrade.VERSION, "wrong tree revision")
    return value


def container(ota):
    """Canonical USTAR directory followed by two zero blocks.

    Header fields follow tarfile's USTAR defaults (uid/gid/mtime 0, mode 0644)
    like every other member this project writes, so read_member parses them.
    """
    require(type(ota) is bytes and 0 < len(ota) <= abrelease.OTA_LIMIT, "OTA size")
    out = io.BytesIO()
    info = tarfile.TarInfo(PREFIX)
    info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o755, 0
    out.write(info.tobuf(tarfile.USTAR_FORMAT))
    upgrade.write_member(out, PREFIX + "/CONTROL", CONTROL, len(CONTROL))
    upgrade.write_member(out, PREFIX + "/" + MEMBER, ota, abrelease.OTA_LIMIT)
    out.write(bytes(1024))
    return out.getvalue()


def split_container(data):
    """Return (tar_bytes, metadata_json) exactly as fwtool -T / -i would.

    fullimage.split already validates the FWx0 trailer CRC and removes the
    trailer and the zeroed fwimage_header in front of the metadata."""
    require(type(data) is bytes and 1024 < len(data) <= CONTAINER_LIMIT, "container size")
    return fullimage.split(data, 1)


def verify_container(data):
    """Check container structure and metadata; inner signatures are checked by abrelease."""
    tar_bytes, meta = split_container(data)
    # nand_verify_tar_file: the whole tar stream must be readable, nothing else.
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tar:
        members = tar.getmembers()
        require(tuple(m.name for m in members) == MEMBERS, "unexpected sysupgrade tar members")
        require(members[0].isdir() and all(m.isfile() for m in members[1:]),
                "unexpected sysupgrade member type")
        require(members[1].size == len(CONTROL) and 0 < members[2].size <= abrelease.OTA_LIMIT,
                "invalid sysupgrade member size")
        require(tar.extractfile(PREFIX + "/CONTROL").read() == CONTROL, "wrong CONTROL board")
        ota = tar.extractfile(PREFIX + "/" + MEMBER).read()
    require(0 < len(ota) <= abrelease.OTA_LIMIT, "OTA member size")
    record = json.loads(meta.decode("ascii"))
    require(isinstance(record, dict) and record.get("metadata_version") == "1.1" and
            record.get("compat_version") == "1.0" and record.get("supported_devices") == [DEVICE],
            "incompatible sysupgrade metadata")
    version = record.get("version")
    require(isinstance(version, dict) and version.get("target") == upgrade.TARGET and
            version.get("board") == BOARD, "wrong sysupgrade target")
    return ota


def verify(path):
    """Check container structure and metadata; return inner OTA for signature verification."""
    return verify_container(upgrade.read(Path(path).absolute(), CONTAINER_LIMIT))


def _fwtool(args):
    result = subprocess.run([upgrade.HOST / "fwtool", *args], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=30,
                            env=dict(os.environ, LC_ALL="C"))
    require(result.returncode == 0, "fwtool: " + result.stderr.decode(errors="replace"))
    return result.stdout


def wrap(ota_path, output):
    """Append the fwtool metadata to the container around a signed v2 OTA.

    The OTA bytes are not re-verified here; abrelease authenticate/verify own
    that. Only the standard trailer is produced, with the real host fwtool.
    """
    source = Path(ota_path).absolute()
    ota = upgrade.read(source, abrelease.OTA_LIMIT)
    meta = (json.dumps(metadata(revision()), sort_keys=True, separators=(",", ":")) + "\n").encode()
    require(len(meta) <= METADATA_LIMIT, "metadata overflow")
    parent = upgrade.directory(Path(output).absolute().parent)
    dest = Path(output).absolute()
    require(dest != source, "output equals input")
    require(not os.path.lexists(dest), "output exists")
    with tempfile.TemporaryDirectory(dir=parent) as name:
        stage = Path(name) / "sysupgrade.bin"
        info = Path(name) / "metadata.json"
        stage.write_bytes(container(ota))
        info.write_bytes(meta)
        # fwtool -I <file> appends <file> plus the FWx0 info trailer and hashes
        # the complete image, exactly as Build/append-metadata does.
        _fwtool(["-I", str(info), str(stage)])
        data = upgrade.read(stage, CONTAINER_LIMIT)
        verify_container(data)
        # Prove the real extractor agrees before publishing.
        require(_fwtool(["-q", "-i", "/dev/stdout", str(stage)]) == meta,
                "fwtool metadata round trip")
        with dest.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(data)
    return hashlib.sha256(data).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("wrap", allow_abbrev=False)
    create.add_argument("ota", type=Path)
    create.add_argument("output", type=Path)
    check = sub.add_parser("verify", allow_abbrev=False)
    check.add_argument("container", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "wrap":
            print("SYSUPGRADE_SHA256=" + wrap(args.ota, args.output))
        else:
            print("PASS sysupgrade container", len(verify_container(
                upgrade.read(Path(args.container).absolute(), CONTAINER_LIMIT))))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit(f"REJECT: {error}") from None


if __name__ == "__main__":
    main()
