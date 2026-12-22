import hashlib
import os

import numpy as np
import pytest

from staticdrive.format import Info, Profile, grid_bits, mask, parse_header, threshold
from staticdrive.video import frames, render, sample, writer


@pytest.mark.parametrize("length", [0, 1, 1024, 2 * 1024 * 1024])
def test_lossless_transport(tmp_path, length):
    p = Profile(check=0, parity=0, hold=1)
    src = os.urandom(length)
    stream = b"x" + src
    info = Info(p, p.total(length, 1), length, hashlib.sha256(src).digest(), 1)
    path = tmp_path / "test.mp4"
    block = p.blocks * 255
    with writer(path, p.width, p.height, crf=0) as pipe:
        for i in range(info.total):
            data = stream[i * p.capacity : (i + 1) * p.capacity].ljust(block, b"\0")
            encoded = np.frombuffer(data, np.uint8) ^ mask(i, block)
            pipe.write(render(grid_bits(info, i, encoded), p.width, p.height))
    out = bytearray()
    for i, frame in enumerate(frames(path)):
        values = sample(frame, p.shape)
        bits = values > threshold(values, p)
        assert parse_header(bits[p.positions[1]], p) == (info, i)
        out.extend((np.packbits(bits[p.positions[2]]) ^ mask(i, block))[:-4].tobytes())
    assert out[: len(stream)] == stream
    assert hashlib.sha256(out[1 : length + 1]).digest() == info.digest
