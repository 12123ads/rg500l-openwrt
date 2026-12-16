"""Build and check the authenticated RG500L panel in the OpenWrt overlay."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from kernel import sourcekit
from kernel.mtk import require
from . import HERE, WORK, upgrade
from .full import install as full
from .prepare import TREE

WEB = HERE / "webui"
INDEX = Path("www/index.html")
TEMPLATE = Path("usr/share/ucode/luci/template/rg500l/panel.ut")
RESOURCES = Path("www/luci-static/resources")
PANEL = RESOURCES / "rg500l-panel"
IMAGE = "node:22.14.0-bookworm-slim"
LIMIT = 4 << 20


def packages(tree):
    config = upgrade.read(tree / ".config", LIMIT).decode().splitlines()
    for name in ("luci-ssl", "luci-app-rg500l"):
        require(f"CONFIG_PACKAGE_{name}=y" in config, f"missing package: {name}")


def full_profile(root, profile):
    require(profile in ("", "sim", "aonly"), "unknown RG_FULL_PROFILE")
    if profile:
        for target, source in full.HOOKS.items():
            require(upgrade.read(root / target, LIMIT) == (full.FULL / source).read_bytes(),
                    f"missing full upgrade hook: {target}")
    return bool(profile)


def names(directory):
    return {p.name for p in upgrade.directory(directory).iterdir()}


def assets(folder, js, css):
    require(isinstance(js, str) and re.fullmatch(r"assets/main-[\w-]+\.js", js)
            and isinstance(css, str) and re.fullmatch(r"assets/[\w-]+-[\w-]+\.css", css),
            "expected local hashed panel JS and CSS")
    require(names(folder / "assets") == {Path(js).name, Path(css).name}, "unexpected panel assets")
    result = {}
    for path in (js, css):
        data = upgrade.read(folder / path, LIMIT)
        text = data.decode()
        require(not re.search(r"39wrt|/api/|/home/|/mnt/|/build/|@PANEL_|sourceMappingURL", text, re.I),
                "unexpected panel content")
        # The entry is self-contained. Vue includes namespace URIs for SVG and MathML.
        require((path != css or not re.search(r"@import|url\(", text, re.I))
                and not re.search(r"""\b(?:import|fetch)\s*\(\s*['"]|\bfrom\s*['"]""", text)
                and not re.search(r"""['"](?:https?:)?//(?!www\.w3\.org/|vuejs\.org/)""", text),
                "external panel reference")
        result[path] = data
    return result


def render(js, css, enabled):
    text = upgrade.read(WEB / "panel.ut", LIMIT).decode()
    for key, value in (("JS", js), ("CSS", css), ("FULL", "true" if enabled else "false")):
        token = f"@PANEL_{key}@"
        require(text.count(token) == 1, token)
        text = text.replace(token, value)
    require("@PANEL_" not in text, "unresolved panel template")
    return text.encode()


def installed(root, enabled=None):
    folder = root / PANEL
    require(names(folder) == {"assets", "LICENSE"}, "unrelated panel files")
    files = names(folder / "assets")
    js, = [f"assets/{f}" for f in files if f.endswith(".js")]
    css, = [f"assets/{f}" for f in files if f.endswith(".css")]
    data = assets(folder, js, css)
    data["LICENSE"] = upgrade.read(folder / "LICENSE", LIMIT)
    require(data["LICENSE"] == upgrade.read(WEB / "LICENSE", LIMIT), "panel license changed")
    template = upgrade.read(root / TEMPLATE, LIMIT)
    choices = (False, True) if enabled is None else (enabled,)
    require(any(template == render(js, css, flag) for flag in choices), "unexpected panel template")
    require(upgrade.read(root / INDEX, LIMIT) == upgrade.read(WEB / "index.html", LIMIT),
            "unexpected root page")
    return data


