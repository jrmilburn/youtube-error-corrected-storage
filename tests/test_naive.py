import os
import subprocess

from staticdrive import naive
from staticdrive.codec import Stats
from staticdrive.video import frames, writer


def test_uncoded(tmp_path):
    path = tmp_path / "x.dat"
    path.write_bytes(os.urandom(160000))
    out = tmp_path / "demo.mp4"
    naive.encode(path, out)
    stats = Stats()
    assert naive.decode(out, tmp_path, stats).read_bytes() == path.read_bytes()
    assert stats.passed
    damaged = tmp_path / "damaged.mp4"
    with writer(damaged, 1920, 1080) as pipe:
        for frame in frames(out):
            frame = frame.copy()
            frame[80:100, :200] = 0
            pipe.write(frame)
    stats = Stats()
    result = naive.decode(damaged, tmp_path, stats)
    assert not stats.passed and result.suffix == ".corrupt"
    assert result.stat().st_size == path.stat().st_size
    small = tmp_path / "tiny.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            out,
            "-vf",
            "scale=320:180",
            "-c:v",
            "libx264",
            small,
        ],
        check=True,
    )
    stats = Stats()
    result = naive.decode(small, tmp_path, stats)
    assert not stats.passed and result.stat().st_size and result.suffix == ".corrupt"
