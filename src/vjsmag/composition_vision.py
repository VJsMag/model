"""Optional adapter for an independently approved, isolated Unix-socket vision worker."""

from base64 import b64encode
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import socket
import stat
import struct
import time

from .composition_analysis import Finding
from .composition_types import PROFILE, Raster, SAMPLE_EDGE
from .workstation_files import digest_value, encode, private_dir, unique

_MAX_REPLY = 8192
_TIMEOUT = 15


@dataclass(frozen=True)
class LocalVision:
    endpoint: Path
    model_sha256: str

    def __post_init__(self) -> None:
        digest_value(self.model_sha256)
        if not self.endpoint.is_absolute() or len(os.fsencode(self.endpoint)) > 103:
            raise ValueError("private_unix_socket_required")

    def _identity(self) -> tuple[int, int]:
        private_dir(self.endpoint.parent)
        item = self.endpoint.lstat()
        if not stat.S_ISSOCK(item.st_mode) or item.st_uid != os.geteuid() or item.st_mode & 0o077:
            raise ValueError("private_unix_socket_required")
        return item.st_dev, item.st_ino

    def suggest(self, sample: Raster, frame_digest: str, cues: tuple[Finding, ...]) -> object:
        digest_value(frame_digest)
        if max(sample.width, sample.height) > SAMPLE_EDGE or len(cues) > 32:
            raise ValueError("vision_request_limit")
        raw = self.exchange({
            "schema": 1, "task": "composition_cues", "profile": PROFILE,
            "frame_sha256": frame_digest, "sample_sha256": sample.digest,
            "width": sample.width, "height": sample.height,
            "rgb_base64": b64encode(sample.rgb).decode("ascii"),
            "cues": [asdict(cue) for cue in cues],
        })
        if set(raw) != {"model_sha256", "frame_sha256", "suggestions"}:
            raise ValueError("invalid_composition_vision_response")
        return {"frame_sha256": raw["frame_sha256"], "suggestions": raw["suggestions"]}

    def exchange(self, request: dict) -> dict:
        """Share the checked local transport with other closed-vocabulary tasks."""
        identity = self._identity()
        payload = encode({**request, "model_sha256": self.model_sha256})
        if len(payload) > 1024**2:
            raise ValueError("vision_request_limit")
        until = time.monotonic() + _TIMEOUT
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(_TIMEOUT)
            peer.connect(str(self.endpoint))
            if hasattr(socket, "SO_PEERCRED"):
                _, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if uid != os.geteuid():
                    raise ValueError("vision_peer_ownership_changed")
            if self._identity() != identity:
                raise ValueError("vision_socket_changed")
            peer.settimeout(max(.001, until - time.monotonic()))
            peer.sendall(struct.pack("!I", len(payload)) + payload)
            (size,) = struct.unpack("!I", _receive(peer, 4, until))
            if not 1 <= size <= _MAX_REPLY:
                raise ValueError("vision_response_limit")
            raw = json.loads(_receive(peer, size, until), object_pairs_hook=unique)
        if type(raw) is not dict or raw.get("model_sha256") != self.model_sha256:
            raise ValueError("vision_model_identity_mismatch")
        return raw


def _receive(peer: socket.socket, size: int, deadline: float) -> bytes:
    data = bytearray()
    while len(data) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("vision_response_timeout")
        peer.settimeout(remaining)
        chunk = peer.recv(size - len(data))
        if not chunk:
            raise ValueError("incomplete_vision_response")
        data.extend(chunk)
    return bytes(data)
