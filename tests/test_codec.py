import hashlib
import os
import random
import subprocess
import sys

import numpy as np
import pytest

from staticdrive import codec
from staticdrive.codec import (
    Stats,
    decode,
    encode,
    inner_decode,
    inner_encode,
    safe_name,
)
from staticdrive.format import Info, Profile, parse_header, unpack
from staticdrive.video import frames, writer


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "staticdrive", *args],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("length", [0, 1, 1024, 2 * 1024 * 1024])
def test_round_trip(tmp_path, length):
    src = tmp_path / "random file.bin"
    src.write_bytes(os.urandom(length))
    video = tmp_path / "data.mp4"
    encoded = cli("encode", src, video)
    assert encoded.returncode == 0, encoded.stderr
    decoded = cli("decode", video, tmp_path)
    assert decoded.returncode == 0, decoded.stderr
    assert "PASS " + hashlib.sha256(src.read_bytes()).hexdigest() in decoded.stdout
    assert (tmp_path / ("1-" + src.name)).read_bytes() == src.read_bytes()


@pytest.fixture(scope="module")
def recording(tmp_path_factory):
    folder = tmp_path_factory.mktemp("source")
    src = folder / "sample.dat"
    src.write_bytes(os.urandom(180000))
    video = folder / "source.mp4"
    info = encode(src, video)
    return src, video, info


@pytest.mark.parametrize("encoder", ["libx264", "libvpx-vp9"])
def test_transcode(recording, tmp_path, encoder):
    src, video, _ = recording
    out = tmp_path / "compressed.mkv"
    opts = (
        ["-preset", "veryfast", "-crf", "23"]
        if encoder == "libx264"
        else [
            "-deadline",
            "realtime",
            "-cpu-used",
            "6",
            "-row-mt",
            "1",
            "-crf",
            "27",
            "-b:v",
            "0",
        ]
    )
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            video,
            "-vf",
            "scale=1280:720,fps=24",
            "-c:v",
            encoder,
            *opts,
            out,
        ],
        check=True,
    )
    assert decode(out, tmp_path, Stats()).read_bytes() == src.read_bytes()


