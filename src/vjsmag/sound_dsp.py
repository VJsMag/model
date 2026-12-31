"""Bounded deterministic DSP references. Inputs are in-memory samples, with no audio I/O."""

from cmath import exp as complex_exp
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from math import cos, expm1, fsum, isfinite, pi, sqrt

from .lineage import text
from .signal_budget import nonnegative, positive

MAX_SAMPLES = 1_048_576


def sample_rate(hz: int) -> int:
    if type(hz) is not int or not 1 <= hz <= 384_000:
        raise ValueError("invalid_sample_rate_hz")
    return hz


def sample_value(value: float) -> None:
    if type(value) not in (int, float) or not -1e6 <= value <= 1e6 or not isfinite(value):
        raise ValueError("finite_bounded_audio_sample_required")


def validate_samples(samples: tuple[float, ...]) -> None:
    if type(samples) is not tuple or len(samples) > MAX_SAMPLES:
        raise ValueError("bounded_mono_sample_tuple_required")
    for value in samples:
        sample_value(value)


def _fft_size(size: int) -> int:
    if type(size) is not int or not 2 <= size <= 8192 or size & (size - 1):
        raise ValueError("fft_requires_bounded_power_of_two")
    return size


def fft(samples: tuple[complex | float, ...], *, inverse: bool = False) -> tuple[complex, ...]:
    """Radix-2 Fourier transform, negative forward sign and 1/N inverse scaling."""
    size = _fft_size(len(samples))
    if type(inverse) is not bool:
        raise ValueError("explicit_fft_direction_required")
    for value in samples:
        if type(value) not in (int, float, complex):
            raise ValueError("bounded_fft_coefficient_required")
        point = complex(value)
        if any(not isfinite(part) or abs(part) > 1e12 for part in (point.real, point.imag)):
            raise ValueError("bounded_fft_coefficient_required")
    values = [complex(value) for value in samples]
    reversed_index = 0
    for index in range(1, size):
        bit = size >> 1
        while reversed_index & bit:
            reversed_index ^= bit
            bit >>= 1
        reversed_index ^= bit
        if index < reversed_index:
            values[index], values[reversed_index] = values[reversed_index], values[index]
    width = 2
    sign = 1 if inverse else -1
    while width <= size:
        half = width // 2
        twiddles = tuple(complex_exp(sign * 2j * pi * index / width) for index in range(half))
        for start in range(0, size, width):
            for index, twiddle in enumerate(twiddles):
                left = values[start + index]
                right = twiddle * values[start + index + half]
                values[start + index] = left + right
                values[start + index + half] = left - right
        width *= 2
    return tuple(value / size for value in values) if inverse else tuple(values)


class Window(StrEnum):
    RECTANGULAR = "rectangular"
    HANN = "periodic_hann"


