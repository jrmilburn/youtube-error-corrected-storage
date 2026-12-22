import argparse
import subprocess
import sys
from pathlib import Path

from . import experiments, naive
from .codec import Stats, decode, encode
from .format import CELLS, Profile

PROFILES = {
    f"{cell}x{hold}": Profile(cell, hold)
    for cell in sorted(CELLS)
    for hold in (1, 2, 3)
}
PROFILES["default"] = Profile()


def resolution(value):
    try:
        width, height = map(int, value.lower().split("x"))
        return width, height
    except ValueError:
        raise argparse.ArgumentTypeError("Expected WIDTHxHEIGHT") from None


def grid_options(parser):
    parser.add_argument("--profile", choices=PROFILES)
    parser.add_argument("--cell", type=int)
    parser.add_argument("--resolution", type=resolution, default=(1920, 1080))


def grids(args):
    if args.cell is not None or args.profile:
        cell = args.cell if args.cell is not None else PROFILES[args.profile].cell
        return [Profile(cell, 2, *args.resolution)]
    choices = [
        Profile(c, 2, *args.resolution)
        for c in CELLS
        if (args.resolution[0] // c) * (args.resolution[1] // c) >= 3832
    ]
    if not choices:
        raise ValueError("No preset grid fits this resolution. Specify --cell.")
    return choices


def correction_option(parser):
    parser.add_argument(
        "--no-ecc",
        "--no-error-correction",
        action="store_true",
        help="disable Reed–Solomon and parity frames, keeping CRC and SHA-256 checks",
    )


def estimate(path, no_ecc=False):
    size = path.stat().st_size
    print("Profile    Frames   Seconds    File B/s   Net bits/cell")
    for key, p in PROFILES.items():
        if key == "default":
            continue
        if no_ecc:
            p = p.without_correction()
        count = p.frames(p.total(size, len(path.name.encode()))) * p.hold
        print(
            f"{key:<8} {count:8} {count / 30:9.2f} {size * 30 / count:11.1f} {8 * size / count / p.count:15.4f}"
        )


def parser():
    root = argparse.ArgumentParser(
        prog="staticdrive", description="Store files in monochrome TV static."
    )
    commands = root.add_subparsers(dest="command", required=True)
    enc = commands.add_parser("encode", help="write a static MP4")
    enc.add_argument("file", type=Path)
    enc.add_argument("out", type=Path)
    grid_options(enc)
    correction_option(enc)
    enc.add_argument("--hold", type=int)
    enc.add_argument("--data", type=int, default=30)
    enc.add_argument("--parity", type=int)
    enc.add_argument("--rs-parity", type=int)
    dec = commands.add_parser("decode", help="recover a SHA-256 verified file")
    dec.add_argument("video", type=Path)
    dec.add_argument("folder", type=Path)
    grid_options(dec)
    est = commands.add_parser("estimate", help="compare profiles")
    est.add_argument("file", type=Path)
    correction_option(est)
    cal = commands.add_parser("calibrate", help="measure known static patterns")
    cal.add_argument("action", choices=("make", "read"))
    cal.add_argument("video", type=Path)
    cal.add_argument("--samples", type=int, default=30)
    sim = commands.add_parser("simulate", help="test H.264 and VP9 locally")
    sim.add_argument("video", type=Path)
    sim.add_argument(
        "--rates", nargs="+", type=int, default=[1000, 3000, 6000], metavar="KBPS"
    )
    grid_options(sim)
    demo = commands.add_parser("naive", help="2 px demonstration without correction")
    demo.add_argument("action", choices=("encode", "decode"))
    demo.add_argument("source", type=Path)
    demo.add_argument("destination", type=Path)
    web = commands.add_parser("serve", help="open a local browser workspace")
    web.add_argument("--port", type=int, default=8717)
    return root


def run(a):
    if a.command == "serve":
        from .server import serve

        serve(a.port)
    elif a.command == "naive":
        if a.action == "encode":
            info = naive.encode(a.source, a.destination)
            print(
                f"Wrote {a.destination}  {info.total} frames\nSHA-256  {info.digest.hex()}"
            )
        else:
            stats = Stats()
            try:
                print(f"Wrote {naive.decode(a.source, a.destination, stats)}")
                return int(not stats.passed)
            finally:
                print(stats)
    elif a.command == "calibrate":
        if a.action == "make":
            experiments.make(a.video, a.samples)
            print(f"Wrote {a.video}  12 sections")
        else:
            experiments.read(a.video)
    elif a.command == "simulate":
        return experiments.simulate(a.video, grids(a), a.rates)
    elif a.command == "estimate":
        estimate(a.file, a.no_ecc)
    elif a.command == "encode":
        base = PROFILES[a.profile or "default"]
        if a.no_ecc:
            if a.parity or a.rs_parity:
                raise ValueError("--no-ecc conflicts with nonzero parity settings")
            base = base.without_correction()
        p = Profile(
            a.cell if a.cell is not None else base.cell,
            a.hold if a.hold is not None else base.hold,
            *a.resolution,
            a.data,
            base.parity if a.parity is None else a.parity,
            base.check if a.rs_parity is None else a.rs_parity,
        )
        info = encode(a.file, a.out, p)
        print(
            f"Wrote {a.out}  {p.frames(info.total) * p.hold} frames\nSHA-256  {info.digest.hex()}"
        )
    elif a.command == "decode":
        stats = Stats()
        try:
            print(f"Recovered {decode(a.video, a.folder, stats, grids(a))}")
        finally:
            print(stats)


def main():
    try:
        return run(parser().parse_args())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"staticdrive: {error}", file=sys.stderr)
        return 1
