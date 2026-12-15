"""Host-side RG500L-EU configuration bundles. Offline; no device access.

backup() packages an already staged etc/config directory; verify() and
migrate() check and repack a canonical bundle. A bundle is a gzip-compressed
USTAR archive with a canonical manifest.json first, followed by regular files
below etc/config/. Nothing is extracted, executed or printed. Only the
whitelisted UCI files are copied, with owner-only permissions.
See firmware/MIGRATE.md.
"""
import argparse
from contextlib import contextmanager
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tarfile
import zlib

FORMAT = "rg500l-config-v1"
BOARD = "cyber,rg500l-eu-aa"
TARGET = "mediatek/mt6890"
REVISION = "r39359-16caa1fe55"  # firmware/board.sh
MANIFEST = "manifest.json"

# Keep this list small. Anything else is verified but never copied.
CONFIGS = frozenset({
    "dhcp", "dropbear", "firewall", "luci", "network", "system", "wireless",
})
CONFIG_PATHS = frozenset(f"etc/config/{name}" for name in CONFIGS)

MAX_ARCHIVE = 8 << 20
MAX_TAR = 8 << 20
MAX_MANIFEST = 8 << 10
MAX_FILE = 256 << 10
MAX_FILES = 64
MAX_TOTAL = 4 << 20
KEEP, RESET = "keep", "reset"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def safe_name(name):
    """Only short ASCII paths without aliases, links or shell metacharacters."""
    if not isinstance(name, str) or not name or len(name) > 99 or not name.isascii():
        return False
    if name.startswith("/") or "\\" in name or "\0" in name:
        return False
    return all(part not in ("", ".", "..") and
               all(char.isalnum() or char in "._-" for char in part)
               for part in name.split("/"))


def directory(path):
    require(path.is_dir() and path.absolute() == path.resolve(strict=True),
            "expected directory without links or traversal")


@contextmanager
def regular(path, limit):
    directory(path.parent)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, f"unsafe file: {path.name}")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as f:
        actual = os.fstat(f.fileno())
        require(os.path.samestat(info, actual) and 0 < actual.st_size <= limit,
                f"changed or invalid size: {path.name}")
        yield f


def check_revision(revision):
    require(isinstance(revision, str) and 0 < len(revision) <= 64 and revision.isascii()
            and revision.startswith("r") and "-" in revision
            and all(char.isalnum() or char == "-" for char in revision), "invalid revision")


def read_regular(path, limit):
    """Read one real single-link regular file; reject any change during the read."""
    with regular(path, limit) as stream:
        before = os.fstat(stream.fileno())
        data = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
    require(len(data) == before.st_size == after.st_size,
            f"changed or invalid size: {path.name}")
    require((after.st_ino, after.st_dev, after.st_size, after.st_mtime_ns,
             after.st_ctime_ns) ==
            (before.st_ino, before.st_dev, before.st_size, before.st_mtime_ns,
             before.st_ctime_ns), f"changed while reading: {path.name}")
    return data


def check_files(files):
    require(isinstance(files, dict) and len(files) <= MAX_FILES, "invalid file table")
    total = 0
    for name, data in files.items():
        require(safe_name(name) and name != MANIFEST, f"unsafe file name: {name}")
        require(isinstance(data, (bytes, bytearray)) and 0 < len(data) <= MAX_FILE,
                f"bad size: {name}")
        total += len(data)
    require(total <= MAX_TOTAL, "file table too large")


