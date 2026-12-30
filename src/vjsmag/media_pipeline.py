"""Source-bound media processing, private timecoded lookup and withdrawal."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from fractions import Fraction
from html import escape
from pathlib import Path
import re
from struct import iter_unpack
from unicodedata import combining, normalize

from .decision_journal import DecisionJournal
from .evidence import stable_id
from .lineage import RevisionKey, text
from .media_local import private_root, read_attachment
from .media_types import (
    MAX_FRAMES, ASR, Asset, AudioCue, AudioLabel, Chapter, Collection, Correction, Decoder, Frame, Hosting,
    Metadata, PCM, Point, Scene, Span, Timeline, TrackKind, Vision, VisualCue, VisualKind,
)
from .rights import RightsRequest, RightsScope, Use


class MediaDenied(PermissionError):
    pass


@dataclass(frozen=True)
class Scope:
    """An authenticated local host selects this partition and its exact article context."""

    purpose: str
    territory: str = "WORLD"
    article: str | None = None

    def request(self, asset: Asset, use: Use) -> RightsRequest:
        return RightsRequest(asset.component, RightsScope(use, self.territory, "private-media-review", self.purpose, self.article))


@dataclass(frozen=True)
class Intake:
    asset: Asset
    relative_file: str | None = None

    def __post_init__(self) -> None:
        if self.relative_file is not None and (self.asset.hosting is Hosting.EXTERNAL
                                               or self.asset.collection is Collection.PRIVATE_REHEARSAL):
            raise ValueError("metadata_only_input_must_not_have_attachment")


@dataclass(frozen=True)
class SearchHit:
    id: str
    source: RevisionKey
    snapshot_sha256: str
    span: Span
    stream: int | None
    frame: Point | None
    excerpt: str | None


@dataclass(frozen=True)
class _Stored:
    timeline: Timeline
    requirements: frozenset[Use]


def _audio_cues(asset: Asset, metadata: Metadata, pcm: PCM | None, asr: ASR,
                check: Callable[[], None]) -> tuple[tuple[AudioCue, ...], bool]:
    track = metadata.first(TrackKind.AUDIO)
    if track is None:
        if pcm is not None:
            raise ValueError("undeclared_audio_track")
        return (AudioCue(stable_id(asset.id, "no-audio"), Span(Fraction(0), metadata.duration), None, AudioLabel.SILENCE),), False
    if pcm is None or pcm.stream != track.index or pcm.end > metadata.duration:
        raise ValueError("invalid_decoded_audio_coordinates")

    def audible(first: int, last: int) -> bool:
        return any(abs(value) > 8 for (value,) in iter_unpack("<h", memoryview(pcm.samples)[first * 2:last * 2]))

    def cue(start: Fraction, end: Fraction, label: AudioLabel, words: str = "", speaker: int | None = None) -> AudioCue:
        inside_pcm = pcm.start <= start < end <= pcm.end
        return AudioCue(stable_id(asset.id, label, str(pcm.stream), str(start), str(end), words), Span(start, end),
                        pcm.stream, label, words, speaker, int((start - pcm.start) * pcm.rate) if inside_pcm else None,
                        int((end - pcm.start) * pcm.rate) if inside_pcm else None)

    if not audible(0, pcm.count):
        return (cue(Fraction(0), metadata.duration, AudioLabel.SILENCE),), False
    check()
    candidates = asr.transcribe(pcm)
    check()
    if len(candidates) > 256:
        raise ValueError("speech_cue_limit")
    output: list[AudioCue] = []
    previous = 0
    last_model_end = 0

    def gap(first: int, last: int) -> None:
        if first < last:
            label = AudioLabel.NON_SPEECH if audible(first, last) else AudioLabel.SILENCE
            output.append(cue(pcm.at(first), pcm.at(last), label))

    if pcm.start:
        output.append(cue(Fraction(0), pcm.start, AudioLabel.SILENCE))
    for segment in candidates:
        first, last = segment.first_sample, segment.last_sample
        if not last_model_end <= first < last <= pcm.count:
            raise ValueError("invalid_asr_timing")
        last_model_end = last
        if not audible(first, last):
            continue
        gap(previous, first)
        output.append(cue(pcm.at(first), pcm.at(last), AudioLabel.SPEECH, segment.text, segment.speaker_cluster))
        previous = last
    gap(previous, pcm.count)
    if pcm.end < metadata.duration:
        output.append(cue(pcm.end, metadata.duration, AudioLabel.SILENCE))
    return tuple(output), True


def _check_frames(metadata: Metadata, frames: tuple[Frame, ...], limit: int) -> None:
    track = metadata.first(TrackKind.VIDEO)
    if len(frames) > limit or (track is None and frames):
        raise ValueError("unexpected_frame_count")
    previous = None
    for frame in frames:
        p = frame.point
        if (track is None or p.stream != track.index or p.time_base != track.time_base
                or p.pts * p.time_base - metadata.origin != p.at or p.at >= metadata.duration
                or previous is not None and (p.ordinal <= previous.ordinal or p.at <= previous.at)):
            raise ValueError("invalid_sampled_frame_coordinates")
        previous = p


def _scene_candidates(metadata: Metadata, frames: tuple[Frame, ...]) -> tuple[Scene, ...]:
    if not frames:
        return ()
    points = []
    output = []
    start = Fraction(0)
    previous = None
    for frame in frames:
        pixels = frame.width * frame.height
        color = tuple(sum(frame.rgb[i::3]) // pixels for i in range(3))
        if previous is not None and max(abs(a - b) for a, b in zip(previous, color, strict=True)) >= 55:
            output.append(Scene(Span(start, frame.point.at), tuple(points)))
            start, points = frame.point.at, []
        points.append(frame.point)
        previous = color
    output.append(Scene(Span(start, metadata.duration), tuple(points)))
    return tuple(output)


def _chapters(metadata: Metadata, scenes: tuple[Scene, ...], audio: tuple[AudioCue, ...],
              visual: tuple[VisualCue, ...]) -> tuple[Chapter, ...]:
    speech = tuple(cue for cue in audio if cue.label is AudioLabel.SPEECH)
    start: tuple[Fraction, ...] = (Fraction(0),)
    if scenes:
        start = tuple(scene.span.start for scene in scenes)
    elif speech:
        start += tuple(cue.span.start for last, cue in zip(speech, speech[1:]) if cue.span.start - last.span.end >= 1)
    ends = (*start[1:], metadata.duration)
    candidates = []
    for left, right in zip(start, ends, strict=True):
        span = Span(left, right)
        evidence = tuple(item.id for item in speech if span.contains(item.span.start))
        evidence += tuple(item.id for item in visual if item.candidate.kind is not VisualKind.HYPOTHESIS and span.contains(item.point.at))
        if evidence:
            candidates.append(Chapter(span, evidence))
    return tuple(candidates)


def _tokens(value: str) -> frozenset[str]:
    folded = "".join(char for char in normalize("NFKD", value.casefold()) if not combining(char))
    return frozenset(re.findall(r"[\w]+(?:[.-][\w]+)*", folded))


class MediaLibrary:
    """A private in-memory index. Every stage and output has a current source-bound gate."""

    def __init__(
        self, root: Path, journal: DecisionJournal, entries: Iterable[Intake], decoder: Decoder,
        *, asr: ASR | None = None, vision: Vision | None = None,
    ) -> None:
        self._root = private_root(root)
        self._journal = journal
        items = tuple(entries)
        self._entries = {item.asset.id: item for item in items}
        if len(self._entries) != len(items):
            raise ValueError("duplicate_media_intake")
        self._decoder, self._asr, self._vision = decoder, asr, vision
        self._indexed: dict[tuple[Scope, str], _Stored] = {}
        self._corrections: dict[tuple[Scope, str, str], Correction] = {}

    def _allowed(self, asset: Asset, scope: Scope, uses: frozenset[Use]) -> bool:
        return scope.purpose == asset.intended_use and self._journal.permits_media_snapshot(
            asset.source, asset.snapshot_sha256, asset.component,
            tuple(scope.request(asset, use) for use in sorted(uses)),
        )

    def _require(self, asset: Asset, scope: Scope, uses: frozenset[Use]) -> None:
        if not self._allowed(asset, scope, uses):
            raise MediaDenied("media_access_unavailable")

    def metadata_only(self, asset_id: str, scope: Scope) -> Asset:
        """Return the reviewed catalogue reference without opening or probing any media."""
        asset = self._entries[asset_id].asset
        self._require(asset, scope, frozenset({Use.VIEW}))
        return asset

    def process(
        self, asset_id: str, scope: Scope, *, transcribe: bool = False, frame_limit: int = 0, index: bool = False,
    ) -> Timeline:
        entry = self._entries[asset_id]
        asset = entry.asset
        if (asset.hosting is Hosting.EXTERNAL or asset.collection is Collection.PRIVATE_REHEARSAL
                or entry.relative_file is None):
            raise MediaDenied("metadata_only_asset")
        if type(frame_limit) is not int or not 0 <= frame_limit <= MAX_FRAMES:
            raise ValueError("invalid_frame_limit")
        if transcribe and self._asr is None:
            raise ValueError("local_media_adapter_unavailable")
        uses = {Use.VIEW, Use.DECODE}
        if transcribe:
            uses.add(Use.TRANSCRIBE)
        if frame_limit:
            uses.add(Use.ANALYZE)
        requirements = frozenset(uses | ({Use.INDEX} if index else set()))

        def check() -> None:
            self._require(asset, scope, requirements)

        check()
        try:
            raw = read_attachment(self._root, entry.relative_file, asset.snapshot_sha256)
        except OSError:
            raise ValueError("local_media_attachment_unavailable") from None
        check()
        metadata = self._decoder.probe(raw)
        audio: tuple[AudioCue, ...] = ()
        speech_adapter = None
        frames: tuple[Frame, ...] = ()
        visual: list[VisualCue] = []
        if transcribe and self._asr is not None:
            check()
            audio, ran_asr = _audio_cues(asset, metadata, self._decoder.audio(raw, metadata), self._asr, check)
            speech_adapter = self._asr.label if ran_asr else None
        if frame_limit:
            check()
            frames = self._decoder.frames(raw, metadata, frame_limit)
            _check_frames(metadata, frames, frame_limit)
        if self._vision is not None:
            for frame in frames:
                check()
                frame_sha = frame.sha256
                observations = self._vision.observe(frame)
                if len(observations) > 16:
                    raise ValueError("visual_candidate_limit")
                for candidate in sorted(set(observations), key=lambda value: (value.kind, value.label, value.region)):
                    x, y, w, h = candidate.region
                    if x + w > frame.width or y + h > frame.height:
                        raise ValueError("visual_region_outside_sample")
                    key = stable_id(asset.id, frame_sha, str(frame.point.ordinal), candidate.kind,
                                    candidate.label, str(candidate.region))
                    visual.append(VisualCue(key, frame.point, frame_sha, frame.width, frame.height, candidate))
        scenes = _scene_candidates(metadata, frames)
        timeline = Timeline(asset, metadata, tuple(frame.point for frame in frames), audio, tuple(visual), scenes,
                            _chapters(metadata, scenes, audio, tuple(visual)),
                            speech_adapter, self._vision.label if frames and self._vision is not None else None)
        check()
        if index:
            self._indexed[scope, asset_id] = _Stored(timeline, requirements)
        return timeline

    def _verified_correction(self, asset: Asset, correction: Correction) -> bool:
        (item,) = self._journal.assess_exact_claims((correction.claim(),))
        decision, citations = item
        return decision.assessment.status == "supported" and bool(citations) and all(
            cite.source == asset.source and cite.snapshot_sha256 == asset.snapshot_sha256 for cite in citations
        )

    def correct(self, scope: Scope, correction: Correction) -> None:
        self.reconcile()
        stored = self._indexed.get((scope, correction.asset_id))
        if stored is None:
            raise MediaDenied("media_index_unavailable")
        timeline = stored.timeline
        self._require(timeline.asset, scope, stored.requirements)
        speech = [cue for cue in timeline.audio if cue.label is AudioLabel.SPEECH]
        original = next((cue for cue in speech if cue.id == correction.cue_id), None)
        neighbours = [self._corrections.get((scope, correction.asset_id, cue.id), cue).span
                      for cue in speech if cue.id != correction.cue_id]
        if (original is None or correction.span.end > timeline.metadata.duration
                or abs(correction.span.start - original.span.start) > Fraction(1, 2)
                or abs(correction.span.end - original.span.end) > Fraction(1, 2)
                or any(span.start < correction.span.end and span.end > correction.span.start for span in neighbours)
                or any(not _tokens(before) <= _tokens(original.original) or not _tokens(after) <= _tokens(correction.text)
                       for before, after in correction.glossary)):
            raise ValueError("invalid_caption_correction")
        if not self._verified_correction(timeline.asset, correction):
            raise MediaDenied("caption_review_unavailable")
        self._require(timeline.asset, scope, stored.requirements)
        self._corrections[scope, correction.asset_id, correction.cue_id] = correction

    def reconcile(self) -> tuple[str, ...]:
        """Purge disallowed derived data across all local partitions."""
        removed = set()
        for key, stored in tuple(self._indexed.items()):
            scope, asset_id = key
            if not self._allowed(stored.timeline.asset, scope, stored.requirements):
                del self._indexed[key]
                removed.add(asset_id)
        for correction_key, correction in tuple(self._corrections.items()):
            parent = self._indexed.get(correction_key[:2])
            if (parent is None or all(cue.id != correction.cue_id for cue in parent.timeline.audio)
                    or not self._verified_correction(parent.timeline.asset, correction)):
                del self._corrections[correction_key]
        return tuple(sorted(removed))

    def search(self, scope: Scope, query: str, *, limit: int = 5) -> tuple[SearchHit, ...]:
        text(query, limit=256)
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("invalid_media_search_limit")
        self.reconcile()
        terms = _tokens(query)
        hits = []
        if not terms:
            return ()
        for (partition, asset_id), stored in self._indexed.items():
            if partition != scope:
                continue
            timeline = stored.timeline
            asset = timeline.asset
            available = self._allowed(asset, scope, stored.requirements | {Use.QUOTE})
            for cue in timeline.audio:
                correction = self._corrections.get((scope, asset.id, cue.id))
                passage = correction.text if correction else cue.original
                span = correction.span if correction else cue.span
                if terms <= _tokens(passage):
                    hits.append((asset_id, correction, SearchHit(cue.id, asset.source, asset.snapshot_sha256, span, cue.stream, None,
                                                                 passage if available else None)))
            for observation in timeline.visual:
                point = observation.point
                if observation.candidate.kind is not VisualKind.HYPOTHESIS and terms <= _tokens(observation.candidate.label):
                    scene = next(item for item in timeline.scenes if item.span.contains(point.at))
                    hits.append((asset_id, None, SearchHit(observation.id, asset.source, asset.snapshot_sha256, scene.span,
                                                          point.stream, point, observation.candidate.label if available else None)))
        self.reconcile()
        results = []
        for asset_id, correction, hit in sorted(hits, key=lambda row: (
            row[2].frame.at if row[2].frame is not None else row[2].span.start, row[2].id,
        )):
            current = self._indexed.get((scope, asset_id))
            if current is None or correction != self._corrections.get((scope, asset_id, hit.id)):
                continue
            asset = current.timeline.asset
            if not self._allowed(asset, scope, current.requirements):
                continue
            excerpt = hit.excerpt if self._allowed(asset, scope, current.requirements | {Use.QUOTE}) else None
            results.append(replace(hit, excerpt=excerpt))
            if len(results) == limit:
                break
        return tuple(results)

    def caption_draft(self, scope: Scope, asset_id: str) -> str:
        self.reconcile()
        stored = self._indexed.get((scope, asset_id))
        if stored is None:
            raise MediaDenied("media_index_unavailable")
        asset = stored.timeline.asset
        requirements = stored.requirements | {Use.QUOTE, Use.EXPORT}
        self._require(asset, scope, requirements)
        lines = ["WEBVTT", "", "NOTE Local caption draft. Human review required.", ""]
        previous = 0
        applied = []
        for cue in stored.timeline.audio:
            if cue.label is not AudioLabel.SPEECH:
                continue
            changed = self._corrections.get((scope, asset_id, cue.id))
            if changed is not None:
                applied.append(changed)
            span = changed.span if changed else cue.span
            first, last = int(span.start * 1000), int(span.end * 1000)
            if not previous <= first < last:
                raise ValueError("invalid_caption_timestamps")
            lines.extend((cue.id, f"{_vtt_time(first)} --> {_vtt_time(last)}", escape(changed.text if changed else cue.original), ""))
            previous = last
        if any(not self._verified_correction(asset, item) for item in applied):
            raise MediaDenied("caption_review_unavailable")
        self._require(asset, scope, requirements)
        return "\n".join(lines)


def _vtt_time(milliseconds: int) -> str:
    seconds, ms = divmod(milliseconds, 1000)
    minutes, s = divmod(seconds, 60)
    h, m = divmod(minutes, 60)
    return f"{h:02}:{m:02}:{s:02}.{ms:03}"
