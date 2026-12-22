"""Streaming inner and outer codes, reconstruction and safe output."""

import hashlib
import os
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from zlib import crc32

import numpy as np
import zfec

try:
    import creedsolo as rs
except ImportError:
    import reedsolo as rs

from .format import CELLS, Info, Profile, grid_bits, mask, parse_header, threshold
from .video import frames, render, sample, writer


@dataclass
class Stats:
    read: int = 0
    lost: int | None = None
    errors: int = 0
    bits: int = 0
    corrected: int = 0
    rebuilt: int = 0
    passed: bool = False
    digest: str = ""
    population: str = "bits in CRC-valid frames"

    def __str__(self):
        rate = (
            f"{self.errors / self.bits:.6%} ({self.errors}/{self.bits} {self.population})"
            if self.bits
            else "unknown"
        )
        lost = self.lost if self.lost is not None else "unknown"
        status = "PASS" if self.passed else "FAIL"
        return (
            f"Frames read       {self.read}\nFrames lost       {lost}\nRaw bit error rate {rate}\n"
            f"Bytes corrected   {self.corrected}\nFrames rebuilt    {self.rebuilt}\n"
            f"SHA-256           {status} {self.digest}"
        ).rstrip()


def describe(path, p):
    name = path.name.encode()
    if not path.is_file():
        raise ValueError("Choose a regular file")
    size = path.stat().st_size
    total = p.total(size, len(name))
    if p.frames(total) > 2**32:
        raise ValueError("File exceeds the v1 index limit")
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").digest()
    return name, Info(p, total, size, digest, len(name))


def shards(source, name, info):
    p = info.profile
    prefix = name
    for _ in range(info.total):
        take = prefix[: p.capacity]
        prefix = prefix[len(take) :]
        data = take + source.read(p.capacity - len(take))
        yield data.ljust(p.capacity, b"\0")


def outer_encode(source, name, info):
    p = info.profile
    stream = shards(source, name, info)
    if not p.parity:
        yield from enumerate(stream)
        return
    for window in range(0, p.groups(info.total), 8):
        groups = {}
        for g in range(window, min(window + 8, p.groups(info.total))):
            k = min(p.data, info.total - g * p.data)
            groups[g] = zfec.Encoder(k, k + p.parity).encode(
                [next(stream) for _ in range(k)]
            )
        for part in range(p.data + p.parity):
            for g, group in groups.items():
                if part < len(group):
                    yield g * (p.data + p.parity) + part, group[part]


@lru_cache(maxsize=8)
def coder(check):
    return rs.RSCodec(check)


def checksum(index, data):
    return crc32(data, crc32(index.to_bytes(4))).to_bytes(4)


def inner_encode(p, index, data):
    plain = data + checksum(index, data)
    raw = coder(p.check).encode(plain) if p.check else plain
    interleaved = np.frombuffer(raw, np.uint8).reshape(p.blocks, 255).T.ravel()
    return interleaved ^ mask(index, len(raw))


def inner_decode(p, index, packed, stats):
    raw = (packed ^ mask(index, len(packed))).reshape(255, p.blocks).T.tobytes()
    if p.check:
        try:
            plain, fixed, _ = coder(p.check).decode(raw)
        except (rs.ReedSolomonError, IndexError, ZeroDivisionError, ValueError):
            return None
    else:
        plain = fixed = raw
    data = bytes(plain[:-4])
    if checksum(index, data) != plain[-4:]:
        return None
    if not p.check:
        return data
    delta = np.frombuffer(raw, np.uint8) ^ np.frombuffer(fixed, np.uint8)
    stats.corrected += int(np.count_nonzero(delta))
    stats.errors += int(np.unpackbits(delta).sum())
    stats.bits += len(raw) * 8
    return data


def encode(path, out, profile=None):
    profile = profile or Profile()
    name, info = describe(path, profile)
    p = profile
    with path.open("rb") as source, writer(out, p.width, p.height) as pipe:
        for index, data in outer_encode(source, name, info):
            bits = grid_bits(info, index, inner_encode(p, index, data))
            frame = render(bits, p.width, p.height)
            for _ in range(p.hold):
                pipe.write(frame)
    return info


