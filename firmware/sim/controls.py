"""Exercise the approved control scripts with a synthetic GPIO bank on virt."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from firmware import HERE, WORK, dual, ubi, upgrade
from firmware.full import early, inputs
from firmware.sim import native
from kernel.mtk import require


def lights(dt):
    def prop(node, key, kind="s"):
        return subprocess.check_output(["fdtget", "-t", kind, dt, node, key], text=True).strip()

    result = ['testlights { compatible = "gpio-leds";']
    for i, label in enumerate(("sim", "voice", "wifi_mesh", "net_mode",
                               "air_plane", "net_status", "system")):
        if i < 4:
            node = f"/gpio_leds/led{i}"
            controller, offset, invert = map(int, prop(node, "gpios", "u").split())
            require((controller, offset, invert) == (2, (12, 5, 13, 4)[i], 0), "wrong GPIO LED")
        else:
            node = f"/spmi@10026000/mt6330/mt6330-led/Isink{i - 3}"
            require(int(prop(node, "reg", "u")) == i - 3, "wrong PMIC sink ID")
            # Stand-in lines for exercising userspace only. Never use these
            # offsets or the simulated provider in a physical device tree.
            offset = 10 + i
        require(prop(node, "label") == "5g_evb_" + label and
                prop(node, "linux,default-trigger") == "none" and
                prop(node, "default-state") == "off", "wrong LED identity or defaults")
        result.append(f'led{i} {{ label="5g_evb_{label}"; gpios=<&testgpios {offset} 0>; '
                      'default-state="off"; linux,default-trigger="none"; };')
    return result + ["};"]


def overlay(folder, bundle, data, base, *, io=False):
    root = ubi.root_volume(bundle.media)
    with upgrade.memory(ubi.payload(root)) as fd:
        for button in ("reset", "wps"):
            path = "etc/rc.button/" + button
            require(inputs._read(fd, path, 8192) == (HERE / "files" / path).read_bytes(),
                    "unexpected signed button handler")
        if io:
            for path in ("etc/hotplug.d/iface/90-rg-controls", "etc/rg-led-status",
                         "etc/hotplug.d/power_supply/90-rg-controls"):
                require(inputs._read(fd, path, 8192) == (HERE / "files" / path).read_bytes(),
                        "signed root lacks current board control scripts")
    dt = folder / "board.dtb"
    dt.write_bytes(early.resident_tree(data["kernel.sha256"].decode().strip(), root, dual.policy()))
    lines = ["""/dts-v1/;
/plugin/;
&{/} {
    simtest {
        compatible = "gpio-simulator";
        testgpios: bank {
            gpio-controller;
            #gpio-cells = <2>;
            ngpios = <17>;
        };
    };
    testkeys { compatible = "gpio-keys";
    """]
    for i in range(2):
        def values(prop):
            raw = subprocess.check_output(["fdtget", "-t", "u", dt, f"/gpio-keys/button{i}", prop])
            return [int(v) for v in raw.split()]
        gpio, offset, active_low = values("gpios")
        code, = values("linux,code")
        debounce, = values("debounce-interval")
        require((gpio, offset, active_low, code, debounce) ==
                (2, 6 + i, 1, (0x198, 0x211)[i], (5, 10)[i]), "unexpected physical key mapping")
        lines.append(f"""button{i} {{
            gpios = <&testgpios {offset} {active_low}>;
            linux,code = <{code}>;
            linux,input-type = <1>;
            debounce-interval = <{debounce}>;
        }};""")
    lines.append("};")
    if io:
        lines.extend(lights(dt))
    lines.append("};")
    subprocess.run(["dtc", "-q", "-@", "-I", "dts", "-O", "dtb", "-o", folder/"keys.dtbo", "-"],
                   input="\n".join(lines), text=True, check=True)
    output = folder/"virt.dtb"
    subprocess.run(["fdtoverlay", "-i", base, "-o", output, folder/"keys.dtbo"], check=True)
    return output


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    parser.add_argument("pin")
    parser.add_argument("linux", type=Path)
    parser.add_argument("--lights", action="store_true", help="LED class and simulated supply events")
    args = parser.parse_args()
    linux = args.linux.absolute()
    require("CONFIG_GPIO_SIM=y" in (linux/".config").read_text().splitlines(), "need GPIO_SIM")
    bundle, data = native.read_candidate(args.directory.absolute(), args.pin)
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        native.services(Path(name), bundle, data, gpio_linux=linux, io=args.lights)
