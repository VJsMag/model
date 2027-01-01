"""Metrics for timed media candidates against independent fixture judgments."""

from dataclasses import dataclass
from fractions import Fraction
import re
from typing import Iterable

from .lineage import RevisionKey
from .media_pipeline import SearchHit
from .media_types import AudioLabel, Point, Span, Timeline, VisualKind


def _words(value: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", value.casefold()))


def _edits(actual: tuple[str, ...], expected: tuple[str, ...]) -> int:
    row = list(range(len(expected) + 1))
    for index, word in enumerate(actual, 1):
        next_row = [index]
        for col, target in enumerate(expected, 1):
            next_row.append(min(next_row[-1] + 1, row[col] + 1, row[col - 1] + (word != target)))
        row = next_row
    return row[-1]


@dataclass(frozen=True)
class ReferenceCue:
    span: Span
    text: str


@dataclass(frozen=True)
class ReferenceHit:
    source: RevisionKey
    snapshot_sha256: str
    time: Fraction
    stream: int
    frame: Point | None = None


@dataclass(frozen=True)
class Score:
    wer: Fraction | None
    word_edits: int
    reference_words: int
    technical_term_recall: Fraction | None
    caption_mean_boundary_error_ms: Fraction | None
    missing_caption_cues: int
    extra_caption_cues: int
    invalid_captions: int
    chapter_mean_error_ms: Fraction | None
    missing_chapter_boundaries: int
    extra_chapter_boundaries: int
    unexpected_visual_candidates: int
    citation_accuracy: Fraction | None
    expected_citation_hits: int
    observed_citation_hits: int
    correct_citation_hits: int


def _distance(actual: Iterable[Fraction], expected: Iterable[Fraction]) -> tuple[Fraction | None, int, int]:
    """Align ordered boundaries for fixtures; report missing and extra separately."""
    found, target = tuple(actual), tuple(expected)
    count = min(len(found), len(target))
    error = sum((abs(a - b) for a, b in zip(found, target)), Fraction(0))
    return (error * 1000 / count if count else None, max(0, len(target) - count), max(0, len(found) - count))


def score(
    timeline: Timeline, words: tuple[ReferenceCue, ...], technical_terms: tuple[str, ...],
    chapters: tuple[Fraction, ...], allowed_visual: frozenset[tuple[int, str]],
    citations: Iterable[tuple[tuple[SearchHit, ...], ReferenceHit]],
) -> Score:
    cues = tuple(cue for cue in timeline.audio if cue.label is AudioLabel.SPEECH)
    found = _words(" ".join(cue.original for cue in cues))
    expected = _words(" ".join(cue.text for cue in words))
    edits = _edits(found, expected)
    phrases = _words(" ".join(cue.original for cue in cues))
    good_terms = sum(any(phrases[index:index + len(term)] == term for index in range(len(phrases)))
                     for term in map(_words, technical_terms) if term)
    caption_error, missing, extra = _distance(
        (time for item in cues for time in (item.span.start, item.span.end)),
        (time for item in words for time in (item.span.start, item.span.end)),
    )
    chapter_error, chapter_missing, chapter_extra = _distance((item.span.start for item in timeline.chapters), chapters)
    invalid = sum(not item.original or not 0 <= item.span.start < item.span.end <= timeline.metadata.duration
                  or int(item.span.start * 1000) >= int(item.span.end * 1000) for item in cues)
    invalid += sum(left.span.end > right.span.start for left, right in zip(cues, cues[1:]))
    unsupported = sum((item.point.ordinal, item.candidate.label) not in allowed_visual
                      for item in timeline.visual if item.candidate.kind is not VisualKind.HYPOTHESIS)
    found_hits = correct = queries = 0
    for hits, reference in citations:
        queries += 1
        found_hits += len(hits)
        full = any(
            hit.source == reference.source and hit.snapshot_sha256 == reference.snapshot_sha256
            and hit.stream == reference.stream and hit.frame == reference.frame
            and hit.span.contains(reference.time) for hit in hits
        )
        correct += full
    return Score(
        Fraction(edits, len(expected)) if expected else None, edits, len(expected),
        Fraction(good_terms, len(technical_terms)) if technical_terms else None, caption_error, missing // 2, extra // 2, invalid,
        chapter_error, chapter_missing, chapter_extra, unsupported,
        Fraction(correct, found_hits) if found_hits else None, queries, found_hits, correct,
    )
