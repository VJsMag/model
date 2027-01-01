"""FFmpeg and explicitly approved local model adapters. All tools run without networking."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import stat
from typing import Any

from .lineage import text
from .media_local import isolated_process, private_root
from .media_types import (
    MAX_FRAME_EDGE, Frame, Metadata, PCM, Point, Speech, Track, TrackKind, Visual, VisualKind, canonical, digest,
)

_INPUT = (
    "-protocol_whitelist", "pipe", "-format_whitelist", "matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,wav",
    "-probesize", "4194304", "-analyzeduration", "3000000",
)
_PROBE_CAP = 2 * 1024**2
_EDGE = 96


def _json(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw, parse_float=Decimal)
    except (ValueError, RecursionError):
        raise ValueError("invalid_local_media_response") from None
    if type(value) is not dict:
        raise ValueError("invalid_local_media_response")
    return value


def _number(value: object) -> Fraction:
    if type(value) is str and 0 < len(value) <= 64:
        # Keep exponents out of externally supplied rational and decimal strings.
        if any(char not in "0123456789-./" for char in value):
            raise ValueError("invalid_local_media_time")
        try:
            return Fraction(value)
        except (ValueError, ZeroDivisionError):
            pass
    if type(value) is int:
        return Fraction(value)
    if type(value) is Decimal and value.is_finite():
        exponent = value.as_tuple().exponent
        if type(exponent) is int and abs(exponent) <= 18 and abs(value) <= 10**12:
            return Fraction(value)
    raise ValueError("invalid_local_media_time")


def _int(value: object) -> int:
    result = _number(value)
    if result.denominator != 1 or abs(result) > 2**62:
        raise ValueError("invalid_local_media_position")
    return result.numerator


def _optional(value: object) -> int | None:
    return None if value is None or value == "N/A" else _int(value)


def _string(value: object) -> str:
    if type(value) is not str:
        raise ValueError("missing_local_media_string")
    return value


def probe_metadata(raw: bytes) -> Metadata:
    data = _json(raw)
    description = data.get("format")
    streams = data.get("streams")
    if type(description) is not dict or type(streams) is not list:
        raise ValueError("incomplete_media_metadata")
    tracks = []
    for row in streams:
        if type(row) is not dict:
            raise ValueError("incomplete_media_stream")
        if row.get("codec_type") not in {"audio", "video"} or row.get("disposition", {}).get("attached_pic") == 1:
            continue
        tracks.append(Track(
            _int(row.get("index")), TrackKind(row["codec_type"]), _string(row.get("codec_name")),
            _number(row.get("time_base")), _optional(row.get("start_pts")), _optional(row.get("duration_ts")),
            _optional(row.get("width")), _optional(row.get("height")), _optional(row.get("sample_rate")),
        ))
    start = description.get("start_time")
    known = tuple(track.start_pts * track.time_base for track in tracks if track.start_pts is not None)
    if known:
        origin = min(known)
    elif start is not None and start != "N/A":
        origin = _number(start)
    else:
        raise ValueError("media_origin_unavailable")
    duration = _number(description.get("duration"))
    container = description.get("format_name")
    return Metadata(_string(container), duration, origin, tuple(tracks))


def frame_positions(raw: bytes, metadata: Metadata, track: Track) -> tuple[Point, ...]:
    data = _json(raw).get("frames")
    if type(data) is not list or not 1 <= len(data) <= 14_400:
        raise ValueError("invalid_frame_inventory")
    points = []
    before = None
    for ordinal, row in enumerate(data):
        if type(row) is not dict:
            raise ValueError("invalid_frame_inventory")
        pts = _int(row.get("pts"))
        position = pts * track.time_base - metadata.origin
        if before is not None and position <= before or not 0 <= position < metadata.duration:
            raise ValueError("nonmonotonic_frame_pts")
        before = position
        points.append(Point(track.index, ordinal, pts, track.time_base, position))
    return tuple(points)


def select_frames(points: tuple[Point, ...], limit: int, duration: Fraction) -> tuple[Point, ...]:
    if not 1 <= limit <= 24 or not points:
        raise ValueError("invalid_frame_sample_limit")
    selected: list[Point] = []
    cursor = 0
    for index in range(limit):
        target = duration * index / limit
        while cursor + 1 < len(points) and points[cursor].at < target:
            cursor += 1
        if not selected or selected[-1] != points[cursor]:
            selected.append(points[cursor])
    return tuple(selected)


def _audio_extent(raw: bytes, metadata: Metadata, track: Track) -> tuple[Fraction, int]:
    data = _json(raw).get("frames")
    rate = track.sample_rate
    if type(data) is not list or not data or rate is None or track.time_base > Fraction(1, 50):
        raise ValueError("unsupported_audio_timeline")
    count = 0
    first = None
    before = None
    for row in data:
        if type(row) is not dict:
            raise ValueError("invalid_audio_frame")
        position = _int(row.get("pts")) * track.time_base - metadata.origin
        if first is None:
            first = position
        samples = _int(row.get("nb_samples"))
        if (samples < 1 or before is not None and position <= before
                or abs(position - first - Fraction(count, rate)) > track.time_base):
            raise ValueError("unsupported_audio_discontinuity")
        count += samples
        before = position
    if first is None or not 0 <= first < first + Fraction(count, rate) <= metadata.duration:
        raise ValueError("audio_outside_exact_media_range")
    return first, count


class FFmpeg:
    """A bounded single-stream decoder using native PTS and a pipe-only demuxer list."""

    def _invoke(self, tool: str, args: tuple[str, ...], raw: bytes, cap: int) -> bytes:
        return isolated_process((f"/usr/bin/{tool}", *args), raw, cap)

    def probe(self, raw: bytes) -> Metadata:
        data = self._invoke("ffprobe", (
            "-v", "error", "-max_alloc", "67108864", *_INPUT, "-show_entries",
            "format=format_name,duration,start_time:stream=index,codec_type,codec_name,time_base,start_pts,duration_ts,"
            "width,height,sample_rate:stream_disposition=attached_pic", "-of", "json", "-i", "pipe:0",
        ), raw, _PROBE_CAP)
        return probe_metadata(data)

    def _frames(self, raw: bytes, track: Track, fields: str) -> bytes:
        return self._invoke("ffprobe", (
            "-v", "error", "-max_alloc", "67108864", *_INPUT, "-select_streams", str(track.index),
            "-show_frames", "-show_entries", f"frame={fields}", "-of", "json", "-i", "pipe:0",
        ), raw, _PROBE_CAP)

    def frames(self, raw: bytes, metadata: Metadata, limit: int) -> tuple[Frame, ...]:
        track = metadata.first(TrackKind.VIDEO)
        if track is None:
            return ()
        positions = frame_positions(self._frames(raw, track, "pts"), metadata, track)
        picked = select_frames(positions, limit, metadata.duration)
        expression = "+".join(f"eq(n\\,{point.ordinal})" for point in picked)
        filter_chain = (
            f"select={expression},scale={_EDGE}:{_EDGE}:force_original_aspect_ratio=decrease,"
            f"pad={_EDGE}:{_EDGE}:(ow-iw)/2:(oh-ih)/2"
        )
        extent = _EDGE * _EDGE * 3
        pixels = self._invoke("ffmpeg", (
            "-hide_banner", "-loglevel", "error", "-nostdin", "-max_alloc", "67108864", "-threads", "1",
            *_INPUT, "-i", "pipe:0", "-map", f"0:{track.index}", "-an", "-sn", "-dn", "-filter_threads", "1",
            "-vf", filter_chain, "-frames:v", str(len(picked)), "-fps_mode", "passthrough", "-pix_fmt", "rgb24",
            "-c:v", "rawvideo", "-threads", "1", "-f", "rawvideo", "pipe:1",
        ), raw, extent * len(picked))
        if len(pixels) != extent * len(picked):
            raise ValueError("sampled_frame_count_mismatch")
        return tuple(Frame(point, _EDGE, _EDGE, pixels[i * extent:(i + 1) * extent]) for i, point in enumerate(picked))

    def audio(self, raw: bytes, metadata: Metadata) -> PCM | None:
        track = metadata.first(TrackKind.AUDIO)
        if track is None or track.sample_rate is None:
            return None
        start, count = _audio_extent(self._frames(raw, track, "pts,nb_samples"), metadata, track)
        samples = self._invoke("ffmpeg", (
            "-hide_banner", "-loglevel", "error", "-nostdin", "-max_alloc", "67108864", "-threads", "1",
            *_INPUT, "-i", "pipe:0", "-map", f"0:{track.index}", "-vn", "-sn", "-dn", "-ac", "1",
            "-ar", str(track.sample_rate), "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1",
        ), raw, count * 2)
        if len(samples) != count * 2:
            raise ValueError("decoded_pcm_sample_count_mismatch")
        return PCM(track.index, start, track.sample_rate, samples)


@dataclass(frozen=True)
class ApprovedModel:
    """A local operator supplies an explicit approval for each executable and weight artifact."""

    root: Path
    worker: str
    worker_sha256: str
    weights: str
    artifact_sha256: str
    label: str
    license: str
    operation: str
    operator_approved: bool

    def __post_init__(self) -> None:
        for value in (self.worker, self.weights):
            if (not value or Path(value).name != value or value in {".", ".."} or "\\" in value
                    or any(char.isspace() or ord(char) < 32 for char in value)):
                raise ValueError("invalid_model_artifact_path")
        digest(self.worker_sha256)
        digest(self.artifact_sha256)
        text(self.label, limit=80)
        text(self.license, limit=128)
        if self.operation not in {"whisper_transcribe", "technical_vision"} or self.operator_approved is not True:
            raise ValueError("approved_local_media_model_required")


def _file_stamp(path: Path) -> tuple[int, int, int, int, int]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 1 <= info.st_size <= 16 * 1024**3:
        raise ValueError("unsupported_local_model_artifact")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class LocalModelWorker:
    def __init__(self, approval: ApprovedModel) -> None:
        self.approval = approval
        root = private_root(approval.root)
        self.worker = root / approval.worker
        self.model = root / approval.weights
        self.pins = (_file_stamp(self.worker), _file_stamp(self.model))
        for path, digest_value in ((self.worker, approval.worker_sha256), (self.model, approval.artifact_sha256)):
            with path.open("rb") as stream:
                value = sha256()
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    value.update(block)
            if value.hexdigest() != digest_value:
                raise ValueError("local_model_fingerprint_mismatch")
        self._verify()

    def _verify(self) -> None:
        if self.pins != (_file_stamp(self.worker), _file_stamp(self.model)):
            raise ValueError("local_model_revision_changed")

    def invoke(self, payload: dict[str, object]) -> dict[str, Any]:
        self._verify()
        raw = canonical(payload | {"operation": self.approval.operation, "weights": "/model"}).encode()
        capture = isolated_process(("/worker",), raw, 65_536,
                                   mounts=((self.worker, "/worker"), (self.model, "/model")))
        self._verify()
        return _json(capture)


class WhisperCompatible:
    """Read bounded Whisper-style segment JSON from a local approved worker shim."""

    def __init__(self, worker: LocalModelWorker) -> None:
        if worker.approval.operation != "whisper_transcribe":
            raise ValueError("incorrect_model_operation")
        self.worker = worker

    @property
    def label(self) -> str:
        return self.worker.approval.label

    def transcribe(self, audio: PCM) -> tuple[Speech, ...]:
        record = self.worker.invoke({"encoding": "s16le", "channels": 1, "sample_rate": audio.rate,
                                     "pcm": base64.b64encode(audio.samples).decode("ascii")})
        rows = record.get("segments")
        if set(record) != {"segments"} or type(rows) is not list or len(rows) > 256:
            raise ValueError("invalid_local_speech_response")
        values = []
        for row in rows:
            if type(row) is not dict or not {"start", "end", "text"} <= row.keys() or row.keys() - {
                "start", "end", "text", "speaker_cluster",
            }:
                raise ValueError("invalid_local_speech_segment")
            first = round(_number(row["start"]) * audio.rate)
            last = round(_number(row["end"]) * audio.rate)
            values.append(Speech(first, last, row["text"], row.get("speaker_cluster")))
        return tuple(values)


class ApprovedVision:
    """Accept only bounded technical labels, OCR candidates and typed hypotheses."""

    def __init__(self, worker: LocalModelWorker) -> None:
        if worker.approval.operation != "technical_vision":
            raise ValueError("incorrect_model_operation")
        self.worker = worker

    @property
    def label(self) -> str:
        return self.worker.approval.label

    def observe(self, frame: Frame) -> tuple[Visual, ...]:
        if max(frame.width, frame.height) > MAX_FRAME_EDGE:
            raise ValueError("oversized_model_frame")
        record = self.worker.invoke({"encoding": "rgb24", "width": frame.width, "height": frame.height,
                                     "pixels": base64.b64encode(frame.rgb).decode("ascii")})
        rows = record.get("observations")
        if set(record) != {"observations"} or type(rows) is not list or len(rows) > 16:
            raise ValueError("invalid_local_vision_response")
        values = []
        for row in rows:
            if (type(row) is not dict or set(row) != {"kind", "label", "region"}
                    or type(row["region"]) is not list or len(row["region"]) != 4):
                raise ValueError("invalid_local_visual_candidate")
            x, y, width, height = row["region"]
            values.append(Visual(VisualKind(row["kind"]), row["label"], (x, y, width, height)))
        return tuple(values)
