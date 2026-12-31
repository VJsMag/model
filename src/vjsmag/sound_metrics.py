"""Exact metrics for matching annotated and detected onset timestamps."""

from dataclasses import dataclass
from fractions import Fraction
from math import ceil

from .signal_budget import nonnegative
from .sound_dsp import sample_rate


@dataclass(frozen=True)
class DetectionMetrics:
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: Fraction | None
    recall: Fraction | None
    mean_absolute_error_ms: Fraction | None
    p95_absolute_error_ms: Fraction | None
    max_absolute_error_ms: Fraction | None
    signed_error_samples: tuple[int, ...]


def score_onsets(reference: tuple[int, ...], detected: tuple[int, ...], rate_hz: int, *,
                 tolerance_s: Fraction) -> DetectionMetrics:
    """Match earliest eligible events one-to-one within a symmetric tolerance."""
    rate = sample_rate(rate_hz)
    tolerance = nonnegative(tolerance_s) * rate
    for series in (reference, detected):
        if (type(series) is not tuple or len(series) > 4096
                or any(type(index) is not int or not 0 <= index < 2**40 for index in series)
                or any(a > b for a, b in zip(series, series[1:]))):
            raise ValueError("bounded_ordered_onset_samples_required")
    if len(set(reference)) != len(reference):
        raise ValueError("reference_onset_samples_must_be_unique")
    errors = []
    truth, observation = 0, 0
    while truth < len(reference) and observation < len(detected):
        difference = detected[observation] - reference[truth]
        if difference < -tolerance:
            observation += 1
        elif difference > tolerance:
            truth += 1
        else:
            errors.append(difference)
            truth += 1
            observation += 1
    count = len(errors)
    distances = sorted(abs(x) for x in errors)
    return DetectionMetrics(
        count, len(detected) - count, len(reference) - count,
        Fraction(count, len(detected)) if detected else None,
        Fraction(count, len(reference)) if reference else None,
        Fraction(1000 * sum(distances), rate * count) if count else None,
        Fraction(1000 * distances[ceil(Fraction(95 * count, 100)) - 1], rate) if count else None,
        Fraction(1000 * distances[-1], rate) if count else None,
        tuple(errors),
    )
