"""Recover editable, fixed-offset AArch64 assembly for the MT6890 vendor code.

Only the executable ranges are assembled. The checked inputs supply ELF headers,
relocations, constants, archive indices and other data. Never load guest code.
"""
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile

from . import ROOT
from .rootfs import require
from .userspace import PROGRAMS

SOURCES = ROOT / "private/mt6890-src"
INCLUDE = ROOT / "port/mt6890"
CHUNK = 256 * 1024
IMAGE = "Linux-5.15.150/Image"
SGMII = 0x4879d4
ROW = re.compile(r"^\s*([0-9a-f]+):\s+([0-9a-f]{8})\s+(.+)$", re.M)
TARGET = re.compile(r"(?<![#\w])0x([0-9a-f]+)$")
BRANCH = {"b", "bl", "cbz", "cbnz", "tbz", "tbnz", "adr", "ldr", "ldrsw", "prfm"}


def kernel_ranges(data):
    # CONFIG_KALLSYMS_UNCOMPRESSED + CONFIG_KALLSYMS_BASE_RELATIVE.
    cursor = data.index(b"\x0ftgic_handle_irq\x07T_stext")
    count, = struct.unpack_from("<Q", data, cursor - 8)
    require(count == 49075, "unexpected kallsyms")
    offsets = struct.unpack_from(f"<{count}I", data, cursor - 16 - ((count+1)//2)*8)
    labels, symbols = {}, {}
    for offset in offsets:
        n = data[cursor]
        name = data[cursor+2:cursor+1+n].decode("ascii")
        cursor += n + 1
        addr = 0x10000 + offset
        labels.setdefault(addr, []).append(name)
        symbols[name] = addr
    require(symbols["mtk_sgmii_setup_mode_an"]+0x94 == SGMII, "unexpected SGMII symbol")
    return [(0, 8, "head"), (symbols["_stext"], symbols["_etext"], "text"),
            (symbols["_sinittext"], symbols["_einittext"], "init")], labels


def elf_ranges(data, origin=0):
    require(data[:6] == b"\x7fELF\x02\x01" and data[18:20] == b"\xb7\0", "expected AArch64 ELF")
    ph, sh = struct.unpack_from("<QQ", data, 32)
    ps, pn, ss, sn, idx = struct.unpack_from("<5H", data, 54)
    if not sh:
        # Two stripped modem helpers lack section tables. Their executable
        # PT_LOAD contains literal data as well as code. Keep the header intact.
        for i in range(pn):
            typ, flags, start, _, _, size = struct.unpack_from("<IIQQQQ", data, ph + i*ps)
            if typ == 1 and flags & 1:
                first = max(start, ph + ps*pn)
                yield origin+first, origin+start+size, "PT_LOAD_X"
        return
    strings, = struct.unpack_from("<Q", data, sh+idx*ss+24)
    for i in range(sn):
        name, typ, flags, _, start, size = struct.unpack_from("<IIQQQQ", data, sh+i*ss)
        if flags & 4 and typ != 8 and size >= 4:
            off = strings + name
            yield origin+start, origin+start+size, data[off:data.index(b"\0", off)].decode()


def archive_ranges(data):
    require(data.startswith(b"!<arch>\n"), "libre.a format")
    pos = 8
    while pos < len(data):
        name = data[pos:pos+16].decode().strip()
        length = int(data[pos+48:pos+58])
        pos += 60
        if name not in ("/", "//"):
            for a, b, section in elf_ranges(data[pos:pos+length], pos):
                yield a, b, name + section
        pos += length + length%2
    require(pos == len(data), "libre.a length")


def instruction(pc, word, description):
    asm = description.partition("//")[0].strip()
    op = asm.split()[0]
    if op.startswith(".") or op == "adrp":
        return f".inst 0x{word} // {asm}"
    if op in BRANCH or op.startswith("b."):
        target = TARGET.search(asm)
        if target:
            delta = int(target[1], 16) - pc
            if delta >= 1 << 63:
                delta -= 1 << 64
            asm = asm[:target.start()] + f".{delta:+d}"
    return asm


def disassemble(prefix, blob, offsets, symbols):
    raw = subprocess.check_output([prefix+"objdump", "-Dz", "-b", "binary", "-m", "aarch64", blob],
                                  text=True, env=dict(os.environ, LC_ALL="C"))
    lines = [".arch armv8.5-a+crypto+crc+lse+dotprod+sve", ".text"]
    mapping = {}
    original = {}
    for row in ROW.finditer(raw):
        addr, word, description = row.groups()
        pc = int(addr, 16)
        require(pc == len(original)*4, "disassembly gap")
        original[pc] = word
        if pc in offsets:
            lines.append("// " + offsets[pc])
        for name in symbols.get(pc, ()):
            lines.append("// " + name)
        if pc in symbols and "RG500L_SGMII" in symbols[pc]:
            lines.append('.include "sgmii.inc"')
            continue
        if symbols.get(pc) == ["skip"]:
            continue
        lines.append("\t" + instruction(pc, word, description))
        mapping[pc] = len(lines)-1
    require(len(original)*4 == blob.stat().st_size, "disassembly length")
    return lines, mapping, original


def assemble(prefix, source, tmp):
    obj, binary = tmp / "code.o", tmp / "code.bin"
    proc = subprocess.run([prefix+"as", "-I", INCLUDE, "-o", obj, source], capture_output=True,
                          text=True, env=dict(os.environ, LC_ALL="C"))
    if proc.returncode:
        return None, proc.stderr
    subprocess.run([prefix+"objcopy", "-O", "binary", "-j", ".text", obj, binary], check=True)
    return binary.read_bytes(), ""


def recover(prefix, source, tmp, expected, offsets, labels):
    blob = tmp / "input"
    blob.write_bytes(expected)
    lines, mapping, original = disassemble(prefix, blob, offsets, labels)
    for _ in range(4):
        source.write_text("\n".join(lines)+"\n")
        result, errors = assemble(prefix, source, tmp)
        if result == expected:
            return result
        if errors:
            failed = {int(n)-1 for n in re.findall(r":(\d+): Error:", errors)}
            bad = [pc for pc, i in mapping.items() if i in failed]
            require(bad, errors[:800])
        else:
            require(len(result) == len(expected), "assembler size: " + str(source))
            bad = [i for i in range(0,len(result),4) if result[i:i+4] != expected[i:i+4]]
        for pc in bad:
            require(pc in mapping, "MT6890 SGMII code differs from verified fix")
            i = mapping[pc]
            lines[i] = f"\t.inst 0x{original[pc]} // {lines[i].strip()}"
    raise ValueError("non-reproducible assembly: " + str(source))


def code_groups(rel, ranges, size):
    """Use the same source offsets for private kit export and compilation."""
    require(ranges, "no executable ranges: " + rel)
    # Split long text, but batch small ELF sections in one assembler call.
    groups, group, total, end = [], [], 0, 0
    for start, stop, section in ranges:
        require(end <= start < stop <= size and (stop-start)%4 == 0, rel + ": invalid code range")
        end = stop
        while start < stop:
            limit = min(start+CHUNK-total, stop)
            group.append((start, limit, section))
            total += limit-start
            start = limit
            if total == CHUNK:
                groups.append(group)
                group, total = [], 0
    if group:
        groups.append(group)
    return groups


def code_layout(rel, data):
    labels = {}
    if rel == IMAGE:
        ranges, labels = kernel_ranges(data)
        labels[SGMII] = ["RG500L_SGMII"]
        labels[SGMII+4] = labels[SGMII+8] = ["skip"]
    elif rel.endswith(".a"):
        ranges = list(archive_ranges(data))
    else:
        ranges = sorted(elf_ranges(data))
    return code_groups(rel, ranges, len(data)), labels


def source_name(rel, spans):
    return Path(rel) / f"{spans[0][0]:08x}.S"


def rebuild(item):
    rel, path, src, prefix, importing, custom, work, reference = item
    data = path.read_bytes()
    groups, labels = code_layout(rel, data)
    result = bytearray()
    cursor = 0
    digest = sha256()
    with tempfile.TemporaryDirectory(dir=work) as temp:
        for spans in groups:
            first, last = spans[0][0], spans[-1][1]
            source = src / source_name(rel, spans)
            if importing:
                source.parent.mkdir(parents=True, exist_ok=True)
                offsets, region, length = {}, {}, 0
                for lo, hi, name in spans:
                    offsets[length] = f"{name} file offset {lo:#x} size {hi-lo:#x}"
                    length += hi-lo
                if labels:
                    region = {a-first: names for a,names in labels.items() if first <= a < last}
                expected = b"".join(data[a:b] for a,b,_ in spans)
                code = recover(prefix, source, Path(temp), expected, offsets, region)
            else:
                require(source.is_file() and source.resolve().is_relative_to(src), str(source))
                code, error = assemble(prefix, source, Path(temp))
                require(code is not None, error[:1000])
            digest.update(sha256(source.read_bytes()).digest())
            ptr = 0
            for a,b,_ in spans:
                result.extend(data[cursor:a])
                result.extend(code[ptr:ptr+b-a])
                ptr += b-a
                cursor = b
            require(ptr == len(code), "fixed layout changed: " + str(source))
    result.extend(data[cursor:])
    if sha256(result).hexdigest() != reference:
        require(custom and rel != IMAGE and not rel.endswith(".ko"), "code differs: " + rel)
    require(path.stat().st_nlink == 1 or result == data, "shared inode: " + rel)
    if path.stat().st_nlink == 1:
        path.write_bytes(result)
    return rel, dict(sha256=sha256(result).hexdigest(), assembly_sha256=digest.hexdigest(),
                     code_bytes=sum(b-a for spans in groups for a,b,_ in spans), chunks=len(groups))


def compile_all(root, image, work, toolchain, *, sources=SOURCES, custom=False, expected=None):
    prefix = str(toolchain / "bin/aarch64-openwrt-linux-musl-")
    jobs = int(os.environ.get("JOBS", "6"))
    paths = {IMAGE: image}
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        with path.open("rb") as fp:
            if fp.read(4) in (b"\x7fELF", b"!<ar") and rel not in PROGRAMS.values():
                paths[rel] = path
    require(len(paths) == 680 and sum(k.endswith(".ko") for k in paths) == 175, "vendor inventory")
    sources.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    importing = not sources.exists()
    if expected is not None:
        require(not importing and paths.keys() == expected.keys(), "incomplete local assembly kit")
    require(not sources.is_symlink(), "unsafe assembly source path")
    print("Recovering and assembling" if importing else "Assembling", len(paths), "fixed-layout files", flush=True)
    with tempfile.TemporaryDirectory(dir=sources.parent) as td:
        src = Path(td)/"src" if importing else sources.resolve()
        items = [(name, path, src, prefix, importing, custom, work,
                  expected[name] if expected is not None else sha256(path.read_bytes()).hexdigest())
                 for name,path in paths.items()]
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            report = dict(pool.map(rebuild, items))
        if importing:
            src.rename(sources)
    count = sum(row["code_bytes"] for row in report.values())
    print(f"PASS: {len(report)} files, {count} assembled bytes", flush=True)
    return report