def observations(video, grids, stats):
    """Use an individual header for identity, then integrate unthresholded samples."""
    current = sums = None
    count = 0
    for frame in frames(video):
        stats.read += 1
        for grid in grids:
            values = sample(frame, grid.shape)
            identity = parse_header(
                values[grid.positions[1]] > threshold(values, grid), grid
            )
            if identity:
                break
        else:
            continue
        info, _ = identity
        if current and current[0] != info:
            continue
        if identity != current:
            if current:
                yield *current, sums / count
            grids = [info.profile]
            current = identity
            sums = values.astype(np.float32)
            count = 1
        else:
            sums += values
            count += 1
    if current:
        yield *current, sums / count


def safe_name(raw):
    name = (
        raw.decode("utf-8", "replace").replace("\\", "/").split("/")[-1].split(":")[-1]
    )
    name = "".join(c for c in name if c.isprintable()).strip(" .")
    return name if name and len(name.encode()) <= 230 else "recovered.bin"


def publish(tmp, folder, name):
    # Atomic create-if-absent, including when the destination is a dangling symlink.
    for i in range(10000):
        dest = folder / (name if not i else f"{i}-{name}")
        try:
            os.link(tmp.name, dest)
            return dest
        except FileExistsError:
            continue
    raise ValueError("No free output filename")


def recover(info, offsets, spool, stats):
    p = info.profile
    stats.lost = p.frames(info.total) - len(offsets)
    available = {}
    for index in offsets:
        group, part = divmod(index, p.data + p.parity)
        available.setdefault(group, []).append(part)
    failures = []
    # Skip whole missing spans in one step, even for a forged multi-billion
    # frame count. The last group may have a different threshold.
    first = 0
    last = p.groups(info.total) - 1
    for group in sorted(available.keys() | {last}):
        if first < group:
            label = (
                f"group {first}"
                if first == group - 1
                else f"groups {first}–{group - 1}"
            )
            failures.append(f"{label} short by {p.data} (0/{p.data})")
        first = group + 1
        need = min(p.data, info.total - group * p.data)
        got = len(available.get(group, []))
        if got < need:
            failures.append(f"group {group} short by {need - got} ({got}/{need})")
    if failures:
        raise ValueError("Unrecoverable " + ", ".join(failures))
    if not p.parity:
        for index in range(info.total):
            spool.seek(offsets[index])
            yield spool.read(p.capacity)
        return
    for group in range(p.groups(info.total)):
        k = min(p.data, info.total - group * p.data)
        parts = sorted(available[group])[:k]
        blocks = []
        for part in parts:
            spool.seek(offsets[group * (p.data + p.parity) + part])
            blocks.append(spool.read(p.capacity))
        stats.rebuilt += sum(part >= k for part in parts)
        yield from zfec.Decoder(k, k + p.parity).decode(blocks, parts)


def save(stream, info, folder, stats, *, naive=False):
    folder.mkdir(exist_ok=True, parents=True)
    digest = hashlib.sha256()
    name = bytearray()
    left = info.size
    with tempfile.NamedTemporaryFile(dir=folder) as tmp:
        for block in stream:
            prefix = min(len(block), info.name_len - len(name))
            name.extend(block[:prefix])
            data = block[prefix : prefix + left]
            digest.update(data)
            tmp.write(data)
            left -= len(data)
        tmp.flush()
        stats.digest = digest.hexdigest()
        stats.passed = not left and digest.digest() == info.digest
        filename = safe_name(name)
        if not stats.passed:
            if not naive:
                raise ValueError(
                    "SHA-256 mismatch despite sufficient shards in every group"
                )
            filename += ".corrupt"
        return publish(tmp, folder, filename)


def decode(video, folder, stats, grids=None):
    if grids is None:
        grids = [Profile(c) for c in CELLS]
    info = None
    offsets = {}
    with tempfile.TemporaryFile() as spool:
        for info, i, values in observations(video, grids, stats):
            if i in offsets:
                continue
            p = info.profile
            mid = threshold(values, p)
            if not p.check:
                # Without RS there is no corrected payload to compare against.
                pilots = values[p.positions[0]] > mid
                stats.population = "calibration bits"
                stats.errors += int(pilots[::2].sum() + (~pilots[1::2]).sum())
                stats.bits += len(pilots)
            packed = np.packbits(values[p.positions[2]] > mid)
            block = inner_decode(p, i, packed, stats)
            if block is not None:
                offsets[i] = spool.tell()
                spool.write(block)
        if info is None:
            raise ValueError(
                "No valid header. Check the original grid. Group counts unknown."
            )
        return save(recover(info, offsets, spool, stats), info, folder, stats)
