"""Offline simulator, synthetic evaluations and knowledge taxonomy for interactive AV."""

import argparse
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
import json
from math import sqrt
from statistics import fmean

from .interaction import (
    Cadence, Calibration, Curve, Design, Feature, Filter, InputLink, Mapping, Microcontroller, MidiControl, Mix,
    Modality, OscControl, Parameter, ParameterDomain, Pipeline, Render, Sensor, SerialFormat, Unit,
)
from .interaction_sim import ConsentWindow, DeviceEvent, Simulation, SyntheticSample, SyntheticTrace, simulate
from .interaction_taxonomy import PATTERNS, TECHNIQUES
from .lineage import RevisionKey

DESIGN = Design("fixture-rehearsal", "Explore a sensor zone or choose the ambient viewing path.",
                "The ambient viewing path remains available.", "The artwork has responded to an input.")


def sensor(channel: str, modality: Modality, feature: Feature, unit: Unit, high: float,
           config: Filter = Filter(), link: InputLink = InputLink(), *, periodic: bool = True) -> Sensor:
    revision = RevisionKey("synthetic-interaction", channel, "r1")
    calibration = RevisionKey("synthetic-interaction-calibration", channel, "r1")
    return Sensor(channel, revision, modality, feature, Cadence(Fraction(20) if periodic else None),
                  Calibration(revision, calibration, "synthetic two-point reference", 0., 100., 0., high, high / 100, unit),
                  config, link, expected_noise_sigma=high / 50)


def samples(source: Sensor, values: tuple[float, ...], *, confidence: tuple[float, ...] | None = None,
            latency_us: int = 0) -> tuple[SyntheticSample, ...]:
    return tuple(SyntheticSample(source.id, source.revision, i, 50_000 * i, 50_000 * i + latency_us,
                                 value, confidence[i] if confidence is not None else 1.)
                 for i, value in enumerate(values))


def bind(source: Sensor, parameter: str, curve: Curve = Curve.LINEAR, *, priority: int = 1) -> Mapping:
    return Mapping(source.id, parameter, source.calibration.unit, source.calibration.output_min,
                   source.calibration.output_max, 0., 1., curve, priority)


def permission(source: Sensor, end: int) -> ConsentWindow:
    return ConsentWindow(source.id, source.revision, DESIGN.purpose, 0, end)


@dataclass(frozen=True)
class Scenario:
    name: str
    pipeline: Pipeline
    trace: SyntheticTrace
    consent: tuple[ConsentWindow, ...] = ()

    def run(self) -> Simulation:
        return simulate(self.pipeline, self.trace, consent=self.consent)


def environment() -> tuple[Scenario, Scenario]:
    filtering = Filter(median_window=3, alpha=.5, processing_us=2000)
    light = sensor("light", Modality.ENVIRONMENT, Feature.ILLUMINANCE, Unit.LUX, 1000., filtering)
    warmth = sensor("room", Modality.ENVIRONMENT, Feature.TEMPERATURE, Unit.CELSIUS, 40.)
    pattern = (50., 51., 49., 72., 32., 50., 52., 48., 50., 51., 49.)
    trace = SyntheticTrace(600_000, frozenset({"light", "room"}),
                           samples(light, pattern, latency_us=5000) + samples(warmth, (50.,) * 11))
    scale = Parameter("glow", .5, Mix.MEAN, .1, "A quiet shift in glow should preserve a steady atmosphere.")
    hue = Parameter("warmth", .5, Mix.MEAN, .1, "Room warmth slowly affects the colour atmosphere.")
    render = Render(Fraction(20), 8_000, 70_000)
    filtered = Pipeline((light, warmth), (scale, hue), (bind(light, "glow"), bind(warmth, "warmth")), render, DESIGN)
    raw = replace(filtered, sensors=(replace(light, filter=Filter(processing_us=2000)), warmth))
    return Scenario("environment-unfiltered", raw, trace), Scenario("environment-filtered", filtered, trace)


def movement() -> tuple[Scenario, ...]:
    filtering = Filter(median_window=3, alpha=.6, reacquire_samples=2, freshness_us=120_000, processing_us=3000)
    depth = sensor("depth", Modality.DEPTH_CAMERA, Feature.RANGE, Unit.METRE, 6., filtering)
    flow = sensor("flow", Modality.OPTICAL_FLOW, Feature.FLOW, Unit.PIXEL_PER_SECOND, 250.)
    duration = 550_000
    stable = samples(depth, (70., 65., 50., 34., 30., 30., 45., 55.), latency_us=6000)
    noisy = samples(depth, (70., 65., 95., 34., 30., 30., 45., 55.),
                    confidence=(1., 1., .08, 1., 1., 1., 1., 1.), latency_us=6000)
    other = samples(flow, (12., 22., 30., 45., 56., 37., 20., 12.))
    size = Parameter("presence", .15, Mix.PRIORITY, .2, "A closer approach makes an expanding shape.")
    texture = Parameter("texture", .1, Mix.MEAN, .1, "Group movement sets the density of a sound texture.",
                        ParameterDomain.SOUND)
    pipeline = Pipeline((depth, flow), (size, texture), (bind(depth, "presence", Curve.INVERTED), bind(flow, "texture")),
                        Render(Fraction(20), 8000, 60_000), DESIGN)
    consent = tuple(permission(item, duration) for item in (depth, flow))
    trace = SyntheticTrace(duration, frozenset({"depth", "flow"}), stable + other)
    return (
        Scenario("stable-movement", pipeline, trace, consent),
        Scenario("unstable-tracking-and-sample-loss", pipeline, replace(trace, samples=(*noisy[:4], *noisy[5:], *other)),
                 consent),
        Scenario("missing-depth-device", pipeline, replace(trace, initially_present=frozenset({"flow"})), consent),
        Scenario("dropped-render-frames", pipeline, replace(trace, dropped_frames=frozenset({2, 3})), consent),
        Scenario("opt-in-withdrawal", pipeline, trace, (replace(consent[0], revoked_us=252_000), consent[1])),
        Scenario("no-audience-opt-in", pipeline, trace),
    )


