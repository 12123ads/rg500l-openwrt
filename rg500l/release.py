"""Build, test, and atomically publish a local SP Flash Tool release directory."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

from . import ROOT, current, editable, layout, sourcekit
from . import firmware as fw
from .rootfs import require

NAME = "RG500L-EU_OpenWrt_23.05.3_AB256_Current"
ARTIFACTS = ROOT / "dist"


def listing(folder):
    result = {}
    for p in sorted(folder.rglob("*")):
        require(not p.is_symlink(), f"unexpected symlink {p}")
        if p.is_file() and p.name != "SHA256SUMS":
            result[p.relative_to(folder).as_posix()] = fw.digest(p)
    return result


def checksums(folder):
    return "".join(f"{digest}  {file}\n" for file, digest in listing(folder).items())


def verify(base, pkg):
    fw.authenticate(base)
    required = set(layout.IMAGES.values()) | {"download_agent/" + name for name in fw.AGENT}
    required |= {layout.SCATTER, "partitions.tsv", "check_layout.py", "README.md", "build.json"}
    require(set(listing(pkg)) == required, 'flash file inventory mismatch')
    require((pkg/"SHA256SUMS").read_text() == checksums(pkg), "SHA256SUMS mismatch")
    info = json.loads((pkg/"build.json").read_text())
    summary = fw.verify_images(base, pkg)
    for key, value in summary.items():
        require(info[key] == value, key)
    if info.get("baseline_checked"):
        current.check_baseline(pkg)
    require(info["ubi_sha256"] == fw.digest(pkg / "root.squashfs"), "rootfs digest")
    require((pkg/"check_layout.py").read_bytes() == Path(layout.__file__).read_bytes(), "PMT checker")
    print(f"PASS: {summary['signed_segments']} signed segments, {summary['download_count']} "
          f"targets, {summary['partition_count']} total partitions, max {summary['max_image_bytes']} B")


def archive(stage, folder, *, timestamps=None):
    zipname = folder.name + ".zip"
    target = stage / zipname
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(folder.rglob("*")):
            if not f.is_file():
                continue
            if timestamps is None:
                z.write(f, f.relative_to(stage))
            else:
                info = zipfile.ZipInfo(f.relative_to(stage).as_posix(), timestamps[f.name])
                info.external_attr = 0o100600 << 16
                z.writestr(info, f.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    with zipfile.ZipFile(target) as z:
        require(z.testzip() is None, "ZIP CRC")
        require(set(z.namelist()) == {p.relative_to(stage).as_posix()
                                      for p in folder.rglob('*') if p.is_file()}, "ZIP contents")
        for f in z.infolist():
            require(f.filename.startswith(folder.name + "/") and ".." not in f.filename,
                    f.filename)
            require(z.read(f.filename) == (stage / f.filename).read_bytes(), "archive mismatch")
    (stage/(zipname + ".sha256")).write_text(f"{fw.digest(target)}  {zipname}\n")


def validate_tools(paths):
    for exe in ["dtc", "fdtget", "mksquashfs", "unsquashfs", "ubinize", "bwrap", "qemu-aarch64", "openssl"]:
        require(shutil.which(exe), "missing " + exe)
    if not paths:
        print("SKIP: no SPFT specified, XML discovery not tested")
    for p in paths:
        require((p/"SPFlashToolV6").is_file(), str(p))


def test(pkg, fs, spft, base):
    env = dict(os.environ, RG_INPUT=str(base), RG_PACKAGE=str(pkg))
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"], check=True, env=env)
    subprocess.run([ROOT/"scripts/smoke.sh", fs], check=True)
    tools = []
    for app in spft:
        for mode in ["firmware-upgrade", "download"]:
            out = subprocess.check_output([ROOT/"scripts/preflight.sh", pkg, app, mode], text=True)
            version = next(s.strip() for s in out.splitlines() if "Flash Tool V6 v" in s)
            print(version, out.strip().splitlines()[-1])
            tools.append({"version": version, "operation": mode, "test": "offline XML and discovery only"})
    return tools


def main():
    os.chdir(ROOT)
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, default=Path(os.environ.get("RG_INPUT", fw.DEFAULT)))
    p.add_argument("--spft", type=Path, action="append", default=[])
    p.add_argument("--custom", type=Path, help="local, editable rootfs text tree")
    p.add_argument("--verify", type=Path)
    args = p.parse_args()
    base = args.input.resolve()
    if args.verify:
        verify(base, args.verify.resolve())
        return
    validate_tools(args.spft)
    ARTIFACTS.mkdir(exist_ok=True)
    fw.WORK.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="build-", dir=fw.WORK) as temp:
        tmp = Path(temp)
        stage = tmp/"release"
        stage.mkdir()
        name = NAME if args.custom is None else NAME.replace("_Current", "_Custom")
        pkg = stage/name
        report = fw.emit(base, pkg, tmp, args.custom)
        if args.custom is not None:
            report["status"] = "Custom offline build; local changes are outside the source archive."
        report["baseline_checked"] = args.custom is None
        report["inventory"] = editable.inventory(tmp/"check", stage/"inventory")
        report.update(fw.verify_images(base, pkg))
        report["spft"] = test(pkg, tmp/"check", args.spft, base)
        sources = sourcekit.manifest()
        report["source_manifest_sha256"] = hashlib.sha256(
            json.dumps(sources, sort_keys=True).encode()).hexdigest()
        report["source_file_count"] = len(sources)
        report["input_files"] = fw.authenticate(base)
        report["da_modified"] = False
        (pkg/"build.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
        shutil.copyfile(ROOT/"docs/FLASH.md", pkg/"README.md")
        shutil.copyfile(Path(layout.__file__), pkg/"check_layout.py")
        (pkg/"SHA256SUMS").write_text(checksums(pkg))
        verify(base, pkg)
        archive(stage, pkg)
        sourcekit.pack(stage, sources)
        shutil.copytree(tmp/"board", stage/"board")
        dest = ARTIFACTS / fw.digest(stage/(name+".zip"))[:16]
        require(not dest.exists(), "release already exists")
        stage.rename(dest)
        print("Release:", dest)
        print((dest/(name+".zip.sha256")).read_text())


if __name__ == "__main__":
    main()
