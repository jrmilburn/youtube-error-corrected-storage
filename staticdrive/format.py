"""Static Drive v1. The nominal grid is independent of the downloaded raster."""

from dataclasses import dataclass, replace
from functools import cached_property
from struct import Struct
from zlib import crc32

import numpy as np

HEADER = Struct(">4sBBIIQ32sBBBBH")
CELLS = (8, 4, 12, 16)


@dataclass(frozen=True)
class Profile:
    cell: int = 8
    hold: int = 2
    width: int = 1920
    height: int = 1080
    data: int = 30
    parity: int = 10
    check: int = 64

    def __post_init__(self):
        if not (
            1 <= self.cell <= 255
            and 1 <= self.hold <= 255
            and 1 <= self.data
            and 0 <= self.parity
            and self.data + self.parity <= 256
            and max(self.data, self.parity) <= 255
            and 0 <= self.check < 255
        ):
            raise ValueError("Invalid cell, hold or redundancy")
        if (
            min(self.width, self.height) <= 0
            or max(self.width, self.height) > 8192
            or self.width % 2
            or self.height % 2
            or self.capacity < 1
        ):
            raise ValueError(
                "Use even dimensions up to 8192 and a grid large enough for a shard"
            )

    def without_correction(self):
        return replace(self, parity=0, check=0)

    @property
    def shape(self):
        return self.height // self.cell, self.width // self.cell

    @property
    def count(self):
        h, w = self.shape
        return h * w

    @property
    def blocks(self):
        return (self.count - 1536 - 256) // 2040

    @property
    def capacity(self):
        return self.blocks * (255 - self.check) - 4

    @cached_property
    def positions(self):
        count = self.count - 1536 - 2040 * self.blocks
        cells = np.arange(self.count)
        cal = np.arange(count) * self.count // count
        rest = np.delete(cells, cal)
        offsets = np.arange(1536) * len(rest) // 1536
        return cal, rest[offsets], np.delete(rest, offsets)

    def total(self, size, name_len):
        return (size + name_len + self.capacity - 1) // self.capacity

    def groups(self, total):
        return (total + self.data - 1) // self.data

    def frames(self, total):
        return total + self.groups(total) * self.parity


@dataclass(frozen=True)
class Info:
    profile: Profile
    total: int
    size: int
    digest: bytes
    name_len: int

    def header(self, index):
        p = self.profile
        body = HEADER.pack(
            b"SDTV",
            1,
            p.cell,
            index,
            self.total,
            self.size,
            self.digest,
            p.data,
            p.parity,
            p.check,
            p.hold,
            self.name_len,
        )
        return body + crc32(body).to_bytes(4)


def header_choices(bits):
    yield from bits
    yield bits.sum(axis=0) >= 2


def parse_header(bits, grid):
    for copy in header_choices(bits.reshape(3, 512)):
        raw = np.packbits(copy).tobytes()
        if crc32(raw[:60]) != int.from_bytes(raw[60:]):
            continue
        magic, version, cell, i, total, size, digest, k, r, nsym, hold, length = (
            HEADER.unpack(raw[:60])
        )
        if (magic, version, cell) != (b"SDTV", 1, grid.cell) or not length:
            continue
        try:
            p = Profile(cell, hold, grid.width, grid.height, k, r, nsym)
        except ValueError:
            continue
        if total == p.total(size, length) and i < p.frames(total) <= 2**32:
            return Info(p, total, size, digest, length), i


def unpack(data):
    return np.unpackbits(np.frombuffer(data, dtype=np.uint8))


def mask(index, length):
    return np.frombuffer(
        np.random.Generator(np.random.PCG64(index)).bytes(length), np.uint8
    )


def grid_bits(info, index, encoded):
    p = info.profile
    bits = np.empty(p.count, np.uint8)
    cal, headers, payload = p.positions
    bits[cal] = np.arange(len(cal)) % 2
    bits[headers] = np.tile(unpack(info.header(index)), 3)
    bits[payload] = unpack(encoded)
    return bits.reshape(p.shape)


def threshold(samples, grid):
    cal = samples[grid.positions[0]]
    return (cal[::2].mean() + cal[1::2].mean()) / 2