@dataclass(frozen=True)
class Spectrum:
    sample_rate_hz: int
    fft_size: int
    window: Window
    bin_mean_square: tuple[float, ...]

    def __post_init__(self) -> None:
        sample_rate(self.sample_rate_hz)
        size = _fft_size(self.fft_size)
        if (type(self.window) is not Window or type(self.bin_mean_square) is not tuple
                or len(self.bin_mean_square) != size // 2 + 1):
            raise ValueError("invalid_one_sided_spectrum_shape")
        if any(type(value) not in (int, float) or not 0 <= value <= 1e15 for value in self.bin_mean_square):
            raise ValueError("finite_nonnegative_bin_power_required")

    @property
    def bin_width_hz(self) -> Fraction:
        return Fraction(self.sample_rate_hz, self.fft_size)

    def peak_hz(self) -> Fraction | None:
        candidate = max(range(len(self.bin_mean_square)), key=self.bin_mean_square.__getitem__)
        return candidate * self.bin_width_hz if self.bin_mean_square[candidate] > 0 else None


def power_spectrum(samples: tuple[float, ...], rate_hz: int, window: Window) -> Spectrum:
    """One-sided bin powers sum to the window-weighted mean-square of the input."""
    rate = sample_rate(rate_hz)
    size = _fft_size(len(samples))
    validate_samples(samples)
    if type(window) is not Window:
        raise ValueError("defined_analysis_window_required")
    weights = (1.,) * size if window is Window.RECTANGULAR else tuple(.5 - .5 * cos(2 * pi * i / size) for i in range(size))
    values = fft(tuple(value * weight for value, weight in zip(samples, weights, strict=True)))
    normalizer = size * fsum(weight**2 for weight in weights)
    half = size // 2
    powers = tuple(((value.real**2 + value.imag**2) / normalizer) * (1 if i in (0, half) else 2)
                   for i, value in enumerate(values[:half + 1]))
    return Spectrum(rate, size, window, powers)


@dataclass(frozen=True)
class Band:
    id: str
    low_hz: Fraction
    high_hz: Fraction

    def __post_init__(self) -> None:
        text(self.id, limit=64)
        low, high = nonnegative(self.low_hz), positive(self.high_hz)
        if high <= low:
            raise ValueError("frequency_band_requires_positive_width")
        object.__setattr__(self, "low_hz", low)
        object.__setattr__(self, "high_hz", high)


@dataclass(frozen=True)
class BandEnergy:
    band: Band
    mean_square: float
    bin_count: int

    @property
    def rms(self) -> float:
        return sqrt(self.mean_square)


def _band_bins(bands: tuple[Band, ...], rate_hz: int, size: int) -> tuple[tuple[Band, int, int], ...]:
    nyquist = Fraction(rate_hz, 2)
    if (type(bands) is not tuple or len(bands) > 32 or len({band.id for band in bands}) != len(bands)
            or any(band.high_hz > nyquist for band in bands)):
        raise ValueError("unique_bands_within_nyquist_required")
    ordered = sorted(bands, key=lambda x: x.low_hz)
    if any(left.high_hz > right.low_hz for left, right in zip(ordered, ordered[1:])):
        raise ValueError("overlapping_frequency_bands")
    spacing = Fraction(rate_hz, size)
    return tuple((band, -(-band.low_hz // spacing), -(-band.high_hz // spacing) + (band.high_hz == nyquist))
                 for band in bands)


def _energies(spectrum: Spectrum, bins: tuple[tuple[Band, int, int], ...]) -> tuple[BandEnergy, ...]:
    return tuple(BandEnergy(band, fsum(spectrum.bin_mean_square[start:end]), end - start) for band, start, end in bins)


def band_energy(spectrum: Spectrum, bands: tuple[Band, ...]) -> tuple[BandEnergy, ...]:
    """Use bin centres in [low, high). Include Nyquist only in a band ending there."""
    return _energies(spectrum, _band_bins(bands, spectrum.sample_rate_hz, spectrum.fft_size))


@dataclass(frozen=True)
class SignalLevel:
    peak: float
    rms: float
    at_or_over_full_scale: int


def signal_level(samples: tuple[float, ...]) -> SignalLevel:
    validate_samples(samples)
    if not samples:
        return SignalLevel(0., 0., 0)
    return SignalLevel(max(map(abs, samples)), sqrt(fsum(value**2 for value in samples) / len(samples)),
                       sum(abs(value) >= 1 for value in samples))


def _coefficient(seconds: Fraction, rate_hz: int) -> float:
    return -expm1(-1 / float(seconds * rate_hz)) if seconds else 1.


@dataclass(frozen=True)
class EnvelopeTimes:
    attack_s: Fraction
    release_s: Fraction

    def __post_init__(self) -> None:
        for name in ("attack_s", "release_s"):
            value = nonnegative(getattr(self, name))
            if value > 60 or 0 < value < Fraction(1, 10**9):
                raise ValueError("envelope_time_out_of_range")
            object.__setattr__(self, name, value)


def envelope_follow(samples: tuple[float, ...], rate_hz: int, times: EnvelopeTimes) -> tuple[float, ...]:
    """Full-wave envelope with sample-rate-correct one-pole attack and release."""
    rate = sample_rate(rate_hz)
    validate_samples(samples)
    attack, release = _coefficient(times.attack_s, rate), _coefficient(times.release_s, rate)
    envelope = 0.
    values = []
    for sample in samples:
        target = abs(sample)
        envelope += (attack if target > envelope else release) * (target - envelope)
        values.append(envelope)
    return tuple(values)


@dataclass(frozen=True)
class OnsetConfig:
    fast_s: Fraction = Fraction(1, 500)
    slow_s: Fraction = Fraction(2, 25)
    warmup_s: Fraction = Fraction(1, 10)
    confirm_s: Fraction = Fraction(1, 500)
    refractory_s: Fraction = Fraction(3, 25)
    min_rms: float = .025
    enter_ratio: float = 1.8
    rearm_ratio: float = 1.2

    def __post_init__(self) -> None:
        for name in ("fast_s", "slow_s", "warmup_s", "confirm_s", "refractory_s"):
            time = nonnegative(getattr(self, name))
            if time > 10 or 0 < time < Fraction(1, 10**9):
                raise ValueError("onset_time_out_of_bounds")
            object.__setattr__(self, name, time)
        for value in (self.min_rms, self.enter_ratio, self.rearm_ratio):
            sample_value(value)
        if not (0 < self.fast_s < self.slow_s and self.confirm_s <= self.refractory_s
                and 0 < self.min_rms <= 1 and 1 < self.rearm_ratio < self.enter_ratio <= 100):
            raise ValueError("invalid_onset_threshold_and_time_order")


@dataclass(frozen=True)
class Onset:
    sample: int
    decision_sample: int
    rms: float
    rms_ratio: float

    def __post_init__(self) -> None:
        if (type(self.sample) is not int or type(self.decision_sample) is not int
                or not 0 <= self.sample <= self.decision_sample < 2**40):
            raise ValueError("invalid_onset_sample_positions")
        for value in (self.rms, self.rms_ratio):
            if type(value) not in (int, float) or not isfinite(value) or value < 0:
                raise ValueError("invalid_onset_strength")


def _ceil(value: Fraction) -> int:
    return -(-value.numerator // value.denominator)


def detect_onsets(samples: tuple[float, ...], rate_hz: int, config: OnsetConfig = OnsetConfig()) -> tuple[Onset, ...]:
    """Detect rising broadband RMS events with warmup, level floor and hysteresis."""
    validate_samples(samples)
    rate = sample_rate(rate_hz)
    fast_coeff, slow_coeff = _coefficient(config.fast_s, rate), _coefficient(config.slow_s, rate)
    warmup = _ceil(config.warmup_s * rate)
    confirmations = max(1, _ceil(config.confirm_s * rate))
    refractory = _ceil(config.refractory_s * rate)
    floor = config.min_rms**2
    baseline_floor = floor / config.enter_ratio**2
    fast, slow = 0., 0.
    armed = True
    pending = 0
    ready_after = 0
    results = []
    for index, value in enumerate(samples):
        power = value**2
        fast += fast_coeff * (power - fast)
        slow += slow_coeff * (power - slow)
        ratio = sqrt(fast / max(baseline_floor, slow))
        if index < warmup:
            continue
        if ratio <= config.rearm_ratio or fast < floor:
            armed = True
        if not armed or index < ready_after or fast < floor or ratio < config.enter_ratio:
            pending = 0
            continue
        pending += 1
        if pending == confirmations:
            results.append(Onset(index - pending + 1, index, sqrt(fast), ratio))
            pending, armed, ready_after = 0, False, index + refractory
    return tuple(results)


@dataclass(frozen=True)
class Analysis:
    rate_hz: int
    window_frames: int
    hop_frames: int
    window: Window = Window.HANN

    def __post_init__(self) -> None:
        sample_rate(self.rate_hz)
        _fft_size(self.window_frames)
        if type(self.window) is not Window or type(self.hop_frames) is not int or not 1 <= self.hop_frames <= self.window_frames:
            raise ValueError("invalid_window_or_hop_frames")


@dataclass(frozen=True)
class FeatureFrame:
    first_sample: int
    centre_sample: Fraction
    ready_after_sample: int
    level: SignalLevel
    energy: tuple[BandEnergy, ...]
    peak_hz: Fraction | None


def analyze_windows(samples: tuple[float, ...], config: Analysis, bands: tuple[Band, ...]) -> tuple[FeatureFrame, ...]:
    """Complete windows only. Ready time marks the end-exclusive sample boundary."""
    validate_samples(samples)
    size = config.window_frames
    bins = _band_bins(bands, config.rate_hz, size)
    starts = range(0, len(samples) - size + 1, config.hop_frames)
    if len(starts) > 4096:
        raise ValueError("too_many_reference_analysis_windows")
    result = []
    for start in starts:
        end = start + size
        block = samples[start:end]
        spectrum = power_spectrum(block, config.rate_hz, config.window)
        result.append(FeatureFrame(start, Fraction(start + end, 2), end, signal_level(block),
                                   _energies(spectrum, bins), spectrum.peak_hz()))
    return tuple(result)
