"""Offline PMIF, SoC and WFI modules for an explicitly selected kernel tree."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from firmware import HERE, WORK, fullimage, image, mtdpolicy, ubiprobe, upgrade
from firmware.full import install
from kernel import sourcekit
from kernel.mtk import require


SOC = ("rg500l-soc.ko", "CPUFreq/LVTS read-only diagnostics")


def build(linux, *, adc_once=False, lvts=False, demand=False, lab=None):
    require(sum((adc_once, lvts, demand)) <= 1, "select one measurement driver")
    linux = upgrade.directory(linux.absolute())
    native = linux / "arch/arm64/boot/Image"
    signature = sourcekit.digest(native)
    data = upgrade.read(native, 64 << 20)
    require(ubiprobe.RESIDENT_ENABLED in data and ubiprobe.ENABLED not in data,
            "expected a resident kernel")
    config = image.image_config(data)
    require((linux / ".config").read_text().splitlines() == config,
            "resident kernel configuration changed")
    options = set(config)
    require({"CONFIG_MODULES=y", "CONFIG_SPMI=y", "CONFIG_RTC_CLASS=y",
             "CONFIG_COMMON_CLK_MT6890=y", "CONFIG_THERMAL=y", "CONFIG_FW_LOADER=y", "CONFIG_IIO=y",
             "CONFIG_CPU_IDLE=y", "CONFIG_SYSFS=y"} <= options
            and not {"CONFIG_RTC_HCTOSYS=y", "CONFIG_RTC_SYSTOHC=y",
                     "CONFIG_SPMI_MTK_PMIF=y", "CONFIG_SPMI_MTK_PMIF=m",
                     "CONFIG_ARM_PSCI_CPUIDLE=y", "CONFIG_ARM_PSCI_CPUIDLE=m",
                     "CONFIG_ARM_MEDIATEK_CPUFREQ_HW=y",
                     "CONFIG_ARM_MEDIATEK_CPUFREQ_HW=m"} & options, "incompatible model kernel")
    staging = image.TREE / "staging_dir"
    require((linux / "Module.symvers").stat().st_size > 0, "incomplete kernel output")
    compiler, = staging.glob("toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc")
    env = dict(PATH=str(staging / "host/bin") + ":" + os.environ["PATH"], ARCH="arm64",
               CROSS_COMPILE=str(compiler)[:-3], STAGING_DIR=str(staging / install.TARGET), LC_ALL="C")
    sources = ["Makefile", "interrupts.h", "board.h", "rg500l-soc.c", "soc.h", "rg500l-pmif.c", "snapshot.h"]
    targets = [SOC, ("rg500l-pmif.ko", "PMIF/MT6330 read-only diagnostics")]
    if lvts:
        sources.append("lvts-v5.h")
        targets = [("rg500l-lvts.ko", "manual LVTS v5 measurement")]
    elif demand:
        sources.append("once.h")
        targets = [("rg500l-adc-demand.ko", "on-demand MT6330 ADC telemetry")]
    elif adc_once:
        sources.append("once.h")
        targets = [("rg500l-adc-once.ko", "one-shot MT6330 ADC sampler")]
    else:
        sources.extend(["rg500l-idle.c", "rg500l-ntc.c", "ntc.h", "rg500l-freq.c", "frequency.h"])
        targets.append(("rg500l-freq.ko", "shared CPUFreq with LVTS limit"))
        targets.append(("rg500l-ntc.ko", "TIA read-only diagnostics"))
        targets.append(("rg500l-idle.ko", "WFI residency accounting"))
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        temp = Path(tmp)
        env["TMPDIR"] = tmp
        for name in sources:
            shutil.copyfile(HERE / "pmif" / name, temp / name)
        (temp / "identity.h").write_text(f'#define RG_KERNEL_SHA256 "{signature}"\n'
                                        f'#define RG_RELEASE_EPOCH {fullimage.EPOCH}LL\n')
        subprocess.run(["make", "-s", "-C", linux, f"M={temp}", "W=1", "KCFLAGS=-Werror",
                        f"RG_ADC_ONCE={int(adc_once)}", f"RG_LVTS_V5={int(lvts)}",
                        f"RG_ADC_DEMAND={int(demand)}", "modules"],
                       check=True, env=env)
        modules = {}
        for name, purpose in targets:
            data = upgrade.read(temp / name, 8 << 20)
            label = f"description=RG500L-EU AA {purpose}\0".encode()
            require(data.startswith(b"\x7fELF\x02\x01") and data[18:20] == b"\xb7\x00"
                    and signature.encode() in data and b"vermagic=6.18.67 " in data
                    and label in data and b"alias=of:" not in data, "wrong module identity or ABI")
            require((b"adc_once_store\0" in data) == adc_once, "unexpected ADC trigger mode")
            require((b"parmtype=measure:bool" in data) == lvts, "unexpected LVTS control")
            require((b"parmtype=sample:bool" in data) == demand, "unexpected demand ADC")
            require((b"parmtype=activate:bool" in data) == (name == "rg500l-freq.ko"),
                    "unexpected frequency controls")
            modules[name] = data
        require(sourcekit.digest(native) == signature, "kernel changed during build")
        if lab is None:
            lab = WORK / "pmif-lab"
            lab.mkdir(mode=0o700, exist_ok=True)
        output = mtdpolicy.private_dir(lab) / signature
        output.mkdir(mode=0o700, exist_ok=True)
        mtdpolicy.private_dir(output)
        for name, data in modules.items():
            target = output / name
            install.put(target, data, 0o600)
            print("PASS: diagnostic only, not loaded:", name)


def observe(linux, output):
    """Stage the matched diagnostics as a private, manually installed set."""
    require(not os.path.lexists(output), "expected a new output directory")
    parent = mtdpolicy.private_dir(output.parent)
    signature = sourcekit.digest(linux / "arch/arm64/boot/Image")
    # Do not overwrite a previously qualified module set for this kernel.
    with tempfile.TemporaryDirectory(dir=parent) as folder:
        build(linux, lab=Path(folder))
        build(linux, lvts=True, lab=Path(folder))
        build(linux, demand=True, lab=Path(folder))
        lab = mtdpolicy.private_dir(Path(folder) / signature)
        stage = Path(folder) / "observe"
        stage.mkdir(mode=0o700)
        batch = {"kernel.sha256": (signature+"\n").encode()}
        for name in ("adc-demand", "ntc", "lvts", "idle", "freq"):
            filename = f"rg500l-{name}.ko"
            data = upgrade.read(lab / filename, 8 << 20)
            require(signature.encode() in data and b"adc_once_store\0" not in data,
                    "wrong sensor module")
            batch[filename] = data
        for name, data in batch.items():
            install.put(stage/name, data, 0o600)
        manifest = "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n"
                           for name, data in sorted(batch.items()))
        install.put(stage/"SHA256SUMS", manifest.encode(), 0o600)
        for name in ("observe.init", "clock.init"):
            script = upgrade.read(HERE / "pmif" / name, 8192)
            subprocess.run(["sh", "-n"], input=script, check=True)
            install.put(stage/name, script, 0o700)
        require(not os.path.lexists(output) and
                sourcekit.digest(linux / "arch/arm64/boot/Image") == signature, "input changed")
        stage.rename(output)


def observe_candidate(directory, pin, package, output):
    """Recover the exact signed A kernel for the private telemetry build."""
    from firmware import dual, ubi
    from firmware.sim.native import read_candidate

    require(not os.path.lexists(output), "expected a new output directory")
    parent = mtdpolicy.private_dir(output.parent)
    bundle, data = read_candidate(directory, pin)
    baseline, _, _ = dual.components(package)
    volume = ubi.root_volume(bundle.media)
    with tempfile.TemporaryDirectory(dir=parent) as name:
        folder = Path(name)
        rd = dual.initramfs(folder, ubi.payload(volume), volume, clean=True)
        rebuilt = ubiprobe.link_kernel(folder, rd, policy=dual.policy(), model_kernel=baseline,
                                        dev_usb=data["dev_usb"])
        require((fullimage.sha(rebuilt) + "\n").encode() == data["kernel.sha256"],
                "rebuilt kernel differs from signed A")
        # Building Image refreshes vmlinux.symvers only. Rebuild the
        # modules here to replace any inherited, incompatible Module.symvers.
        linux = folder / "linux"
        (linux / "Module.symvers").unlink(missing_ok=True)
        _, env = ubiprobe.toolchain()
        subprocess.run(["make", "-j" + os.environ.get("JOBS", "8"), "modules"],
                       cwd=linux, env=env, check=True)
        require((fullimage.sha((linux / "arch/arm64/boot/Image").read_bytes()) + "\n").encode()
                == data["kernel.sha256"], "kernel changed during module build")
        observe(linux, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--kernel", type=Path, help="complete resident kernel tree")
    source.add_argument("--candidate", nargs=3, metavar=("A", "PIN", "V6_PACKAGE"),
                        help="rebuild the signed model 7 A kernel for --observe")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--observe", type=Path, help="stage a matched telemetry set in a new directory")
    mode.add_argument("--lvts", action="store_true", help="build the separate LVTS v5 measurement driver")
    mode.add_argument("--adc-once", action="store_true",
                        help="build the separate manual ADC conversion sampler, never load it")
    args = parser.parse_args()
    try:
        if args.candidate:
            if not args.observe:
                parser.error("--candidate requires --observe")
            directory, pin, package = args.candidate
            observe_candidate(Path(directory).absolute(), pin, Path(package).absolute(),
                              args.observe.absolute())
        elif args.observe:
            observe(args.kernel.absolute(), args.observe.absolute())
        else:
            build(args.kernel, adc_once=args.adc_once, lvts=args.lvts)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