def install(tree: Path, output: Path, profile: str) -> None:
    root = upgrade.directory(tree / "files")
    enabled = full_profile(root, profile)
    require(names(output) == {"assets", ".vite"} and names(output / ".vite") == {"manifest.json"},
            "unexpected Vite output")
    manifest = json.loads(upgrade.read(output / ".vite/manifest.json", LIMIT))
    require(isinstance(manifest, dict) and set(manifest) == {"src/main.ts"}, "unexpected Vite entries")
    entry = manifest["src/main.ts"]
    require(isinstance(entry, dict) and entry.get("isEntry") is True
            and set(entry) <= {"file", "src", "name", "isEntry", "css"}
            and entry.get("src", "src/main.ts") == "src/main.ts"
            and isinstance(entry.get("css"), list) and len(entry["css"]) == 1, "invalid panel entry")
    js, css = entry.get("file"), entry["css"][0]
    data = assets(output, js, css)
    data["LICENSE"] = upgrade.read(WEB / "LICENSE", LIMIT)
    paths = (PANEL, TEMPLATE, INDEX)
    for path in paths:
        dest = root / path
        require(not dest.is_symlink() and dest.resolve() == dest, "unsafe panel destination")
    if any((root / path).exists() for path in paths):
        installed(root)

    with tempfile.TemporaryDirectory(dir=upgrade.directory(WORK)) as tmp:
        stage = Path(tmp)
        for path, content in data.items():
            full.put(stage / PANEL / path, content)
        full.put(stage / TEMPLATE, render(js, css, enabled))
        full.put(stage / INDEX, upgrade.read(WEB / "index.html", LIMIT))
        installed(stage, enabled)
        for path in paths:
            parent = root
            for part in path.parent.parts:
                parent /= part
                if not parent.exists():
                    parent.mkdir()
                    parent.chmod(0o755)
                upgrade.directory(parent)
        for directory in (stage / PANEL, stage / PANEL / "assets"):
            directory.chmod(0o755)
        if (root / PANEL).exists():
            (root / PANEL).rename(stage / "previous")
        for path in paths:
            (stage / path).replace(root / path)


def npm(folder):
    env = dict(PATH=os.environ["PATH"], HOME=str(folder), TMPDIR=str(folder),
               npm_config_cache=str(WORK / ".npm-cache"), npm_config_userconfig="/dev/null",
               npm_config_globalconfig=str(folder / "global.npmrc"))
    commands = [["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
                ["npm", "run", "build"]]
    if shutil.which("node") and shutil.which("npm"):
        version = subprocess.check_output(["node", "-p", "process.versions.node"], env=env, text=True)
        if tuple(map(int, version.strip().split("."))) >= (22, 12, 0):
            cache = WORK / ".npm-cache"
            cache.mkdir(exist_ok=True)
            upgrade.directory(cache)
            for cmd in commands:
                subprocess.run(cmd, cwd=folder, env=env, check=True)
            return
    docker = ["sudo", "docker"]
    existing = subprocess.check_output(docker + ["image", "ls", "-q", IMAGE]).strip()
    try:
        for cmd in commands:
            subprocess.run(docker + ["run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
                           "-e", "HOME=/build", "-e", "npm_config_cache=/build/.npm-cache",
                           "-v", f"{folder}:/build", "-w", "/build", IMAGE, *cmd], check=True)
    finally:
        if not existing and subprocess.check_output(docker + ["image", "ls", "-q", IMAGE]).strip():
            subprocess.run(docker + ["image", "rm", IMAGE], check=True)


def build(tree: Path, profile: str) -> None:
    packages(tree)
    full_profile(upgrade.directory(tree / "files"), profile)
    with tempfile.TemporaryDirectory(dir=upgrade.directory(WORK)) as tmp:
        folder = Path(tmp)
        for name in sourcekit.TOP:
            if not name.startswith("firmware/webui/"):
                continue
            relative = Path(name).relative_to("firmware/webui")
            require(".." not in relative.parts and not relative.is_absolute(), "invalid panel source")
            full.put(folder / relative, upgrade.read(WEB / relative, LIMIT))
        npm(folder)
        install(tree, folder / "htdocs", profile)


def check(tree: Path) -> None:
    packages(tree)
    overlay = upgrade.directory(tree / "files")
    root = upgrade.directory(tree / "build_dir" / full.TARGET / "root-mediatek")
    profile = os.environ.get("RG_FULL_PROFILE", "")
    enabled = full_profile(overlay, profile)
    full_profile(root, profile)
    require(installed(root, enabled) == installed(overlay, enabled), "panel assets differ")
    menu = json.loads(upgrade.read(root / full.MENU, LIMIT))
    require(menu.get("admin/rg500l") == {
        "action": {"type": "template", "path": "rg500l/panel"},
        "depends": {"acl": ["rg500l"]}, "firstchild_ineligible": True
    } and "admin/network/rg500l" in menu, "panel route missing")
    for name in ("rg500l/link.js", "view/rg500l/status.js"):
        upgrade.read(root / RESOURCES / name, LIMIT)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    if parser.parse_args().check:
        check(TREE)
    else:
        build(TREE, os.environ.get("RG_FULL_PROFILE", ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
