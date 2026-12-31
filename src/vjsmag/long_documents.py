"""Lossless document segmentation for staging candidates before evidence admission."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re

from .lineage import Locator, LocatorKind, text

_HEADING = re.compile(r" {0,3}(#{1,6})[ \t]+(.+?)\s*")
_TABLE_RULE = re.compile(r"\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_MAX_DOCUMENT = 8 * 1024**2
_MAX_BLOCKS = 20_000
_MAX_LINES = 200_000


@dataclass(frozen=True)
class LayoutMark:
    """An operator-supplied heading or complete table range in an extracted page."""

    start: int
    end: int
    label: str
    level: int | None = None

    def __post_init__(self) -> None:
        text(self.label, limit=120)
        if (type(self.start) is not int or type(self.end) is not int or not 0 <= self.start < self.end
                or (self.level is not None and (type(self.level) is not int or not 1 <= self.level <= 6))):
            raise ValueError("invalid_layout_range")


@dataclass(frozen=True)
class Page:
    number: int | None
    content: str
    layout: tuple[LayoutMark, ...] = ()


@dataclass(frozen=True)
class Section:
    number: int
    title: str

    def __post_init__(self) -> None:
        if type(self.number) is not int or self.number < 1:
            raise ValueError("invalid_section")
        text(self.title, limit=120)


@dataclass(frozen=True)
class Location:
    sections: tuple[Section, ...]
    paragraph: int | None = None
    table: int | None = None
    label: str | None = None

    def __post_init__(self) -> None:
        if len(self.sections) > 6 or tuple(sorted({s.number for s in self.sections})) != tuple(
            s.number for s in self.sections
        ):
            raise ValueError("invalid_section_hierarchy")
        if (self.paragraph is None) == (self.table is None):
            raise ValueError("invalid_block_kind")
        number = self.paragraph if self.paragraph is not None else self.table
        if type(number) is not int or number < 1 or (self.label is not None and self.table is None):
            raise ValueError("invalid_block_number")
        if self.label is not None:
            text(self.label, limit=120)

    def anchor(self) -> str:
        value = json.dumps(["long-document-v1", [[section.number, section.title] for section in self.sections],
                            self.paragraph, self.table, self.label], ensure_ascii=False, separators=(",", ":"))
        text(value, limit=512)
        return value

    @classmethod
    def from_locator(cls, locator: Locator) -> Location:
        if locator.kind not in (LocatorKind.HEADING, LocatorKind.PAGE):
            raise ValueError("document_locator_required")
        try:
            schema, path, paragraph, table, label = json.loads(locator.anchor)
            if schema != "long-document-v1" or type(path) is not list:
                raise ValueError
            result = cls(tuple(Section(*row) for row in path), paragraph, table, label)
            if result.anchor() != locator.anchor:
                raise ValueError
        except (ValueError, TypeError, RecursionError):
            raise ValueError("document_locator_required") from None
        return result


@dataclass(frozen=True)
class Segment:
    locator: Locator
    passage: str
    location: Location


@dataclass(frozen=True)
class _Block:
    start: int
    end: int
    mark: LayoutMark | None = None
    table: bool = False


def _scan(content: str, *, start: int, markdown: bool) -> list[_Block]:
    lines = content.splitlines(keepends=True)
    if len(lines) > _MAX_LINES:
        raise ValueError("document_line_limit")
    offsets = [start]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    blocks = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        first = i
        heading = _HEADING.fullmatch(line.rstrip("\r\n")) if markdown else None
        fence = _FENCE.fullmatch(line.rstrip("\r\n")) if markdown else None
        end = offsets[i + 1]
        if heading:
            mark = LayoutMark(offsets[i], end, heading[2], len(heading[1]))
            blocks.append(_Block(offsets[i], end, mark))
            i += 1
            continue
        if fence:
            i += 1
            while i < len(lines):
                closing = _FENCE.fullmatch(lines[i].rstrip("\r\n"))
                i += 1
                if closing and closing[1][0] == fence[1][0] and len(closing[1]) >= len(fence[1]) and not closing[2].strip():
                    break
            blocks.append(_Block(offsets[first], offsets[i]))
            continue
        if markdown and "|" in line and i + 1 < len(lines) and _TABLE_RULE.fullmatch(lines[i + 1]):
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                i += 1
            blocks.append(_Block(offsets[first], offsets[i], table=True))
            continue
        i += 1
        while i < len(lines) and lines[i].strip():
            current = lines[i].rstrip("\r\n")
            if markdown and (_HEADING.fullmatch(current) or _FENCE.fullmatch(current) or
                             ("|" in current and i + 1 < len(lines) and _TABLE_RULE.fullmatch(lines[i + 1]))):
                break
            i += 1
        blocks.append(_Block(offsets[first], offsets[i]))
    return blocks


def _page_blocks(page: Page, markdown: bool) -> list[_Block]:
    if len(page.layout) > _MAX_BLOCKS:
        raise ValueError("layout_limit")
    blocks: list[_Block] = []
    start = 0
    for mark in page.layout:
        if (mark.start < start or mark.end > len(page.content)
                or (mark.start and page.content[mark.start - 1] != "\n")
                or (mark.end < len(page.content) and page.content[mark.end - 1] != "\n")
                or not page.content[mark.start:mark.end].strip()):
            raise ValueError("invalid_layout_range")
        blocks.extend(_scan(page.content[start:mark.start], start=start, markdown=markdown))
        blocks.append(_Block(mark.start, mark.end, mark, table=mark.level is None))
        start = mark.end
    blocks.extend(_scan(page.content[start:], start=start, markdown=markdown))
    return blocks


def segment(pages: tuple[Page, ...], *, markdown: bool = False) -> tuple[Segment, ...]:
    """Segment original extracted text using page-relative Unicode code point offsets."""
    if not pages or len(pages) > 5000 or any(type(page.content) is not str for page in pages):
        raise ValueError("document_limit")
    if sum(len(page.content) for page in pages) > _MAX_DOCUMENT:
        raise ValueError("document_limit")
    if sum(len(page.content.encode()) for page in pages) > _MAX_DOCUMENT or any("\x00" in page.content for page in pages):
        raise ValueError("document_limit")
    if not (len(pages) == 1 and pages[0].number is None):
        numbers: list[int] = []
        for page in pages:
            if type(page.number) is not int or page.number < 1 or (numbers and page.number <= numbers[-1]):
                raise ValueError("invalid_page_order")
            numbers.append(page.number)
    result = []
    path: list[tuple[int, Section]] = []
    section_number = table_number = 0
    for page in pages:
        paragraph = 0
        kind = LocatorKind.PAGE if page.number is not None else LocatorKind.HEADING
        for block in _page_blocks(page, markdown):
            mark = block.mark
            if mark is not None and mark.level is not None:
                while path and path[-1][0] >= mark.level:
                    path.pop()
                section_number += 1
                path.append((mark.level, Section(section_number, mark.label)))
                continue
            sections = tuple(section for _, section in path)
            if block.table:
                table_number += 1
                location = Location(sections, table=table_number, label=mark.label if mark else None)
            else:
                paragraph += 1
                location = Location(sections, paragraph=paragraph)
            locator = Locator(kind, location.anchor(), block.start, block.end, page.number)
            result.append(Segment(locator, page.content[block.start:block.end], location))
            if len(result) > _MAX_BLOCKS:
                raise ValueError("document_block_limit")
    return tuple(result)
