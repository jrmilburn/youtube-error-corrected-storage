# Static Drive

Store any file as black-and-white video static, then recover it and check the
bytes against SHA-256. Reed–Solomon coding and parity frames repair damage from
video compression.

This is an experiment. Survival on YouTube is unverified, so keep the original.
The static is reversible and provides no privacy.

## Install

Requires Python 3.11+ and FFmpeg with ffprobe, libx264 and libvpx-vp9 on `PATH`.

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[test]"
```

For much faster coding of large files, build the optional C extension. It is
used automatically when present.

```sh
pip install setuptools wheel cython
pip install --no-build-isolation --no-binary reedsolo --force-reinstall reedsolo==1.7.0 --config-settings="--build-option=--cythonize"
```

## Use

`staticdrive serve` opens a local web interface at <http://127.0.0.1:8717>.
Results are temporary, so download them before stopping the server.

```sh
staticdrive encode file.zip static.mp4
staticdrive decode static.mp4 recovered/
```

| Command | Purpose |
| --- | --- |
| `estimate FILE` | Compare the length and density of each profile |
| `simulate VIDEO` | Test recovery after H.264 and VP9 transcodes |
| `calibrate make VIDEO` | Create a video of known patterns |
| `calibrate read VIDEO` | Measure errors and suggest a profile |
| `naive encode\|decode` | Demonstrate damage without any correction |

Profiles are named by cell size in pixels (4, 8, 12, 16) and frames held (1–3).
The default is `--profile 8x2`. `--no-ecc` disables repair but keeps the
integrity checks. For a custom grid, pass the original `--resolution` and
`--cell` when decoding.

## Results

A local `simulate` run with 2 MiB of random data at the default profile:

| Codec | 1,000 kb/s | 3,000 kb/s | 6,000 kb/s |
| --- | --- | --- | --- |
| H.264 | Fail | Pass | Pass |
| VP9 | Pass | Pass | Pass |

Real platforms may use different codecs, bitrates and scaling.

## Develop

```sh
python -m pytest
```

See the [wire format](docs/FORMAT.md) for the frame layout and coding details.
