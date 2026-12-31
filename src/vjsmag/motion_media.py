"""FFmpeg pipe adapters for short clips with an exact native presentation timeline."""

from collections.abc import Callable
from fractions import Fraction
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile

from .motion_types import Audio, Clip, MAX_CLIP_BYTES, MAX_EDGE, MAX_FRAMES, MAX_SECONDS, Point
from .workstation_files import unique

Runner = Callable[[tuple[str, ...], bytes, int], bytes]
_PROBE_CAP = 512 * 1024
_INPUT = (
    "-protocol_whitelist", "pipe", "-format_whitelist", "matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,nut",
    "-probesize", "4194304", "-analyzeduration", "3000000",
)
_PLUGINS = {
    "video": {"ffv1", "rawvideo", "h264", "hevc", "vp8", "vp9", "av1", "prores", "mpeg4"},
    "audio": {"pcm_s16le", "pcm_s24le", "pcm_f32le", "aac", "opus", "flac", "vorbis"},
}


class IsolationUnavailable(ValueError):
    pass


@lru_cache(maxsize=1)
def _sandbox() -> tuple[str, ...]:
    bwrap = Path("/usr/bin/bwrap")
    if sys.platform != "linux" or not bwrap.is_file() or not Path("/usr/bin/prlimit").is_file():
        raise IsolationUnavailable("motion_namespace_unavailable")
    command = [str(bwrap), "--unshare-all", "--die-with-parent", "--clearenv", "--ro-bind", "/usr", "/usr",
               "--dev", "/dev", "--tmpfs", "/tmp", "--chdir", "/tmp", "--setenv", "LANG", "C"]
    for name in ("/lib", "/lib64", "/bin"):
        path = Path(name)
        if path.is_symlink():
            command.extend(("--symlink", os.readlink(path), name))
        elif path.is_dir():
            command.extend(("--ro-bind", name, name))
    if Path("/etc/ld.so.cache").exists():
        command.extend(("--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache"))
    try:
        check = subprocess.run([*command, "/usr/bin/true"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={}, timeout=4)
    except (OSError, subprocess.SubprocessError):
        raise IsolationUnavailable("motion_namespace_unavailable") from None
    if check.returncode:
        raise IsolationUnavailable("motion_namespace_unavailable")
    return tuple(command)


def _bounded(argv: tuple[str, ...], raw: bytes, cap: int) -> bytes:
    limits = (f"--fsize={cap}", "--as=2147483648", "--cpu=12", "--nofile=64", "--core=0", "--")
    # Keep prlimit outside the tool namespace and bound output before reading it into Python.
    with tempfile.TemporaryFile() as output, subprocess.Popen(
        ("/usr/bin/prlimit", *limits, *argv), stdin=subprocess.PIPE, stdout=output,
        stderr=subprocess.DEVNULL, start_new_session=True, env={"LANG": "C", "PATH": "/usr/bin:/bin"},
    ) as child:
        try:
            child.communicate(raw, timeout=16)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
            raise ValueError("local_motion_tool_timeout") from None
        if child.returncode:
            raise ValueError("local_motion_tool_failed")
        output.seek(0)
        data = output.read(cap + 1)
    if len(data) > cap:
        raise ValueError("local_motion_output_limit")
    return data


def isolated(argv: tuple[str, ...], raw: bytes, cap: int) -> bytes:
    return _bounded((*_sandbox(), *argv), raw, cap)


def _number(value: object) -> int:
    if type(value) is int and -(2**53) < value < 2**53:
        return value
    if type(value) is str and re.fullmatch(r"-?\d{1,16}", value):
        return _number(int(value))
    raise ValueError("invalid_native_media_integer")


def _rate(value: object) -> Fraction:
    if type(value) is not str or re.fullmatch(r"[1-9]\d{0,8}/[1-9]\d{0,8}", value) is None:
        raise ValueError("invalid_native_time_base")
    return Fraction(value)


def _ffprobe(invoke: Runner, raw: bytes, args: tuple[str, ...], field: str, limit: int) -> list[dict]:
    answer = json.loads(invoke(("/usr/bin/ffprobe", "-v", "error", "-max_alloc", "67108864", "-threads", "1",
                                *_INPUT, *args, "-of", "json", "-i", "pipe:0"), raw, _PROBE_CAP),
                        object_pairs_hook=unique)
    rows = answer.get(field) if type(answer) is dict else None
    if type(rows) is not list or not 1 <= len(rows) <= limit or any(type(row) is not dict for row in rows):
        raise ValueError("unsupported_or_oversized_media_inventory")
    return rows


def _stream(rows: list[dict], kind: str) -> dict | None:
    eligible = [row for row in rows if row.get("codec_type") == kind
                and row.get("disposition", {}).get("attached_pic") != 1]
    if len(eligible) > 1:
        raise ValueError("motion_requires_one_stream_per_kind")
    if not eligible:
        return None
    row = eligible[0]
    if row.get("codec_name") not in _PLUGINS[kind] or not 0 <= _number(row["index"]) <= 63:
        raise ValueError("unapproved_motion_codec_or_stream")
    return row


def _positions(invoke: Runner, raw: bytes, stream: int, fields: str, limit: int) -> list[dict]:
    return _ffprobe(invoke, raw, ("-select_streams", str(stream), "-show_frames", "-show_entries", f"frame={fields}"),
                    "frames", limit)


def _audio(invoke: Runner, raw: bytes, row: dict) -> Audio:
    index, rate = _number(row["index"]), _number(row["sample_rate"])
    unit = _rate(row["time_base"])
    if not 8000 <= rate <= 48000 or unit > Fraction(1, 25) or not 1 <= _number(row["channels"]) <= 2:
        raise ValueError("unsupported_motion_audio_format")
    frames = _positions(invoke, raw, index, "pts,nb_samples", 4096)
    count = 0
    start = _number(frames[0]["pts"]) * unit
    previous = None
    for frame in frames:
        pts, size = _number(frame["pts"]), _number(frame["nb_samples"])
        if (size <= 0 or previous is not None and pts <= previous
                or abs(pts * unit - (start + Fraction(count, rate))) > unit):
            raise ValueError("discontinuous_motion_audio")
        previous = pts
        count += size
    if count > rate * MAX_SECONDS:
        raise ValueError("motion_audio_duration_limit")
    pcm = invoke(("/usr/bin/ffmpeg", "-v", "error", "-nostdin", "-max_alloc", "67108864", "-threads", "1",
                  *_INPUT, "-i", "pipe:0", "-map", f"0:{index}", "-vn", "-sn", "-dn", "-ac", "1",
                  "-ar", str(rate), "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"), raw, count * 2)
    if len(pcm) != count * 2:
        raise ValueError("motion_audio_sample_count_mismatch")
    return Audio(index, start, rate, pcm, unit)


def decode(raw: bytes, *, audio: bool = False, invoke: Runner = isolated) -> Clip:
    """Decode every bounded display frame. The default runner requires kernel isolation."""
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_CLIP_BYTES or type(audio) is not bool:
        raise ValueError("motion_input_limit")
    streams = _ffprobe(invoke, raw, ("-show_streams", "-show_entries",
                       "stream=index,codec_type,codec_name,time_base,width,height,sample_rate,channels:stream_disposition=attached_pic"),
                       "streams", 8)
    video = _stream(streams, "video")
    if video is None:
        raise ValueError("motion_video_stream_required")
    stream, source_width, source_height = (_number(video[field]) for field in ("index", "width", "height"))
    if not (16 <= source_width <= 4096 and 16 <= source_height <= 4096 and source_width * source_height <= 4096 * 2160):
        raise ValueError("motion_source_dimensions")
    ratio = min(1., MAX_EDGE / max(source_width, source_height))
    width, height = round(source_width * ratio), round(source_height * ratio)
    if min(width, height) < 16:
        raise ValueError("motion_processed_dimensions")
    base = _rate(video["time_base"])
    rows = _positions(invoke, raw, stream, "pts,width,height", MAX_FRAMES)
    if any((_number(row["width"]), _number(row["height"])) != (source_width, source_height) for row in rows):
        raise ValueError("motion_video_dimensions_changed")
    points = tuple(Point(i, _number(row["pts"]), base) for i, row in enumerate(rows))
    if (len(points) < 2 or points[-1].seconds - points[0].seconds >= MAX_SECONDS
            or any(a.pts >= b.pts for a, b in zip(points, points[1:]))):
        raise ValueError("invalid_or_oversized_motion_timeline")
    extent = width * height
    pixels = invoke(("/usr/bin/ffmpeg", "-v", "error", "-nostdin", "-max_alloc", "67108864", "-threads", "1",
                     *_INPUT, "-noautorotate", "-i", "pipe:0", "-map", f"0:{stream}", "-an", "-sn", "-dn",
                     "-filter_threads", "1", "-vf", f"scale={width}:{height}:flags=area,format=gray",
                     "-fps_mode", "passthrough", "-frames:v", str(len(points)), "-pix_fmt", "gray",
                     "-c:v", "rawvideo", "-threads", "1", "-f", "rawvideo", "pipe:1"), raw, len(points) * extent)
    if len(pixels) != len(points) * extent:
        raise ValueError("motion_frame_count_mismatch")
    audio_row = _stream(streams, "audio") if audio else None
    return Clip(stream, width, height, source_width, source_height, points,
                tuple(pixels[i:i + extent] for i in range(0, len(pixels), extent)),
                _audio(invoke, raw, audio_row) if audio_row else None)
