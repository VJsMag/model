"""Exact signal estimates for a declared LED canvas and controller topology."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from enum import StrEnum
from fractions import Fraction
from itertools import combinations
from math import ceil

from .led_types import Cabinet, CabinetProfile, Feed, Mode, Plan, Processor, Raster, Role, Run, ServerOutput, Window
from .signal_budget import nonnegative, video_payload
from .signal_types import Clock, ClockMethod

type Subject = tuple[str, ...]
type PortKey = tuple[str, str]


class Severity(StrEnum):
    BLOCKED = "blocked"
    UNKNOWN = "unknown"
    WARNING = "warning"


@dataclass(frozen=True, order=True)
class Finding:
    subject: Subject
    code: str
    severity: Severity


@dataclass(frozen=True)
class PanelLayout:
    columns: int
    rows: int
    installed_cabinets: int
    spare_cabinets: int
    raster: Raster
    excess_pixels: int
    nominal_width_mm: Fraction | None
    nominal_height_mm: Fraction | None


def panel_layout(requested: Raster, cabinet: CabinetProfile, spare_fraction: Fraction) -> PanelLayout:
    """Rectangular, aligned cabinet grid. Spare units are stock, outside the signal map."""
    spare = nonnegative(spare_fraction)
    if spare > 1:
        raise ValueError("spare_stock_fraction_exceeds_one")
    panel = cabinet.raster
    cols = -(-requested.width // panel.width)
    rows = -(-requested.height // panel.height)
    raster = Raster(cols * panel.width, rows * panel.height)
    return PanelLayout(cols, rows, cols * rows, ceil(cols * rows * spare), raster, raster.pixels - requested.pixels,
                       None if cabinet.pitch_mm_x is None else raster.width * cabinet.pitch_mm_x,
                       None if cabinet.pitch_mm_y is None else raster.height * cabinet.pitch_mm_y)


@dataclass(frozen=True)
class CanvasEstimate:
    raster: Raster
    cabinet_bounds: Window
    cabinet_pixels: int
    effective_pixels: int
    blank_pixels: int


@dataclass(frozen=True)
class FeedEstimate:
    id: str
    active_bit_s: Fraction
    wire_bit_s: Fraction
    spare_wire_bit_s: Fraction | None
    basis: str


@dataclass(frozen=True)
class RunEstimate:
    processor: str
    output_port: str
    mapped_cabinets: int
    mapped_pixels: int
    active_bit_s: Fraction
    wire_bit_s: Fraction
    spare_cabinets: int | None
    spare_pixels: int | None
    spare_wire_bit_s: Fraction | None
    basis: str


@dataclass(frozen=True)
class ProcessorEstimate:
    id: str
    mapped_pixel_copies: int
    spare_mapped_pixels: int | None
    spare_output_ports: int


@dataclass(frozen=True)
class Path:
    cabinet: str
    run: PortKey
    address: int
    feed: str
    primary_run: bool
    primary_feed: bool
    failure_domains: frozenset[Subject]

    @property
    def subjects(self) -> tuple[Subject, ...]:
        return (("plan",), ("cabinet", self.cabinet), ("processor", self.run[0]),
                ("run", *self.run), ("feed", self.feed))


@dataclass(frozen=True)
class SignalPlan:
    canvas: CanvasEstimate
    feeds: tuple[FeedEstimate, ...]
    runs: tuple[RunEstimate, ...]
    processors: tuple[ProcessorEstimate, ...]
    findings: tuple[Finding, ...]
    paths: tuple[Path, ...]
    status: str = field(default="estimated_from_declared_inputs", init=False)


@dataclass
class Topology:
    cabinets: dict[str, Cabinet]
    processors: dict[str, Processor]
    outputs: dict[str, ServerOutput]
    feeds: dict[str, Feed]
    runs: dict[PortKey, Run]

    @classmethod
    def from_plan(cls, plan: Plan) -> "Topology":
        topology = cls({x.id: x for x in plan.cabinets}, {x.id: x for x in plan.processors},
                       {x.id: x for x in plan.outputs}, {x.id: x for x in plan.feeds}, {x.key: x for x in plan.runs})
        endpoints: set[PortKey] = set()
        server_outputs: set[str] = set()
        priorities: set[tuple[str, Role]] = set()
        for feed in plan.feeds:
            target = topology.processors.get(feed.processor)
            endpoint = (feed.processor, feed.input_port)
            priority = (feed.processor, feed.priority)
            if (target is None or feed.input_port not in {port.id for port in target.profile.inputs}
                    or feed.server_output not in topology.outputs):
                raise ValueError("feed_references_unknown_port")
            if endpoint in endpoints or feed.server_output in server_outputs or priority in priorities:
                raise ValueError("duplicate_feed_endpoint_or_priority")
            endpoints.add(endpoint)
            server_outputs.add(feed.server_output)
            priorities.add(priority)
        for run in plan.runs:
            target = topology.processors.get(run.processor)
            if target is None or run.output_port not in {port.id for port in target.profile.outputs}:
                raise ValueError("run_references_unknown_port")
            if any(item.cabinet not in topology.cabinets for item in run.addresses):
                raise ValueError("run_references_unknown_cabinet")
        return topology


def _union_pixels(windows: list[Window], canvas: Raster) -> int:
    rectangles = [(w.x, min(w.x + w.size.width, canvas.width), w.y, min(w.y + w.size.height, canvas.height))
                  for w in windows if w.x < canvas.width and w.y < canvas.height]
    cuts = sorted({x for left, right, _, _ in rectangles for x in (left, right)})
    total = 0
    for start, end in zip(cuts, cuts[1:]):
        intervals = sorted((top, bottom) for left, right, top, bottom in rectangles if left <= start < right)
        height = covered_to = 0
        for top, bottom in intervals:
            if bottom > covered_to:
                height += bottom - max(top, covered_to)
                covered_to = bottom
        total += (end - start) * height
    return total


def _canvas(plan: Plan, findings: set[Finding]) -> CanvasEstimate:
    canvas = Window(0, 0, plan.canvas)
    positioned = [(item.id, item.window) for item in plan.cabinets]
    for name, window in positioned:
        if not canvas.contains(window):
            findings.add(Finding(("cabinet", name), "cabinet_outside_canvas", Severity.BLOCKED))
    for (a, first), (b, second) in combinations(positioned, 2):
        if (max(first.x, second.x) < min(first.x + first.size.width, second.x + second.size.width)
                and max(first.y, second.y) < min(first.y + first.size.height, second.y + second.size.height)):
            findings.update(Finding(("cabinet", key), "cabinet_canvas_overlap", Severity.BLOCKED) for key in (a, b))
    windows = [window for _, window in positioned]
    x, y = min(w.x for w in windows), min(w.y for w in windows)
    width = max(w.x + w.size.width for w in windows) - x
    height = max(w.y + w.size.height for w in windows) - y
    covered = _union_pixels(windows, plan.canvas)
    return CanvasEstimate(plan.canvas, Window(x, y, Raster(width, height)), sum(w.size.pixels for w in windows),
                          covered, plan.canvas.pixels - covered)


def _capacity[T: (int, Fraction)](limit: T | None, used: T, subject: Subject, code: str,
                                  findings: set[Finding]) -> T | None:
    if limit is None:
        findings.add(Finding(subject, code + "_unknown", Severity.UNKNOWN))
        return None
    if used > limit:
        findings.add(Finding(subject, code + "_exceeded", Severity.BLOCKED))
    return limit - used


def check_clock(actual: Clock | None, reference: Clock | None, subject: Subject, findings: set[Finding]) -> None:
    if reference is None:
        return
    if actual is None or not actual.described:
        findings.add(Finding(subject, "clock_reference_unknown", Severity.UNKNOWN))
    elif actual != reference:
        findings.add(Finding(subject, "clock_domain_or_profile_mismatch", Severity.BLOCKED))


def check_mode(actual: Mode, expected: Mode, subject: Subject, findings: set[Finding]) -> None:
    if actual.raster != expected.raster:
        findings.add(Finding(subject, "processor_raster_mismatch", Severity.BLOCKED))
    if actual.refresh_hz != expected.refresh_hz:
        findings.add(Finding(subject, "signal_refresh_mismatch", Severity.BLOCKED))
    if (actual.sampling, actual.bits_per_component) != (expected.sampling, expected.bits_per_component):
        findings.add(Finding(subject, "signal_color_format_mismatch", Severity.BLOCKED))


def _feed(feed: Feed, topo: Topology, required: Clock | None, findings: set[Finding]) -> FeedEstimate:
    server = topo.outputs[feed.server_output]
    processor = topo.processors[feed.processor]
    port = next(item for item in processor.profile.inputs if item.id == feed.input_port)
    subject = ("feed", feed.id)
    mode = server.timing
    check_mode(mode, processor.profile.input_mode, subject, findings)
    check_clock(server.clock, required, subject, findings)
    if required is not None and required.method is ClockMethod.GENLOCK and required.rate_hz != mode.refresh_hz:
        findings.add(Finding(subject, "genlock_rate_mismatch", Severity.BLOCKED))
    if server.profile.connector != port.connector:
        findings.add(Finding(subject, "feed_connector_mismatch", Severity.BLOCKED))
    for options, label in ((server.profile.supported_modes, "server_mode"), (feed.edid.modes if feed.edid else None, "edid")):
        if options is None:
            findings.add(Finding(subject, label + "_unknown", Severity.UNKNOWN))
        elif mode not in options:
            findings.add(Finding(subject, label + "_mode_unsupported", Severity.BLOCKED))
    if server.profile.revision.version is None:
        findings.add(Finding(subject, "server_revision_unknown", Severity.UNKNOWN))
    active = video_payload(mode.raster.width, mode.raster.height, mode.refresh_hz,
                           mode.bits_per_component, mode.sampling).value
    wire = feed.wire.wire_rate(active)
    margins = []
    for endpoint, label in ((server.profile, "server_wire_limit"), (port, "processor_input_wire_limit")):
        limit = endpoint.max_wire_bit_s
        if endpoint.wire_basis != feed.wire.basis:
            findings.add(Finding(subject, label + "_basis_mismatch", Severity.UNKNOWN))
            limit = None
        margins.append(_capacity(limit, wire, subject, label, findings))
    spare = min(margins[0], margins[1]) if margins[0] is not None and margins[1] is not None else None
    return FeedEstimate(feed.id, active, wire, spare, feed.wire.basis)


def _run(run: Run, topo: Topology, findings: set[Finding]) -> RunEstimate:
    processor = topo.processors[run.processor]
    profile = processor.profile
    limit = next(port.limits for port in profile.outputs if port.id == run.output_port)
    subject = ("run", *run.key)
    if {a.slot for a in run.addresses} != set(range(1, len(run.addresses) + 1)):
        findings.add(Finding(subject, "cabinet_address_slots_mismatch", Severity.BLOCKED))
    if len({a.cabinet for a in run.addresses}) != len(run.addresses):
        findings.add(Finding(subject, "cabinet_repeated_on_output", Severity.BLOCKED))

    mode = profile.panel_transfer
    pixels = 0
    active = Fraction(0)
    for address in run.addresses:
        cabinet = topo.cabinets[address.cabinet]
        panel = cabinet.profile
        if not processor.window.contains(cabinet.window):
            findings.add(Finding(subject, "mapped_cabinet_outside_processor_window", Severity.BLOCKED))
        if panel.timings is None:
            findings.add(Finding(subject, "cabinet_scan_profile_unknown", Severity.UNKNOWN))
        elif profile.panel_timing not in panel.timings:
            findings.add(Finding(subject, "cabinet_scan_refresh_or_depth_mismatch", Severity.BLOCKED))
        if panel.revision.version is None:
            findings.add(Finding(subject, "cabinet_revision_unknown", Severity.UNKNOWN))
        pixels += panel.raster.pixels
        active += video_payload(panel.raster.width, panel.raster.height, mode.refresh_hz,
                                mode.bits_per_component, mode.sampling).value
    wire = run.wire.wire_rate(active)
    ceiling = limit.max_wire_bit_s
    if limit.wire_basis != run.wire.basis:
        findings.add(Finding(subject, "port_wire_limit_basis_mismatch", Severity.UNKNOWN))
        ceiling = None
    return RunEstimate(*run.key, len(run.addresses), pixels, active, wire,
                       _capacity(limit.max_cabinets, len(run.addresses), subject, "port_cabinet_limit", findings),
                       _capacity(limit.max_pixels, pixels, subject, "port_pixel_limit", findings),
                       _capacity(ceiling, wire, subject, "port_wire_limit", findings), run.wire.basis)


def _processors(plan: Plan, runs: tuple[RunEstimate, ...], findings: set[Finding]) -> tuple[ProcessorEstimate, ...]:
    results = []
    wall = Window(0, 0, plan.canvas)
    for processor in sorted(plan.processors, key=lambda x: x.id):
        profile, window = processor.profile, processor.window
        subject = ("processor", processor.id)
        if profile.revision.version is None:
            findings.add(Finding(subject, "processor_revision_unknown", Severity.UNKNOWN))
        if not wall.contains(window) or profile.input_mode.raster != window.size:
            findings.add(Finding(subject, "incorrect_processor_canvas_raster", Severity.BLOCKED))
        if profile.max_canvas is None:
            findings.add(Finding(subject, "processor_canvas_limit_unknown", Severity.UNKNOWN))
        elif not Window(0, 0, profile.max_canvas).contains(Window(0, 0, window.size)):
            findings.add(Finding(subject, "processor_canvas_limit_exceeded", Severity.BLOCKED))
        check_clock(processor.clock, plan.required_clock, subject, findings)
        mapped = [run for run in runs if run.processor == processor.id]
        total = sum(run.mapped_pixels for run in mapped)
        results.append(ProcessorEstimate(processor.id, total,
                                         _capacity(profile.max_mapped_pixels, total, subject,
                                                   "processor_mapped_pixel_limit", findings),
                                         len(profile.outputs) - len(mapped)))
    return tuple(results)


def _paths(topo: Topology, clock_domain: str | None, findings: set[Finding]) -> tuple[Path, ...]:
    by_processor: dict[str, list[Feed]] = defaultdict(list)
    for feed in sorted(topo.feeds.values(), key=lambda item: (item.priority is Role.BACKUP, item.id)):
        by_processor[feed.processor].append(feed)
    paths: dict[str, list[Path]] = defaultdict(list)
    runs_used: Counter[tuple[str, Role]] = Counter()
    for run in sorted(topo.runs.values(), key=lambda x: (x.role is Role.BACKUP, x.key)):
        processor = topo.processors[run.processor]
        for address in sorted(run.addresses, key=lambda item: (item.slot, item.cabinet)):
            runs_used[address.cabinet, run.role] += 1
            for feed in by_processor[run.processor]:
                server = topo.outputs[feed.server_output]
                domains = frozenset({
                    ("processor", processor.id), ("server_output", server.id), ("run", *run.key), ("feed", feed.id),
                    *(("domain", name) for name in
                      (processor.failure_domain, server.failure_domain, run.failure_domain, feed.failure_domain)),
                })
                if clock_domain is not None:
                    domains = domains | {("domain", clock_domain)}
                paths[address.cabinet].append(Path(address.cabinet, run.key, address.slot, feed.id,
                                                   run.role is Role.PRIMARY, feed.priority is Role.PRIMARY, domains))
    for cabinet in sorted(topo.cabinets):
        subject = ("cabinet", cabinet)
        if runs_used[cabinet, Role.PRIMARY] != 1 or runs_used[cabinet, Role.BACKUP] > 1:
            findings.add(Finding(subject, "missing_or_ambiguous_cabinet_route", Severity.BLOCKED))
        available = paths[cabinet]
        primary = next((path for path in available if path.primary_run and path.primary_feed), None)
        alternates = [path for path in available if not (path.primary_run and path.primary_feed)]
        if primary is None:
            findings.add(Finding(subject, "primary_feed_path_missing", Severity.BLOCKED))
        elif alternates and all(primary.failure_domains & path.failure_domains for path in alternates):
            findings.add(Finding(subject, "redundancy_shares_failure_domain", Severity.WARNING))
        elif not alternates and runs_used[cabinet, Role.BACKUP]:
            findings.add(Finding(subject, "backup_feed_path_missing", Severity.WARNING))
    return tuple(path for cabinet in sorted(paths) for path in paths[cabinet])


def estimate(plan: Plan) -> SignalPlan:
    """Estimate capacities from declarations. Use private evidence assessment for documented specs."""
    topology = Topology.from_plan(plan)
    findings: set[Finding] = set()
    if plan.required_clock is not None and plan.clock_failure_domain is None:
        findings.add(Finding(("plan",), "clock_distribution_failure_domain_unknown", Severity.WARNING))
    canvas = _canvas(plan, findings)
    feeds = tuple(_feed(topology.feeds[key], topology, plan.required_clock, findings) for key in sorted(topology.feeds))
    runs = tuple(_run(topology.runs[key], topology, findings) for key in sorted(topology.runs))
    processors = _processors(plan, runs, findings)
    paths = _paths(topology, plan.clock_failure_domain, findings)
    return SignalPlan(canvas, feeds, runs, processors, tuple(sorted(findings)), paths)
