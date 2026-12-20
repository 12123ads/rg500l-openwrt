"""Exercise the Linux SPMI core and the actual modem SIM lookup on QEMU virt."""
import argparse
import gzip
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from firmware import TOP, WORK, HERE, ubiprobe
from kernel.mtk import require


def extract(folder):
    port = "drivers/misc/mediatek/eccci/port"
    path = folder / port
    path.mkdir(parents=True)
    shutil.copy(TOP / "kernel/src" / port / "port_rpc.c", path)
    subprocess.run(["patch", "--batch", "-s", "-p1", "--fuzz=0", "-i",
                    HERE / "target/mt6890-eint.patch"], cwd=folder, check=True)
    c = (path / "port_rpc.c").read_text()
    h = (TOP / "kernel/src" / port / "port_rpc.h").read_text()
    members = h[h.index("#define MD_SIM_MAX"):h.index("struct gpio_item {")]
    functions = c[c.index("static struct eint_struct md_eint_struct"):c.index("static int get_eint_attr(")]
    (folder / "rpc-test.h").write_text(members + functions)


def prepare_tree(folder, base):
    def dt(include):
        output = folder / ("board.dtb" if include else "legacy.dtb")
        text = '/include/ "rg500l.dts"\n'
        if include:
            text += '/include/ "modem-eint.dtsi"\n'
        subprocess.run(["dtc", "-q", "-i", TOP/"kernel", "-o", output, "-"], input=text,
                       text=True, check=True)
        return output

    original, board = dt(False), dt(True)
    def read(path, node, prop=None):
        args = ["-t", "u", path, node, prop] if prop else ["-l", path, node]
        return subprocess.check_output(["fdtget", *args], text=True).split()

    overlay = ['/dts-v1/; /plugin/;', '&{/chosen} { rg500l,spmi-test; };', '&{/} {']
    # Rebase the two controller phandles onto the guest GIC and an
    # test EINT node that starts with no associated domain.
    gic, = read(base, "/", "interrupt-parent")
    original_gic, = read(board, "/interrupt-controller", "phandle")
    original_pin, = read(board, "/pinctrl@10005000", "phandle")
    overlay.append('pintest: pin-test { compatible="rg500l,sim-eint"; '
                   'interrupt-controller; #interrupt-cells=<2>; #address-cells=<0>; };')
    for bus, name in (("/spmi@10026000", "lab-m"), ("/spmi_p@10027000", "lab-p")):
        overlay.append(name + ' { compatible = "rg500l,test-bus"; #address-cells=<2>; #size-cells=<0>;')
        prop = "interrupts-extended" if name == "lab-m" else "interrupts"
        args = read(board, bus, prop)
        events = read(board, bus, "irq_event_en")
        names = subprocess.check_output(["fdtget", "-t", "s", board, bus, "interrupt-names"],
                                        text=True).split()
        require(names == (["pmif_irq", "rcs_irq"] if name == "lab-m" else ["pmif_irq"]),
                "wrong interrupt names")
        require(args == read(original, bus, prop) and events == read(original, bus, "irq_event_en"),
                "changed PMIF IRQ data")
        if name == "lab-m":
            require(len(args) == 7 and args[0] == original_gic and args[4] == original_pin,
                    "wrong PMIF interrupt parents")
            args[0], args[4] = gic, "&pintest"
            overlay.append('interrupt-names = "pmif_irq", "rcs_irq";')
        else:
            require(read(board, "/", "interrupt-parent") == [original_gic], "wrong PMIF-P parent")
            overlay.append('interrupt-names = "pmif_irq";')
        overlay.append(prop + ' = <' + ' '.join(args) + '>;')
        overlay.append('irq_event_en = <' + ' '.join(events) + '>;')
        for child in read(board, bus):
            node = bus + "/" + child
            reg = read(board, node, "reg")
            require(reg == read(original, node, "reg"), "SPMI address changed")
            overlay.append(child + ' { compatible="rg500l,test-slave"; reg=<' + ' '.join(reg) + '>; };')
        overlay.append('};')
    overlay.append('rg500l-sim-data {')
    for slot in (1, 2):
        name = f"MD1_SIM{slot}_HOT_PLUG_EINT"
        node = "/rg500l-sim-data/" + name
        overlay.append(name + ' {')
        for prop in ("interrupts", "debounce", "src_pin", "sockettype", "dedicated"):
            new = "mediatek,md-eint" if prop == "interrupts" else prop
            words = read(board, node, new)
            require(words == read(original, "/spmi@10026000/" + name.lower(), prop),
                    "changed modem SIM metadata")
            overlay.append(new + ' = <' + ' '.join(words) + '>;')
        overlay.append('};')
    overlay += ['};', '};']
    require("dvfsrc-helper" not in read(board, "/dvfsrc@10012000"), "unused regulator helper")
    require(read(board,"/dvfsrc@10012000","mediatek,vcore-level")==["2"], "changed Vcore")
    subprocess.run(["dtc", "-q", "-@", "-I", "dts", "-O", "dtb", "-o", folder/"test.dtbo", "-"],
                   input="\n".join(overlay), text=True, check=True)
    subprocess.run(["fdtoverlay", "-i", base, "-o", folder/"test.dtb", folder/"test.dtbo"], check=True)