def manifest(files, revision=REVISION):
    check_revision(revision)
    check_files(files)
    items = {name: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
             for name, data in files.items()}
    record = {"board": BOARD, "files": items, "format": FORMAT,
              "revision": revision, "target": TARGET}
    return (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def header(name, size):
    require(safe_name(name), f"unsafe file name: {name}")
    limit = MAX_MANIFEST if name == MANIFEST else MAX_FILE
    require(0 < size <= limit, f"bad size: {name}")
    info = tarfile.TarInfo(name)
    info.size = size
    info.mode = 0o600
    info.uid = info.gid = 0
    info.mtime = 0
    info.uname = info.gname = ""
    return info.tobuf(tarfile.USTAR_FORMAT)


def write_member(stream, name, data):
    stream.write(header(name, len(data)))
    stream.write(data)
    stream.write(bytes(-len(data) % 512))


def encode(files, revision=REVISION):
    """Build a canonical bundle from already selected files. Shared by
    backup(), migrate() and the tests; callers apply the UCI whitelist."""
    message = manifest(files, revision)
    raw = io.BytesIO()
    write_member(raw, MANIFEST, message)
    for name in sorted(files):
        write_member(raw, name, files[name])
    raw.write(bytes(1024))
    return gzip.compress(raw.getvalue(), compresslevel=9, mtime=0)


def inflate(compressed):
    try:
        stream = zlib.decompressobj(31)
        raw = stream.decompress(compressed, MAX_TAR + 1)
        require(len(raw) <= MAX_TAR, "archive expands beyond limit")
        require(stream.eof, "truncated gzip stream")
        require(not stream.unused_data, "trailing gzip data")
        tail = stream.flush()
    except zlib.error as error:
        raise ValueError("invalid gzip stream") from error
    require(len(raw) + len(tail) <= MAX_TAR, "archive expands beyond limit")
    return raw + tail


def member_name(block):
    require(len(block) == 512, "short tar header")
    require(block[257:263] == b"ustar\0" and block[263:265] == b"00", "not USTAR")
    # Reject links, directories, devices, PAX/GNU extensions and all other types.
    require(block[156:157] in (b"0", b"\0"), "non-regular member")
    prefix = block[345:500]
    require(prefix == bytes(len(prefix)), "tar prefix not supported")
    field = block[:100]
    head, separator, tail = field.partition(b"\0")
    require(separator and tail == bytes(len(tail)), "invalid tar name encoding")
    require(head, "empty tar name")
    try:
        name = head.decode("ascii")
    except UnicodeDecodeError as error:
        raise ValueError("non-ASCII tar name") from error
    require(safe_name(name), f"unsafe member name: {name}")
    return name


def member_size(block):
    field = block[124:136]
    text = field.rstrip(b"\0 ")
    require(text and all(48 <= char <= 55 for char in text), "invalid tar size")
    return int(text, 8)


def read_members(raw):
    stream = io.BytesIO(raw)
    members = {}
    order = []
    while True:
        block = stream.read(512)
        require(len(block) == 512, "truncated tar archive")
        if block == bytes(512):
            require(stream.read(512) == bytes(512), "missing tar end blocks")
            require(stream.read(1) == b"", "trailing tar data")
            break
        name = member_name(block)
        require(name not in members, f"duplicate member: {name}")
        limit = MAX_MANIFEST if name == MANIFEST else MAX_FILE
        size = member_size(block)
        require(0 < size <= limit, f"bad size: {name}")
        # Canonical headers also enforce regular type, 0600 and no link targets.
        require(block == header(name, size), f"noncanonical tar header: {name}")
        data = stream.read(size)
        require(len(data) == size, f"short member: {name}")
        pad = -size % 512
        require(stream.read(pad) == bytes(pad), f"dirty member padding: {name}")
        members[name] = data
        order.append(name)
        require(len(members) <= MAX_FILES + 1, "too many members")
    require(order and order[0] == MANIFEST, "manifest must be first")
    return members


def parse_manifest(message, files, revision):
    try:
        text = message.decode("ascii")
    except UnicodeDecodeError as error:
        raise ValueError("manifest is not ASCII") from error

    def unique(pairs):
        record = {}
        for key, value in pairs:
            require(key not in record, "duplicate manifest key")
            record[key] = value
        return record

    try:
        record = json.loads(text, object_pairs_hook=unique)
    except (json.JSONDecodeError, RecursionError) as error:
        raise ValueError("invalid manifest JSON") from error
    require(isinstance(record, dict), "invalid manifest")
    require(set(record) == {"board", "files", "format", "revision", "target"},
            "invalid manifest fields")
    require(record["format"] == FORMAT, "wrong bundle format")
    require(record["board"] == BOARD, "wrong board")
    require(record["target"] == TARGET, "wrong target")
    require(record["revision"] == revision, "unexpected revision")
    require(isinstance(record["files"], dict) and len(record["files"]) <= MAX_FILES,
            "invalid file table")
    require(set(record["files"]) == set(files), "manifest and archive differ")
    total = 0
    for name, item in record["files"].items():
        require(safe_name(name) and name != MANIFEST, "unsafe manifest entry")
        require(isinstance(item, dict) and set(item) == {"sha256", "size"},
                "invalid manifest entry")
        digest = item["sha256"]
        require(isinstance(digest, str) and len(digest) == 64 and
                all(char in "0123456789abcdef" for char in digest), "invalid digest")
        require(type(item["size"]) is int and 0 < item["size"] <= MAX_FILE, "invalid size")
        data = files[name]
        require(len(data) == item["size"], f"size mismatch: {name}")
        require(hashlib.sha256(data).hexdigest() == digest, f"digest mismatch: {name}")
        total += len(data)
    require(total <= MAX_TOTAL, "archive payload too large")
    canonical = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()
    require(message == canonical, "noncanonical manifest")
    return record


def check_config(name, data):
    require(name in CONFIG_PATHS, f"not a trusted UCI config: {name}")
    require(not data.startswith(b"#!"), f"executable content: {name}")
    require(b"\0" not in data, f"binary config: {name}")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"non-UTF-8 config: {name}") from error
    for char in text:
        require(char in "\t\n\r" or
                (ord(char) >= 0x20 and not 0x7f <= ord(char) <= 0x9f),
                f"control character in config: {name}")


