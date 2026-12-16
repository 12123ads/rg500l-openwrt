"""Build opt-in PMIF, SoC and WFI modules against a complete model kernel, offline."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from firmware import HERE, WORK, fullimage, image, upgrade
from firmware.full import cache, install
from kernel import sourcekit
from kernel.mtk import require


# The LAN repair build predates THERMAL, CPU_IDLE and SPMI. Only compile
# explicitly queried diagnostic interfaces for that precise kernel.
LEGACY_KERNEL = "5fc23df681c03aa2cb6fe0e3466393c5c32b6906e34ee0f6d9ef4f4c2cb7e33b"
SOC = ("rg500l-soc.ko", "CPUFreq/LVTS read-only diagnostics")


def build(folder, *, adc_once=False):
    linux = upgrade.directory(folder / "model-linux")
    native = linux / "arch/arm64/boot/Image"
    signature = sourcekit.digest(native)
    options = set(image.image_config(upgrade.read(native, 64 << 20)))
    require({"CONFIG_MODULES=y", "CONFIG_SPMI=y", "CONFIG_RTC_CLASS=y",
             "CONFIG_COMMON_CLK_MT6890=y", "CONFIG_THERMAL=y", "CONFIG_FW_LOADER=y", "CONFIG_IIO=y",
             "CONFIG_CPU_IDLE=y", "CONFIG_SYSFS=y"} <= options
            and not {"CONFIG_RTC_HCTOSYS=y", "CONFIG_RTC_SYSTOHC=y",
                     "CONFIG_SPMI_MTK_PMIF=y", "CONFIG_SPMI_MTK_PMIF=m",
                     "CONFIG_ARM_PSCI_CPUIDLE=y", "CONFIG_ARM_PSCI_CPUIDLE=m",
                     "CONFIG_ARM_MEDIATEK_CPUFREQ_HW=y",
                     "CONFIG_ARM_MEDIATEK_CPUFREQ_HW=m"} & options, "incompatible model kernel")
    _compile(linux, folder / "src/work/firmware/openwrt/staging_dir", signature,
             legacy=False, adc_once=adc_once)


def legacy_build(linux, *, adc_once=False):
    linux = upgrade.directory(linux.absolute())
    native = linux / "arch/arm64/boot/Image"
    require(sourcekit.digest(native) == LEGACY_KERNEL, "expected exact LAN repair kernel")
    require((linux / ".config").read_text().splitlines() ==
            image.image_config(upgrade.read(native, 64 << 20)), "legacy kernel configuration changed")
    _compile(linux, image.TREE / "staging_dir", LEGACY_KERNEL, legacy=True, adc_once=adc_once)


def _compile(linux, staging, signature, *, legacy, adc_once):
    native = linux / "arch/arm64/boot/Image"
    require((linux / "Module.symvers").stat().st_size > 0 and
            sourcekit.digest(native) == signature, "incomplete kernel output")
    compiler, = staging.glob("toolchain-aarch64_*/bin/aarch64-openwrt-linux-gcc")
    env = dict(PATH=str(staging / "host/bin") + ":" + os.environ["PATH"], ARCH="arm64",
               CROSS_COMPILE=str(compiler)[:-3], STAGING_DIR=str(staging / install.TARGET), LC_ALL="C")
    sources = ["Makefile", "board.h", "rg500l-soc.c", "soc.h", "rg500l-pmif.c", "snapshot.h"]
    targets = [SOC, ("rg500l-pmif.ko", "PMIF/MT6330 read-only diagnostics")]
    if adc_once:
        sources.append("once.h")
        targets = [("rg500l-adc-once.ko", "one-shot MT6330 ADC sampler")]
    elif not legacy:
        sources.append("rg500l-idle.c")
        targets.append(("rg500l-idle.ko", "WFI residency accounting"))
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        temp = Path(tmp)
        env["TMPDIR"] = tmp
        for name in sources:
            shutil.copyfile(HERE / "pmif" / name, temp / name)
        (temp / "identity.h").write_text(f'#define RG_KERNEL_SHA256 "{signature}"\n'
                                           f'#define RG_RELEASE_EPOCH {fullimage.EPOCH}LL\n')
        subprocess.run(["make", "-s", "-C", linux, f"M={temp}", "W=1", "KCFLAGS=-Werror",
                        f"RG_LEGACY={int(legacy)}", f"RG_ADC_ONCE={int(adc_once)}", "modules"],
                       check=True, env=env)
        modules = {}
        for name, purpose in targets:
            data = upgrade.read(temp / name, 8 << 20)
            label = f"description=RG500L-EU AA {purpose}\0".encode()
            require(data.startswith(b"\x7fELF\x02\x01") and data[18:20] == b"\xb7\x00"
                    and signature.encode() in data and b"vermagic=6.18.67 " in data
                    and label in data and b"alias=of:" not in data, "wrong module identity or ABI")
            require((b"adc_once_store\0" in data) == adc_once, "unexpected ADC trigger mode")
            modules[name] = data
        require(sourcekit.digest(native) == signature, "kernel changed during build")
        output = cache.secure(cache.secure(WORK / "pmif-lab") / signature)
        for name, data in modules.items():
            target = output / name
            install.put(target, data, 0o600)
            print("PASS: diagnostic only, not loaded:", target.relative_to(WORK))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--legacy-kernel", type=Path, help="build LAN repair SoC and PMIF diagnostics only")
    parser.add_argument("--adc-once", action="store_true",
                        help="build the separate manual ADC conversion sampler, never load it")
    args = parser.parse_args()
    try:
        if args.legacy_kernel:
            legacy_build(args.legacy_kernel, adc_once=args.adc_once)
        else:
            with cache.locked() as folder:
                build(folder, adc_once=args.adc_once)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