def controls() -> tuple[Scenario, ...]:
    board = Microcontroller("synthetic-touch-board", "rev-a", "fw-1", "fixture-microsecond-clock")
    touch = sensor("touch", Modality.CAPACITIVE, Feature.CONTACT, Unit.NORMALIZED, 1.,
                   link=InputLink(SerialFormat(board, 115_200, 8, "none", 1, "scalar-v1")), periodic=False)
    midi = sensor("midi", Modality.CONTROLLER, Feature.CONTROL, Unit.NORMALIZED, 1.,
                  link=InputLink(MidiControl(1, 21)), periodic=False)
    osc = sensor("osc", Modality.CONTROLLER, Feature.CONTROL, Unit.NORMALIZED, 1.,
                  link=InputLink(OscControl("/fixture/texture")), periodic=False)
    duration = 300_000
    focus = Parameter("focus", .3, Mix.FALLBACK_ON_CONFLICT, .15, "A shared centre should settle when commands disagree.")
    texture = Parameter("texture", .3, Mix.PRIORITY, .1, "An explicit control offers an alternate way to affect texture.")
    trace = SyntheticTrace(duration, frozenset({"touch", "midi", "osc"}),
                           samples(touch, (90., 70., 85.)) + samples(midi, (10., 70., 15.)) + samples(osc, (50., 80., 40.)))
    pipeline = Pipeline((touch, midi, osc), (focus, texture),
                        (bind(touch, "focus", priority=2), bind(midi, "focus"), bind(osc, "texture")),
                        Render(Fraction(20), 5000, 60_000), DESIGN)
    consent = tuple(permission(item, duration) for item in pipeline.sensors)
    override = replace(pipeline, parameters=(replace(focus, mix=Mix.PRIORITY), texture))
    return (
        Scenario("interaction-conflict-fallback", pipeline, trace, consent),
        Scenario("intentional-controller-priority", override, trace, consent),
        Scenario("touch-device-reconnect", pipeline,
                 replace(trace, device_events=(DeviceEvent("touch", 60_000, False), DeviceEvent("touch", 140_000, True))),
                 consent),
    )


def _rms_glow(result: Simulation) -> float:
    return sqrt(fmean((value.value - .5)**2 for frame in result.frames for value in frame.parameters
                      if value.id == "glow" and value.response == "mapped_sample"))


def _step_delay(scenario: Scenario) -> Fraction:
    onset_us = 100_000
    changing = samples(scenario.pipeline.sensors[0], (20., 20.) + (80.,) * 9, latency_us=5000)
    trace = replace(scenario.trace, samples=changing + tuple(x for x in scenario.trace.samples if x.sensor == "room"))
    for frame in simulate(scenario.pipeline, trace).frames:
        if any(value.id == "glow" and value.response == "mapped_sample" and value.value >= .74 for value in frame.parameters):
            return frame.presentation_us - onset_us
    raise RuntimeError("synthetic_step_threshold_not_reached")


def evaluation() -> dict[str, object]:
    raw_case, filtered_case = environment()
    noisy, filtered = raw_case.run(), filtered_case.run()
    results: dict[str, object] = {
        "environment-unfiltered": asdict(noisy), "environment-filtered": asdict(filtered),
    }
    for scenario in (*movement(), *controls()):
        results[scenario.name] = asdict(scenario.run())
    return {
        "status": "synthetic_model_only",
        "noise_trial": {
            "fixture_reference_normalized": .5,
            "rms_unfiltered": _rms_glow(noisy),
            "rms_filtered": _rms_glow(filtered),
            "basis": "Rendered normalized glow compared with a known steady synthetic input.",
        },
        "step_trial": {
            "unfiltered_90_percent_us": _step_delay(raw_case),
            "filtered_90_percent_us": _step_delay(filtered_case),
            "basis": "Synthetic normalized glow step from 0.20 to 0.80, measured at the 0.74 threshold.",
        },
        "scenarios": results,
    }


def _json_value(value: object) -> object:
    if isinstance(value, Fraction):
        return {"numerator": value.numerator, "denominator": value.denominator}
    raise TypeError("unsupported_interaction_report_value")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", nargs="?", choices=("evaluate", "taxonomy"), default="evaluate")
    options = parser.parse_args(argv)
    artifact = (evaluation() if options.artifact == "evaluate" else
                {"techniques": [asdict(item) for item in TECHNIQUES], "patterns": [asdict(item) for item in PATTERNS]})
    print(json.dumps(artifact, sort_keys=True, indent=2, default=_json_value, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
