"""Carry measured usage and odhcpd prefix history between confirmed mirror visits."""
import argparse
import calendar
import hashlib
import io
import ipaddress
import json
import os
from datetime import date
from pathlib import Path, PurePosixPath
import tarfile


METER = "etc/rgstats"
PIO = "etc/odhcpd-piodir/odhcpd.pio."
GENERATED = "etc/uci-defaults/10_disable_services"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def snapshot(path):
    stable, changing = {}, {}
    with tarfile.open(path, "r:gz") as archive:
        for item in archive:
            name = item.name
            require(not name.startswith("/") and ".." not in PurePosixPath(name).parts and
                    name not in stable and name not in changing, "unsafe or repeated archive member")
            if item.isdir() or name == GENERATED:
                continue
            if item.issym():
                stable[name] = ("link", item.linkname)
                continue
            require(item.isfile(), "unsupported archive member")
            stream = archive.extractfile(item)
            if name == METER or name.startswith(PIO) and "/" not in name[len(PIO):]:
                require(item.size <= 1 << 20, "oversize runtime state")
                changing[name] = stream.read()
            else:
                stable[name] = ("file", hashlib.file_digest(stream, "sha256").digest())
    require(METER in changing and any(k.startswith(PIO) for k in changing), "missing meter or PIO")
    return stable, changing


def count(value):
    require(value.isascii() and value.isdigit() and len(value) <= 32 and
            (value == "0" or not value.startswith("0")), "invalid usage counter")
    return int(value)


def meter(raw):
    lines = raw.decode("ascii").splitlines()
    require(len(lines) == 1, "invalid usage checkpoint")
    parts = lines[0].split()
    totals = tuple(map(count, parts[:2]))
    require(len(totals) == 2, "missing totals")
    if len(parts) == 2:
        return totals, {}, None
    require(8 <= len(parts) <= 39, "invalid usage fields")
    day = None if parts[2] == "-" else date.fromisoformat(parts[2])
    daily = {}
    for token in parts[8:]:
        stamp, rx, tx = token.split(":")
        key = date.fromisoformat(stamp)
        require(key not in daily, "repeated usage date")
        daily[key] = (count(rx), count(tx))
    today = (count(parts[3]), count(parts[4]))
    if day and (day in daily or any(today)):
        require(daily.setdefault(day, today) == today, "inconsistent daily checkpoint")
    return totals, daily, day


def period(day, billing):
    first = day.replace(day=1)
    if day.day < min(billing, calendar.monthrange(day.year, day.month)[1]):
        first = date.fromordinal(first.toordinal() - 1).replace(day=1)
    return first


def carry_meter(source, base, current, billing):
    prior, old, live = map(meter, (source, base, current))
    delta = [live[0][i] - old[0][i] for i in range(2)]
    require(all(x >= 0 for x in delta) and all(prior[0][i] >= old[0][i] for i in range(2)),
            "usage counter reset or unrelated source checkpoint")
    daily = dict(prior[1])
    assigned = [0, 0]
    for day, values in live[1].items():
        change = tuple(values[i] - old[1].get(day, (0, 0))[i] for i in range(2))
        require(min(change) >= 0, "daily usage reset since destination baseline")
        if any(change):
            daily[day] = tuple(daily.get(day, (0, 0))[i] + change[i] for i in range(2))
            assigned = [assigned[i] + change[i] for i in range(2)]
    require(assigned == delta, "cannot attribute every measured byte to a retained day")
    dates = [s[2] for s in (prior, live) if s[2]]
    now = max(dates) if dates else None
    days = sorted(daily)[-31:]
    cycle = period(now, billing) if now else None
    cumulative = [prior[0][i] + delta[i] for i in range(2)]
    month = [sum(daily[d][i] for d in days if period(d, billing) == cycle) for i in range(2)]
    fields = [*cumulative, now or "-", *daily.get(now, (0, 0)),
              cycle.strftime("%Y-%m") if cycle else "-", *month]
    fields.extend(f"{d}:{daily[d][0]}:{daily[d][1]}" for d in days)
    result = (" ".join(map(str, fields)) + "\n").encode()
    require(meter(result)[0] == tuple(cumulative), "invalid merged usage")
    return result


def prefixes(raw):
    obj = json.loads(raw)
    require(type(obj) is dict and set(obj) == {"slaac"} and type(obj["slaac"]) is list,
            "invalid native PIO file")
    rows = {}
    for row in obj["slaac"]:
        require(type(row) is dict and set(row) in ({"prefix", "length"}, {"prefix", "length", "time"})
                and type(row["length"]) is int and isinstance(row["prefix"], str) and
                ("time" not in row or type(row["time"]) is int and row["time"] > 0),
                "invalid native PIO entry")
        key = ipaddress.IPv6Network((row["prefix"], row["length"]), strict=True)
        require(key not in rows, "duplicate native PIO prefix")
        rows[key] = row
    return rows


def carry_pio(source, current):
    # Keep the live bank's current/deprecated classification. Carry omitted
    # prefixes so odhcpd itself can deprecate them using the live interface.
    rows = prefixes(current)
    changed = False
    for key, row in prefixes(source).items():
        if key not in rows or ("time" in row and "time" in rows[key] and row["time"] > rows[key]["time"]):
            rows[key] = row
            changed = True
    return json.dumps({"slaac": list(rows.values())}, separators=(",", ":")).encode() if changed else current


def merge(source, base, current, output, billing):
    require(1 <= billing <= 31, "invalid billing day")
    (sa, a), (sb, b), (sc, c) = map(snapshot, (source, base, current))
    changed = sorted(k for k in sa.keys() | sb.keys() | sc.keys()
                     if sa.get(k) != sb.get(k) or sb.get(k) != sc.get(k))
    require(not changed, "independent configuration differs: " + ", ".join(changed))
    require(a.keys() == b.keys() == c.keys(), "runtime file set differs")
    values = {METER: carry_meter(a[METER], b[METER], c[METER], billing)}
    for name in c:
        if name != METER:
            values[name] = carry_pio(a[name], c[name])
    # Only changed regular files enter this private handoff, never credentials.
    out = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(out, "wb") as file, tarfile.open(fileobj=file, mode="w:gz") as archive:
            for name, content in values.items():
                if content != c[name]:
                    item = tarfile.TarInfo(name)
                    item.mode, item.size = 0o600, len(content)
                    archive.addfile(item, io.BytesIO(content))
    except BaseException:
        Path(output).unlink()
        raise
    return {k: hashlib.sha256(v).hexdigest() for k, v in values.items()}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path, help="latest checkpoint from the bank just left")
    cli.add_argument("base", type=Path, help="destination's checkpoint before this boot")
    cli.add_argument("current", type=Path, help="destination checkpoint after stopping its writer")
    cli.add_argument("output", type=Path, help="new private archive of changed runtime files")
    cli.add_argument("--billing-day", required=True, type=int)
    args = cli.parse_args()
    print(json.dumps(merge(args.source, args.base, args.current, args.output, args.billing_day), indent=2))
