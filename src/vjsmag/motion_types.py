"""Bounded timestamps and raw samples from one local media snapshot."""

from dataclasses import dataclass
from fractions import Fraction

MAX_CLIP_BYTES = 48 * 1024**2
MAX_FRAMES = 240
MAX_SECONDS = 12
MAX_EDGE = 320
MAX_AUDIO_RATE = 48_000


@dataclass(frozen=True)
class Point:
    ordinal: int
    pts: int
    time_base: Fraction

    def __post_init__(self) -> None:
        if (type(self.ordinal) is not int or not 0 <= self.ordinal < MAX_FRAMES
                or type(self.pts) is not int or not -(2**53) < self.pts < 2**53
                or type(self.time_base) is not Fraction or not 0 < self.time_base <= 1
                or self.time_base.denominator > 10**9):
            raise ValueError("invalid_motion_timestamp")

    @property
    def seconds(self) -> Fraction:
        return self.pts * self.time_base

    def record(self) -> dict[str, int | str]:
        return {"ordinal": self.ordinal, "pts": self.pts, "time_base": str(self.time_base),
                "seconds": str(self.seconds)}


@dataclass(frozen=True)
class Audio:
    stream: int
    start: Fraction
    rate: int
    pcm_s16le: bytes
    time_base: Fraction

    def __post_init__(self) -> None:
        if (type(self.stream) is not int or not 0 <= self.stream <= 63
                or type(self.start) is not Fraction or type(self.time_base) is not Fraction
                or not 0 < self.time_base <= Fraction(1, 25) or self.time_base.denominator > 10**9
                or type(self.rate) is not int or not 8000 <= self.rate <= MAX_AUDIO_RATE
                or type(self.pcm_s16le) is not bytes or len(self.pcm_s16le) % 2
                or not 2 <= len(self.pcm_s16le) <= 2 * self.rate * MAX_SECONDS):
            raise ValueError("invalid_motion_audio")


@dataclass(frozen=True)
class Clip:
    stream: int
    width: int
    height: int
    original_width: int
    original_height: int
    points: tuple[Point, ...]
    luminance: tuple[bytes, ...]
    audio: Audio | None = None

    def __post_init__(self) -> None:
        if (type(self.stream) is not int or not 0 <= self.stream <= 63
                or any(type(v) is not int or not 16 <= v <= MAX_EDGE for v in (self.width, self.height))
                or any(type(v) is not int or not 16 <= v <= 4096 for v in (self.original_width, self.original_height))
                or self.original_width * self.original_height > 4096 * 2160
                or not 2 <= len(self.points) == len(self.luminance) <= MAX_FRAMES
                or self.points[-1].seconds - self.points[0].seconds >= MAX_SECONDS
                or any(type(raw) is not bytes or len(raw) != self.width * self.height for raw in self.luminance)):
            raise ValueError("invalid_motion_clip")
        if any(point.ordinal != index or point.time_base != self.points[0].time_base
               or index and point.seconds - self.points[index - 1].seconds < Fraction(1, 240) for index, point in enumerate(self.points)):
            raise ValueError("unordered_motion_pts")
