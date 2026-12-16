"""python3 -B -m firmware.audio < sample.wav

Measure mono/stereo PCM16 material offline, independently per channel.
No sample data, filenames or ancillary metadata leave the process.
"""

import sys


def number(data):
    return int.from_bytes(data, "little")


def measure(data):
    if (data[:4] != b"RIFF" or data[8:12] != b"WAVE"
            or number(data[4:8]) + 8 != len(data)):
        raise ValueError
    offset = 12
    fmt = samples = None
    while offset < len(data):
        tag = data[offset:offset + 4]
        size = number(data[offset + 4:offset + 8])
        start = offset + 8
        offset = start + size + (size & 1)
        if offset > len(data):
            raise ValueError
        if tag == b"fmt ":
            if fmt is not None or size not in (16, 18):
                raise ValueError
            fmt = data[start:start + size]
        elif tag == b"data":
            if fmt is None or samples is not None:
                raise ValueError
            samples = memoryview(data)[start:start + size]
    if not samples:
        raise ValueError
    channels = number(fmt[2:4])
    rate = number(fmt[4:8])
    stride = channels * 2
    if (number(fmt[:2]) != 1 or channels not in (1, 2) or not rate
            or number(fmt[8:12]) != rate * stride or number(fmt[12:14]) != stride
            or number(fmt[14:16]) != 16 or number(fmt[16:]) or len(samples) % stride):
        raise ValueError
    frames = len(samples) // stride
    report = [f"rate={rate} channels={channels} frames={frames}"]
    identical = inverted = channels == 2
    both_vary = True
    for channel in range(channels):
        total = squares = rails = 0
        for index in range(channel * 2, len(samples), stride):
            value = int.from_bytes(samples[index:index + 2], "little", signed=True)
            if channel == 1 and (identical or inverted):
                left = int.from_bytes(samples[index - 2:index], "little", signed=True)
                identical &= left == value
                inverted &= left == -value
            total += value
            squares += value * value
            rails += value in (-32768, 32767)
        variance = frames * squares - total * total
        state = "varying" if variance else "dc" if total else "silent"
        both_vary &= variance != 0
        rms = variance ** 0.5 / frames
        report.append(f"channel={channel + 1} signal={state} ac_rms={rms:.3f} rail_samples={rails}")
        if rails == frames and variance:
            report[-1] += " rails-only"
    if channels == 2:
        relation = "undetermined"
        if both_vary:
            relation = "identical" if identical else "inverted" if inverted else "different"
        report.append(f"stereo={relation}")
    return report


def main():
    limit = 16 * 1024 * 1024
    try:
        data = sys.stdin.buffer.read(limit + 1)
        if len(data) > limit:
            raise ValueError
        report = measure(data)
    except (ValueError, OSError):
        print("invalid or unsupported PCM16 WAV (16 MiB maximum)", file=sys.stderr)
        return 2
    print(*report, sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
