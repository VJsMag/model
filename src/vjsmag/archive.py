"""Archive preservation metadata. A matching slug is not evidence of identity."""
from dataclasses import dataclass
from hashlib import sha256


@dataclass(frozen=True)
class Capture:
    original_url: str
    capture_date: str | None
    archive_locator: str | None
    checksum: str | None


def restoration_status(capture: Capture, raw: bytes | None) -> str:
    if raw is None:
        return "missing"
    if not capture.checksum:
        return "unknown"
    return "checksum_match" if sha256(raw).hexdigest()==capture.checksum else "changed"


def compare(previous: Capture, current: Capture) -> str:
    if not previous.checksum or not current.checksum:
        return "unconfirmed"
    return "same_bytes" if previous.checksum==current.checksum else "different_bytes"