def run(folder, linux, *, irq=False):
    extract(folder)
    cc, env = ubiprobe.toolchain()
    require("CONFIG_SPMI=y" in (linux / ".config").read_text().splitlines(), "enable SPMI on simulator")
    shutil.copyfile(HERE / "pmif/interrupts.h", folder/"interrupts.h")
    shutil.copyfile(HERE / "sim/spmi.c", folder/"spmi.c")
    (folder / "Makefile").write_text("obj-m := spmi.o\n")
    subprocess.run(["make", "-s", "-C", linux, "M="+str(folder), "modules"], env=env, check=True)
    subprocess.run([cc, "-Os", "-Wall", "-Werror", "-static", HERE/"sim/spmi-init.c", "-o", folder/"init"],
                   env=env, check=True)
    (folder/"list").write_text("dir /dev 755 0 0\nnod /dev/console 600 0 0 c 5 1\n"
                               f"file /init {folder}/init 755 0 0\nfile /spmi.ko {folder}/spmi.ko 400 0 0\n")
    data = subprocess.check_output([linux/"usr/gen_init_cpio", "-t", "0", folder/"list"])
    (folder/"rd").write_bytes(gzip.compress(data, mtime=0))
    local = TOP/"work/qemu/usr"
    cmd = ["qemu-system-aarch64"]
    env = dict(os.environ)
    if (local/"bin/qemu-system-aarch64").exists():
        cmd = [local/"bin/qemu-system-aarch64", "-L", local/"share/qemu"]
        env["LD_LIBRARY_PATH"] = str(local/"lib")
    cmd += ["-no-user-config", "-nodefaults", "-no-reboot", "-nographic", "-nic", "none",
            "-monitor", "none", "-serial", "stdio", "-cpu", "cortex-a55", "-m", "768",
            "-kernel", linux/"arch/arm64/boot/Image", "-initrd", folder/"rd",
            "-append", "console=ttyAMA0 panic=1 loglevel=6"]
    base = folder/"base.dtb"
    machine = "virt,gic-version=3"
    subprocess.run([*cmd, "-machine", machine + ",dumpdtb=" + str(base)], env=env, check=True, timeout=15)
    prepare_tree(folder, base)
    if irq:
        subprocess.run(["fdtput", folder/"test.dtb", "/chosen", "rg500l,irq-delivery"],
                       check=True, timeout=5)
    out = subprocess.check_output([*cmd, "-machine", machine, "-dtb", folder/"test.dtb"],
                                  env=env, stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT, timeout=45)
    require(b"RG-SPMI-PASS" in out and b"does not have 'reg'" not in out and
            b"Kernel panic" not in out and b"WARNING:" not in out, out[-1400:].decode(errors="replace"))
    marker = b"RG-IRQ-PASS SPI220=1 SPI221=1 EINT216=1 restored=1"
    require(out.count(marker) == int(irq), "missing or unexpected virtual IRQ evidence")
    if irq:
        print(marker.decode())
    print(next(line.decode() for line in out.splitlines() if b"RG-SPMI-PASS" in line))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("linux", type=Path)
    parser.add_argument("--irq", action="store_true", help="deliver events inside the virtual GIC and IRQ_SIM")
    args = parser.parse_args()
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        run(Path(name), args.linux.absolute(), irq=args.irq)