@pytest.mark.parametrize("too_many", [False, True])
def test_drop(recording, tmp_path, too_many):
    src, video, info = recording
    p = info.profile
    with src.open("rb") as f:
        order = [i for i, _ in codec.outer_encode(f, src.name.encode(), info)]
    assert order[:3] == [0, 40, 80]
    data = [i for i in order if i % 40 < 30 and i < 83]
    drop = (
        set(range(11))
        if too_many
        else set(random.Random(7).sample(data, round(len(data) * 0.1)))
    )
    out = tmp_path / "deleted.mp4"
    with writer(out, p.width, p.height) as pipe:
        for i, frame in enumerate(frames(video)):
            if order[i // p.hold] not in drop:
                pipe.write(frame)
    dest = tmp_path / "result"
    result = cli("decode", out, dest)
    if too_many:
        assert result.returncode and "group 0 short by 1" in result.stderr
        assert "FAIL" in result.stdout and not list(dest.iterdir())
    else:
        assert "Frames rebuilt    6" in result.stdout
        assert (dest / src.name).read_bytes() == src.read_bytes()


def test_burst_and_crc():
    p = Profile()
    data = os.urandom(p.capacity)
    enc = inner_encode(p, 5, data)
    enc[: 32 * p.blocks] ^= 7
    stats = Stats()
    assert inner_decode(p, 5, enc, stats) == data
    assert stats.corrected == 480 and stats.errors == 1440
    enc[32 * p.blocks] ^= 7
    assert inner_decode(p, 5, enc, stats) is None
    p = Profile(check=0)
    enc = inner_encode(p, 0, bytes(p.capacity))
    enc[0] ^= 1
    assert inner_decode(p, 0, enc, stats) is None


def test_majority():
    p = Profile()
    info = Info(p, 1, 12, bytes(32), 2)
    bits = np.tile(unpack(info.header(2)), (3, 1))
    for i in range(3):
        bits[i, i * 77] ^= 1
    assert parse_header(bits, p) == (info, 2)
    assert safe_name(b"../../a\\b.exe") == "b.exe"
    assert safe_name(b"..") == "recovered.bin"


def test_custom_and_digest(tmp_path):
    src = tmp_path / "x"
    src.write_bytes(os.urandom(2048))
    video = tmp_path / "custom.mp4"
    p = Profile(6, 3, 800, 600, 4, 2, 32)
    info = encode(src, video, p)
    assert decode(video, tmp_path, Stats(), [p]).read_bytes() == src.read_bytes()
    with pytest.raises(ValueError, match="mismatch"):
        codec.save([b"x" + bytes(2048)], info, tmp_path / "bad", Stats())
    assert not list((tmp_path / "bad").iterdir())


def test_reordered_mixed_damage_and_short_group(tmp_path, monkeypatch):
    # k=3 then k=1. Take exactly k valid shards from each group.
    p = Profile(cell=8, width=960, height=540, data=3, parity=2)
    src = tmp_path / "body.bin"
    src.write_bytes(os.urandom(p.capacity * 3))
    name, info = codec.describe(src, p)
    with src.open("rb") as source:
        blocks = dict(codec.outer_encode(source, name, info))

    def stream(_):
        for index in [7, 4, 3, 0, 1]:
            encoded = inner_encode(p, index, blocks[index])
            if index == 0:
                encoded[: 33 * p.blocks] ^= 255
            if index == 3:
                encoded[0] ^= 3
            bits = codec.grid_bits(info, index, encoded)
            yield codec.render(bits, p.width, p.height)

    monkeypatch.setattr(codec, "frames", stream)
    stats = Stats()
    dest = decode(None, tmp_path, stats, [p])
    assert dest.read_bytes() == src.read_bytes()
    assert (stats.rebuilt, stats.lost, stats.corrected, stats.errors) == (3, 4, 1, 2)


def test_repeat_soft_average(tmp_path, monkeypatch):
    p = Profile(check=0, parity=0)
    src = tmp_path / "tiny"
    src.write_bytes(b"data")
    name, info = codec.describe(src, p)
    with src.open("rb") as source:
        _, shard = next(codec.outer_encode(source, name, info))
    bits = codec.grid_bits(info, 0, inner_encode(p, 0, shard))

    def stream(_):
        for pos in p.positions[2][:2]:
            # A different bit is marginally across threshold in each copy.
            image = bits * 192 + 32
            image.flat[pos] = 120 if bits.flat[pos] else 136
            yield np.repeat(np.repeat(image, p.cell, axis=0), p.cell, axis=1)

    monkeypatch.setattr(codec, "frames", stream)
    stats = Stats()
    assert decode(None, tmp_path, stats, [p]).read_bytes() == b"data"
    assert stats.read == 2 and stats.lost == 0


def test_untrusted_path_and_symlink(tmp_path):
    raw = b"../dir/..\\output"
    src = b"harmless"
    info = Info(Profile(), 1, len(src), hashlib.sha256(src).digest(), len(raw))
    (tmp_path / "output").symlink_to(tmp_path / "target")
    dest = codec.save([raw + src], info, tmp_path, Stats())
    assert dest == tmp_path / "1-output" and not (tmp_path / "target").exists()
    assert not dest.stat().st_mode & 0o111


def test_no_ecc_cli(tmp_path):
    src = tmp_path / "sample.bin"
    src.write_bytes(os.urandom(7400))
    video = tmp_path / "uncoded.mp4"
    result = cli("encode", src, video, "--no-ecc")
    assert result.returncode == 0, result.stderr
    assert "4 frames" in result.stdout
    estimate = cli("estimate", src, "--no-error-correction")
    assert (
        next(
            row for row in estimate.stdout.splitlines() if row.startswith("8x2")
        ).split()[1]
        == "4"
    )
    stats = Stats()
    observed = list(codec.observations(video, [Profile()], stats))
    assert [i for _, i, _ in observed] == [0, 1]
    assert observed[0][0].profile == Profile(check=0, parity=0)
    result = cli("decode", video, tmp_path / "out")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "out" / src.name).read_bytes() == src.read_bytes()
    assert "calibration bits" in result.stdout


def test_no_ecc_rejects_single_damaged_bit(tmp_path, monkeypatch):
    p = Profile().without_correction()
    src = tmp_path / "x"
    src.write_bytes(b"hello")
    name, info = codec.describe(src, p)
    with src.open("rb") as f:
        index, block = next(codec.outer_encode(f, name, info))
    payload = inner_encode(p, index, block)
    payload[0] ^= 1
    bits = codec.grid_bits(info, index, payload)
    monkeypatch.setattr(
        codec, "frames", lambda _: [codec.render(bits, p.width, p.height)]
    )
    stats = Stats()
    with pytest.raises(ValueError, match="group 0 short by 1"):
        decode(None, tmp_path / "out", stats)
    assert not stats.passed and stats.lost == 1
    assert stats.rebuilt == stats.corrected == 0
    assert not list((tmp_path / "out").iterdir())
