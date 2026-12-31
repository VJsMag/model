"""Contracts for bounded, display-referred RGB frames and composition evidence."""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from hashlib import sha256
import re

MAX_EDGE = 4096
MAX_PIXELS = 4096 * 2160
MAX_INPUT = MAX_PIXELS * 3 + 1024
MAX_FRAMES = 8
MAX_SEQUENCE_PIXELS = 2 * MAX_PIXELS
SAMPLE_EDGE = 128
PROFILE = "srgb-rgb8-full"


class Context(StrEnum):
    VJ_FRAME = "vj_frame"
    PROJECTION = "projection_artwork"
    MOTION_GRAPHICS = "motion_graphics"
    INSTALLATION = "installation"


@dataclass(frozen=True)
class Raster:
    width: int
    height: int
    rgb: bytes

    def __post_init__(self) -> None:
        if (type(self.width) is not int or type(self.height) is not int
                or not 1 <= self.width <= MAX_EDGE or not 1 <= self.height <= MAX_EDGE
                or self.width * self.height > MAX_PIXELS or type(self.rgb) is not bytes
                or len(self.rgb) != self.width * self.height * 3):
            raise ValueError("invalid_composition_raster")

    @property
    def digest(self) -> str:
        # Include the shape so an identical byte string cannot authorize a different rectangle.
        checksum = sha256(f"{PROFILE}:{self.width}:{self.height}:".encode())
        checksum.update(self.rgb)
        return checksum.hexdigest()


@dataclass(frozen=True)
class Point:
    stream: int
    ordinal: int
    pts: int
    time_base: Fraction

    def __post_init__(self) -> None:
        if (type(self.stream) is not int or not 0 <= self.stream <= 63
                or type(self.ordinal) is not int or not 0 <= self.ordinal <= 10_000_000
                or type(self.pts) is not int or not -(2**53) < self.pts < 2**53
                or type(self.time_base) is not Fraction or not 0 < self.time_base <= 1
                or self.time_base.denominator > 10**9):
            raise ValueError("invalid_composition_timebase")

    @property
    def seconds(self) -> Fraction:
        return self.pts * self.time_base

    def record(self) -> dict[str, int | str]:
        return {"stream": self.stream, "ordinal": self.ordinal, "pts": self.pts,
                "time_base": str(self.time_base), "seconds": str(self.seconds)}


@dataclass(frozen=True)
class Frame:
    raster: Raster
    point: Point | None = None


@dataclass(frozen=True)
class Region:
    """Half-open rectangle in pixels of the original raster, origin at top left."""

    x0: int
    y0: int
    x1: int
    y1: int


@dataclass(frozen=True)
class Metric:
    id: str
    value: int | float | str | None
    unit: str
    region: Region | None = None


# A bounded interchange subset: P6, 8-bit, RGB order, exactly one image and no extra data.
_HEADER = re.compile(rb"P6[ \t\r\n]+([0-9]{1,4})[ \t\r\n]+([0-9]{1,4})[ \t\r\n]+255(?:\r\n|[ \t\n\r])")


def read_ppm(raw: bytes) -> Raster:
    if type(raw) is not bytes or len(raw) > MAX_INPUT:
        raise ValueError("composition_input_limit")
    header = _HEADER.match(raw[:1024])
    if header is None:
        raise ValueError("composition_requires_rgb8_ppm")
    return Raster(int(header[1]), int(header[2]), raw[header.end():])


def write_ppm(raster: Raster) -> bytes:
    return f"P6\n{raster.width} {raster.height}\n255\n".encode("ascii") + raster.rgb
