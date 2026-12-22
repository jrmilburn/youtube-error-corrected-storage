"""Demonstration format with one uncoded header and no payload repair."""

import tempfile
from zlib import crc32

import numpy as np

from .codec import describe, save
from .format import HEADER, Info, Profile, mask, unpack
from .video import frames, render, sample, writer

GRID = Profile(2, 1, data=1, parity=0, check=0)
CAPACITY = GRID.count // 8 - 128
WHITEN = mask(0, CAPACITY)
PILOTS = mask(1, 64)


def encode(path, out):
    name, base = describe(path, GRID)
    total = (len(name) + base.size + CAPACITY - 1) // CAPACITY
    info = Info(GRID, total, base.size, base.digest, len(name))
    with path.open("rb") as source, writer(out, GRID.width, GRID.height) as pipe:
        for index in range(total):
            prefix = name if not index else b""
            data = (prefix + source.read(CAPACITY - len(prefix))).ljust(CAPACITY, b"\0")
            payload = np.frombuffer(data, np.uint8) ^ WHITEN
            bits = unpack(info.header(index) + PILOTS.tobytes() + payload.tobytes())
            pipe.write(render(bits.reshape(GRID.shape), GRID.width, GRID.height))
    return info


def parse(data):
    if crc32(data[:60]) != int.from_bytes(data[60:64]):
        return
    magic, version, cell, i, total, size, digest, k, r, check, hold, length = (
        HEADER.unpack(data[:60])
    )
    if (
        (magic, version, cell, k, r, check, hold) == (b"SDTV", 1, 2, 1, 0, 0, 1)
        and 0 < length <= CAPACITY
        and i < total == (size + length + CAPACITY - 1) // CAPACITY
    ):
        return Info(GRID, total, size, digest, length), i


def decode(video, folder, stats):
    stats.population = "pilot bits"
    known = unpack(PILOTS)
    info = None
    offsets = {}
    with tempfile.TemporaryFile() as spool:
        for frame in frames(video):
            stats.read += 1
            values = sample(frame, GRID.shape)
            pilots = values[512:1024]
            mid = (pilots[known == 0].mean() + pilots[known == 1].mean()) / 2
            bits = values > mid
            stats.errors += int(np.count_nonzero(bits[512:1024] != known))
            stats.bits += len(known)
            label = parse(np.packbits(bits[:512]).tobytes())
            if label and (info is None or info == label[0]):
                info, index = label
                offsets.setdefault(index, spool.tell())
            spool.write((np.packbits(bits[1024:]) ^ WHITEN).tobytes())
        if not stats.read:
            raise ValueError("No frames to sample")
        if info is None or info.total > 2 * stats.read + 16:
            # No trusted lengths. Preserve sampled bytes without amplifying forged sizes.
            spool.seek(0)
            unknown = Info(GRID, stats.read, stats.read * CAPACITY, b"", 0)
            return save(
                iter(lambda: spool.read(CAPACITY), b""),
                unknown,
                folder,
                stats,
                naive=True,
            )
        stats.lost = info.total - len(offsets)

        def blocks():
            for i in range(info.total):
                if i in offsets:
                    spool.seek(offsets[i])
                elif i < stats.read:
                    # Best effort for unreadable headers in this demonstration only.
                    spool.seek(i * CAPACITY)
                else:
                    yield bytes(CAPACITY)
                    continue
                yield spool.read(CAPACITY)

        return save(blocks(), info, folder, stats, naive=True)
