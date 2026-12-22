"""Bounded-memory FFmpeg transport. Chroma stays neutral."""

import subprocess as sp
from contextlib import contextmanager
from functools import lru_cache

import cv2
import numpy as np

FF = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]


class GrayWriter:
    def __init__(self, pipe, width, height):
        self.pipe = pipe
        self.chroma = bytes([128]) * (width * height // 2)

    def write(self, image):
        self.pipe.write(image)
        self.pipe.write(self.chroma)


@contextmanager
def writer(path, width, height, crf=12):
    args = FF + [
        "-n",
        "-f",
        "rawvideo",
        "-pixel_format",
        "yuv420p",
        "-video_size",
        f"{width}x{height}",
        "-framerate",
        "30",
        "-i",
        "pipe:0",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        str(crf),
        "-color_range",
        "tv",
        "-pix_fmt",
        "yuv420p",
        "-f",
        "mp4",
        str(path.absolute()),
    ]
    with sp.Popen(args, stdin=sp.PIPE) as proc:
        try:
            yield GrayWriter(proc.stdin, width, height)
        finally:
            proc.stdin.close()
        if proc.wait():
            raise ValueError("FFmpeg could not write video")


def frames(path):
    src = str(path.absolute())
    dims = sp.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=s=x:p=0",
            src,
        ]
    )
    width, height = (
        map(int, dims.splitlines()[0].split(b"x")[:2]) if dims.strip() else (0, 0)
    )
    if not (0 < width * height <= 8192**2):
        raise ValueError("Missing video or unsupported raster size")
    args = FF + [
        "-protocol_whitelist",
        "file",
        "-noautorotate",
        "-i",
        src,
        "-map",
        "0:v:0",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "gray",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    with sp.Popen(args, stdout=sp.PIPE) as proc:
        try:
            while raw := proc.stdout.read(width * height):
                yield np.frombuffer(raw, np.uint8).reshape(height, width)
            if proc.wait():
                raise ValueError("FFmpeg could not read video")
        finally:
            if proc.poll() is None:
                proc.terminate()


def render(bits, width, height):
    return cv2.resize(
        bits.astype(np.uint8) * 192 + 32,
        (width, height),
        interpolation=cv2.INTER_NEAREST_EXACT,
    )


@lru_cache(maxsize=32)
def axis(length, cells):
    step = length / cells
    span = max(1, round(step / 2))
    starts = np.rint((np.arange(cells) + 0.5) * step - span / 2).astype(int)
    return np.clip(starts, 0, length - span), span


def sample(frame, shape):
    """Average a central rectangle at each fractional grid centre."""
    y, h = axis(frame.shape[0], shape[0])
    x, w = axis(frame.shape[1], shape[1])
    if h * w > 1:
        frame = cv2.boxFilter(frame, -1, (w, h), anchor=(0, 0))
    return frame[np.ix_(y, x)].ravel()
