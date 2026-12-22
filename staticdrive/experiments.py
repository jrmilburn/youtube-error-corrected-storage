"""Known-pattern calibration and local lossy codec trials."""

import subprocess
import tempfile
from pathlib import Path
from struct import Struct
from zlib import crc32

import cv2
import numpy as np

from .codec import Stats, decode
from .format import CELLS, Profile, header_choices, mask, unpack
from .video import FF, frames, render, sample, writer

SECTIONS = [Profile(c, h) for c in sorted(CELLS) for h in (1, 2, 3)]
LABEL = Struct(">2sBBHH")
BAND = 96


def pattern(p, index):
    n = (p.height - BAND) // p.cell * (p.width // p.cell)
    return unpack(mask((p.cell << 24) + (p.hold << 16) + index, (n + 7) // 8))[:n]


def make(path, samples=30):
    if not 1 <= samples <= 65535:
        raise ValueError("Choose 1 to 65535 patterns per section")
    with writer(path, 1920, 1080) as pipe:
        for p in SECTIONS:
            frame = np.full((1080, 1920), 32, np.uint8)
            cv2.putText(
                frame,
                f"{p.cell} px    hold {p.hold}    30 fps",
                (38, 68),
                cv2.FONT_HERSHEY_SIMPLEX,
                1.65,
                224,
                3,
                cv2.LINE_AA,
            )
            for index in range(samples):
                label = LABEL.pack(b"SC", p.cell, p.hold, samples, index)
                code = unpack(label + crc32(label).to_bytes(4))
                frame[:BAND, -768:] = render(np.tile(code, 3).reshape(6, 48), 768, BAND)
                bits = pattern(p, index).reshape(-1, p.width // p.cell)
                frame[BAND:] = render(bits, 1920, 1080 - BAND)
                for _ in range(p.hold):
                    pipe.write(frame)


def identify(frame):
    h, w = frame.shape
    band = round(h * BAND / 1080)
    cells = sample(frame[:band, -round(w * 768 / 1920) :], (6, 48))
    for copy in header_choices((cells > 128).reshape(3, 96)):
        data = np.packbits(copy).tobytes()
        if crc32(data[:8]) == int.from_bytes(data[8:]):
            magic, cell, hold, count, index = LABEL.unpack(data[:8])
            if magic == b"SC" and cell in CELLS and 1 <= hold <= 3 and index < count:
                return Profile(cell, hold), count, index


def measurements(path):
    previous = sums = None
    n = 0
    for frame in frames(path):
        label = identify(frame)
        if not label:
            continue
        p, _, _ = label
        region = frame[round(frame.shape[0] * BAND / 1080) :]
        values = sample(region, ((1080 - BAND) // p.cell, 1920 // p.cell))
        if label != previous:
            if previous:
                yield previous, sums / n
            previous = label
            sums = values.astype(np.float32)
            n = 1
        else:
            sums += values
            n += 1
    if previous:
        yield previous, sums / n


def read(path):
    results = {p: {} for p in SECTIONS}
    expected = None
    for (p, count, index), values in measurements(path):
        if expected is not None and count != expected:
            raise ValueError("Inconsistent calibration lengths")
        expected = count
        known = pattern(p, index)
        mid = (values[known == 0].mean() + values[known == 1].mean()) / 2
        wrong = (values > mid) != known
        # Project every damaged byte onto the same round-robin layout as RS.
        bad = np.packbits(wrong) != 0
        worst = np.bincount(np.flatnonzero(bad) % p.blocks, minlength=p.blocks).max()
        results[p][index] = (int(wrong.sum()), len(known), int(worst))
    print("Profile   Patterns     Raw BER   Worst bad bytes/block")
    safe = []
    for p, rows in results.items():
        key = f"{p.cell}x{p.hold}"
        seen = f"{len(rows)}/{expected or '?'}"
        if not rows:
            print(f"{key:<9} {seen:>8}     unknown")
            continue
        errors, bits, peaks = zip(*rows.values())
        print(f"{key:<9} {seen:>8}  {sum(errors) / sum(bits):10.5%}   {max(peaks):4}")
        if len(rows) >= 0.95 * expected and max(peaks) <= p.check // 4:
            safe.append(p)
    if not expected:
        raise ValueError("No readable calibration labels")
    if safe:
        best = max(safe, key=lambda p: p.capacity / p.hold)
        print(f"Fastest with margin  {best.cell}x{best.hold}")
        return best
    print("No profile met the safety margin")


def simulate(path, grids, rates):
    failures = 0
    if min(rates) < 1:
        raise ValueError("Use positive bitrates in kb/s")
    for codec, flags in [
        ("libx264", ["-preset", "veryfast"]),
        ("libvpx-vp9", ["-deadline", "realtime", "-cpu-used", "5", "-row-mt", "1"]),
    ]:
        for rate in rates:
            print(f"\n{codec}   {rate} kb/s", flush=True)
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "trial.mkv"
                stats = Stats()
                try:
                    subprocess.run(
                        FF
                        + [
                            "-protocol_whitelist",
                            "file",
                            "-i",
                            str(path.absolute()),
                            "-an",
                            "-c:v",
                            codec,
                            *flags,
                            "-b:v",
                            f"{rate}k",
                            "-maxrate",
                            f"{rate}k",
                            "-bufsize",
                            f"{rate * 2}k",
                            str(dest),
                        ],
                        check=True,
                    )
                    decode(dest, Path(tmp) / "out", stats, grids)
                except (ValueError, subprocess.SubprocessError, OSError) as exc:
                    print(exc)
                    failures += 1
                print(stats, flush=True)
    print(f"\n{2 * len(rates) - failures}/{2 * len(rates)} trials passed")
    return int(failures > 0)