def decode(data, revision=REVISION):
    check_revision(revision)
    members = read_members(inflate(data))
    message = members.pop(MANIFEST)
    record = parse_manifest(message, members, revision)
    for name, content in members.items():
        if name in CONFIG_PATHS:
            check_config(name, content)
    return record, members


def read_archive(path):
    return read_regular(Path(path), MAX_ARCHIVE)


def summary(record, files, digest):
    return {"archive_sha256": digest, "board": record["board"],
            "configs": sum(name in CONFIG_PATHS for name in files),
            "files": len(files), "format": record["format"],
            "revision": record["revision"], "target": record["target"]}


def verify(path, revision=REVISION):
    data = read_archive(path)
    record, files = decode(data, revision)
    return summary(record, files, hashlib.sha256(data).hexdigest())


def write_output(path, data):
    directory(path.parent)
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
        stream = os.fdopen(descriptor, "wb")
    except BaseException:
        os.close(descriptor)
        path.unlink(missing_ok=True)
        raise
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def collect(configs):
    """Read only the whitelisted entries of an already staged etc/config directory."""
    root = Path(configs)
    directory(root)
    files = {}
    total = 0
    for name in sorted(CONFIGS):
        path = root / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                f"unsafe config: {name}")
        data = read_regular(path, MAX_FILE)
        check_config(f"etc/config/{name}", data)
        total += len(data)
        files[f"etc/config/{name}"] = data
    require(files, "empty config directory")
    require(total <= MAX_TOTAL, "configs too large")
    return files


def backup(configs, output, revision=REVISION):
    files = collect(configs)
    packed = encode(files, revision)
    write_output(Path(output), packed)
    record = {"board": BOARD, "format": FORMAT, "revision": revision, "target": TARGET}
    return summary(record, files, hashlib.sha256(packed).hexdigest())


def migrate(path, output, revision=REVISION, mode=KEEP):
    require(mode in (KEEP, RESET), "invalid mode")
    source = read_archive(path)
    record, files = decode(source, revision)
    selected = {} if mode == RESET else {
        name: data for name, data in files.items() if name in CONFIG_PATHS}
    packed = encode(selected, revision)
    write_output(Path(output), packed)
    result = summary(record, files, hashlib.sha256(source).hexdigest())
    result.update(mode=mode, output_sha256=hashlib.sha256(packed).hexdigest(),
                  selected=len(selected), skipped=len(files) - len(selected))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser(
        "backup", allow_abbrev=False,
        help="bundle whitelisted configs from a staged etc/config directory")
    capture.add_argument("configs", type=Path)
    capture.add_argument("output", type=Path)
    check = commands.add_parser("verify", allow_abbrev=False,
                                help="verify a bundle without writing anything")
    check.add_argument("bundle", type=Path)
    copy = commands.add_parser("migrate", allow_abbrev=False,
                               help="verify and repack a whitelisted bundle")
    copy.add_argument("bundle", type=Path)
    copy.add_argument("output", type=Path)
    copy.add_argument("--mode", choices=(KEEP, RESET), default=KEEP)
    for command in (capture, check, copy):
        command.add_argument("--revision", default=REVISION)
    args = parser.parse_args()
    try:
        if args.command == "backup":
            result = backup(args.configs, args.output, args.revision)
        elif args.command == "migrate":
            result = migrate(args.bundle, args.output, args.revision, args.mode)
        else:
            result = verify(args.bundle, args.revision)
    except (ValueError, OSError, EOFError, zlib.error, RecursionError) as error:
        parser.exit(1, f"REJECT: {error or type(error).__name__}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
