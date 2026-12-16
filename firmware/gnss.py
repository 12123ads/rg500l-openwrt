"""python3 -B -m firmware.gnss < capture.nmea

Report the last GGA and subsequent complete GN GSV cycle in capture order.
GSV has no timestamp. Visibility does not establish signal or antenna health.
"""

import re
import sys


def coordinate(value, direction, axis, degrees):
    if len(direction) != 1 or direction not in axis:
        return False
    width = len(str(degrees))
    if not re.fullmatch(r"[0-9]{%d}[0-5][0-9](?:\.[0-9]+)?" % width, value):
        return False
    whole = int(value[:width])
    return whole < degrees or (whole == degrees and not value[width:].strip("0."))


def position(fields):
    if len(fields) != 15:
        raise ValueError
    _, utc, lat, ns, lon, ew, quality, satellites = fields[:8]
    if not re.fullmatch(r"[0-9]{1,2}", satellites):
        raise ValueError
    if utc or quality != "0":
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3])[0-5][0-9][0-5][0-9](?:\.[0-9]+)?", utc):
            raise ValueError
    if quality == "0":
        return "no-fix"
    if quality not in ("1", "2", "4", "5"):
        if quality in ("3", "6", "7", "8"):
            return "unverified"
        raise ValueError
    if (not int(satellites) or not coordinate(lat, ns, "NS", 90)
            or not coordinate(lon, ew, "EW", 180)):
        raise ValueError
    return "fix"


def _visibility(fields, cycle):
    # Only aggregate GN reports without a signal-specific suffix. A partial
    # constellation or band cannot establish zero visibility for the receiver.
    if len(fields) < 4 or not re.fullmatch("[1-9]", fields[1]) or not re.fullmatch(
            "[1-9]", fields[2]) or not re.fullmatch("[0-9]{1,2}", fields[3]):
        return "unknown", None
    pages, page, count = map(int, fields[1:4])
    if not count:
        empty = pages == page == 1 and len(fields) == 4
        return "zero-reported" if empty else "unknown", None
    if pages != (count + 3) // 4 or page > pages:
        return "unknown", None
    if page == 1:
        cycle = (count, 1, set())
    if cycle is None or cycle[:2] != (count, page):
        return "unknown", None
    seen = cycle[2]
    if len(fields) != 4 + 4 * min(4, count - len(seen)):
        return "unknown", None
    for index in range(4, len(fields), 4):
        satellite, elevation, azimuth, snr = fields[index:index + 4]
        if (not re.fullmatch("[0-9]{1,3}", satellite) or not int(satellite)
                or int(satellite) in seen
                or elevation and not re.fullmatch(r"[0-8]?[0-9]|90", elevation)
                or azimuth and not re.fullmatch(r"[0-9]{1,2}|[0-2][0-9]{2}|3[0-5][0-9]", azimuth)
                or snr and not re.fullmatch("[0-9]{1,2}", snr)):
            return "unknown", None
        seen.add(int(satellite))
    if page == pages:
        return "in-view", None
    return "unknown", (count, page + 1, seen)


def snapshot(stream):
    state = cycle = None
    visibility = "unknown"
    while line := stream.readline(128):
        if len(line) == 128:
            raise ValueError
        body, sep, checksum = line.rstrip(b"\r\n").partition(b"*")
        if not body.startswith(b"$") or not sep or not re.fullmatch(b"[0-9a-fA-F]{2}", checksum):
            raise ValueError
        check = 0
        for byte in body[1:]:
            if not 32 <= byte <= 126 or byte == 36:
                raise ValueError
            check ^= byte
        if check != int(checksum, 16):
            raise ValueError
        fields = body[1:].decode("ascii").split(",")
        if fields[0] in ("GNGGA", "GPGGA"):
            state = position(fields)
            visibility, cycle = "unknown", None
        elif fields[0] == "GNGSV":
            visibility, cycle = _visibility(fields, cycle)
            if state != "no-fix" and visibility == "zero-reported":
                visibility = "unknown"
        elif len(fields[0]) == 5 and fields[0].endswith("GSV"):
            visibility, cycle = "unknown", None
    if state is None:
        raise ValueError
    return state, visibility


def main():
    try:
        state, visibility = snapshot(sys.stdin.buffer)
    except (ValueError, OSError):
        print("invalid or missing GNSS snapshot", file=sys.stderr)
        return 2
    print(f"position={state} visibility={visibility}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
