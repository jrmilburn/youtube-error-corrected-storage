import subprocess

from staticdrive.codec import encode
from staticdrive.experiments import make, read, simulate
from staticdrive.format import Profile


def test_calibrate(tmp_path):
    path = tmp_path / "cal.mp4"
    make(path, 3)
    scaled = tmp_path / "small.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            path,
            "-vf",
            "scale=1280:720",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            scaled,
        ],
        check=True,
    )
    assert read(scaled) == Profile(4, 1)


def test_simulate(tmp_path, capsys):
    path = tmp_path / "in.mp4"
    src = tmp_path / "file"
    src.write_bytes(b"abc" * 1500)
    encode(src, path)
    simulate(path, [Profile()], [1000, 6000])
    result = capsys.readouterr().out
    assert result.count("SHA-256") == 4 and "PASS" in result
