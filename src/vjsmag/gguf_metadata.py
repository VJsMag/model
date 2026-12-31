"""Read selected GGUF metadata without mapping tensors or loading a tokenizer."""

from pathlib import Path
import struct
from typing import BinaryIO

_WIDTHS = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_INTS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 10: "<Q", 11: "<q"}
_LIMIT = 64 * 1024**2
_SUFFIXES = (".context_length", ".block_count", ".attention.head_count_kv", ".attention.key_length",
             ".attention.value_length", ".attention.head_count", ".embedding_length")


class _Reader:
    def __init__(self, stream: BinaryIO, size: int):
        self.stream = stream
        self.limit = min(size, _LIMIT)

    def advance(self, size: int, *, read: bool = False) -> bytes:
        if self.stream.tell() + size > self.limit:
            raise ValueError("gguf_metadata_bounds")
        if read:
            block = self.stream.read(size)
            if len(block) != size:
                raise ValueError("gguf_metadata_truncated")
            return block
        self.stream.seek(size, 1)
        return b""

    def unsigned(self, size: int) -> int:
        return int.from_bytes(self.advance(size, read=True), "little")

    def string(self, *, read: bool) -> str:
        size = self.unsigned(8)
        if read and size > 1024:
            raise ValueError("gguf_metadata_string")
        return self.advance(size, read=read).decode("utf-8")

    def skip(self, kind: int) -> None:
        if kind in _WIDTHS:
            self.advance(_WIDTHS[kind])
        elif kind == 8:
            self.string(read=False)
        elif kind == 9:
            subtype, count = self.unsigned(4), self.unsigned(8)
            if subtype in _WIDTHS:
                self.advance(count * _WIDTHS[subtype])
            elif subtype == 8 and count <= 2_000_000:
                for _ in range(count):
                    self.string(read=False)
            else:
                raise ValueError("gguf_metadata_array")
        else:
            raise ValueError("gguf_metadata_type")


def inspect(path: Path) -> dict[str, int | str]:
    with path.open("rb") as stream:
        reader = _Reader(stream, path.stat().st_size)
        if reader.advance(4, read=True) != b"GGUF" or reader.unsigned(4) not in (2, 3):
            raise ValueError("invalid_gguf_header")
        tensors, count = reader.unsigned(8), reader.unsigned(8)
        if not 1 <= tensors <= 1_000_000 or not 1 <= count <= 16_384:
            raise ValueError("gguf_metadata_count")
        fields: dict[str, int | str] = {}
        for _ in range(count):
            key, kind = reader.string(read=True), reader.unsigned(4)
            if key == "general.architecture" and kind == 8:
                name = reader.string(read=True)
                if not name.isascii() or not name.replace("-", "").isalnum() or len(name) > 32:
                    raise ValueError("gguf_architecture")
                value: int | str = name
            elif kind in _INTS and (key == "general.file_type" or key.endswith(_SUFFIXES)):
                value = int(struct.unpack(_INTS[kind], reader.advance(_WIDTHS[kind], read=True))[0])
            else:
                reader.skip(kind)
                continue
            if key in fields:
                raise ValueError("gguf_duplicate_metadata")
            fields[key] = value
        architecture = fields.get("general.architecture")
        if type(architecture) is not str:
            raise ValueError("gguf_missing_architecture")
        return {key: value for key, value in fields.items()
                if key.startswith("general.") or key.startswith(f"{architecture}.")}
